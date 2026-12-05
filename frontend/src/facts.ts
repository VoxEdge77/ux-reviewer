// Подписи фактов о странице по-русски и их значения для показа.
// Имена фактов — поля PageFacts из page_parser.py.

import type { FactName, PageFacts } from './types.ts'

export const FACT_LABELS: Record<FactName, string> = {
  title: 'Заголовок страницы (title)',
  meta_description: 'Описание (meta description)',
  has_viewport: 'Адаптация под телефон (meta viewport)',
  h1_count: 'Заголовков h1',
  headings: 'Заголовки h1–h3',
  links_count: 'Ссылок',
  images_total: 'Картинок',
  images_without_alt: 'Картинок без alt',
  inputs_without_label: 'Полей ввода без подписи',
  buttons_without_text: 'Кнопок без текста',
}

/** Порядок фактов в блоке «Факты о странице». */
export const FACT_ORDER: readonly FactName[] = [
  'title',
  'meta_description',
  'has_viewport',
  'h1_count',
  'links_count',
  'images_total',
  'images_without_alt',
  'inputs_without_label',
  'buttons_without_text',
  'headings',
]

/** Значение факта одной строкой. */
export function formatFact(name: FactName, facts: PageFacts): string {
  switch (name) {
    case 'title':
    case 'meta_description':
      return facts[name] ?? 'нет'
    case 'has_viewport':
      return facts.has_viewport ? 'есть' : 'нет'
    case 'headings':
      return facts.headings.length === 0 ? 'нет' : `${facts.headings.length} шт.`
    default:
      return String(facts[name])
  }
}
