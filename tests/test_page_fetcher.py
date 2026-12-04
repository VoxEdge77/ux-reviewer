"""Тесты page_fetcher без сети: резолвер и HTTP-сессия подменены."""

from __future__ import annotations

import io
import socket
import unittest
from unittest.mock import MagicMock

import requests
from urllib3.exceptions import MaxRetryError, ProtocolError

from page_fetcher import (
    MAX_BYTES,
    ForbiddenAddressError,
    InvalidUrlError,
    NotHtmlError,
    PageTooLargeError,
    PageUnavailableError,
    check_url,
    fetch_page,
)

PUBLIC_IP = "93.184.215.14"
# Фейковый DNS: имя -> адреса.
FAKE_DNS: dict[str, list[str]] = {
    "example.com": [PUBLIC_IP],
    "localhost": ["127.0.0.1", "::1"],
    "mixed.test": [PUBLIC_IP, "10.0.0.5"],
    "v6only.test": ["2606:2800:220:1::1"],
    "mapped.test": ["::ffff:192.168.1.1"],
}


def fake_resolver(host: str, port: int) -> list[str]:
    """Отвечает из FAKE_DNS; неизвестное имя — как ошибка DNS."""
    if host not in FAKE_DNS:
        raise socket.gaierror("not found")
    return FAKE_DNS[host]


def make_response(
    status: int = 200,
    body: bytes = b"<html><body>ok</body></html>",
    headers: dict[str, str] | None = None,
) -> requests.Response:
    """Настоящий requests.Response с телом из памяти."""
    response = requests.Response()
    response.status_code = status
    response.headers.update(
        headers if headers is not None else {"Content-Type": "text/html"}
    )
    response.raw = io.BytesIO(body)
    return response


def make_session(*responses: requests.Response) -> MagicMock:
    """Сессия, у которой get по очереди отдаёт заданные ответы."""
    session = MagicMock(spec=requests.Session)
    session.get.side_effect = list(responses)
    return session


class CheckUrlTest(unittest.TestCase):
    """Проверка схемы, порта, формата и адресов."""

    def test_bad_schemes(self) -> None:
        for url in (
            "ftp://example.com/",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "example.com",
            "gopher://example.com/",
        ):
            with self.subTest(url=url), self.assertRaises(InvalidUrlError):
                check_url(url, fake_resolver)

    def test_bad_format(self) -> None:
        for url in (
            "http://",
            "http://user:pass@example.com/",
            "http://example.com\\@127.0.0.1/",
            "http://exa mple.com/",
            "http://example.com:99999/",
        ):
            with self.subTest(url=url), self.assertRaises(InvalidUrlError):
                check_url(url, fake_resolver)

    def test_ports(self) -> None:
        with self.assertRaises(InvalidUrlError):
            check_url("http://example.com:5678/", fake_resolver)
        with self.assertRaises(InvalidUrlError):
            check_url(f"http://{PUBLIC_IP}:5432/", fake_resolver)
        # Явные 80 и 443 разрешены.
        self.assertEqual(
            check_url("https://example.com:443/a", fake_resolver),
            "https://example.com:443/a",
        )

    def test_forbidden_addresses(self) -> None:
        for url in (
            "http://localhost/",
            "http://127.0.0.1/",
            "http://10.1.2.3/",
            "http://172.17.0.2/",
            "http://192.168.0.1/",
            "http://169.254.169.254/latest/meta-data/",
            "http://100.64.0.1/",
            "http://0.0.0.0/",
            "http://[::1]/",
            "http://[fe80::1]/",
            "http://[fd00::1]/",
            "http://[::ffff:127.0.0.1]/",
            "http://mixed.test/",
            "http://mapped.test/",
        ):
            with self.subTest(url=url), self.assertRaises(ForbiddenAddressError):
                check_url(url, fake_resolver)

    def test_allowed(self) -> None:
        self.assertEqual(
            check_url("HTTPS://Example.com/path?q=1#frag", fake_resolver),
            "https://example.com/path?q=1",
        )
        self.assertEqual(check_url("http://v6only.test", fake_resolver),
                         "http://v6only.test/")

    def test_unknown_host(self) -> None:
        with self.assertRaises(PageUnavailableError):
            check_url("https://no-such-host.invalid/", fake_resolver)


