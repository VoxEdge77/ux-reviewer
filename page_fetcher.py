"""Загрузка HTML-страницы по URL с защитой от SSRF.

Сервис будет работать на сервере рядом с n8n и PostgreSQL, поэтому адрес
от пользователя нельзя открывать «как есть»: он мог бы указывать на
внутренние сервисы (localhost, docker-сеть, метаданные облака) или на
служебные порты сервера по его публичному IP.

Что проверяется на каждом шаге, включая каждый редирект:
- схема только http/https, порт только 80/443, без логина/пароля в URL;
- имя хоста резолвится, и ВСЕ полученные адреса должны быть глобальными
  (ipaddress: is_global); IPv4 внутри IPv6 (::ffff:a.b.c.d) разворачивается;
- редиректы обрабатываются вручную, не больше MAX_REDIRECTS;
- таймаут, предел размера (тело читается потоком), только HTML.

Ограничение — DNS rebinding. Между нашей проверкой адреса и соединением
requests резолвит имя ещё раз, и злоумышленник с коротким TTL может во
второй раз вернуть внутренний адрес. В коде это не закрыто: закрываем
сетевыми правилами при деплое — контейнеру сервиса запрещены исходящие
соединения к частным сетям (10/8, 172.16/12, 192.168/16, 127/8,
169.254/16, 100.64/10, fc00::/7, fe80::/10), к docker-сети n8n и
PostgreSQL и к портам сервера, кроме 80/443 в интернет.
Ещё одно ограничение: у системного резолвера (getaddrinfo) нет своего
таймаута, долгий DNS-запрос не ограничен TIMEOUT.
"""

from __future__ import annotations

import ipaddress
import logging
import socket
import ssl
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit

import idna
import requests
import truststore
from requests.adapters import HTTPAdapter

# Логгер модуля: настройку вывода делает вызывающий код.
logger = logging.getLogger(__name__)

# --- Константы -------------------------------------------------------------
# Сколько символов причины сетевой ошибки писать в лог.
CAUSE_LIMIT = 200
# Глубина поиска исходной причины в цепочке исключений.
CAUSE_DEPTH = 6
ALLOWED_SCHEMES = frozenset({"http", "https"})
# Только стандартные веб-порты: http://<IP сервера>:5678 попал бы в n8n.
ALLOWED_PORTS = frozenset({80, 443})
DEFAULT_PORTS = {"http": 80, "https": 443}
# Сколько перенаправлений разрешено пройти.
MAX_REDIRECTS = 5
# Таймаут соединения и чтения, а также общий срок чтения тела, секунды.
TIMEOUT = 10.0
# Предел размера страницы после распаковки (gzip и т. п.), байты.
MAX_BYTES = 2 * 1024 * 1024
# Размер порции при потоковом чтении, байты.
CHUNK_SIZE = 64 * 1024
HTML_TYPES = frozenset({"text/html", "application/xhtml+xml"})
REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})
# Обычный браузерный User-Agent: без имени проекта и контактов.
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

# Резолвер: (хост, порт) -> список IP-адресов строками. Тесты подменяют его.
Resolver = Callable[[str, int], list[str]]
IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address


# --- Исключения ------------------------------------------------------------
class FetchError(RuntimeError):
    """Общая ошибка загрузки; текст понятен пользователю."""


class InvalidUrlError(FetchError):
    """Неверный URL: схема, порт, формат."""


class ForbiddenAddressError(FetchError):
    """Адрес ведёт во внутреннюю или служебную сеть."""


class PageUnavailableError(FetchError):
    """Сайт не найден, не ответил, ответил ошибкой или зациклил редиректы."""


class NotHtmlError(FetchError):
    """Ответ — не HTML-страница."""


class PageTooLargeError(FetchError):
    """Страница больше MAX_BYTES."""


# --- Результат -------------------------------------------------------------
@dataclass(frozen=True)
class FetchedPage:
    """Загруженная страница: адрес запроса, итоговый адрес, байты, кодировка."""

    url: str
    final_url: str
    content: bytes
    # Кодировка из заголовка Content-Type; None — пусть определит парсер.
    encoding: str | None


# --- Исходная причина сетевой ошибки ---------------------------------------
def _root_cause(exc: BaseException) -> BaseException:
    """Самое глубокое исключение в цепочке.

    requests заворачивает ошибки в несколько слоёв: ConnectionError ->
    MaxRetryError (поле reason) -> ProtocolError (в args) ->
    ConnectionResetError. Пользователю полезен последний слой.
    """
    current = exc
    for _ in range(CAUSE_DEPTH):
        reason = getattr(current, "reason", None)
        inner_args = [a for a in current.args if isinstance(a, BaseException)]
        if isinstance(reason, BaseException):
            current = reason
        elif inner_args:
            current = inner_args[0]
        elif current.__cause__ is not None:
            current = current.__cause__
        else:
            break
    return current


