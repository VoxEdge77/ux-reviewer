"""Единственная точка обращения проекта к LLM (ProxyAPI, OpenAI-совместимый API).

Настройки берутся из переменных окружения (файл .env, образец — .env.example):
OPENAI_BASE_URL, OPENAI_API_KEY, LLM_MODEL.

Запуск проверки связи (из папки урока, venv активирован):
    python openai_module.py
"""

from __future__ import annotations

import difflib
import logging
import os
import sys
import time
from typing import TypeVar

from dotenv import load_dotenv
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    BadRequestError,
    Omit,
    OpenAI,
    RateLimitError,
    omit,
)
from openai.lib import type_to_response_format_param
from openai.types.chat import ChatCompletion, ChatCompletionMessageParam
from openai.types.chat.completion_create_params import ResponseFormat
from pydantic import BaseModel, Field, ValidationError
from tenacity import (
    Retrying,
    retry_if_exception,
    stop_after_attempt,
    wait_chain,
    wait_fixed,
)

# Логгер модуля: настройку вывода (уровень, формат) делает вызывающий код.
logger = logging.getLogger(__name__)

# --- Константы -------------------------------------------------------------
# Всего попыток на один запрос (первая + 2 повтора).
MAX_ATTEMPTS = 3
# Таймаут одной попытки по умолчанию, секунды.
DEFAULT_TIMEOUT = 20.0
# Паузы перед 2-й и 3-й попытками, секунды.
RETRY_WAITS = (2, 4)
# Сколько символов сырого ответа сохранять в исключении.
RAW_RESPONSE_LIMIT = 500
# Сколько символов причины ошибки сервиса писать в лог.
ERROR_REASON_LIMIT = 200

# Тип «любая Pydantic-модель»: chat_structured вернёт экземпляр той же схемы.
SchemaT = TypeVar("SchemaT", bound=BaseModel)


# --- Исключения ------------------------------------------------------------
class LLMConfigError(RuntimeError):
    """Не хватает настройки (переменной окружения). Значения в текст не попадают."""


class LLMResponseError(RuntimeError):
    """Ответ модели непригоден: пустой, обрезан, отказ или не прошёл схему.

    raw_response — сырой ответ модели, обрезанный до RAW_RESPONSE_LIMIT символов.
    """

    def __init__(self, message: str, raw_response: str | None = None) -> None:
        super().__init__(message)
        self.raw_response: str = (raw_response or "")[:RAW_RESPONSE_LIMIT]


# --- Какие ошибки считаем временными ---------------------------------------
def _is_transient(exc: BaseException) -> bool:
    """True — сбой временный и запрос стоит повторить.

    Повторяем: таймаут, обрыв соединения, 429 (слишком много запросов), 5xx.
    400/401/403/404 и прочие 4xx — ошибка в самом запросе, повтор не поможет.
    """
    # APITimeoutError — подкласс APIConnectionError, перечислены оба для ясности.
    if isinstance(exc, (APITimeoutError, APIConnectionError, RateLimitError)):
        return True
    return isinstance(exc, APIStatusError) and exc.status_code >= 500


def _error_reason(exc: BaseException) -> str:
    """Короткая причина ошибки для лога (до ERROR_REASON_LIMIT символов).

    Для ответов 4xx/5xx берём текст из тела ответа сервиса. Формат тела
    у разных сервисов разный, поэтому проверяем несколько вариантов:
    {"error": {"message": ...}}, {"message": ...}, {"detail": ...}
    (формат ошибок ProxyAPI), иначе всё тело текстом.
    """
    reason: str
    if isinstance(exc, APIStatusError) and exc.body is not None:
        body = exc.body
        if isinstance(body, dict):
            error = body.get("error")
            if isinstance(error, dict) and error.get("message"):
                reason = str(error["message"])
            elif body.get("message"):
                reason = str(body["message"])
            elif body.get("detail"):
                reason = str(body["detail"])
            else:
                reason = str(body)
        else:
            reason = str(body)
    else:
        # Нет тела (обрыв, таймаут) — короткий текст самой ошибки.
        reason = str(exc)
    # Переводы строк в одну строку, чтобы запись лога не разваливалась.
    return " ".join(reason.split())[:ERROR_REASON_LIMIT]


def _require_env(name: str) -> str:
    """Читает обязательную переменную окружения; в ошибке — только имя."""
    value = os.getenv(name, "").strip()
    if not value:
        raise LLMConfigError(
            f"Не задана переменная {name}: добавьте её в файл .env "
            "(образец — .env.example)."
        )
    return value