class FetchPageTest(unittest.TestCase):
    """Загрузка: редиректы, статусы, тип и размер ответа."""

    def fetch(self, url: str, session: MagicMock) -> object:
        return fetch_page(url, session=session, resolver=fake_resolver)

    def test_ok(self) -> None:
        session = make_session(
            make_response(headers={"Content-Type": "text/html; charset=windows-1251"})
        )
        page = fetch_page(
            "https://example.com/", session=session, resolver=fake_resolver
        )
        self.assertEqual(page.content, b"<html><body>ok</body></html>")
        self.assertEqual(page.encoding, "windows-1251")
        # Редиректы requests выключены — их обрабатывает наш код.
        self.assertIs(session.get.call_args.kwargs["allow_redirects"], False)

    def test_xhtml_allowed(self) -> None:
        session = make_session(
            make_response(headers={"Content-Type": "application/xhtml+xml"})
        )
        page = fetch_page(
            "https://example.com/", session=session, resolver=fake_resolver
        )
        self.assertIsNone(page.encoding)

    def test_redirect_followed(self) -> None:
        session = make_session(
            make_response(301, b"", {"Location": "/new"}),
            make_response(),
        )
        page = fetch_page(
            "http://example.com/old", session=session, resolver=fake_resolver
        )
        self.assertEqual(page.final_url, "http://example.com/new")

    def test_redirect_to_internal(self) -> None:
        for location in (
            "http://127.0.0.1/admin",
            "http://localhost:80/",
            "http://169.254.169.254/",
            "http://example.com:5678/",
        ):
            with self.subTest(location=location):
                session = make_session(make_response(302, b"", {"Location": location}))
                with self.assertRaises((ForbiddenAddressError, InvalidUrlError)):
                    self.fetch("https://example.com/", session)
                # Второй запрос не делался: адрес отклонён до соединения.
                self.assertEqual(session.get.call_count, 1)

    def test_too_many_redirects(self) -> None:
        responses = [
            make_response(302, b"", {"Location": f"/r{i}"}) for i in range(6)
        ]
        session = make_session(*responses)
        with self.assertRaises(PageUnavailableError) as ctx:
            self.fetch("https://example.com/", session)
        self.assertIn("перенаправлений", str(ctx.exception))
        self.assertEqual(session.get.call_count, 6)

    def test_not_html(self) -> None:
        session = make_session(make_response(headers={"Content-Type": "image/png"}))
        with self.assertRaises(NotHtmlError):
            self.fetch("https://example.com/a.png", session)

    def test_too_large_by_header(self) -> None:
        session = make_session(
            make_response(
                headers={
                    "Content-Type": "text/html",
                    "Content-Length": str(MAX_BYTES + 1),
                }
            )
        )
        with self.assertRaises(PageTooLargeError):
            self.fetch("https://example.com/", session)

    def test_too_large_by_stream(self) -> None:
        session = make_session(make_response(body=b"x" * (MAX_BYTES + 1)))
        with self.assertRaises(PageTooLargeError):
            self.fetch("https://example.com/", session)

    def test_http_error_status(self) -> None:
        session = make_session(make_response(404))
        with self.assertRaises(PageUnavailableError) as ctx:
            self.fetch("https://example.com/missing", session)
        self.assertIn("404", str(ctx.exception))

    def test_connection_errors(self) -> None:
        for exc in (
            requests.ConnectTimeout(),
            requests.ConnectionError(),
            requests.exceptions.SSLError(),
        ):
            with self.subTest(exc=type(exc).__name__):
                session = MagicMock(spec=requests.Session)
                session.get.side_effect = exc
                with self.assertRaises(PageUnavailableError):
                    self.fetch("https://example.com/", session)

    def test_root_cause_logged(self) -> None:
        # Цепочка как у requests: ConnectionError -> MaxRetryError ->
        # ProtocolError -> ConnectionResetError.
        reset = ConnectionResetError(10054, "Connection was reset")
        error = requests.ConnectionError(
            MaxRetryError(
                pool=None,  # type: ignore[arg-type]
                url="/",
                reason=ProtocolError("Connection aborted.", reset),
            )
        )
        session = MagicMock(spec=requests.Session)
        session.get.side_effect = error

        with self.assertLogs("page_fetcher", level="WARNING") as logs:
            with self.assertRaises(PageUnavailableError) as ctx:
                self.fetch("https://example.com/path?token=abc", session)

        # Пользователю — прежнее короткое сообщение.
        self.assertEqual(
            str(ctx.exception),
            "Сайт недоступен: ошибка соединения (ConnectionError).",
        )
        record = "\n".join(logs.output)
        self.assertIn("ошибка=ConnectionError", record)
        self.assertIn("причина=ConnectionResetError:", record)
        self.assertIn("Connection was reset", record)
        self.assertIn("url=https://example.com/path ", record)
        # query в лог не попадает.
        self.assertNotIn("token", record)

    def test_cause_truncated(self) -> None:
        session = MagicMock(spec=requests.Session)
        session.get.side_effect = requests.ConnectionError("x" * 500)
        with self.assertLogs("page_fetcher", level="WARNING") as logs:
            with self.assertRaises(PageUnavailableError):
                self.fetch("https://example.com/", session)
        reason = logs.output[0].split("причина=", 1)[1]
        self.assertEqual(len(reason), 200)

    def test_dns_cause_logged(self) -> None:
        with self.assertLogs("page_fetcher", level="WARNING") as logs:
            with self.assertRaises(PageUnavailableError):
                check_url("https://no-such-host.invalid/", fake_resolver)
        record = "\n".join(logs.output)
        self.assertIn("этап=DNS", record)
        self.assertIn("причина=gaierror: not found", record)


if __name__ == "__main__":
    unittest.main()