def _log_cause(stage: str, url: str, exc: BaseException) -> None:
    """WARNING в лог: класс ошибки и текст её исходной причины.

    Пользователь видит короткое сообщение FetchError, а настоящая причина
    («Connection was reset» и т. п.) остаётся в логе для разбора.
    """
    root = _root_cause(exc)
    reason = " ".join(f"{type(root).__name__}: {root}".split())[:CAUSE_LIMIT]
    # В лог — адрес без query: в параметрах могут быть чужие данные.
    parts = urlsplit(url)
    short_url = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    logger.warning(
        "загрузка: этап=%s url=%s ошибка=%s причина=%s",
        stage, short_url, type(exc).__name__, reason,
    )


# --- Проверка URL и адреса ---------------------------------------------------
def _default_resolver(host: str, port: int) -> list[str]:
    """Все адреса хоста (IPv4 и IPv6) через системный резолвер."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


def _parse_ip(text: str) -> IPAddress | None:
    """IP-адрес из строки или None; зона IPv6 (fe80::1%eth0) отбрасывается."""
    try:
        return ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return None


def _check_ip(ip: IPAddress, host: str) -> None:
    """Отклоняет любой не глобальный адрес."""
    # IPv4, упакованный в IPv6 (::ffff:127.0.0.1), проверяем как IPv4.
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if not ip.is_global:
        raise ForbiddenAddressError(
            f"Запрещённый адрес: {host} указывает на внутреннюю или "
            f"служебную сеть ({ip})."
        )


def check_url(url: str, resolver: Resolver = _default_resolver) -> str:
    """Проверяет URL и адреса хоста; возвращает URL, собранный заново.

    URL пересобирается из проверенных частей, чтобы requests не мог
    понять его иначе, чем наша проверка.
    """
    # Пробелы, управляющие символы и обратная косая черта разные парсеры
    # понимают по-разному — такие URL не принимаем.
    if any(ch.isspace() or ord(ch) < 32 or ch == "\\" for ch in url):
        raise InvalidUrlError("Неверный URL: пробелы или недопустимые символы.")
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise InvalidUrlError(
            "Неверный URL: нужен адрес вида https://example.com "
            "(разрешены только http и https)."
        )
    if "@" in parts.netloc:
        raise InvalidUrlError("Неверный URL: логин и пароль в адресе запрещены.")
    try:
        port = parts.port or DEFAULT_PORTS[scheme]
    except ValueError:
        raise InvalidUrlError("Неверный URL: некорректный порт.") from None
    if port not in ALLOWED_PORTS:
        raise InvalidUrlError(
            f"Неверный URL: порт {port} запрещён, разрешены только 80 и 443."
        )
    host = (parts.hostname or "").rstrip(".")
    if not host:
        raise InvalidUrlError("Неверный URL: не указан сайт.")

    ip = _parse_ip(host)
    if ip is not None:
        # В URL сразу IP — резолвить нечего.
        _check_ip(ip, host)
        host_for_url = f"[{ip}]" if ip.version == 6 else str(ip)
    else:
        # Домен на национальном алфавите (сайт.рф) -> xn--...
        try:
            ascii_host = idna.encode(host, uts46=True).decode("ascii")
        except idna.IDNAError:
            raise InvalidUrlError(f"Неверный URL: некорректное имя {host}.") from None
        try:
            addresses = resolver(ascii_host, port)
        except (socket.gaierror, UnicodeError) as exc:
            _log_cause("DNS", url, exc)
            raise PageUnavailableError(
                f"Сайт недоступен: имя {host} не найдено в DNS."
            ) from None
        if not addresses:
            raise PageUnavailableError(f"Сайт недоступен: у {host} нет адресов.")
        # Проверяем все адреса: соединение может пойти на любой из них.
        for address in addresses:
            parsed = _parse_ip(address)
            if parsed is None:
                raise ForbiddenAddressError(
                    f"Запрещённый адрес: не удалось разобрать адрес {host}."
                )
            _check_ip(parsed, host)
        host_for_url = ascii_host

    netloc = host_for_url if parts.port is None else f"{host_for_url}:{port}"
    return urlunsplit((scheme, netloc, parts.path or "/", parts.query, ""))


# --- HTTP-сессия -------------------------------------------------------------
class _TruststoreAdapter(HTTPAdapter):
    """HTTPS через truststore: сертификаты из хранилища Windows.

    Решение проекта: на Windows Python не видит системное хранилище
    сертификатов. Контекст ставим только этой сессии, без глобального
    truststore.inject_into_ssl(); проверка сертификата остаётся включённой.
    """

    def init_poolmanager(
        self,
        connections: int,
        maxsize: int,
        block: bool = False,
        **pool_kwargs: Any,
    ) -> None:
        pool_kwargs["ssl_context"] = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        super().init_poolmanager(connections, maxsize, block, **pool_kwargs)


def build_session() -> requests.Session:
    """Сессия requests с truststore и без настроек из окружения."""
    session = requests.Session()
    # trust_env=False: прокси из HTTP(S)_PROXY и .netrc не используются,
    # иначе запрос мог бы уйти мимо нашей проверки адреса.
    session.trust_env = False
    session.headers["User-Agent"] = USER_AGENT
    session.headers["Accept"] = "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1"
    session.mount("https://", _TruststoreAdapter())
    return session


# --- Чтение ответа -------------------------------------------------------------
def _content_type(header: str) -> tuple[str, str | None]:
    """Тип и charset из заголовка Content-Type."""
    media_type, *params = header.split(";")
    charset: str | None = None
    for param in params:
        key, _, value = param.partition("=")
        if key.strip().lower() == "charset":
            charset = value.strip().strip("\"'") or None
    return media_type.strip().lower(), charset


def _read_limited(response: requests.Response) -> bytes:
    """Читает тело потоком: не больше MAX_BYTES и не дольше TIMEOUT."""
    declared = response.headers.get("Content-Length", "")
    if declared.isdigit() and int(declared) > MAX_BYTES:
        raise PageTooLargeError(
            f"Страница слишком большая: {int(declared)} байт "
            f"(предел {MAX_BYTES})."
        )
    started = time.monotonic()
    chunks: list[bytes] = []
    total = 0
    # iter_content отдаёт уже распакованные байты — это защищает и от
    # «бомбы» из маленького gzip.
    for chunk in response.iter_content(chunk_size=CHUNK_SIZE):
        total += len(chunk)
        if total > MAX_BYTES:
            raise PageTooLargeError(
                f"Страница слишком большая: больше {MAX_BYTES} байт."
            )
        if time.monotonic() - started > TIMEOUT:
            raise PageUnavailableError(
                f"Сайт недоступен: страница грузится дольше {TIMEOUT:.0f} с."
            )
        chunks.append(chunk)
    return b"".join(chunks)


def fetch_page(
    url: str,
    *,
    session: requests.Session | None = None,
    resolver: Resolver = _default_resolver,
) -> FetchedPage:
    """Загружает HTML-страницу; при любой проблеме — подкласс FetchError."""
    own_session = session is None
    http = session if session is not None else build_session()
    try:
        current = url.strip()
        # Первый запрос + до MAX_REDIRECTS перенаправлений.
        for _ in range(MAX_REDIRECTS + 1):
            target = check_url(current, resolver)
            try:
                response = http.get(
                    target,
                    allow_redirects=False,
                    stream=True,
                    timeout=(TIMEOUT, TIMEOUT),
                )
            except requests.exceptions.SSLError as exc:
                _log_cause("соединение", target, exc)
                raise PageUnavailableError(
                    "Сайт недоступен: ошибка проверки сертификата HTTPS."
                ) from None
            except requests.Timeout as exc:
                _log_cause("соединение", target, exc)
                raise PageUnavailableError(
                    f"Сайт недоступен: нет ответа за {TIMEOUT:.0f} с."
                ) from None
            except requests.RequestException as exc:
                _log_cause("соединение", target, exc)
                raise PageUnavailableError(
                    f"Сайт недоступен: ошибка соединения ({type(exc).__name__})."
                ) from None

            with response:
                # Редирект: следующий адрес проверяется на новом шаге цикла.
                if response.status_code in REDIRECT_CODES:
                    location = response.headers.get("Location")
                    if not location:
                        raise PageUnavailableError(
                            "Сайт недоступен: перенаправление без адреса."
                        )
                    current = urljoin(target, location)
                    continue
                if response.status_code != 200:
                    raise PageUnavailableError(
                        f"Сайт недоступен: ответ с кодом {response.status_code}."
                    )
                media_type, charset = _content_type(
                    response.headers.get("Content-Type", "")
                )
                if media_type not in HTML_TYPES:
                    raise NotHtmlError(
                        f"Это не HTML-страница: тип {media_type or 'не указан'}."
                    )
                try:
                    content = _read_limited(response)
                except requests.RequestException as exc:
                    _log_cause("чтение", target, exc)
                    raise PageUnavailableError(
                        f"Сайт недоступен: обрыв при чтении ({type(exc).__name__})."
                    ) from None
                return FetchedPage(
                    url=url, final_url=target, content=content, encoding=charset
                )

        raise PageUnavailableError(
            f"Сайт недоступен: больше {MAX_REDIRECTS} перенаправлений."
        )
    finally:
        if own_session:
            http.close()
