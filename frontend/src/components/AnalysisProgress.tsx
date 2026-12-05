import { CircleCheck, LoaderCircle, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { BUTTON_SECONDARY, CARD } from './ui.ts'

// Этапы переключаются по времени: сервер не сообщает, на каком он шаге.
// Это примерная картина, о чём честно написано на экране.
const STAGES = [
  { title: 'Загружаем страницу', from: 0 },
  { title: 'Анализируем', from: 8 },
  { title: 'Пишем рекомендации', from: 30 },
] as const

interface AnalysisProgressProps {
  /** Адрес, который проверяется. */
  url: string
  /** Время начала проверки (Date.now()). */
  startedAt: number
  onCancel: () => void
}

/** Экран ожидания: этапы, прошедшее время, заготовки карточек и кнопка «Отменить». */
export function AnalysisProgress({ url, startedAt, onCancel }: AnalysisProgressProps) {
  const [now, setNow] = useState(() => Date.now())

  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(id)
  }, [])

  const elapsed = Math.max(0, Math.floor((now - startedAt) / 1000))
  let current = 0
  STAGES.forEach((stage, index) => {
    if (elapsed >= stage.from) current = index
  })

  return (
    <section aria-live="polite" aria-busy="true" className="flex flex-col gap-6">
      <div className={`${CARD} p-6 sm:p-8`}>
        <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
          <div className="min-w-0">
            <p className="text-sm text-zinc-500 dark:text-zinc-400">Проверяем</p>
            <p className="truncate font-medium">{url}</p>
          </div>
          <button type="button" onClick={onCancel} className={BUTTON_SECONDARY}>
            <X className="size-4" aria-hidden />
            Отменить
          </button>
        </div>

        <ol className="mt-6 flex flex-col gap-3 sm:flex-row sm:gap-6">
          {STAGES.map((stage, index) => {
            const done = index < current
            const active = index === current
            return (
              <li
                key={stage.title}
                className={`flex items-center gap-2 text-sm ${
                  active
                    ? 'font-medium text-indigo-600 dark:text-indigo-400'
                    : done
                      ? 'text-zinc-700 dark:text-zinc-300'
                      : 'text-zinc-400 dark:text-zinc-600'
                }`}
              >
                {done ? (
                  <CircleCheck className="size-4" aria-hidden />
                ) : active ? (
                  <LoaderCircle className="size-4 animate-spin" aria-hidden />
                ) : (
                  <span className="size-4 rounded-full ring-1 ring-current" aria-hidden />
                )}
                {stage.title}
              </li>
            )
          })}
        </ol>

        <p className="mt-6 text-xs text-zinc-500 dark:text-zinc-400">
          Прошло {elapsed} с. Обычно проверка занимает до полутора минут. Этапы показаны примерно:
          сервер не сообщает, на каком он шаге.
        </p>
      </div>

      {/* Заготовки карточек результата */}
      <div aria-hidden className="flex animate-pulse flex-col gap-6">
        <div className={`${CARD} h-32`} />
        <div className="grid gap-6 md:grid-cols-2">
          <div className={`${CARD} h-40`} />
          <div className={`${CARD} h-40`} />
        </div>
        {[0, 1, 2].map((key) => (
          <div key={key} className={`${CARD} h-28`} />
        ))}
      </div>
    </section>
  )
}
