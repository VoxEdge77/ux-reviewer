import { useCallback, useEffect, useRef, useState } from 'react'
import { ReviewError, reviewSite } from './api.ts'
import { AnalysisProgress } from './components/AnalysisProgress.tsx'
import { ErrorAlert } from './components/ErrorAlert.tsx'
import { ReportView } from './components/ReportView.tsx'
import { SearchForm } from './components/SearchForm.tsx'
import { ThemeToggle } from './components/ThemeToggle.tsx'
import type { UXReport } from './types.ts'
import { normalizeUrl } from './url.ts'

// Состояние экрана: ожидание ввода → анализ → результат или ошибка
type ViewState =
  | { phase: 'idle' }
  | { phase: 'loading'; url: string; startedAt: number }
  | { phase: 'done'; report: UXReport }
  | { phase: 'error'; url: string; error: ReviewError }

export default function App() {
  const [view, setView] = useState<ViewState>({ phase: 'idle' })
  const [inputError, setInputError] = useState<string | null>(null)
  // Контроллер текущего запроса — для кнопки «Отменить»
  const controllerRef = useRef<AbortController | null>(null)

  // Уходим со страницы — прерываем незаконченный запрос
  useEffect(() => () => controllerRef.current?.abort(), [])

  const busy = view.phase === 'loading'

  const start = useCallback(async (url: string) => {
    if (controllerRef.current) return // анализ уже идёт: второй запрос не отправляем
    const controller = new AbortController()
    controllerRef.current = controller
    setView({ phase: 'loading', url, startedAt: Date.now() })

    try {
      const report = await reviewSite(url, { signal: controller.signal })
      setView({ phase: 'done', report })
    } catch (e: unknown) {
      const error =
        e instanceof ReviewError
          ? e
          : new ReviewError('network', 'Что-то пошло не так, попробуйте ещё раз', { retryable: true })
      setView({ phase: 'error', url, error })
    } finally {
      controllerRef.current = null
    }
  }, [])

  const handleSubmit = (rawUrl: string): void => {
    const check = normalizeUrl(rawUrl)
    if (!check.ok) {
      setInputError(check.message)
      return
    }
    setInputError(null)
    void start(check.url)
  }

  const handleCancel = (): void => controllerRef.current?.abort()

  return (
    <>
      <ThemeToggle />
      <main className="mx-auto flex min-h-dvh w-full max-w-4xl flex-col px-4 pb-16 sm:px-6">
        <header
          className={`flex flex-col items-center text-center transition-all duration-500 ${
            view.phase === 'idle' ? 'pt-[18vh] sm:pt-[24vh]' : 'pt-16 sm:pt-20'
          }`}
        >
          <p className="mb-3 rounded-full bg-indigo-50 px-3 py-1 text-xs font-medium text-indigo-600 dark:bg-indigo-500/10 dark:text-indigo-400">
            UX-рецензент
          </p>
          <h1 className="text-3xl font-semibold tracking-tight text-balance sm:text-5xl">
            Насколько удобен ваш сайт?
          </h1>
          <p className="mt-4 max-w-xl text-zinc-600 text-pretty dark:text-zinc-400">
            Вставьте адрес страницы — получите итог, сильные и слабые стороны и пять рекомендаций с
            проверкой доказательств.
          </p>
          <div className="mt-8 w-full max-w-2xl">
            <SearchForm
              busy={busy}
              inputError={inputError}
              onSubmit={handleSubmit}
              onInputChange={() => setInputError(null)}
            />
          </div>
        </header>

        <div className="mt-12">
          {view.phase === 'loading' && (
            <AnalysisProgress url={view.url} startedAt={view.startedAt} onCancel={handleCancel} />
          )}
          {view.phase === 'error' && (
            <ErrorAlert error={view.error} onRetry={() => void start(view.url)} />
          )}
          {view.phase === 'done' && <ReportView report={view.report} />}
        </div>
      </main>
    </>
  )
}
