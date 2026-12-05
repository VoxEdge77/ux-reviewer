// Типы ответа бэкенда. Источник правды — схемы pydantic:
// agent.py (UXReport, Recommendation), page_parser.py (PageFacts, Heading),
// api.py (ErrorBody). Меняется бэкенд — меняем и здесь.

/** Приоритет рекомендации (agent.py, Priority). */
export type Priority = 'high' | 'medium' | 'low'

/** Вид доказательства: цитата со страницы или ссылка на факт (agent.py, EvidenceKind). */
export type EvidenceKind = 'quote' | 'fact'

/** Статус доказательства, его ставит код бэкенда (agent.py, EvidenceStatus). */
export type EvidenceStatus = 'подтверждено' | 'не найдено' | 'противоречит фактам' | 'справочно'

export const EVIDENCE_STATUSES: readonly EvidenceStatus[] = [
  'подтверждено',
  'не найдено',
  'противоречит фактам',
  'справочно',
]

/** Заголовок страницы уровня 1–3 (page_parser.py, Heading). */
export interface Heading {
  level: number
  text: string
}

/** Факты о странице, посчитанные кодом (page_parser.py, PageFacts). */
export interface PageFacts {
  title: string | null
  meta_description: string | null
  has_viewport: boolean
  h1_count: number
  headings: Heading[]
  links_count: number
  images_total: number
  images_without_alt: number
  inputs_without_label: number
  buttons_without_text: number
}

/** Имя факта, на которое может сослаться рекомендация (agent.py, FactName). */
export type FactName = keyof PageFacts

/** Одна рекомендация с проверенным доказательством (agent.py, Recommendation). */
export interface Recommendation {
  problem: string
  suggestion: string
  priority: Priority
  evidence_kind: EvidenceKind
  quote: string | null
  fact_name: FactName | null
  evidence_status: EvidenceStatus
}

/** Полный отчёт — ответ POST /api/review (agent.py, UXReport). */
export interface UXReport {
  url: string
  final_url: string
  summary: string
  strengths: string[]
  weaknesses: string[]
  recommendations: Recommendation[]
  facts: PageFacts
}

/** Тело ответа с ошибкой (api.py, ErrorBody). */
export interface ErrorBody {
  error: string
  detail: string
}

/**
 * Вид ошибки на стороне клиента:
 * http — бэкенд ответил JSON с ошибкой; network — сеть недоступна;
 * backend_down — прокси/сервер ответил 5xx не JSON (бэкенд не запущен);
 * not_json — ответ не JSON; bad_shape — JSON не той формы;
 * timeout — истёк таймаут клиента; aborted — пользователь нажал «Отменить».
 */
export type ReviewErrorKind =
  | 'http'
  | 'network'
  | 'backend_down'
  | 'not_json'
  | 'bad_shape'
  | 'timeout'
  | 'aborted'
