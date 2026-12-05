// Тесты клиента API: fetch подменяется, настоящих запросов нет.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CLIENT_TIMEOUT_MS, ReviewError, reviewSite } from './api.ts'
import type { UXReport } from './types.ts'
import { normalizeUrl } from './url.ts'

// Корректный отчёт по схеме agent.py
const REPORT: UXReport = {
  url: 'https://example.com',
  final_url: 'https://example.com/',
  summary: 'Страница простая, но без описания.',
  strengths: ['Короткий текст', 'Понятный заголовок'],
  weaknesses: ['Нет meta description', 'Мало ссылок'],
  recommendations: [
    {
      problem: 'Нет описания',
      suggestion: 'Добавить meta description',
      priority: 'high',
      evidence_kind: 'fact',
      quote: null,
      fact_name: 'meta_description',
      evidence_status: 'подтверждено',
    },
    {
      problem: 'Неясный призыв',
      suggestion: 'Переписать текст ссылки',
      priority: 'medium',
      evidence_kind: 'quote',
      quote: 'More information...',
      fact_name: null,
      evidence_status: 'не найдено',
    },
    {
      problem: 'P3',
      suggestion: 'S3',
      priority: 'low',
      evidence_kind: 'fact',
      quote: null,
      fact_name: 'h1_count',
      evidence_status: 'противоречит фактам',
    },
    {
      problem: 'P4',
      suggestion: 'S4',
      priority: 'low',
      evidence_kind: 'fact',
      quote: null,
      fact_name: 'links_count',
      evidence_status: 'справочно',
    },
    {
      problem: 'P5',
      suggestion: 'S5',
      priority: 'low',
      evidence_kind: 'quote',
      quote: 'Example Domain',
      fact_name: null,
      evidence_status: 'подтверждено',
    },
  ],
  facts: {
    title: 'Example Domain',
    meta_description: null,
    has_viewport: true,
    h1_count: 1,
    headings: [{ level: 1, text: 'Example Domain' }],
    links_count: 1,
    images_total: 0,
    images_without_alt: 0,
    inputs_without_label: 0,
    buttons_without_text: 0,
  },
}

const fetchMock = vi.fn<typeof fetch>()

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

/** fetch, который висит, пока его не прервут через signal (как настоящий). */
function hangingFetch(_input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  return new Promise((_resolve, reject) => {
    init?.signal?.addEventListener('abort', () => {
      reject(new DOMException('The operation was aborted.', 'AbortError'))
    })
  })
}

/** Ждёт ошибку reviewSite и проверяет, что это ReviewError. */
async function catchReviewError(promise: Promise<unknown>): Promise<ReviewError> {
  const error: unknown = await promise.then(
    () => null,
    (e: unknown) => e,
  )
  expect(error).toBeInstanceOf(ReviewError)
  return error as ReviewError
}

beforeEach(() => {
  fetchMock.mockReset()
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('reviewSite: успех', () => {
  it('возвращает отчёт и шлёт POST на относительный /api/review', async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, REPORT))

    await expect(reviewSite('https://example.com')).resolves.toEqual(REPORT)

    const [input, init] = fetchMock.mock.calls[0] ?? []
    expect(input).toBe('/api/review')
    expect(init?.method).toBe('POST')
    expect(init?.body).toBe(JSON.stringify({ url: 'https://example.com' }))
  })
})

describe('reviewSite: ошибки бэкенда {"error","detail"}', () => {
  const cases: Array<[number, string, string, boolean]> = [
    [400, 'invalid_url', 'Не получилось проверить этот адрес', false],
    [422, 'validation_error', 'Сервер не принял запрос', false],
    [429, 'busy', 'Сейчас идёт много проверок, попробуйте через минуту', true],
    [500, 'internal_error', 'На сервере произошла ошибка', true],
    [502, 'page_unavailable', 'Сайт не открылся', true],
    [502, 'llm_bad_response', 'Модель ответила с ошибкой', true],
    [503, 'llm_unavailable', 'Сервис анализа временно недоступен', true],
  ]

  it.each(cases)('%i %s', async (status, code, message, retryable) => {
    fetchMock.mockResolvedValue(jsonResponse(status, { error: code, detail: 'текст бэкенда' }))

    const error = await catchReviewError(reviewSite('https://example.com'))

    expect(error.kind).toBe('http')
    expect(error.status).toBe(status)
    expect(error.code).toBe(code)
    expect(error.message).toContain(message)
    expect(error.retryable).toBe(retryable)
  })

  it('400: показывает пояснение бэкенда', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(400, { error: 'forbidden_address', detail: 'Адрес ведёт во внутреннюю сеть' }),
    )
    const error = await catchReviewError(reviewSite('https://example.com'))
    expect(error.detail).toBe('Адрес ведёт во внутреннюю сеть')
  })

  it('неизвестный код: общее сообщение с номером', async () => {
    fetchMock.mockResolvedValue(jsonResponse(418, { error: 'teapot', detail: 'x' }))
    const error = await catchReviewError(reviewSite('https://example.com'))
    expect(error.kind).toBe('http')
    expect(error.message).toContain('418')
    expect(error.retryable).toBe(false)
  })
})

