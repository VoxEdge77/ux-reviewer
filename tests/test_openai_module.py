"""Тесты openai_module без сети и без .env.

Запуск из папки урока:
    python -m unittest -v
"""

from __future__ import annotations

import os
import unittest
from typing import Any
from unittest.mock import MagicMock, patch

import httpx2
from openai import (
    APIConnectionError,
    AuthenticationError,
    InternalServerError,
)
from openai.types.chat import ChatCompletion
from pydantic import BaseModel

from openai_module import LLMClient, LLMResponseError

# Фейковые настройки: тесты не видят настоящий .env.
FAKE_KEY = "sk-test-FAKE-KEY-123456"
FAKE_ENV = {
    "OPENAI_API_KEY": FAKE_KEY,
    "OPENAI_BASE_URL": "http://llm.test/v1",
    "LLM_MODEL": "test-model",
}
# Адрес для фейковых HTTP-объектов в исключениях openai.
FAKE_URL = "http://llm.test/v1/chat/completions"


# --- Тестовые схемы --------------------------------------------------------
class Item(BaseModel):
    """Вложенная модель."""

    title: str


class Report(BaseModel):
    """Схема с вложенной моделью."""

    score: int
    items: list[Item]


# --- Построители фейковых ответов и ошибок ---------------------------------
def make_completion(
    content: str | None,
    finish_reason: str = "stop",
    refusal: str | None = None,
) -> ChatCompletion:
    """Собирает ChatCompletion так, как его вернул бы SDK."""
    return ChatCompletion.model_validate(
        {
            "id": "chatcmpl-test",
            "object": "chat.completion",
            "created": 0,
            "model": "test-model",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": finish_reason,
                    "message": {
                        "role": "assistant",
                        "content": content,
                        "refusal": refusal,
                    },
                }
            ],
            "usage": {
                "prompt_tokens": 10,
                "completion_tokens": 5,
                "total_tokens": 15,
            },
        }
    )


def make_status_error(
    cls: type[InternalServerError] | type[AuthenticationError],
    status: int,
    body: object,
) -> InternalServerError | AuthenticationError:
    """Ошибка HTTP-статуса openai с фейковыми запросом и ответом."""
    request = httpx2.Request("POST", FAKE_URL)
    response = httpx2.Response(status_code=status, request=request)
    return cls(f"Error code: {status}", response=response, body=body)


def make_connection_error() -> APIConnectionError:
    """Обрыв соединения — временный сбой."""
    return APIConnectionError(request=httpx2.Request("POST", FAKE_URL))


