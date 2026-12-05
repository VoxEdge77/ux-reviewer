// Запросы к бэкенду. Только относительные адреса /api/...: в разработке их
// пересылает прокси Vite, на сервере — Caddy, поэтому CORS не нужен.

import {
  EVIDENCE_STATUSES,
  type ErrorBody,
  type PageFacts,
  type Recommendation,
  type ReviewErrorKind,
  type UXReport,
} from './types.ts'

/** Сколько ждём ответ анализа: бэкенду нужно до ~90 с, берём с запасом. */
export const CLIENT_TIMEOUT_MS = 120_000

const REVIEW_ENDPOINT = '/api/review'

/** Ошибка запроса с текстом для пользователя. */
export class ReviewError extends Error {
  readonly kind: ReviewErrorKind
  /** HTTP-код, если сервер ответил. */
  readonly status: number | null
  /** Код ошибки бэкенда (поле error), например "busy". */
  readonly code: string | null
  /** Пояснение под основным сообщением (например, текст бэкенда). */
  readonly detail: string | null
  /** Есть ли смысл повторить тот же запрос. */
  readonly retryable: boolean

  constructor(
    kind: ReviewErrorKind,
    message: string,
    options: { status?: number; code?: string; detail?: string | null; retryable: boolean },
  ) {
    super(message)
    this.name = 'ReviewError'
    this.kind = kind
    this.status = options.status ?? null
    this.code = options.code ?? null
    this.detail = options.detail ?? null
    this.retryable = options.retryable
  }
}

// --- Сообщения ---------------------------------------------------------------

/** Ошибка по ответу бэкенда в формате {"error","detail"}. */
function httpError(status: number, body: ErrorBody): ReviewError {
  const base = { status, code: body.error }
  switch (status) {
    case 400:
      // Тексты 400 у бэкенда уже понятны пользователю (см. classify_error в api.py)
      return new ReviewError('http', 'Не получилось проверить этот адрес', {
        ...base,
        detail: body.detail,
        retryable: false,
      })
    case 422:
      return new ReviewError('http', 'Сервер не принял запрос: проверьте адрес и попробуйте снова', {
        ...base,
        retryable: false,
      })
    case 429:
      return new ReviewError('http', 'Сейчас идёт много проверок, попробуйте через минуту', {
        ...base,
        retryable: true,
      })
    case 500:
      return new ReviewError('http', 'На сервере произошла ошибка, попробуйте позже', {
        ...base,
        retryable: true,
      })
    case 502:
      if (body.error === 'page_unavailable') {
        return new ReviewError('http', 'Сайт не открылся', {
          ...base,
          detail: body.detail,
          retryable: true,
        })
      }
      if (body.error === 'llm_bad_response') {
        return new ReviewError('http', 'Модель ответила с ошибкой, попробуйте ещё раз', {
          ...base,
          retryable: true,
        })
      }
      return new ReviewError('http', 'Не удалось получить ответ от сайта или модели', {
        ...base,
        detail: body.detail,
        retryable: true,
      })
    case 503:
      return new ReviewError('http', 'Сервис анализа временно недоступен, попробуйте позже', {
        ...base,
        retryable: true,
      })
    default:
      return new ReviewError('http', `Сервер ответил ошибкой (код ${status})`, {
        ...base,
        detail: body.detail,
        retryable: status >= 500,
      })
  }
}

const networkError = (): ReviewError =>
  new ReviewError('network', 'Нет связи с сервером: проверьте интернет и обновите страницу', {
    retryable: true,
  })

const backendDownError = (status: number): ReviewError =>
  new ReviewError(
    'backend_down',
    'Сервер проверки не отвечает — возможно, бэкенд не запущен',
    { status, detail: `Код ответа ${status} без данных об ошибке`, retryable: true },
  )

const notJsonError = (status: number): ReviewError =>
  new ReviewError('not_json', 'Сервер прислал ответ в непонятном формате', {
    status,
    retryable: true,
  })

const badShapeError = (status: number): ReviewError =>
  new ReviewError('bad_shape', 'Сервер прислал отчёт неожиданного вида', {
    status,
    retryable: true,
  })

const timeoutError = (): ReviewError =>
  new ReviewError(
    'timeout',
    `Проверка заняла больше ${CLIENT_TIMEOUT_MS / 1000} секунд и была остановлена`,
    { retryable: true },
  )

const abortedError = (): ReviewError =>
  new ReviewError('aborted', 'Проверка отменена', { retryable: true })

// --- Проверка формы ответа -----------------------------------------------------

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

