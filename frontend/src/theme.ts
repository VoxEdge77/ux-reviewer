// Тема оформления: по умолчанию системная, выбор пользователя хранится в localStorage.
// Начальный класс .dark ставит скрипт в index.html (без мигания), хук его продолжает.

import { useCallback, useEffect, useState } from 'react'

export type Theme = 'light' | 'dark'

const STORAGE_KEY = 'theme' // тот же ключ, что в скрипте index.html
const DARK_QUERY = '(prefers-color-scheme: dark)'

function readSaved(): Theme | null {
  try {
    const value = localStorage.getItem(STORAGE_KEY)
    return value === 'light' || value === 'dark' ? value : null
  } catch {
    return null // localStorage недоступен — живём без сохранения
  }
}

const systemTheme = (): Theme => (window.matchMedia(DARK_QUERY).matches ? 'dark' : 'light')

export function useTheme(): { theme: Theme; toggle: () => void } {
  const [theme, setTheme] = useState<Theme>(() => readSaved() ?? systemTheme())
  const [hasChoice, setHasChoice] = useState<boolean>(() => readSaved() !== null)

  // Применяем тему к <html>
  useEffect(() => {
    document.documentElement.classList.toggle('dark', theme === 'dark')
  }, [theme])

  // Пока пользователь не выбрал сам, следуем за системной темой
  useEffect(() => {
    if (hasChoice) return
    const media = window.matchMedia(DARK_QUERY)
    const onChange = (event: MediaQueryListEvent): void => setTheme(event.matches ? 'dark' : 'light')
    media.addEventListener('change', onChange)
    return () => media.removeEventListener('change', onChange)
  }, [hasChoice])

  const toggle = useCallback(() => {
    setTheme((current) => {
      const next: Theme = current === 'dark' ? 'light' : 'dark'
      try {
        localStorage.setItem(STORAGE_KEY, next)
      } catch {
        // не сохранилось — тема всё равно переключится до перезагрузки
      }
      return next
    })
    setHasChoice(true)
  }, [])

  return { theme, toggle }
}