describe('reviewSite: сбои без ответа бэкенда', () => {
  it('сеть недоступна (fetch выбрасывает TypeError)', async () => {
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'))
    const error = await catchReviewError(reviewSite('https://example.com'))
    expect(error.kind).toBe('network')
    expect(error.retryable).toBe(true)
  })

  it('бэкенд не запущен: прокси отвечает 500 с пустым телом', async () => {
    fetchMock.mockResolvedValue(new Response('', { status: 500 }))
    const error = await catchReviewError(reviewSite('https://example.com'))
    expect(error.kind).toBe('backend_down')
    expect(error.status).toBe(500)
  })

  it('бэкенд не запущен: 502 с HTML от прокси', async () => {
    fetchMock.mockResolvedValue(new Response('<html>Bad Gateway</html>', { status: 502 }))
    const error = await catchReviewError(reviewSite('https://example.com'))
    expect(error.kind).toBe('backend_down')
  })

  it('ответ 200 не JSON', async () => {
    fetchMock.mockResolvedValue(new Response('<!doctype html><p>hi</p>', { status: 200 }))
    const error = await catchReviewError(reviewSite('https://example.com'))
    expect(error.kind).toBe('not_json')
  })

  it('ответ 4xx не JSON', async () => {
    fetchMock.mockResolvedValue(new Response('Not Found', { status: 404 }))
    const error = await catchReviewError(reviewSite('https://example.com'))
    expect(error.kind).toBe('not_json')
  })

  it('JSON неожиданной формы', async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, { ...REPORT, recommendations: [{ problem: 1 }] }))
    const error = await catchReviewError(reviewSite('https://example.com'))
    expect(error.kind).toBe('bad_shape')
  })

  it('неизвестный статус доказательства', async () => {
    const [first, ...rest] = REPORT.recommendations
    const broken = { ...REPORT, recommendations: [{ ...first, evidence_status: 'ok' }, ...rest] }
    fetchMock.mockResolvedValue(jsonResponse(200, broken))
    const error = await catchReviewError(reviewSite('https://example.com'))
    expect(error.kind).toBe('bad_shape')
  })
})

describe('reviewSite: таймаут и отмена', () => {
  it(`таймаут клиента ${CLIENT_TIMEOUT_MS / 1000} с`, async () => {
    vi.useFakeTimers()
    fetchMock.mockImplementation(hangingFetch)

    const pending = catchReviewError(reviewSite('https://example.com'))
    // За миг до срока запрос ещё идёт
    await vi.advanceTimersByTimeAsync(CLIENT_TIMEOUT_MS - 1)
    expect(fetchMock.mock.calls[0]?.[1]?.signal?.aborted).toBe(false)
    await vi.advanceTimersByTimeAsync(1)

    const error = await pending
    expect(error.kind).toBe('timeout')
    expect(error.retryable).toBe(true)
  })

  it('отмена пользователем во время запроса', async () => {
    fetchMock.mockImplementation(hangingFetch)
    const controller = new AbortController()

    const pending = catchReviewError(reviewSite('https://example.com', { signal: controller.signal }))
    controller.abort()

    const error = await pending
    expect(error.kind).toBe('aborted')
  })

  it('отмена до запроса: fetch не вызывается', async () => {
    const controller = new AbortController()
    controller.abort()
    const error = await catchReviewError(
      reviewSite('https://example.com', { signal: controller.signal }),
    )
    expect(error.kind).toBe('aborted')
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('после успешного ответа таймер снят', async () => {
    vi.useFakeTimers()
    fetchMock.mockResolvedValue(jsonResponse(200, REPORT))
    await reviewSite('https://example.com')
    expect(vi.getTimerCount()).toBe(0)
  })
})

describe('normalizeUrl', () => {
  it.each([
    ['example.com', 'https://example.com'],
    ['  https://example.com/page  ', 'https://example.com/page'],
    ['http://example.com', 'http://example.com'],
    ['пример.рф', 'https://пример.рф'],
  ])('%s → %s', (input, expected) => {
    expect(normalizeUrl(input)).toEqual({ ok: true, url: expected })
  })

  it.each(['', '   ', 'ftp://example.com', 'javascript://x.y', 'https://localhost', 'exa mple.com', 'https://'])(
    'отклоняет «%s»',
    (input) => {
      expect(normalizeUrl(input).ok).toBe(false)
    },
  )

  it('отклоняет слишком длинный адрес', () => {
    expect(normalizeUrl(`https://example.com/${'a'.repeat(2100)}`).ok).toBe(false)
  })
})
