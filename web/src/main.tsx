import { Component, useEffect, useState, type ReactNode } from "react"
import { createRoot } from "react-dom/client"
import {
  Radar as Logo,
  FlaskConical,
  Pill,
  ChartNoAxesCombined,
  Library,
  ChartPie,
  Settings as Gear,
  PanelLeft,
  Search,
  ChevronRight,
  Star,
  ArrowRight,
  Database,
  Stethoscope,
  Check,
  Menu,
} from "lucide-react"
import { MoleculePage, StudyPage } from "./dossier"
import { Listing, Radar } from "./lists"
import { Inspector } from "./inspector"
import { JobManager, Running } from "./jobs"
import { Sources, Therapy } from "./research"
import { Commerce } from "./commerce"
import { Settings, Packages, themes, type Status } from "./settings"
import {
  link,
  molLink,
  path,
  params,
  Result,
  useData,
  useDelayed,
  Workspace,
  Problem,
  Dialog,
  Find,
} from "./shared"
import type { Model, Mol, Study, Page } from "./types"
import "./style.css"

const menu = [
  { page: "radar", title: "Радар", Icon: ChartNoAxesCombined },
  { page: "molecules", title: "Молекулы", Icon: Pill },
  { page: "studies", title: "Исследования", Icon: FlaskConical },
  { page: "therapy", title: "Нозологии", Icon: Stethoscope },
  { page: "sources", title: "Источники", Icon: Library },
  { page: "commercial", title: "Коммерческий анализ", Icon: ChartPie },
  { page: "settings", title: "Настройки", Icon: Gear },
]
const get = <T,>(key: string, initial: T): T => {
  try {
    return JSON.parse(localStorage.getItem("pr." + key) ?? "null") ?? initial
  } catch {
    return initial
  }
}
function usePref<T>(key: string, initial: T) {
  const [v, set] = useState(() => get(key, initial))
  useEffect(() => {
    try {
      localStorage.setItem("pr." + key, JSON.stringify(v))
    } catch {
      /* Session-only when browser storage is disabled. */
    }
  }, [key, v])
  return [v, set] as const
}

function GlobalSearch({ close, local }: { close: () => void; local: boolean }) {
  const [input, set] = useState("")
  const q = useDelayed(input.trim())
  const mol = useData<Page<Mol>>(local && q ? path("molecules", { q, limit: 4 }) : null)
  const study = useData<Page<Study>>(local && q ? path("studies", { q, limit: 3 }) : null)
  return (
    <Dialog title="Поиск" wide close={close}>
      <Find value={input} onChange={set} autoFocus placeholder="Молекула, NCT, ChEMBL, заболевание или МКБ-10" />
      {!input.trim() && (
        <p className="caption mt-3">Найди запись в локальной базе или перейди к поиску терапии и публикаций.</p>
      )}
      {!!q && q === input.trim() && (
        <div
          onClick={(e) => {
            if ((e.target as HTMLElement).closest("a")) close()
          }}
        >
          {local && (
            <>
              <a href={link("molecules", { q })} className="between mt-4 mb-1 caption">
                Молекулы · все совпадения
                <ChevronRight size={14} />
              </a>
              <Result state={mol}>
                {(r) =>
                  r.items.length ? (
                    r.items.map((m) => (
                      <a className="resultLink" key={m.molecule_id} href={molLink(m.molecule_id)}>
                        <Pill size={16} />
                        <strong className="truncate">{m.display}</strong>
                        <span className="caption truncate">{m.molecule_id}</span>
                      </a>
                    ))
                  ) : (
                    <p>В каталоге нет совпадений</p>
                  )
                }
              </Result>
              <a href={link("studies", { q })} className="between mt-4 mb-1 caption">
                Исследования · все совпадения
                <ChevronRight size={14} />
              </a>
              <Result state={study}>
                {(r) =>
                  r.items.length ? (
                    r.items.map((v) => (
                      <a key={v.nct_id} className="resultLink" href={link("study", { id: v.nct_id })}>
                        <FlaskConical size={16} />
                        <strong>{v.nct_id}</strong>
                        <span className="caption truncate">{v.title}</span>
                      </a>
                    ))
                  ) : (
                    <p>Протоколы не найдены</p>
                  )
                }
              </Result>
            </>
          )}
          <div className="caption mt-4">Продолжить поиск</div>
          {[
            ["therapy", "Карта терапии"],
            ["sources", "Публикации Europe PMC"],
            ["commercial", "Предварительное досье"],
          ].map(([page, label]) => (
            <a key={page} className="resultLink" href={link(page, { q, tab: page === "sources" ? 1 : undefined })}>
              <ArrowRight size={15} />
              {label}
            </a>
          ))}
        </div>
      )}
    </Dialog>
  )
}

