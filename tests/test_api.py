"""Тесты api: успех, сопоставление ошибок и кодов, 429, health, 422, старт."""

from __future__ import annotations

import unittest
from typing import Any
from unittest.mock import MagicMock, patch

import httpx2
from fastapi.testclient import TestClient
from openai import (
    APIConnectionError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    InternalServerError,
    RateLimitError,
)

import api
import agent
from agent import Recommendation, ReportLanguageError, UXReport
from openai_module import LLMConfigError, LLMResponseError
from page_fetcher import (
    FetchedPage,
    ForbiddenAddressError,
    InvalidUrlError,
    NotHtmlError,
    PageTooLargeError,
    PageUnavailableError,
)
from page_parser import PageFacts

FAKE_LLM_URL = "https://llm.invalid/v1/chat/completions"
PAGE_URL = "https://example.com/page"


# --- Заготовки -------------------------------------------------------------
def make_report() -> UXReport:
    """Готовый отчёт, который возвращает подменённый run()."""
    facts = PageFacts(
        title="Пример",
        meta_description=None,
        has_viewport=True,
        h1_count=1,
        headings=[],
        links_count=3,
        images_total=0,
        images_without_alt=0,
        inputs_without_label=0,
        buttons_without_text=0,
    )
    rec = Recommendation(
        problem="Нет описания для поисковиков",
        suggestion="Добавить meta description",
        priority="high",
        evidence_kind="fact",
        quote=None,
        fact_name="meta_description",
        evidence_status="подтверждено",
    )
    return UXReport(
        url=PAGE_URL,
        final_url=PAGE_URL,
        summary="Страница простая и понятная.",
        strengths=["Короткий текст", "Есть h1"],
        weaknesses=["Нет описания", "Мало ссылок"],
        recommendations=[rec] * 5,
        facts=facts,
    )


def status_error(cls: Any, status: int) -> Any:
    """Ошибка HTTP-статуса openai с фейковыми запросом и ответом."""
    request = httpx2.Request("POST", FAKE_LLM_URL)
    response = httpx2.Response(status_code=status, request=request)
    return cls(f"Error code: {status}", response=response, body=None)


def llm_request() -> httpx2.Request:
    """Фейковый запрос к LLM для ошибок соединения."""
    return httpx2.Request("POST", FAKE_LLM_URL)


# Исключение из run() -> (статус, код error). detail проверяется отдельно.
ERROR_CASES: list[tuple[str, BaseException, int, str]] = [
    ("неверный URL", InvalidUrlError("Неверный URL: x"), 400, "invalid_url"),
    (
        "запрещённый адрес",
        ForbiddenAddressError("Запрещённый адрес: x"),
        400,
        "forbidden_address",
    ),
    ("не HTML", NotHtmlError("Это не HTML-страница: x"), 400, "not_html"),
    (
        "слишком большая",
        PageTooLargeError("Страница слишком большая: x"),
        400,
        "page_too_large",
    ),
    (
        "сайт недоступен",
        PageUnavailableError("Сайт недоступен: x"),
        502,
        "page_unavailable",
    ),
    (
        "плохой ответ модели",
        LLMResponseError("секретный сырой ответ", "raw"),
        502,
        "llm_bad_response",
    ),
    (
        "отчёт не на русском",
        ReportLanguageError("секретный сырой ответ", "raw"),
        502,
        "llm_wrong_language",
    ),
    ("таймаут LLM", APITimeoutError(request=llm_request()), 503, "llm_unavailable"),
    (
        "обрыв соединения LLM",
        APIConnectionError(request=llm_request()),
        503,
        "llm_unavailable",
    ),
    ("LLM 429", status_error(RateLimitError, 429), 503, "llm_unavailable"),
    ("LLM 5xx", status_error(InternalServerError, 502), 503, "llm_unavailable"),
    ("LLM 401", status_error(AuthenticationError, 401), 500, "internal_error"),
    ("LLM 400", status_error(BadRequestError, 400), 500, "internal_error"),
    (
        "нет настроек",
        LLMConfigError("Не задана переменная X"),
        500,
        "internal_error",
    ),
    ("непредвиденная", ValueError("секрет внутри"), 500, "internal_error"),
]


