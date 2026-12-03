import { useEffect, useState, useContext, createContext, useRef, type ReactNode } from "react"
import {
  Search,
  CircleAlert,
  ExternalLink,
  Star,
  X,
  ChevronLeft,
  ChevronRight,
  LoaderCircle,
  Check,
  Copy,
} from "lucide-react"
import type { Model, Mol, Obj } from "./types"
export const api = "/api/v1/"
type Fields = Record<string, string | number | undefined>
export const path = (name: string, query: Fields = {}) => {
  const params = new URLSearchParams()
  for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== "") params.set(k, String(v))
  return name + (params.size ? "?" + params : "")
}
export const link = (name: string, query?: Fields) => "#" + path(name, query)
export const molLink = (id: string, model_id?: string) => link("molecule", { id, model_id })
export const params = () => Object.fromEntries(new URLSearchParams(location.hash.split("?")[1]))
export function update(fields: Fields) {
  const hash = location.hash.split("?")[0]
  history.replaceState(history.state, "", path(hash || "#radar", { ...params(), ...fields }))
  window.dispatchEvent(new Event("hashchange"))
}
export const object = (v: unknown): Obj => (v && typeof v === "object" && !Array.isArray(v) ? (v as Obj) : {})
export const array = (v: unknown): unknown[] => (Array.isArray(v) ? v : [])
export const str = (v: unknown, empty = "Нет данных"): string =>
  v === null || v === undefined || v === ""
    ? empty
    : typeof v === "string"
      ? v
      : typeof v === "boolean"
        ? v
          ? "Да"
          : "Нет"
        : typeof v === "object"
          ? JSON.stringify(v)
          : String(v)
export async function request<T>(url: string, method = "GET", body?: unknown, signal?: AbortSignal): Promise<T> {
  let response: Response
  try {
    response = await fetch(api + url, {
      method,
      body: body === undefined ? undefined : body instanceof Blob ? body : JSON.stringify(body),
      signal,
      headers:
        method === "GET"
          ? {}
          : {
              "X-PharmaRadar": "1",
              "Content-Type": body instanceof Blob ? "application/octet-stream" : "application/json",
            },
      redirect: "error",
    })
  } catch {
    throw new Error("Сервер недоступен. Проверь, что PharmaRadar запущен.")
  }
  if (!response.ok) {
    const error = await response.json().catch(() => null)
    // Never echo validation details for API keys.
    const detail = url.startsWith("credentials/")
      ? "Не удалось изменить ключ. Проверь доступ к хранилищу и формат ключа."
      : typeof error?.detail === "string"
        ? error.detail
        : typeof error?.error === "string"
          ? error.error
          : "Сервер отклонил запрос."
    throw new Error(detail + " (" + response.status + ")")
  }
  if (response.status === 204) return undefined as T
  return response.json()
}
export interface Resource<T> {
  data?: T
  error?: string
  reload: () => void
}
export function useData<T>(url: string | null): Resource<T> {
  const [seq, set] = useState(0)
  const key = seq + ":" + (url ?? "")
  const [state, setState] = useState<{ key: string; data?: T; error?: string }>()
  useEffect(() => {
    if (!url) return
    const cancel = new AbortController()
    request<T>(url, "GET", undefined, cancel.signal).then(
      (data) => {
        if (!cancel.signal.aborted) setState({ key, data })
      },
      (err) => {
        if (!cancel.signal.aborted) setState({ key, error: err.message })
      },
    )
    return () => cancel.abort()
  }, [key, url])
  return { ...(state?.key === key ? state : {}), reload: () => set((s) => s + 1) }
}
export function useDelayed(text: string) {
  const [value, set] = useState(text)
  useEffect(() => {
    const timer = setTimeout(() => set(text), 300)
    return () => clearTimeout(timer)
  }, [text])
  return value
}
export function Problem({ children, retry }: { children: ReactNode; retry?: () => void }) {
  return (
    <div className="notice danger" role="alert">
      <CircleAlert size={17} />
      <span>{children}</span>
      {retry && (
        <button className="btn" onClick={retry}>
          Повторить
        </button>
      )}
    </div>
  )
}
export function Result<T>({ state, children }: { state: Resource<T>; children: (data: T) => ReactNode }) {
  if (state.error) return <Problem retry={state.reload}>{state.error}</Problem>
  if (state.data === undefined)
    return (
      <div className="muted flex items-center gap-2 py-6" role="status">
        <LoaderCircle size={17} className="motion-safe:animate-spin" />
        Загружаю данные…
      </div>
    )
  return children(state.data)
}
export const number = (v: number | null | undefined) =>
  v == null ? "—" : v.toLocaleString("ru-RU", { maximumSignificantDigits: 7 })
export const score = (v: number | null | undefined) =>
  v == null
    ? "—"
    : v === 0
      ? "0"
      : v.toLocaleString("ru-RU", { maximumSignificantDigits: 6, minimumSignificantDigits: 6 })
export const date = (v: string | null | undefined) =>
  v ? v.replace(/^(\d{4})-(\d{2})-(\d{2})(T.*)?$/, "$3.$2.$1") : "Не указана"