function App() {
  const [hash, setHash] = useState(location.hash)
  const url = hash.slice(1).split("?")[0] || "radar"
  const section = url === "molecule" || url === "inspector" ? "molecules" : url === "study" ? "studies" : url
  const current = menu.find((x) => x.page === section)
  const [mobile, setMobile] = useState(false)
  const [collapsed, fold] = usePref("collapsed", false)
  const [modal, setModal] = useState("")
  const [saved, toggle] = usePref<Pick<Mol, "display" | "molecule_id">[]>("saved", [])
  const [theme, select] = usePref("theme", "auto")
  const [revision, revise] = useState(0)
  const [editor, setEditor] = useState("")
  const status = useData<Status>("status")
  const models = useData<Model[]>("models")
  const ThemeIcon = (themes.find((t) => t.value === theme) || themes[0]).Icon
  const narrow = collapsed && !mobile
  useEffect(() => {
    const system = matchMedia("(prefers-color-scheme:dark)")
    const refresh = () =>
      document.documentElement.setAttribute(
        "data-theme",
        theme === "auto" ? (system.matches ? "dark" : "light") : theme,
      )
    refresh()
    system.addEventListener("change", refresh)
    return () => system.removeEventListener("change", refresh)
  }, [theme])
  useEffect(() => {
    const navigate = () => {
      setHash(location.hash)
      setMobile(false)
      setModal("")
    }
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMobile(false)
      if ((e.ctrlKey || e.metaKey) && e.code === "KeyK" && !document.querySelector("dialog[open]")) {
        e.preventDefault()
        setModal("search")
      }
    }
    window.addEventListener("hashchange", navigate)
    window.addEventListener("keydown", key)
    return () => {
      window.removeEventListener("hashchange", navigate)
      window.removeEventListener("keydown", key)
    }
  }, [])
  useEffect(() => {
    document.querySelector("main")?.scrollTo(0, 0)
    document.title = (current?.title || "Раздел") + " · PharmaRadar"
  }, [url, params().id])
  const item = ({ page, title, Icon }: (typeof menu)[number]) => (
    <a
      className="menuItem"
      key={page}
      title={title}
      aria-label={title}
      aria-current={page === section ? "page" : undefined}
      href={"#" + page}
      onClick={() => setMobile(false)}
    >
      <Icon size={19} />
      {!narrow && title}
    </a>
  )
  function changed() {
    status.reload()
    models.reload()
    revise((r) => r + 1)
  }
  function display() {
    switch (url) {
      case "settings":
        return <Settings status={status} theme={theme} select={select} />
      case "commercial":
        return <Commerce text={editor} setText={setEditor} />
      case "sources":
        return <Sources />
      case "therapy":
        return <Therapy status={status.data} />
      default:
        return (
          <Result state={status}>
            {(s) =>
              !s.active ? (
                <section className="dossier">
                  <h1 className="mb-5">Начало работы</h1>
                  <Packages s={s} />
                </section>
              ) : url === "molecules" || url === "studies" ? (
                <Listing mode={url} />
              ) : url === "inspector" ? (
                <Inspector />
              ) : url === "molecule" ? (
                <MoleculePage />
              ) : url === "study" ? (
                <StudyPage />
              ) : url === "radar" ? (
                <Radar />
              ) : (
                <a href="#radar">На главную</a>
              )
            }
          </Result>
        )
    }
  }
  return (
    <Workspace.Provider
      value={{
        models,
        saved,
        toggle: ({ display, molecule_id }) =>
          toggle((old) =>
            old.some((m) => m.molecule_id === molecule_id)
              ? old.filter((m) => m.molecule_id !== molecule_id)
              : [{ display, molecule_id }, ...old],
          ),
      }}
    >
      <JobManager changed={changed}>
        <div className="layout">
          {mobile && (
            <button aria-label="Закрыть меню" className="scrim mobile" onClick={() => setMobile(false)} />
          )}
          <aside className={(narrow ? "fold" : "") + (mobile ? " visible" : "")}>
            <div className="brandBar between">
              {!narrow && (
                <a className="row brand" href="#radar">
                  <Logo size={24} />
                  PharmaRadar
                </a>
              )}
              <button
                aria-label={narrow ? "Развернуть меню" : "Свернуть меню"}
                title={narrow ? "Развернуть меню" : "Свернуть меню"}
                className="icon"
                onClick={() => (mobile ? setMobile(false) : fold(!collapsed))}
              >
                {narrow ? <Logo size={23} /> : <PanelLeft size={18} />}
              </button>
            </div>
            <div className="overflow-y-auto grow min-h-0">
              <nav className="menu">{menu.slice(0, -1).map(item)}</nav>
              {!narrow && saved.length > 0 && (
                <>
                  <p className="sectionLabel">Избранное</p>
                  {saved.map((v) => (
                    <div className="row gap-0" key={v.molecule_id}>
                      <a className="menuItem" href={molLink(v.molecule_id)}>
                        <span className="truncate">{v.display}</span>
                      </a>
                      <button
                        className="icon"
                        title="Удалить из избранного"
                        aria-label={"Удалить из избранного " + v.display}
                        onClick={() => toggle(saved.filter((m) => m !== v))}
                      >
                        <Star fill="currentColor" size={13} />
                      </button>
                    </div>
                  ))}
                </>
              )}
            </div>
            {!narrow && (
              <a href="#settings" className="menuItem caption" title={status.data?.active || ""}>
                <Database size={16} />
                <span className="truncate">{status.data?.active || "Хранилище"}</span>
              </a>
            )}
            {item(menu[menu.length - 1])}
          </aside>
          <main>
            <header className="top">
              <div className="row min-w-0">
                <button className="mobile icon" aria-label="Открыть меню" onClick={() => setMobile(true)}>
                  <Menu size={20} />
                </button>
                <span className="caption truncate">
                  {current?.title}
                  {url === "molecule"
                    ? " / Досье"
                    : url === "study"
                      ? " / Протокол"
                      : url === "inspector"
                        ? " / Инспектор"
                        : ""}
                </span>
              </div>
              <div className="row">
                <Running />
                <button
                  className="row caption rounded-lg px-2 py-2 hover:bg-[var(--hover)]"
                  aria-label="Глобальный поиск"
                  onClick={() => setModal("search")}
                >
                  <Search size={17} />
                  <span className="desktop">Поиск по всем разделам</span>
                  <kbd className="desktop rounded border border-[var(--outline)] px-1">
                    {navigator.platform.includes("Mac") ? "⌘ K" : "Ctrl K"}
                  </kbd>
                </button>
                <button
                  className="icon"
                  title="Выбрать тему"
                  aria-label="Выбрать тему"
                  onClick={() => setModal("theme")}
                >
                  <ThemeIcon size={18} />
                </button>
              </div>
            </header>
            <div className="content">
              <div key={url + "-" + revision}>{display()}</div>
            </div>
          </main>
        </div>
        {modal === "search" && <GlobalSearch close={() => setModal("")} local={!!status.data?.active} />}
        {modal === "theme" && (
          <Dialog title="Тема интерфейса" close={() => setModal("")}>
            {themes.map(({ value, name, Icon }) => (
              <button
                key={value}
                className="menuItem"
                onClick={() => {
                  select(value)
                  setModal("")
                }}
              >
                <Icon size={17} />
                {name}
                {theme === value && <Check size={17} className="ml-auto" />}
              </button>
            ))}
          </Dialog>
        )}
      </JobManager>
    </Workspace.Provider>
  )
}
class Boundary extends Component<{ children: ReactNode }, { broken: boolean }> {
  state = { broken: false }
  static getDerivedStateFromError() {
    return { broken: true }
  }
  render() {
    return this.state.broken ? (
      <div className="p-6">
        <Problem
          retry={() => {
            location.hash = "settings"
            location.reload()
          }}
        >
          Не получилось прочитать ответ сервера. Проверь совместимость базы и версий клиента и API.
        </Problem>
      </div>
    ) : (
      this.props.children
    )
  }
}
createRoot(document.querySelector("#root")!).render(
  <Boundary>
    <App />
  </Boundary>,
)