class ApiTestCase(unittest.TestCase):
    """Клиент с подменёнными LLMClient, логированием и run()."""

    def setUp(self) -> None:
        self.llm = MagicMock(name="llm")
        self.llm.model = "test-model"
        for target, kwargs in (
            ("api.LLMClient", {"return_value": self.llm}),
            ("api.configure_logging", {}),
        ):
            patcher = patch(target, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)
        run_patcher = patch("api.run", return_value=make_report())
        self.run_mock = run_patcher.start()
        self.addCleanup(run_patcher.stop)
        self.client = TestClient(api.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def post_review(self, body: Any) -> httpx2.Response:
        """POST /api/review с JSON-телом."""
        return self.client.post("/api/review", json=body)


# --- Тесты -----------------------------------------------------------------
class ReviewSuccessTest(ApiTestCase):
    def test_success_returns_report(self) -> None:
        response = self.post_review({"url": PAGE_URL})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["final_url"], PAGE_URL)
        self.assertEqual(len(data["recommendations"]), 5)
        self.assertEqual(data["facts"]["title"], "Пример")
        # run вызван с адресом и общим LLM-клиентом из lifespan.
        self.run_mock.assert_called_once_with(PAGE_URL, llm=self.llm)

    def test_log_has_no_query_and_credentials(self) -> None:
        url = "https://user:pass@example.com/path?token=SECRET#frag"
        with self.assertLogs("api", "INFO") as logs:
            self.post_review({"url": url})
        text = "\n".join(logs.output)
        self.assertIn("url=https://example.com/path статус=200", text)
        for secret in ("SECRET", "token", "pass", "frag"):
            self.assertNotIn(secret, text)


class ReviewErrorsTest(ApiTestCase):
    def test_error_mapping(self) -> None:
        for name, exc, status, code in ERROR_CASES:
            with self.subTest(name):
                self.run_mock.side_effect = exc
                with self.assertLogs("api", "INFO"):
                    response = self.post_review({"url": PAGE_URL})
                self.assertEqual(response.status_code, status)
                body = response.json()
                self.assertEqual(set(body), {"error", "detail"})
                self.assertEqual(body["error"], code)
                self.assertTrue(body["detail"])

    def test_two_english_answers_give_502(self) -> None:
        """Настоящий agent.run с заглушкой LLM: два английских ответа -> 502."""
        english = {
            "summary": "The page is a simple tea shop landing with a short text.",
            "strengths": ["The offer is clear and short for new visitors"] * 2,
            "weaknesses": ["The delivery terms are hidden below the first screen"] * 2,
            "recommendations": [
                {
                    "problem": "The visitor cannot quickly find the key action",
                    "suggestion": "Add a clear call to action above the fold",
                    "priority": "high",
                    "evidence_kind": "fact",
                    "quote": None,
                    "fact_name": "has_viewport",
                }
            ]
            * 5,
        }
        calls: list[str] = []

        class EnglishLLM:
            def chat_structured(self, system_prompt: str, user_prompt: str, schema: Any) -> Any:
                calls.append(user_prompt)
                return schema.model_validate(english)

        def fetcher(url: str) -> FetchedPage:
            return FetchedPage(
                url=url, final_url=url, content=b"<html><body>Tea</body></html>",
                encoding="utf-8",
            )

        self.run_mock.side_effect = lambda url, llm: agent.run(
            url, llm=EnglishLLM(), fetcher=fetcher
        )
        with self.assertLogs("api", "INFO"):
            response = self.post_review({"url": PAGE_URL})
        self.assertEqual(response.status_code, 502)
        body = response.json()
        self.assertEqual(set(body), {"error", "detail"})
        self.assertEqual(body["error"], "llm_wrong_language")
        self.assertEqual(len(calls), 2)

    def test_fetch_error_detail_is_shown(self) -> None:
        self.run_mock.side_effect = NotHtmlError("Это не HTML-страница: тип image/png.")
        response = self.post_review({"url": PAGE_URL})
        self.assertEqual(
            response.json()["detail"], "Это не HTML-страница: тип image/png."
        )

    def test_internal_details_are_hidden(self) -> None:
        cases: list[BaseException] = [
            ValueError("секрет внутри"),
            LLMResponseError("секретный сырой ответ", "raw"),
            LLMConfigError("Не задана переменная X"),
        ]
        for exc in cases:
            with self.subTest(type(exc).__name__):
                self.run_mock.side_effect = exc
                with self.assertLogs("api", "INFO"):
                    detail = self.post_review({"url": PAGE_URL}).json()["detail"]
                self.assertNotIn("секрет", detail)
                self.assertNotIn("Не задана", detail)

    def test_unexpected_error_logged_with_traceback(self) -> None:
        self.run_mock.side_effect = ValueError("сломалось")
        with self.assertLogs("api", "ERROR") as logs:
            self.post_review({"url": PAGE_URL})
        self.assertIn("ValueError: сломалось", "\n".join(logs.output))

    def test_slots_released_after_errors(self) -> None:
        self.run_mock.side_effect = PageUnavailableError("Сайт недоступен: x")
        for _ in range(api.MAX_CONCURRENT_REVIEWS + 1):
            self.post_review({"url": PAGE_URL})
        self.run_mock.side_effect = None
        self.assertEqual(self.post_review({"url": PAGE_URL}).status_code, 200)


