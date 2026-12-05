import { LoaderCircle, Search } from 'lucide-react'
import { useState, type FormEvent } from 'react'

interface SearchFormProps {
  /** Идёт анализ: поле и кнопка заблокированы, повторно отправить нельзя. */
  busy: boolean
  /** Ошибка проверки адреса (показывается под полем). */
  inputError: string | null
  onSubmit: (rawUrl: string) => void
  onInputChange: () => void
}

/** Большое поле адреса по центру, как строка поиска, и кнопка «Проверить». */
export function SearchForm({ busy, inputError, onSubmit, onInputChange }: SearchFormProps) {
  const [value, setValue] = useState('')

  const handleSubmit = (event: FormEvent<HTMLFormElement>): void => {
    event.preventDefault()
    if (busy) return // защита от повторной отправки (например, Enter во время анализа)
    onSubmit(value)
  }

  return (
    <form onSubmit={handleSubmit} noValidate className="w-full">
      <div
        className={`flex flex-col gap-2 rounded-2xl bg-white p-2 shadow-[0_1px_2px_rgb(0_0_0/0.04),0_16px_40px_-20px_rgb(0_0_0/0.25)] ring-1 transition focus-within:ring-2 sm:flex-row sm:items-center dark:bg-zinc-900 dark:shadow-none ${
          inputError
            ? 'ring-red-400 focus-within:ring-red-500 dark:ring-red-500/70'
            : 'ring-zinc-200 focus-within:ring-indigo-500 dark:ring-zinc-800 dark:focus-within:ring-indigo-400'
        }`}
      >
        <label htmlFor="site-url" className="sr-only">
          Адрес сайта
        </label>
        <div className="flex flex-1 items-center gap-3 px-3">
          <Search className="size-5 shrink-0 text-zinc-400" aria-hidden />
          <input
            id="site-url"
            type="text"
            inputMode="url"
            autoComplete="url"
            autoCapitalize="off"
            spellCheck={false}
            placeholder="example.com"
            value={value}
            disabled={busy}
            aria-invalid={inputError !== null}
            aria-describedby={inputError ? 'site-url-error' : undefined}
            onChange={(event) => {
              setValue(event.target.value)
              onInputChange()
            }}
            className="h-12 w-full min-w-0 bg-transparent text-lg outline-none placeholder:text-zinc-400 disabled:opacity-60"
          />
        </div>
        <button
          type="submit"
          disabled={busy}
          className="inline-flex h-12 items-center justify-center gap-2 rounded-xl bg-indigo-600 px-6 font-medium text-white transition hover:bg-indigo-500 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-500 disabled:cursor-not-allowed disabled:bg-indigo-400 dark:disabled:bg-indigo-800 dark:disabled:text-indigo-300"
        >
          {busy && <LoaderCircle className="size-4 animate-spin" aria-hidden />}
          {busy ? 'Проверяем…' : 'Проверить'}
        </button>
      </div>
      {inputError && (
        <p id="site-url-error" role="alert" className="mt-2 px-2 text-sm text-red-600 dark:text-red-400">
          {inputError}
        </p>
      )}
    </form>
  )
}
