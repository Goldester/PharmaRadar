import { useContext, useState } from "react"
import {
  Download,
  FileArchive,
  Sun,
  Moon,
  Monitor,
  Database,
  KeyRound,
  Trash2,
  Check,
  ShieldCheck,
} from "lucide-react"
import {
  Tabs,
  Workspace,
  Result,
  Facts,
  Problem,
  Dialog,
  number,
  date,
  params,
  update,
  useData,
  path,
  request,
  Empty,
  type Resource,
} from "./shared"
import { Progress, useJob } from "./jobs"
import type { Credential } from "./types"
import { Passport } from "./lists"
import { Engine, Directory, Backup, InitialSources } from "./manager"

export interface Pack {
  data_series?: string
  version: string
  score_date: string
  sources: string[]
  license: string
  bytes: number
  installed_bytes: number
  sha256: string
  schema: string
  models: string[]
  dependencies: string[]
  installed: boolean
  available: boolean
}
export interface Status {
  version: string
  path: string
  free_bytes: number
  active: string | null
  packages: Pack[]
  molecules: number
  studies: number
  shap: boolean
  reviewed_index: boolean
}
export const themes = [
  { value: "auto", name: "Системная", Icon: Monitor },
  { value: "light", name: "Светлая", Icon: Sun },
  { value: "dark", name: "Тёмная", Icon: Moon },
]
function Credentials() {
  const list = useData<Credential[]>("credentials")
  const [choice, set] = useState<{ credential: Credential; remove: boolean }>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const close = () => {
    if (!busy) {
      set(undefined)
      setError("")
    }
  }
  async function save(form: HTMLFormElement) {
    if (!choice) return
    setError("")
    setBusy(true)
    const data = choice.remove ? undefined : { value: String(new FormData(form).get("secret")).trim() }
    form.reset()
    try {
      await request(
        "credentials/" + encodeURIComponent(choice.credential.id),
        choice.remove ? "DELETE" : "PUT",
        data,
      )
      list.reload()
      set(undefined)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <h2>Доступ к источникам</h2>
      <p className="muted mt-2 mb-4">
        Личные ключи необязательны. Браузер передаёт ключ локальному серверу и не сохраняет его в настройках
        страницы.
      </p>
      <Result state={list}>
        {(items) =>
          items.map((c) => (
            <div className="line" key={c.id}>
              <div className="between flex-wrap">
                <h3 className="row">
                  <KeyRound size={18} />
                  {c.name}
                  <span className={c.configured ? "badge positive" : "badge"}>
                    {c.configured ? "Ключ задан" : "Без ключа"}
                  </span>
                </h3>
                {c.editable && (
                  <div className="row">
                    <button className="btn" onClick={() => set({ credential: c, remove: false })}>
                      {c.configured ? "Заменить" : "Добавить ключ"}
                    </button>
                    {c.configured && (
                      <button
                        aria-label="Удалить ключ"
                        title="Удалить ключ"
                        className="icon"
                        onClick={() => set({ credential: c, remove: true })}
                      >
                        <Trash2 size={16} />
                      </button>
                    )}
                  </div>
                )}
              </div>
              <p className="mt-2">{c.description}</p>
              <div className="caption">Хранилище · {c.storage}</div>
            </div>
          ))
        }
      </Result>
      {choice && (
        <Dialog title={(choice.remove ? "Удалить ключ " : "Ключ ") + choice.credential.name} close={close}>
          <form
            autoComplete="off"
            onSubmit={(e) => {
              e.preventDefault()
              void save(e.currentTarget)
            }}
          >
            {choice.remove ? (
              <p>
                Сохранённый ключ будет удалён из локального хранилища. Для повторного подключения потребуется
                ввести его заново.
              </p>
            ) : (
              <label className="field">
                Новый ключ
                <input
                  className="input"
                  name="secret"
                  type="password"
                  required
                  spellCheck={false}
                  autoComplete="off"
                />
              </label>
            )}
            {error && <Problem>{error}</Problem>}
            <div className="actions mt-4">
              <button className="btn primary" disabled={busy}>
                {choice.remove ? "Удалить" : "Сохранить ключ"}
              </button>
              <button type="button" className="btn" onClick={close} disabled={busy}>
                Отмена
              </button>
            </div>
          </form>
        </Dialog>
      )}
      <h2 className="mt-7">Локальный API</h2>
      <p className="mt-2">
        Адрес сервера · <code>{location.origin}/api/v1</code>
      </p>
      <a className="inline-link" target="_blank" rel="noreferrer" href="/openapi.json">
        Схема OpenAPI
      </a>
    </>
  )
}
const bytes = (size: number) => (size == null ? "Не указан" : size.toLocaleString("ru-RU") + " байт")
function Package({ p, active }: { p: Pack; active: boolean }) {
  const job = useJob("packages")
  const start = (op: string, body?: File) =>
    job.start("Пакет " + p.version, path(op, { version: p.version }), body)
  return (
    <article className="line">
      <div className="between flex-wrap">
        <div>
          <h3 className="row">
            <FileArchive size={18} />
            {p.version}
          </h3>
          {p.data_series === "ctgov-overlay-v1" && <span className="badge warn">Экспериментальные данные</span>}
          <span className="caption">
            Срез {date(p.score_date)} · {p.sources.join(", ")}
          </span>
        </div>
        {active ? (
          <span className="badge positive">
            <Check size={13} />
            Активен
          </span>
        ) : (
          p.installed && (
            <button className="btn" disabled={job.busy} onClick={() => start("activate")}>
              Выбрать
            </button>
          )
        )}
      </div>
      <p className="mt-2">{p.license}</p>
      <details>
        <summary>Размер и совместимость</summary>
        <Facts
          entries={{
            Архив: bytes(p.bytes),
            "После установки": bytes(p.installed_bytes),
            "SHA-256": <code>{p.sha256 || "Не указан"}</code>,
            Схема: p.schema,
            Модели: p.models.join(", ") || "В пакете нет моделей",
            Зависимости: p.dependencies.join(", ") || "Нет",
          }}
        />
      </details>
    </article>
  )
}
export function Packages({ s }: { s: Status }) {
  const state = useJob("packages")
  return (
    <>
      {!s.active && (
        <div className="notice mb-4">
          <Database size={18} />
          <span>
            Выбери папку и подключи нужные источники. PharmaRadar соберёт базу на этом устройстве и использует её
            при повторном запуске.
          </span>
        </div>
      )}
      <h2>Хранилище данных</h2>
      <Directory s={s} />
      {s.active && (
        <Facts
          entries={{
            "Активный пакет": s.active,
            Содержимое: number(s.molecules) + " молекул · " + number(s.studies) + " исследований",
            "Объяснения SHAP": s.shap ? "Модуль установлен" : "Модуль или исходные файлы моделей не подключены",
            "Индекс терапии": s.reviewed_index ? "Подключён" : "Не установлен",
          }}
        />
      )}
      <InitialSources />
      <Engine />
      <Progress state={state} />
      <h2 className="mt-5">Свежая выборка ClinicalTrials.gov</h2>
      <p className="muted mt-2 mb-4">
        Быстрый старт без ключа. Сервер запросит до 1 000 записей (примерно 1–10 МБ) и создаст отдельный срез без
        рейтингов. Оставь 200 МБ свободного места. Для расчёта рейтингов используй «Обновить данные» выше.
      </p>
      <form
        className="actions mb-4"
        onSubmit={(e) => {
          e.preventDefault()
          const d = new FormData(e.currentTarget)
          state.submit("Выборка ClinicalTrials.gov", {
            kind: "refresh",
            query: String(d.get("q")).trim(),
            live: true,
            incremental: d.has("incremental"),
            resume: true,
          })
        }}
      >
        {s.active?.startsWith("ct-") && (
          <label className="row basis-full">
            <input type="checkbox" name="incremental" />
            Дополнить активную выборку ClinicalTrials.gov
          </label>
        )}
        <input
          className="input grow basis-64"
          name="q"
          aria-label="Запрос ClinicalTrials.gov"
          placeholder="Поисковый запрос (необязательно)"
          maxLength={200}
        />
        <button className="btn" disabled={state.busy}>
          <Download size={16} />
          Получить выборку
        </button>
      </form>
      {!!s.packages.length && (
        <>
          <h2 className="mt-5">Локальные версии</h2>
          {s.packages.map((p) => (
            <Package key={p.version} p={p} active={s.active === p.version} />
          ))}
        </>
      )}
      <Backup s={s} />
    </>
  )
}
export function Settings({
  status,
  theme,
  select,
}: {
  status: Resource<Status>
  theme: string
  select: (v: string) => void
}) {
  const { models } = useContext(Workspace)
  const tab = Number(params().tab) || 0
  return (
    <div className="dossier">
      <div className="between">
        <h1>Настройки</h1>
        <span className="caption">PharmaRadar {status.data?.version}</span>
      </div>
      <Tabs
        labels={["Данные", "Модели", "Ключи и API", "Оформление"]}
        active={tab}
        select={(tab) => update({ tab })}
      />
      {tab === 0 && <Result state={status}>{(s) => <Packages s={s} />}</Result>}
      {tab === 1 && (
        <Result state={models}>
          {(ms) =>
            ms.length ? (
              ms.map((m) => (
                <details className="line" key={m.model_id}>
                  <summary>
                    {m.title} · {m.horizon_months} мес. · {date(m.score_date)}
                  </summary>
                  <Passport m={m} />
                  <a className="btn" download href={"/api/v1/" + path("ranking.csv", { model_id: m.model_id })}>
                    <Download size={16} />
                    Рейтинг CSV
                  </a>
                </details>
              ))
            ) : (
              <><Empty>Для этой базы рейтинги ещё не рассчитаны.</Empty><Engine /></>
            )
          }
        </Result>
      )}
      {tab === 2 && <Credentials />}
      {tab === 3 && (
        <>
          <h2>Тема интерфейса</h2>
          <div className="actions mt-4">
            {themes.map(({ name, value, Icon }) => (
              <button
                key={value}
                className={"btn " + (theme === value ? "primary" : "")}
                aria-pressed={theme === value}
                onClick={() => select(value)}
              >
                <Icon size={16} />
                {name}
              </button>
            ))}
          </div>
          <p className="caption row mt-5">
            <ShieldCheck size={16} />
            Тема, вид меню и избранное сохраняются в этом браузере.
          </p>
        </>
      )}
    </div>
  )
}
