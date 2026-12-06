"""Веб-API «UX-рецензент сайта» (FastAPI).

Локальный запуск из папки урока (venv активирован):
    uvicorn api:app --host 127.0.0.1 --port 8000

Всё под /api (фронтенд и API будут за одним Caddy, CORS не нужен):
    POST /api/review  — тело {"url": "..."}, ответ — UXReport в JSON;
    GET  /api/health  — {"status": "ok"}, без обращения к LLM;
    /api/docs         — Swagger.

Ошибки — JSON {"error": "<код>", "detail": "<текст по-русски>"}.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from openai import (
    APIConnectionError,
    APIError,
    APIStatusError,
    RateLimitError,
)
from pydantic import BaseModel, Field

from agent import ReportLanguageError, StructuredLLM, UXReport, run
from openai_module import LLMClient, LLMConfigError, LLMResponseError
from page_fetcher import (
    FetchError,
    ForbiddenAddressError,
    InvalidUrlError,
    NotHtmlError,
    PageTooLargeError,
)

logger = logging.getLogger("api")

# --- Константы -------------------------------------------------------------
# Формат лога — как в agent.py.
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
# Предел длины URL в теле запроса.
MAX_URL_LENGTH = 2048
# Сколько анализов может идти одновременно (защита расходов на LLM).
MAX_CONCURRENT_REVIEWS = 2
# Через сколько секунд клиенту стоит повторить запрос после 429.
RETRY_AFTER_SECONDS = 30
# Сколько символов адреса писать в лог.
LOG_URL_LIMIT = 200

# Слоты анализа. Один процесс uvicorn — один семафор на всё приложение.
REVIEW_SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT_REVIEWS)

# Общие тексты: подробности ошибок пользователю не показываем, они в логе.
BUSY_TEXT = "Сервис занят, повторите позже"
LLM_BAD_RESPONSE_TEXT = (
    "Модель вернула некорректный ответ. Повторите запрос позже."
)
LLM_WRONG_LANGUAGE_TEXT = (
    "Модель написала отчёт не на русском языке. Повторите запрос позже."
)
LLM_UNAVAILABLE_TEXT = "Сервис анализа временно недоступен, повторите позже."
INTERNAL_TEXT = "Внутренняя ошибка сервера. Повторите запрос позже."
VALIDATION_TEXT = (
    'Неверное тело запроса: нужен JSON вида {"url": "https://example.com"}, '
    f"url — строка от 1 до {MAX_URL_LENGTH} символов."
)


# --- Схемы -------------------------------------------------------------------
class ReviewRequest(BaseModel):
    """Тело POST /api/review."""

    url: str = Field(
        min_length=1,
        max_length=MAX_URL_LENGTH,
        description="Адрес страницы, например https://example.com",
    )


class ErrorBody(BaseModel):
    """Тело ответа с ошибкой."""

    error: str
    detail: str


class HealthBody(BaseModel):
    """Ответ GET /api/health."""

    status: str


# --- Вспомогательные функции -------------------------------------------------
def configure_logging() -> None:
    """Вывод логов приложения в stderr (если корневой логгер не настроен)."""
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)


def url_for_log(url: str) -> str:
    """Адрес для лога: без логина и пароля, параметров после ? и фрагмента."""
    try:
        parts = urlsplit(url.strip())
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        return "<неверный URL>"
    netloc = host if port is None else f"{host}:{port}"
    short = urlunsplit((parts.scheme, netloc, parts.path, "", ""))
    return short[:LOG_URL_LIMIT] or "<пусто>"


def error_response(
    status: int, code: str, detail: str, headers: dict[str, str] | None = None
) -> JSONResponse:
    """JSON-ответ с ошибкой в едином формате."""
    return JSONResponse(
        status_code=status,
        content=ErrorBody(error=code, detail=detail).model_dump(),
        headers=headers,
    )


def classify_error(exc: Exception) -> tuple[int, str, str]:
    """Статус, код и текст для пользователя по исключению из run().

    Порядок проверок важен: подклассы — раньше базовых классов.
    """
    # Ошибки загрузки: их тексты уже понятны пользователю.
    if isinstance(exc, InvalidUrlError):
        return 400, "invalid_url", str(exc)
    if isinstance(exc, ForbiddenAddressError):
        return 400, "forbidden_address", str(exc)
    if isinstance(exc, NotHtmlError):
        return 400, "not_html", str(exc)
    if isinstance(exc, PageTooLargeError):
        return 400, "page_too_large", str(exc)
    if isinstance(exc, FetchError):
        # PageUnavailableError и любые будущие ошибки загрузки.
        return 502, "page_unavailable", str(exc)
    # Отчёт не на русском даже после повторного запроса (подкласс LLMResponseError,
    # поэтому проверяется раньше него).
    if isinstance(exc, ReportLanguageError):
        return 502, "llm_wrong_language", LLM_WRONG_LANGUAGE_TEXT
    # Ответ модели не прошёл проверку: в тексте может быть сырой ответ.
    if isinstance(exc, LLMResponseError):
        return 502, "llm_bad_response", LLM_BAD_RESPONSE_TEXT
    # Временные сбои LLM-сервиса (APITimeoutError — подкласс APIConnectionError).
    if isinstance(exc, (APIConnectionError, RateLimitError)):
        return 503, "llm_unavailable", LLM_UNAVAILABLE_TEXT
    if isinstance(exc, APIStatusError) and exc.status_code >= 500:
        return 503, "llm_unavailable", LLM_UNAVAILABLE_TEXT
    # LLMConfigError, прочие APIError (401, 400 и т. п.) и всё непредвиденное.
    return 500, "internal_error", INTERNAL_TEXT


# --- Приложение --------------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Старт: логирование, версия, LLM-клиент (один на всё приложение)."""
    configure_logging()
    logger.info("старт версия=%s", os.getenv("APP_VERSION", "dev"))
    try:
        app.state.llm = LLMClient()
    except LLMConfigError as exc:
        # Без настроек приложение не стартует; в тексте — только имя переменной.
        logger.critical("приложение не запущено: %s", exc)
        raise
    logger.info("LLM-клиент готов, модель=%s", app.state.llm.model)
    yield
    logger.info("остановка")


