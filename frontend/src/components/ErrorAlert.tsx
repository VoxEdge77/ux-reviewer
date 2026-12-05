import {
  Ban,
  Clock,
  RotateCcw,
  ServerOff,
  TriangleExclamationPoint,
  WifiOff,
} from 'lucide-react'
import type { ReviewError } from '../api.ts'
import { BUTTON_SECONDARY, CARD } from './ui.ts'

// Иконка по виду ошибки
function ErrorIcon({ error }: { error: ReviewError }) {
  const props = { className: 'size-5', 'aria-hidden': true } as const
  switch (error.kind) {
    case 'network':
      return <WifiOff {...props} />
    case 'backend_down':
      return <ServerOff {...props} />
    case 'timeout':
      return <Clock {...props} />
    case 'aborted':
      return <Ban {...props} />
    default:
      return error.status === 429 ? <Clock {...props} /> : <TriangleExclamationPoint {...props} />
  }
}

interface ErrorAlertProps {
  error: ReviewError
  onRetry: () => void
}

/** Сообщение об ошибке или отмене, с кнопкой «Повторить», если повтор имеет смысл. */
export function ErrorAlert({ error, onRetry }: ErrorAlertProps) {
  // Отмена — не ошибка: показываем спокойно, без красного
  const neutral = error.kind === 'aborted'

  return (
    <div role="alert" className={`${CARD} flex flex-col gap-4 p-6 sm:flex-row sm:items-start`}>
      <span
        className={`grid size-10 shrink-0 place-items-center rounded-full ${
          neutral
            ? 'bg-zinc-100 text-zinc-500 dark:bg-zinc-800 dark:text-zinc-400'
            : 'bg-red-50 text-red-600 dark:bg-red-500/10 dark:text-red-400'
        }`}
      >
        <ErrorIcon error={error} />
      </span>
      <div className="min-w-0 flex-1">
        <p className="font-semibold">{error.message}</p>
        {error.detail && (
          <p className="mt-1 text-sm break-words text-zinc-600 dark:text-zinc-400">{error.detail}</p>
        )}
        {error.status !== null && error.kind !== 'aborted' && (
          <p className="mt-2 text-xs text-zinc-400 dark:text-zinc-500">
            Код ответа: {error.status}
            {error.code ? ` (${error.code})` : ''}
          </p>
        )}
      </div>
      {error.retryable && (
        <button type="button" onClick={onRetry} className={`${BUTTON_SECONDARY} self-start`}>
          <RotateCcw className="size-4" aria-hidden />
          {neutral ? 'Запустить снова' : 'Повторить'}
        </button>
      )}
    </div>
  )
}
