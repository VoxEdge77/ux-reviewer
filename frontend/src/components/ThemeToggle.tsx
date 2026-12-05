import { Moon, Sun } from 'lucide-react'
import { useTheme } from '../theme.ts'

/** Переключатель «солнце/луна» в правом верхнем углу. */
export function ThemeToggle() {
  const { theme, toggle } = useTheme()
  const isDark = theme === 'dark'
  const label = isDark ? 'Включить светлую тему' : 'Включить тёмную тему'

  return (
    <button
      type="button"
      onClick={toggle}
      aria-label={label}
      title={label}
      className="fixed top-4 right-4 z-10 grid size-10 place-items-center rounded-full bg-white/80 text-zinc-600 shadow-sm ring-1 ring-zinc-200 backdrop-blur transition hover:text-indigo-600 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-500 dark:bg-zinc-900/80 dark:text-zinc-300 dark:ring-zinc-800 dark:hover:text-indigo-400"
    >
      {isDark ? <Sun className="size-5" aria-hidden /> : <Moon className="size-5" aria-hidden />}
    </button>
  )
}