app = FastAPI(
    title="UX-рецензент сайта",
    version=os.getenv("APP_VERSION", "dev"),
    lifespan=lifespan,
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    redoc_url=None,
)

ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    code: {"model": ErrorBody} for code in (400, 422, 429, 500, 502, 503)
}


@app.exception_handler(RequestValidationError)
async def validation_error_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """422 в едином формате; в лог — только места ошибок, без значений."""
    places = ", ".join(
        ".".join(str(part) for part in err.get("loc", ())) for err in exc.errors()
    )
    logger.info(
        "запрос: путь=%s url=- статус=422 поля=%s", request.url.path, places
    )
    return error_response(422, "validation_error", VALIDATION_TEXT)


@app.exception_handler(Exception)
async def unexpected_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Непредвиденная ошибка вне обработчика: 500, подробности — в лог."""
    logger.exception("непредвиденная ошибка: путь=%s", request.url.path)
    return error_response(500, "internal_error", INTERNAL_TEXT)


@app.get("/api/health", response_model=HealthBody)
def health() -> HealthBody:
    """Проверка живости: без обращения к LLM и сети."""
    return HealthBody(status="ok")


@app.post("/api/review", response_model=UXReport, responses=ERROR_RESPONSES)
def review(body: ReviewRequest, request: Request) -> Any:
    """UX-рецензия страницы.

    Синхронный обработчик: FastAPI выполняет его в пуле потоков.
    Больше MAX_CONCURRENT_REVIEWS анализов одновременно не идёт —
    лишний запрос сразу получает 429.
    """
    started = time.perf_counter()
    log_url = url_for_log(body.url)
    status = 500

    if not REVIEW_SLOTS.acquire(blocking=False):
        status = 429
        logger.warning(
            "запрос: url=%s статус=%d время=%.2f с (все слоты заняты)",
            log_url, status, time.perf_counter() - started,
        )
        return error_response(
            status,
            "busy",
            BUSY_TEXT,
            headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
        )

    try:
        llm: StructuredLLM = request.app.state.llm
        report = run(body.url, llm=llm)
        status = 200
        return report
    except Exception as exc:
        status, code, detail = classify_error(exc)
        if status == 500:
            # Полная трассировка — только в лог.
            logger.exception("ошибка анализа: url=%s", log_url)
        else:
            logger.warning(
                "ошибка анализа: url=%s ошибка=%s", log_url, type(exc).__name__
            )
        return error_response(status, code, detail)
    finally:
        REVIEW_SLOTS.release()
        logger.info(
            "запрос: url=%s статус=%d время=%.2f с",
            log_url, status, time.perf_counter() - started,
        )