# --- Клиент ----------------------------------------------------------------
class LLMClient:
    """Обёртка над OpenAI-клиентом: повторы, логирование, проверка ответов."""

    def __init__(
        self,
        model: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        max_tokens: int | None = None,
        retry_waits: tuple[float, ...] = RETRY_WAITS,
    ) -> None:
        """retry_waits — паузы перед повторами, с; тесты передают (0, 0)."""
        # Подхватываем .env из текущей папки (уже заданные переменные не трогаем).
        load_dotenv()

        # Обязательные настройки; ключ хранится только внутри OpenAI-клиента.
        api_key = _require_env("OPENAI_API_KEY")
        # Адрес тоже обязателен: без него SDK пошёл бы напрямую на api.openai.com.
        base_url = _require_env("OPENAI_BASE_URL")

        # Модель из аргумента важнее, чем LLM_MODEL из окружения.
        self.model: str = model or _require_env("LLM_MODEL")
        self.timeout: float = timeout
        self.max_tokens: int | None = max_tokens
        self.retry_waits: tuple[float, ...] = retry_waits

        # max_retries=0 — встроенные повторы SDK выключены, повторяет tenacity.
        # timeout — предел одной попытки (одного HTTP-запроса).
        self.client: OpenAI = OpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=timeout,
            max_retries=0,
        )

    # --- Публичные методы ---------------------------------------------------
    def chat_with_system(self, system_prompt: str, user_prompt: str) -> str:
        """Обычный запрос: системная инструкция + вопрос, ответ — текст."""
        messages = self._build_messages(system_prompt, user_prompt)
        completion = self._request(messages, response_format=omit)
        return self._extract_content(completion)

    def chat_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: type[SchemaT],
    ) -> SchemaT:
        """Structured output: модель обязана ответить JSON по схеме Pydantic.

        Строгую JSON-схему (с вложенными моделями через $defs) строит
        функция SDK type_to_response_format_param; ответ мы проверяем
        сами через schema.model_validate_json. Невалидный ответ —
        LLMResponseError без повторов.
        """
        messages = self._build_messages(system_prompt, user_prompt)
        # {"type": "json_schema", "json_schema": {name, schema, strict: True}}
        response_format = type_to_response_format_param(schema)
        try:
            completion = self._request(messages, response_format=response_format)
        except BadRequestError as exc:
            # 400 на structured-запросе: в лог — схема и причина от сервиса.
            # strict не отключаем, ошибку пробрасываем дальше.
            logger.error(
                "LLM: 400 на схеме %s: %s", schema.__name__, _error_reason(exc)
            )
            raise
        content = self._extract_content(completion)

        # Проверка ответа по схеме: все ограничения Pydantic действуют здесь.
        try:
            return schema.model_validate_json(content)
        except ValidationError as exc:
            raise LLMResponseError(
                f"Ответ не прошёл проверку схемы {schema.__name__}: "
                f"ошибок {exc.error_count()}",
                content,
            ) from exc

    # --- Внутренние методы --------------------------------------------------
    @staticmethod
    def _build_messages(
        system_prompt: str, user_prompt: str
    ) -> list[ChatCompletionMessageParam]:
        """Собирает список сообщений в формате Chat Completions."""
        return [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

    def _request(
        self,
        messages: list[ChatCompletionMessageParam],
        response_format: ResponseFormat | Omit,
    ) -> ChatCompletion:
        """Один запрос к LLM с повторами tenacity только на временных сбоях."""
        # Правила повторов: до MAX_ATTEMPTS попыток, паузы 2 и 4 с,
        # только временные ошибки; после последней — исходное исключение.
        retrying = Retrying(
            stop=stop_after_attempt(MAX_ATTEMPTS),
            wait=wait_chain(*(wait_fixed(sec) for sec in self.retry_waits)),
            retry=retry_if_exception(_is_transient),
            reraise=True,
        )
        # В лог — только длина промптов, не их текст.
        prompt_chars = sum(len(str(m.get("content", ""))) for m in messages)

        for attempt in retrying:
            with attempt:
                number = attempt.retry_state.attempt_number
                started = time.perf_counter()
                try:
                    completion = self.client.chat.completions.create(
                        model=self.model,
                        messages=messages,
                        max_tokens=(
                            self.max_tokens if self.max_tokens is not None else omit
                        ),
                        response_format=response_format,
                    )
                except Exception as exc:
                    # Неудачная попытка: класс ошибки, код HTTP, причина,
                    # время, будет ли повтор.
                    elapsed = time.perf_counter() - started
                    status = getattr(exc, "status_code", "-")
                    will_retry = _is_transient(exc) and number < MAX_ATTEMPTS
                    logger.warning(
                        "LLM: модель=%s попытка=%d/%d ошибка=%s статус=%s "
                        "причина=%s время=%.2f с повтор=%s",
                        self.model, number, MAX_ATTEMPTS, type(exc).__name__,
                        status, _error_reason(exc), elapsed,
                        "да" if will_retry else "нет",
                    )
                    raise

                # Удачная попытка: время ответа и расход токенов.
                elapsed = time.perf_counter() - started
                usage = completion.usage
                logger.info(
                    "LLM: модель=%s попытка=%d/%d время=%.2f с "
                    "токены prompt=%s completion=%s total=%s промпт=%d симв.",
                    self.model, number, MAX_ATTEMPTS, elapsed,
                    usage.prompt_tokens if usage else "н/д",
                    usage.completion_tokens if usage else "н/д",
                    usage.total_tokens if usage else "н/д",
                    prompt_chars,
                )
                return completion

        # Сюда не попадаем: tenacity либо вернул ответ, либо бросил исключение.
        raise RuntimeError("Retrying завершился без результата")

    @staticmethod
    def _extract_content(completion: ChatCompletion) -> str:
        """Достаёт текст ответа и отсекает непригодные ответы."""
        if not completion.choices:
            raise LLMResponseError("Пустой ответ: в ответе нет choices.")
        choice = completion.choices[0]
        content = choice.message.content or ""

        # Ответ упёрся в max_tokens — JSON/текст почти наверняка неполный.
        if choice.finish_reason == "length":
            raise LLMResponseError("ответ обрезан по лимиту токенов", content)
        # Модель явно отказалась отвечать (поле refusal).
        if choice.message.refusal:
            raise LLMResponseError(
                "Модель отказалась отвечать (refusal).", choice.message.refusal
            )
        # Ответ остановлен фильтром содержимого.
        if choice.finish_reason == "content_filter":
            raise LLMResponseError("Ответ остановлен фильтром содержимого.", content)
        if not content.strip():
            raise LLMResponseError("Пустой ответ модели.", content)
        return content


# --- Проверка связи --------------------------------------------------------
class _TestCity(BaseModel):
    """Вложенная модель — попадёт в $defs схемы."""

    name: str
    country: str


class _TestAnswer(BaseModel):
    """Тестовая схема: вложенная модель + ограничение длины списка.

    min_length/max_length превращаются в minItems/maxItems — так проверка
    заодно покажет, принимает ли strict-режим эти ключевые слова.
    """

    cities: list[_TestCity] = Field(min_length=1, max_length=3)


def _main() -> int:
    """Три проверки связи; возвращает код выхода (0 — все прошли)."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    try:
        llm = LLMClient()
    except LLMConfigError as exc:
        print(f"[настройка] {exc}")
        return 1

    print(f"Модель: {llm.model}; таймаут попытки: {llm.timeout} с")
    failed = 0

    # (а) Есть ли модель в списке моделей провайдера.
    try:
        model_ids = [m.id for m in llm.client.models.list()]
        if llm.model in model_ids:
            print(f"(а) OK: модель {llm.model} есть в списке ({len(model_ids)} шт.)")
        else:
            failed += 1
            close = difflib.get_close_matches(llm.model, model_ids, n=5)
            print(f"(а) НЕТ: модели {llm.model} нет в списке; похожие: {close}")
    except Exception as exc:  # noqa: BLE001 — проверка, печатаем и идём дальше
        failed += 1
        print(f"(а) ОШИБКА: {type(exc).__name__}: {exc}")

    # (б) Простой текстовый запрос.
    try:
        answer = llm.chat_with_system(
            "Ты отвечаешь одним коротким предложением.",
            "Скажи «связь есть».",
        )
        print(f"(б) OK: {answer}")
    except LLMResponseError as exc:
        failed += 1
        print(f"(б) ОТВЕТ НЕГОДЕН: {exc}; сырой ответ: {exc.raw_response!r}")
    except Exception as exc:  # noqa: BLE001
        failed += 1
        print(f"(б) ОШИБКА: {type(exc).__name__}: {exc}")

    # (в) Structured output по тестовой схеме.
    try:
        result = llm.chat_structured(
            "Ты отвечаешь строго по JSON-схеме.",
            "Назови две столицы европейских стран.",
            _TestAnswer,
        )
        print(f"(в) OK: {result.model_dump()}")
    except LLMResponseError as exc:
        failed += 1
        print(f"(в) ОТВЕТ НЕГОДЕН: {exc}; сырой ответ: {exc.raw_response!r}")
    except Exception as exc:  # noqa: BLE001
        failed += 1
        print(f"(в) ОШИБКА: {type(exc).__name__}: {exc}")

    print("Итог: все проверки прошли" if failed == 0 else f"Итог: не прошло {failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(_main())
