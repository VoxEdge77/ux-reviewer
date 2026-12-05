import { ExternalLink, Sparkles, ThumbsDown, ThumbsUp, type LucideIcon } from 'lucide-react'
import type { UXReport } from '../types.ts'
import { FactsPanel } from './FactsPanel.tsx'
import { RecommendationCard } from './RecommendationCard.tsx'
import { CARD } from './ui.ts'

/** Результат проверки: итог, плюсы и минусы, рекомендации, факты. */
export function ReportView({ report }: { report: UXReport }) {
  const redirected = report.final_url !== report.url

  return (
    <section className="flex flex-col gap-6">
      {/* Итог крупной карточкой */}
      <article className={`${CARD} p-6 sm:p-8`}>
        <div className="flex items-center gap-2 text-sm font-medium text-indigo-600 dark:text-indigo-400">
          <Sparkles className="size-4" aria-hidden />
          Итог
        </div>
        <p className="mt-3 text-lg leading-relaxed text-pretty sm:text-xl">{report.summary}</p>
        <div className="mt-6 flex flex-col gap-1 text-sm text-zinc-500 dark:text-zinc-400">
          <p>
            Проверена страница:{' '}
            {/* Ссылкой — только http(s), чтобы адрес вида javascript: не стал кликабельным */}
            {/^https?:\/\//i.test(report.final_url) ? (
              <a
                href={report.final_url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 break-all text-zinc-700 underline decoration-zinc-300 underline-offset-4 hover:text-indigo-600 dark:text-zinc-200 dark:decoration-zinc-600 dark:hover:text-indigo-400"
              >
                {report.final_url}
                <ExternalLink className="size-3.5 shrink-0" aria-hidden />
              </a>
            ) : (
              <span className="break-all text-zinc-700 dark:text-zinc-200">{report.final_url}</span>
            )}
          </p>
          {redirected && <p className="break-all">Вы вводили: {report.url} (сайт перенаправил)</p>}
        </div>
      </article>

      {/* Плюсы и минусы: две колонки, на телефоне — одна */}
      <div className="grid gap-6 md:grid-cols-2">
        <PointList title="Сильные стороны" items={report.strengths} icon={ThumbsUp} tone="good" />
        <PointList title="Слабые стороны" items={report.weaknesses} icon={ThumbsDown} tone="bad" />
      </div>

      <div>
        <h2 className="mb-4 text-xl font-semibold">Рекомендации</h2>
        <ol className="flex flex-col gap-4">
          {report.recommendations.map((rec, i) => (
            <RecommendationCard key={`${i}-${rec.problem}`} index={i + 1} rec={rec} facts={report.facts} />
          ))}
        </ol>
      </div>

      <FactsPanel facts={report.facts} />
    </section>
  )
}

interface PointListProps {
  title: string
  items: string[]
  icon: LucideIcon
  tone: 'good' | 'bad'
}

function PointList({ title, items, icon: Icon, tone }: PointListProps) {
  const iconClass =
    tone === 'good'
      ? 'bg-emerald-50 text-emerald-600 dark:bg-emerald-500/10 dark:text-emerald-400'
      : 'bg-rose-50 text-rose-600 dark:bg-rose-500/10 dark:text-rose-400'
  const dotClass = tone === 'good' ? 'bg-emerald-500' : 'bg-rose-500'

  return (
    <article className={`${CARD} p-6`}>
      <h2 className="flex items-center gap-3 font-semibold">
        <span className={`grid size-8 place-items-center rounded-full ${iconClass}`}>
          <Icon className="size-4" aria-hidden />
        </span>
        {title}
      </h2>
      <ul className="mt-4 flex flex-col gap-3">
        {items.map((item, i) => (
          <li key={`${i}-${item}`} className="flex gap-3 text-zinc-700 dark:text-zinc-300">
            <span className={`mt-2 size-1.5 shrink-0 rounded-full ${dotClass}`} aria-hidden />
            <span>{item}</span>
          </li>
        ))}
      </ul>
    </article>
  )
}