class BusyTest(ApiTestCase):
    def test_429_when_all_slots_taken(self) -> None:
        taken = 0
        try:
            for _ in range(api.MAX_CONCURRENT_REVIEWS):
                self.assertTrue(api.REVIEW_SLOTS.acquire(blocking=False))
                taken += 1
            response = self.post_review({"url": PAGE_URL})
        finally:
            for _ in range(taken):
                api.REVIEW_SLOTS.release()
        self.assertEqual(response.status_code, 429)
        self.assertEqual(
            response.json(),
            {"error": "busy", "detail": "Сервис занят, повторите позже"},
        )
        self.assertEqual(response.headers["Retry-After"], "30")
        self.run_mock.assert_not_called()
        # Слоты освобождены — следующий запрос проходит.
        self.assertEqual(self.post_review({"url": PAGE_URL}).status_code, 200)


class HealthTest(ApiTestCase):
    def test_health(self) -> None:
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})
        self.run_mock.assert_not_called()
        self.llm.chat_structured.assert_not_called()

    def test_docs_under_api(self) -> None:
        self.assertEqual(self.client.get("/api/docs").status_code, 200)
        self.assertEqual(self.client.get("/api/openapi.json").status_code, 200)
        self.assertEqual(self.client.get("/docs").status_code, 404)


class ValidationTest(ApiTestCase):
    def test_invalid_bodies(self) -> None:
        cases: list[tuple[str, dict[str, Any]]] = [
            ("нет поля url", {"json": {}}),
            ("url не строка", {"json": {"url": 123}}),
            ("пустой url", {"json": {"url": ""}}),
            ("url длиннее 2048", {"json": {"url": "https://a.ru/" + "x" * 2040}}),
            ("тело не JSON", {"content": b"not json",
                              "headers": {"Content-Type": "application/json"}}),
        ]
        for name, kwargs in cases:
            with self.subTest(name):
                response = self.client.post("/api/review", **kwargs)
                self.assertEqual(response.status_code, 422)
                body = response.json()
                self.assertEqual(body["error"], "validation_error")
                self.assertIn("url", body["detail"])
        self.run_mock.assert_not_called()

    def test_url_of_max_length_accepted(self) -> None:
        url = "https://a.ru/" + "x" * (api.MAX_URL_LENGTH - len("https://a.ru/"))
        self.assertEqual(self.post_review({"url": url}).status_code, 200)


class LifespanTest(unittest.TestCase):
    def test_no_settings_app_does_not_start(self) -> None:
        with (
            patch("api.configure_logging"),
            patch(
                "api.LLMClient",
                side_effect=LLMConfigError("Не задана переменная OPENAI_API_KEY"),
            ),
            self.assertLogs("api", "CRITICAL") as logs,
            self.assertRaises(LLMConfigError),
            TestClient(api.app),
        ):
            pass
        self.assertIn("OPENAI_API_KEY", "\n".join(logs.output))

    def test_version_logged_on_start(self) -> None:
        llm = MagicMock()
        llm.model = "m"
        with (
            patch.dict("os.environ", {"APP_VERSION": "1.2.3"}),
            patch("api.configure_logging"),
            patch("api.LLMClient", return_value=llm),
            self.assertLogs("api", "INFO") as logs,
            TestClient(api.app),
        ):
            pass
        self.assertIn("старт версия=1.2.3", "\n".join(logs.output))


class UrlForLogTest(unittest.TestCase):
    def test_cases(self) -> None:
        cases = [
            ("https://a.ru/p?x=1#f", "https://a.ru/p"),
            ("http://u:p@a.ru:8080/", "http://a.ru:8080/"),
            ("http://[::1", "<неверный URL>"),
            ("   ", "<пусто>"),
        ]
        for url, expected in cases:
            with self.subTest(url):
                self.assertEqual(api.url_for_log(url), expected)
        self.assertEqual(len(api.url_for_log("https://a.ru/" + "x" * 500)), 200)


if __name__ == "__main__":
    unittest.main()
