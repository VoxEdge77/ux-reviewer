import { Quote } from 'lucide-react'
import { FACT_LABELS, formatFact } from '../facts.ts'
import type { PageFacts, Priority, Recommendation } from '../types.ts'
import { EvidenceBadge } from './EvidenceBadge.tsx'
import { CARD } from './ui.ts'

const PRIORITY_LABELS: Record<Priority, string> = {
  high: 'Высокий приоритет',
  medium: 'Средний приоритет',
  low: 'Низкий приоритет',
}

interface RecommendationCardProps {
  index: number
  rec: Recommendation
  facts: PageFacts
}

/** Пронумерованная рекомендация: проблема, что сделать и доказательство со статусом. */
export function RecommendationCard({ index, rec, facts }: RecommendationCardProps) {
  return (
    <li className={`${CARD} flex gap-4 p-5 sm:p-6`}>
      <span
        aria-hidden
        className="grid size-8 shrink-0 place-items-center rounded-full bg-indigo-50 text-sm font-semibold text-indigo-600 dark:bg-indigo-500/10 dark:text-indigo-400"
      >
        {index}
      </span>
      <div className="flex min-w-0 flex-1 flex-col gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <EvidenceBadge status={rec.evidence_status} />
          <span className="text-xs text-zinc-500 dark:text-zinc-400">
            {PRIORITY_LABELS[rec.priority]}
          </span>
        </div>
        <h3 className="font-semibold text-pretty">
          <span className="sr-only">Рекомендация {index}. </span>
          {rec.problem}
        </h3>
        <p className="text-zinc-700 dark:text-zinc-300">{rec.suggestion}</p>
        <Evidence rec={rec} facts={facts} />
      </div>
    </li>
  )
}

/** Доказательство: цитата со страницы или факт с его значением. */
function Evidence({ rec, facts }: { rec: Recommendation; facts: PageFacts }) {
  if (rec.evidence_kind === 'quote' && rec.quote) {
    return (
      <blockquote className="flex gap-2 rounded-xl bg-zinc-50 px-4 py-3 text-sm text-zinc-600 dark:bg-zinc-800/60 dark:text-zinc-300">
        <Quote className="mt-0.5 size-4 shrink-0 text-zinc-400" aria-hidden />
        <span className="break-words">{rec.quote}</span>
      </blockquote>
    )
  }
  if (rec.evidence_kind === 'fact' && rec.fact_name) {
    return (
      <p className="rounded-xl bg-zinc-50 px-4 py-3 text-sm text-zinc-600 dark:bg-zinc-800/60 dark:text-zinc-300">
        <span className="text-zinc-500 dark:text-zinc-400">Факт: </span>
        {FACT_LABELS[rec.fact_name]} — <span className="font-medium">{formatFact(rec.fact_name, facts)}</span>
      </p>
    )
  }
  return null
}
