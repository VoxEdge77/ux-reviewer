"""Извлечение текста и фактов из HTML (BeautifulSoup, html.parser).

Факты считает код, а не модель: модель получает их готовыми и может
ссылаться на них по имени поля (evidence = "fact:<имя>").
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from bs4 import BeautifulSoup, Tag
from pydantic import BaseModel

# --- Константы -------------------------------------------------------------
# Сколько символов текста страницы отдаём модели.
TEXT_LIMIT = 12_000
# Сколько заголовков h1–h3 сохраняем и сколько символов в каждом.
HEADINGS_LIMIT = 50
HEADING_CHARS = 200
# Теги, которые не относятся к видимому тексту страницы.
REMOVED_TAGS = ("script", "style", "noscript", "svg")
# Поля input, которым подпись не нужна (скрытые и кнопки).
INPUT_TYPES_WITHOUT_LABEL = frozenset(
    {"hidden", "submit", "button", "image", "reset"}
)


# --- Модели ------------------------------------------------------------------
class Heading(BaseModel):
    """Заголовок страницы: уровень 1–3 и текст."""

    level: int
    text: str


class PageFacts(BaseModel):
    """Факты о странице, посчитанные кодом."""

    title: str | None
    meta_description: str | None
    has_viewport: bool
    h1_count: int
    headings: list[Heading]
    links_count: int
    images_total: int
    images_without_alt: int
    inputs_without_label: int
    buttons_without_text: int


# Имена фактов, на которые модель может сослаться в evidence.
FACT_NAMES = frozenset(PageFacts.model_fields)


@dataclass(frozen=True)
class ParsedPage:
    """Результат разбора: текст (обрезанный) и факты."""

    text: str
    facts: PageFacts


# --- Вспомогательные функции -----------------------------------------------
def _norm(text: str) -> str:
    """Схлопывает пробелы и переносы в один пробел."""
    return " ".join(text.split())


def _attr(tag: Tag, name: str) -> str:
    """Значение атрибута строкой; нет атрибута — пустая строка."""
    value = tag.get(name)
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    # Многозначные атрибуты (class и т. п.) bs4 отдаёт списком.
    return " ".join(value).strip()


def _tags(results: Any) -> list[Tag]:
    """Только теги из результата find_all (без строк и комментариев)."""
    return [item for item in results if isinstance(item, Tag)]


def _has_aria_name(tag: Tag) -> bool:
    """Есть ли у элемента доступное имя через aria-label/aria-labelledby."""
    return bool(_attr(tag, "aria-label") or _attr(tag, "aria-labelledby"))


# --- Подсчёт фактов --------------------------------------------------------
def _count_inputs_without_label(soup: BeautifulSoup) -> int:
    """Поля форм без label (for или обёртка), aria-label, aria-labelledby."""
    label_ids = {
        _attr(label, "for") for label in _tags(soup.find_all("label"))
    } - {""}
    count = 0
    for field in _tags(soup.find_all(["input", "select", "textarea"])):
        if field.name == "input":
            input_type = (_attr(field, "type") or "text").lower()
            if input_type in INPUT_TYPES_WITHOUT_LABEL:
                continue
        field_id = _attr(field, "id")
        labelled = (
            (field_id and field_id in label_ids)
            or field.find_parent("label") is not None
            or _has_aria_name(field)
        )
        if not labelled:
            count += 1
    return count


def _count_buttons_without_text(soup: BeautifulSoup) -> int:
    """Кнопки (button, role=button), у которых нет никакого имени."""
    buttons = _tags(soup.find_all("button")) + [
        tag
        for tag in _tags(soup.find_all(role="button"))
        if tag.name != "button"
    ]
    count = 0
    for button in buttons:
        has_name = (
            bool(_norm(button.get_text()))
            or _has_aria_name(button)
            or bool(_attr(button, "title"))
            # Картинка с alt внутри кнопки тоже даёт ей имя.
            or any(_attr(img, "alt") for img in _tags(button.find_all("img")))
        )
        if not has_name:
            count += 1
    return count


def _collect_facts(soup: BeautifulSoup) -> PageFacts:
    """Считает все факты по уже очищенному дереву."""
    title_tag = soup.find("title")
    title = _norm(title_tag.get_text()) if isinstance(title_tag, Tag) else ""

    description = ""
    has_viewport = False
    for meta in _tags(soup.find_all("meta")):
        name = _attr(meta, "name").lower()
        if name == "description" and not description:
            description = _norm(_attr(meta, "content"))
        elif name == "viewport":
            has_viewport = True

    headings = [
        Heading(level=int(tag.name[1]), text=_norm(tag.get_text())[:HEADING_CHARS])
        for tag in _tags(soup.find_all(["h1", "h2", "h3"]))
    ]
    images = _tags(soup.find_all("img"))

    return PageFacts(
        title=title or None,
        meta_description=description or None,
        has_viewport=has_viewport,
        h1_count=sum(1 for h in headings if h.level == 1),
        headings=headings[:HEADINGS_LIMIT],
        links_count=len(_tags(soup.find_all("a", href=True))),
        images_total=len(images),
        # alt="" — допустимая декоративная картинка; считаем только без alt.
        images_without_alt=sum(1 for img in images if not img.has_attr("alt")),
        inputs_without_label=_count_inputs_without_label(soup),
        buttons_without_text=_count_buttons_without_text(soup),
    )


# --- Главная функция ---------------------------------------------------------
def extract_text(soup: BeautifulSoup) -> str:
    """Видимый текст: строки без лишних пробелов, не длиннее TEXT_LIMIT."""
    root = soup.body if soup.body is not None else soup
    lines = (_norm(line) for line in root.get_text("\n").splitlines())
    return "\n".join(line for line in lines if line)[:TEXT_LIMIT]


def parse_page(content: bytes, encoding: str | None = None) -> ParsedPage:
    """Разбирает HTML: убирает служебные теги, считает факты, берёт текст.

    encoding — кодировка из заголовка ответа; None — bs4 определит сам
    (по meta charset или по содержимому).
    """
    soup = BeautifulSoup(content, "html.parser", from_encoding=encoding)
    for tag in _tags(soup.find_all(REMOVED_TAGS)):
        tag.decompose()
    return ParsedPage(text=extract_text(soup), facts=_collect_facts(soup))