const isString = (value: unknown): value is string => typeof value === 'string'
const isNullableString = (value: unknown): value is string | null =>
  value === null || typeof value === 'string'
const isInt = (value: unknown): value is number => Number.isInteger(value)
const isStringArray = (value: unknown): value is string[] =>
  Array.isArray(value) && value.every(isString)

/** Ответ похож на {"error","detail"} из api.py. */
export function isErrorBody(value: unknown): value is ErrorBody {
  return isRecord(value) && isString(value.error) && isString(value.detail)
}

function isPageFacts(value: unknown): value is PageFacts {
  return (
    isRecord(value) &&
    isNullableString(value.title) &&
    isNullableString(value.meta_description) &&
    typeof value.has_viewport === 'boolean' &&
    isInt(value.h1_count) &&
    Array.isArray(value.headings) &&
    value.headings.every((h) => isRecord(h) && isInt(h.level) && isString(h.text)) &&
    isInt(value.links_count) &&
    isInt(value.images_total) &&
    isInt(value.images_without_alt) &&
    isInt(value.inputs_without_label) &&
    isInt(value.buttons_without_text)
  )
}

function isRecommendation(value: unknown, factNames: readonly string[]): value is Recommendation {
  return (
    isRecord(value) &&
    isString(value.problem) &&
    isString(value.suggestion) &&
    (value.priority === 'high' || value.priority === 'medium' || value.priority === 'low') &&
    (value.evidence_kind === 'quote' || value.evidence_kind === 'fact') &&
    isNullableString(value.quote) &&
    (value.fact_name === null ||
      (isString(value.fact_name) && factNames.includes(value.fact_name))) &&
    EVIDENCE_STATUSES.some((status) => status === value.evidence_status)
  )
}

/** Ответ совпадает со схемой UXReport из agent.py. */
export function isUXReport(value: unknown): value is UXReport {
  if (!isRecord(value) || !isPageFacts(value.facts)) return false
  const factNames = Object.keys(value.facts)
  return (
    isString(value.url) &&
    isString(value.final_url) &&
    isString(value.summary) &&
    isStringArray(value.strengths) &&
    isStringArray(value.weaknesses) &&
    Array.isArray(value.recommendations) &&
    value.recommendations.every((rec) => isRecommendation(rec, factNames))
  )
}

// --- Запрос --------------------------------------------------------------------

/**
 * Отправляет адрес на анализ и возвращает отчёт.
 * signal — для кнопки «Отменить». Таймаут клиента — свой, через setTimeout:
 * его можно ускорить fake timers в тестах (AbortSignal.timeout они не трогают).
 * Любая неудача — ReviewError с текстом для пользователя.
 */
export async function reviewSite(
  url: string,
  options: { signal?: AbortSignal; timeoutMs?: number } = {},
): Promise<UXReport> {
  const { signal, timeoutMs = CLIENT_TIMEOUT_MS } = options
  if (signal?.aborted) throw abortedError()

  // Один контроллер на запрос: его прерывает и таймаут, и кнопка «Отменить»
  const controller = new AbortController()
  let timedOut = false
  const timer = setTimeout(() => {
    timedOut = true
    controller.abort()
  }, timeoutMs)
  const onUserAbort = (): void => controller.abort()
  signal?.addEventListener('abort', onUserAbort, { once: true })

  // Почему прервались: таймаут важнее, иначе — отмена пользователем
  const abortReason = (): ReviewError | null => {
    if (timedOut) return timeoutError()
    if (signal?.aborted) return abortedError()
    return null
  }

  try {
    let response: Response
    let text: string
    try {
      response = await fetch(REVIEW_ENDPOINT, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ url }),
        signal: controller.signal,
      })
      text = await response.text()
    } catch {
      // fetch падает при обрыве сети или при прерывании контроллером
      throw abortReason() ?? networkError()
    }

    let data: unknown
    try {
      data = JSON.parse(text)
    } catch {
      // 5xx без JSON отдаёт прокси (Vite/Caddy), когда FastAPI не запущен
      if (response.status >= 500) throw backendDownError(response.status)
      throw notJsonError(response.status)
    }

    if (!response.ok) {
      if (isErrorBody(data)) throw httpError(response.status, data)
      if (response.status >= 500) throw backendDownError(response.status)
      throw badShapeError(response.status)
    }
    if (!isUXReport(data)) throw badShapeError(response.status)
    return data
  } finally {
    clearTimeout(timer)
    signal?.removeEventListener('abort', onUserAbort)
  }
}
