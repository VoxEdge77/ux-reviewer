import { CircleCheck, CircleQuestionMark, CircleX, Info, type LucideIcon } from 'lucide-react'
import type { EvidenceStatus } from '../types.ts'

// Цвет и подсказка для каждого статуса из agent.py (EvidenceStatus)
const STYLES: Record<EvidenceStatus, { className: string; icon: LucideIcon; hint: string }> = {
  подтверждено: {
    className:
      'bg-emerald-50 text-emerald-700 ring-emerald-600/20 dark:bg-emerald-500/10 dark:text-emerald-400 dark:ring-emerald-400/20',
    icon: CircleCheck,
    hint: 'Доказательство найдено на странице',
  },
  'не найдено': {
    className:
      'bg-amber-50 text-amber-800 ring-amber-600/20 dark:bg-amber-500/10 dark:text-amber-300 dark:ring-amber-400/20',
    icon: CircleQuestionMark,
    hint: 'Цитату или факт не удалось найти на странице',
  },
  'противоречит фактам': {
    className:
      'bg-red-50 text-red-700 ring-red-600/20 dark:bg-red-500/10 dark:text-red-400 dark:ring-red-400/20',
    icon: CircleX,
    hint: 'Факты о странице говорят обратное',
  },
  справочно: {
    className:
      'bg-zinc-100 text-zinc-600 ring-zinc-500/20 dark:bg-zinc-500/10 dark:text-zinc-400 dark:ring-zinc-400/20',
    icon: Info,
    hint: 'Факт приведён для справки, сам по себе проблему не доказывает',
  },
}

/** Бейдж статуса доказательства. */
export function EvidenceBadge({ status }: { status: EvidenceStatus }) {
  const { className, icon: Icon, hint } = STYLES[status]
  return (
    <span
      title={hint}
      className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-medium ring-1 ring-inset ${className}`}
    >
      <Icon className="size-3.5" aria-hidden />
      {status}
    </span>
  )
}