# --- Тесты -----------------------------------------------------------------
class LLMClientTest(unittest.TestCase):
    """Проверки LLMClient с подменённым методом create."""

    def setUp(self) -> None:
        # Окружение только из FAKE_ENV; clear=True убирает настоящие переменные.
        env_patch = patch.dict(os.environ, FAKE_ENV, clear=True)
        env_patch.start()
        self.addCleanup(env_patch.stop)
        # load_dotenv подменён, чтобы не подтянуть настоящий .env.
        dotenv_patch = patch("openai_module.load_dotenv")
        dotenv_patch.start()
        self.addCleanup(dotenv_patch.stop)

        # Нулевые паузы между повторами — тесты не ждут.
        self.llm = LLMClient(retry_waits=(0, 0))

    def patch_create(self, side_effect: Any) -> MagicMock:
        """Подменяет client.chat.completions.create и возвращает мок."""
        create_patch = patch.object(
            self.llm.client.chat.completions, "create", side_effect=side_effect
        )
        mock_create: MagicMock = create_patch.start()
        self.addCleanup(create_patch.stop)
        return mock_create

    # --- structured output --------------------------------------------------
    def test_structured_valid(self) -> None:
        raw = '{"score": 7, "items": [{"title": "a"}, {"title": "b"}]}'
        mock_create = self.patch_create([make_completion(raw)])

        result = self.llm.chat_structured("sys", "user", Report)

        self.assertIsInstance(result, Report)
        self.assertEqual(result.score, 7)
        self.assertEqual([i.title for i in result.items], ["a", "b"])
        # В запрос ушла строгая схема с вложенной моделью в $defs.
        sent = mock_create.call_args.kwargs["response_format"]
        self.assertEqual(sent["type"], "json_schema")
        self.assertTrue(sent["json_schema"]["strict"])
        self.assertIn("Item", sent["json_schema"]["schema"]["$defs"])

    def test_structured_invalid_schema(self) -> None:
        raw = '{"score": "не число", "items": []}' + " " * 600
        mock_create = self.patch_create([make_completion(raw)])

        with self.assertRaises(LLMResponseError) as ctx:
            self.llm.chat_structured("sys", "user", Report)

        # Сырой ответ сохранён и обрезан до 500 символов; повторов нет.
        self.assertEqual(ctx.exception.raw_response, raw[:500])
        self.assertEqual(len(ctx.exception.raw_response), 500)
        self.assertEqual(mock_create.call_count, 1)

    # --- непригодные ответы ------------------------------------------------
    def test_refusal(self) -> None:
        self.patch_create([make_completion(None, refusal="Не могу помочь.")])

        with self.assertRaises(LLMResponseError) as ctx:
            self.llm.chat_with_system("sys", "user")

        self.assertIn("refusal", str(ctx.exception))
        self.assertEqual(ctx.exception.raw_response, "Не могу помочь.")

    def test_finish_reason_length(self) -> None:
        self.patch_create([make_completion("Начало отв", finish_reason="length")])

        with self.assertRaises(LLMResponseError) as ctx:
            self.llm.chat_with_system("sys", "user")

        self.assertIn("ответ обрезан по лимиту токенов", str(ctx.exception))
        self.assertEqual(ctx.exception.raw_response, "Начало отв")

    def test_finish_reason_content_filter(self) -> None:
        self.patch_create([make_completion("", finish_reason="content_filter")])

        with self.assertRaises(LLMResponseError) as ctx:
            self.llm.chat_with_system("sys", "user")

        self.assertIn("фильтром", str(ctx.exception))

    def test_empty_answer(self) -> None:
        self.patch_create([make_completion("   ")])

        with self.assertRaises(LLMResponseError) as ctx:
            self.llm.chat_with_system("sys", "user")

        self.assertIn("Пустой ответ", str(ctx.exception))

    # --- повторы -----------------------------------------------------------
    def test_transient_twice_then_success(self) -> None:
        mock_create = self.patch_create(
            [
                make_connection_error(),
                make_status_error(InternalServerError, 503, None),
                make_completion("ok"),
            ]
        )

        self.assertEqual(self.llm.chat_with_system("sys", "user"), "ok")
        self.assertEqual(mock_create.call_count, 3)

    def test_transient_three_times_reraises_original(self) -> None:
        errors = [make_status_error(InternalServerError, 502, None) for _ in range(3)]
        mock_create = self.patch_create(errors)

        with self.assertRaises(InternalServerError) as ctx:
            self.llm.chat_with_system("sys", "user")

        # Наружу выходит исходная ошибка последней попытки, не RetryError.
        self.assertIs(ctx.exception, errors[2])
        self.assertEqual(mock_create.call_count, 3)

    def test_auth_error_no_retry(self) -> None:
        mock_create = self.patch_create(
            [make_status_error(AuthenticationError, 401, None)]
        )

        with self.assertRaises(AuthenticationError):
            self.llm.chat_with_system("sys", "user")

        self.assertEqual(mock_create.call_count, 1)

    # --- лог: причина ошибки и отсутствие ключа ----------------------------
    def test_log_has_reason_and_no_key(self) -> None:
        reason = "Incorrect API key provided"
        self.patch_create(
            [
                make_status_error(
                    AuthenticationError, 401, {"error": {"message": reason}}
                )
            ]
        )

        # Корневой логгер, уровень DEBUG — ловим записи всех логгеров.
        with self.assertLogs(level="DEBUG") as logs:
            with self.assertRaises(AuthenticationError):
                self.llm.chat_with_system("секретный системный", "секретный вопрос")

        joined = "\n".join(logs.output)
        self.assertIn("статус=401", joined)
        self.assertIn(f"причина={reason}", joined)
        # Ключ и текст промптов не попали ни в одну запись.
        for record in logs.output:
            self.assertNotIn(FAKE_KEY, record)
            self.assertNotIn("секретный", record)

    def test_log_reason_from_detail(self) -> None:
        # Формат ошибок ProxyAPI: {"detail": "..."}.
        reason = "Insufficient balance"
        self.patch_create(
            [make_status_error(AuthenticationError, 401, {"detail": reason})]
        )

        with self.assertLogs(level="DEBUG") as logs:
            with self.assertRaises(AuthenticationError):
                self.llm.chat_with_system("sys", "user")

        self.assertIn(f"причина={reason}", "\n".join(logs.output))


if __name__ == "__main__":
    unittest.main()
