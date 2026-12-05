import { ChevronDown } from 'lucide-react'
import { FACT_LABELS, FACT_ORDER, formatFact } from '../facts.ts'
import type { PageFacts } from '../types.ts'
import { CARD } from './ui.ts'

/** Сворачиваемый блок «Факты о странице» (посчитаны кодом, не моделью). */
export function FactsPanel({ facts }: { facts: PageFacts }) {
  return (
    <details className={`${CARD} group`}>
      <summary className="flex cursor-pointer list-none items-center justify-between gap-4 rounded-2xl p-5 font-semibold focus-visible:outline-2 focus-visible:outline-indigo-500 sm:p-6 [&::-webkit-details-marker]:hidden">
        <span>
          Факты о странице
          <span className="ml-2 text-sm font-normal text-zinc-500 dark:text-zinc-400">
            посчитаны программой, без модели
          </span>
        </span>
        <ChevronDown className="size-5 shrink-0 text-zinc-400 transition group-open:rotate-180" aria-hidden />
      </summary>

      <div className="border-t border-zinc-100 px-5 pb-5 sm:px-6 sm:pb-6 dark:border-zinc-800">
        <dl className="divide-y divide-zinc-100 dark:divide-zinc-800">
          {FACT_ORDER.filter((name) => name !== 'headings').map((name) => (
            <div key={name} className="grid gap-1 py-3 sm:grid-cols-[minmax(0,2fr)_minmax(0,3fr)] sm:gap-4">
              <dt className="text-sm text-zinc-500 dark:text-zinc-400">{FACT_LABELS[name]}</dt>
              <dd className="text-sm break-words">{formatFact(name, facts)}</dd>
            </div>
          ))}
        </dl>

        <h3 className="mt-4 mb-2 text-sm text-zinc-500 dark:text-zinc-400">{FACT_LABELS.headings}</h3>
        {facts.headings.length === 0 ? (
          <p className="text-sm">нет</p>
        ) : (
          <ul className="flex flex-col gap-1.5 text-sm">
            {facts.headings.map((heading, i) => (
              <li
                key={`${i}-${heading.text}`}
                className="flex gap-2"
                style={{ paddingLeft: `${Math.max(0, heading.level - 1) * 1}rem` }}
              >
                <span className="shrink-0 font-mono text-xs leading-5 text-indigo-600 dark:text-indigo-400">
                  h{heading.level}
                </span>
                <span className="break-words">{heading.text}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </details>
  )
}
