// Проверка адреса до запроса: ловим явные ошибки сразу, не дожидаясь сервера.
// Окончательную проверку (запрещённые адреса и т. п.) всё равно делает бэкенд.

/** Предел длины URL — как MAX_URL_LENGTH в api.py. */
export const MAX_URL_LENGTH = 2048

export type UrlCheck = { ok: true; url: string } | { ok: false; message: string }

// Есть ли у адреса схема вида «что-то://».
const HAS_SCHEME = /^[a-z][a-z\d+.-]*:\/\//i

/**
 * Нормализует ввод: убирает пробелы по краям, подставляет https://, если схемы нет.
 * Возвращает адрес для отправки или понятное сообщение об ошибке.
 */
export function normalizeUrl(input: string): UrlCheck {
  const trimmed = input.trim()
  if (trimmed === '') {
    return { ok: false, message: 'Введите адрес сайта, например example.com' }
  }
  if (/\s/.test(trimmed)) {
    return { ok: false, message: 'В адресе не должно быть пробелов' }
  }

  const candidate = HAS_SCHEME.test(trimmed) ? trimmed : `https://${trimmed}`
  if (candidate.length > MAX_URL_LENGTH) {
    return { ok: false, message: `Адрес слишком длинный: больше ${MAX_URL_LENGTH} символов` }
  }

  let parsed: URL
  try {
    parsed = new URL(candidate)
  } catch {
    return { ok: false, message: 'Адрес выглядит неправильно. Пример: https://example.com' }
  }

  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return { ok: false, message: 'Поддерживаются только адреса http:// и https://' }
  }
  // Домен без точки (например, «https://site») почти всегда опечатка
  if (!parsed.hostname.includes('.')) {
    return { ok: false, message: 'Укажите домен целиком, например example.com' }
  }

  // Отправляем то, что ввёл пользователь (с подставленной схемой), а не parsed.href:
  // href переводит кириллические домены в punycode и меняет вид адреса
  return { ok: true, url: candidate }
}
