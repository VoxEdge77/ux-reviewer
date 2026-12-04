"""Тесты page_parser на маленьком HTML."""

from __future__ import annotations

import unittest

from page_parser import TEXT_LIMIT, parse_page

SAMPLE_HTML = """<!doctype html>
<html><head>
  <title>  Магазин   чая </title>
  <meta name="Description" content="Лучший чай в городе">
  <meta name="viewport" content="width=device-width">
  <style>.x { color: red }</style>
  <script>var secret = "script text";</script>
</head><body>
  <h1>Главная</h1>
  <h2>Каталог</h2>
  <h3>Зелёный   чай</h3>
  <h1>Второй h1</h1>
  <p>Купите   чай
     сегодня.</p>
  <noscript>Включите JS</noscript>
  <svg><text>svg text</text></svg>
  <a href="/a">Ссылка</a> <a href="/b">Ещё</a> <a name="anchor">без href</a>
  <img src="1.png" alt="Чай"> <img src="2.png" alt=""> <img src="3.png">
  <form>
    <label for="email">Почта</label><input id="email" type="email">
    <label>Имя <input type="text"></label>
    <input type="text" aria-label="Поиск">
    <input type="text" placeholder="Без подписи">
    <input type="hidden" name="token">
    <input type="submit" value="Отправить">
    <textarea></textarea>
    <select><option>1</option></select>
  </form>
  <button>Купить</button>
  <button aria-label="Закрыть"></button>
  <button><svg></svg></button>
  <button><img src="i.png" alt="Корзина"></button>
  <div role="button"></div>
</body></html>
"""


class ParsePageTest(unittest.TestCase):
    """Факты и текст."""

    def setUp(self) -> None:
        self.page = parse_page(SAMPLE_HTML.encode("utf-8"), "utf-8")

    def test_facts(self) -> None:
        facts = self.page.facts
        self.assertEqual(facts.title, "Магазин чая")
        self.assertEqual(facts.meta_description, "Лучший чай в городе")
        self.assertTrue(facts.has_viewport)
        self.assertEqual(facts.h1_count, 2)
        self.assertEqual(
            [(h.level, h.text) for h in facts.headings],
            [(1, "Главная"), (2, "Каталог"), (3, "Зелёный чай"), (1, "Второй h1")],
        )
        self.assertEqual(facts.links_count, 2)
        self.assertEqual(facts.images_total, 4)
        self.assertEqual(facts.images_without_alt, 1)
        # Без подписи: placeholder-поле, textarea, select.
        self.assertEqual(facts.inputs_without_label, 3)
        # Без имени: кнопка с одной svg и div role=button.
        self.assertEqual(facts.buttons_without_text, 2)

    def test_text_cleaned(self) -> None:
        text = self.page.text
        self.assertIn("Купите чай\nсегодня.", text)
        for junk in ("script text", "color: red", "Включите JS", "svg text"):
            self.assertNotIn(junk, text)

    def test_empty_page(self) -> None:
        page = parse_page(b"<html></html>")
        self.assertIsNone(page.facts.title)
        self.assertIsNone(page.facts.meta_description)
        self.assertFalse(page.facts.has_viewport)
        self.assertEqual(page.text, "")

    def test_text_truncated(self) -> None:
        html = "<body>" + "<p>слово</p>" * 5000 + "</body>"
        page = parse_page(html.encode("utf-8"))
        self.assertEqual(len(page.text), TEXT_LIMIT)

    def test_encoding_from_header(self) -> None:
        html = "<html><body><p>Привет</p></body></html>".encode("cp1251")
        self.assertEqual(parse_page(html, "windows-1251").text, "Привет")


if __name__ == "__main__":
    unittest.main()