export const phase = (n: number | null) =>
  n == null ? "—" : n === 0.5 ? "Ранняя I" : ["0", "I", "II", "III", "IV"][n] || String(n)
export function External({ url, children }: { url?: string; children: ReactNode }) {
  return url && /^https?:\/\//i.test(url) ? (
    <a className="inline-link" href={url} target="_blank" rel="noopener noreferrer">
      {children} <ExternalLink size={13} className="inline" />
    </a>
  ) : null
}
export function Empty({ children }: { children: ReactNode }) {
  return <div className="muted py-6 text-center">{children}</div>
}
export function Find({
  placeholder,
  value,
  onChange,
  autoFocus = false,
}: {
  placeholder: string
  value: string
  onChange: (s: string) => void
  autoFocus?: boolean
}) {
  return (
    <label className="find">
      <Search size={17} />
      <input
        type="search"
        aria-label={placeholder}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        maxLength={160}
        autoFocus={autoFocus}
      />
    </label>
  )
}
export function Dialog({
  title,
  children,
  close,
  wide = false,
}: {
  title: string
  children: ReactNode
  close: () => void
  wide?: boolean
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const el = ref.current!
    el.showModal()
    el.querySelector<HTMLInputElement>("input")?.focus()
    return () => el.close()
  }, [])
  return (
    <dialog
      ref={ref}
      aria-label={title}
      className={wide ? "wide" : ""}
      onCancel={close}
      onClick={(e) => {
        if (e.target === ref.current) close()
      }}
    >
      <div className="p-5">
        <div className="between mb-4">
          <h2>{title}</h2>
          <button className="icon" aria-label="Закрыть" onClick={close}>
            <X size={19} />
          </button>
        </div>
        {children}
      </div>
    </dialog>
  )
}
export function CopyButton({ text }: { text: string }) {
  const [ok, set] = useState<string>()
  return (
    <button
      className="icon"
      aria-label="Скопировать"
      title={ok || "Скопировать"}
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text)
          set("Скопировано")
        } catch {
          set("Буфер обмена недоступен")
        }
        setTimeout(() => set(undefined), 1800)
      }}
    >
      {ok === "Скопировано" ? <Check size={14} /> : ok ? <CircleAlert size={14} /> : <Copy size={14} />}
    </button>
  )
}
export const Workspace = createContext<{
  models: Resource<Model[]>
  saved: Pick<Mol, "molecule_id" | "display">[]
  toggle: (m: Mol) => void
}>({ models: { reload() {} }, saved: [], toggle() {} })
export function Save({ mol }: { mol: Mol }) {
  const ctx = useContext(Workspace)
  const active = ctx.saved.some((item) => item.molecule_id === mol.molecule_id)
  const label = (active ? "Убрать из избранного " : "В избранное ") + mol.display
  return (
    <button
      className={"icon star " + (active ? "saved" : "")}
      title={label}
      aria-label={label}
      aria-pressed={active}
      onClick={() => ctx.toggle(mol)}
    >
      <Star size={16} fill={active ? "currentColor" : "none"} />
    </button>
  )
}
export function Pager({
  total,
  offset,
  limit,
  change,
}: {
  total: number
  offset: number
  limit: number
  change: (offset: number) => void
}) {
  const move = (n: number) => {
    change(n)
    document.querySelector("main")?.scrollTo(0, 0)
  }
  const pages = Math.ceil(total / limit)
  return (
    <footer className="pager between">
      <span>
        {number(Math.min(offset + 1, total))}–{number(Math.min(offset + limit, total))} из {number(total)}
      </span>
      <div className="row">
        <button
          className="icon"
          aria-label="Предыдущая страница"
          disabled={offset === 0}
          onClick={() => move(Math.max(0, offset - limit))}
        >
          <ChevronLeft size={17} />
        </button>
        {pages > 1 && (
          <form
            onSubmit={(e) => {
              e.preventDefault()
              move((Number(new FormData(e.currentTarget).get("page")) - 1) * limit)
            }}
          >
            <input
              aria-label="Страница"
              title="Номер страницы • Enter"
              className="pageNo"
              key={offset}
              name="page"
              type="number"
              required
              min="1"
              max={pages}
              defaultValue={Math.floor(offset / limit) + 1}
            />
            <span> / {number(pages)}</span>
          </form>
        )}
        <button
          className="icon"
          aria-label="Следующая страница"
          disabled={offset + limit >= total}
          onClick={() => move(offset + limit)}
        >
          <ChevronRight size={17} />
        </button>
      </div>
    </footer>
  )
}
export function Tabs({
  labels,
  active,
  select,
}: {
  labels: string[]
  active: number
  select: (n: number) => void
}) {
  return (
    <nav className="tabs" aria-label="Разделы">
      {labels.map((label, i) => (
        <button key={label} aria-current={active === i ? "page" : undefined} onClick={() => select(i)}>
          {label}
        </button>
      ))}
    </nav>
  )
}
export function Facts({ entries }: { entries: Record<string, ReactNode> }) {
  return (
    <dl className="facts">
      {Object.entries(entries).map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value ?? "Нет данных"}</dd>
        </div>
      ))}
    </dl>
  )
}
