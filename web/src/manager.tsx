import { useState } from "react"
import {
  Download,
  RefreshCw,
  Archive,
  Upload,
  FolderOpen,
  Power,
  Calculator,
  Brain,
  TriangleAlert,
} from "lucide-react"
import {
  Facts,
  Result,
  date,
  number,
  request,
  path,
  Problem,
  api,
  CopyButton,
  useData,
  str,
  Dialog,
} from "./shared"
import { Progress, useJob } from "./jobs"
import { Evidence, Tree } from "./evidence"
import { Registry } from "./research"
import type { Source } from "./types"
import type { Status } from "./settings"

export function SourceActions({ s }: { s: Source }) {
  const action = useJob("source:" + s.id)
  const [agree, set] = useState(false)
  const [when, setDate] = useState("")
  const ops = s.operations || []
  const has = (k: string) => ops.includes(k)
  const datedSync = has("sync") && ["pmda", "europe_pmc"].includes(s.id)
  const run = (operation: string, fields?: object) =>
    action.submit(s.name, { kind: "source", source: s.id, operation, consent: agree, ...fields })
  return (
    <>
      {s.last && <Evidence label="Последняя операция" value={s.last} />}
      <details className="my-1">
        <summary>Получение данных</summary>
        <p className="mb-2">{s.hint || s.access}</p>
        <div className="caption">
          Оценка загрузки · {s.estimate_bytes == null ? "неизвестна" : number(s.estimate_bytes / 1048576) + " МиБ"}{" "}
          · Место на диске ·{" "}
          {s.required_bytes == null ? "зависит от размера файла" : number(s.required_bytes / 1048576) + " МиБ"}
        </div>
        {!!ops.length && (
          <label className="row my-3">
            <input type="checkbox" checked={agree} onChange={(e) => set(e.target.checked)} />Я принимаю условия
            источника и вправе использовать эти данные.
          </label>
        )}
        <div className="actions mt-2">
          {has("probe") && (
            <button disabled={action.busy || !agree} className="btn" onClick={() => run("probe")}>
              <Power size={15} />
              Проверить доступ
            </button>
          )}
          {has("sync") && !datedSync && (
            <button disabled={action.busy || !agree} className="btn" onClick={() => run("sync")}>
              <Download size={15} />
              Загрузить данные
            </button>
          )}
          {has("dictionary") && (
            <button disabled={action.busy || !agree} className="btn" onClick={() => run("dictionary")}>
              <Download size={15} />
              Загрузить словарь
            </button>
          )}
        </div>
        {has("import") && (
          <form
            className="actions mt-3 items-end"
            onSubmit={(e) => {
              e.preventDefault()
              const file = new FormData(e.currentTarget).get("file")
              if (file instanceof File)
                action.start(
                  "Импорт · " + s.name,
                  path("source-import", { source: s.id, consent: "true", date: when }),
                  file,
                )
            }}
          >
            <label className="field caption max-w-full">
              Файл для импорта
              <input
                type="file"
                name="file"
                className="input"
                required
                onChange={(e) => {
                  const match = e.target.files?.[0]?.name.match(/^(\d{4})(\d{2})(\d{2})_flat\.zip$/i)
                  setDate(match ? match.slice(1).join("-") : "")
                }}
              />
            </label>
            <label className="field caption">
              Дата среза
              <input
                type="date"
                className="input"
                required={s.id.toLowerCase() === "aact"}
                value={when}
                onChange={(e) => setDate(e.target.value)}
              />
            </label>
            <button className="btn" disabled={action.busy || !agree}>
              <Upload size={16} />
              Импортировать
            </button>
          </form>
        )}
        {datedSync && (
          <form
            className="actions mt-3 items-end"
            onSubmit={(e) => {
              e.preventDefault()
              const data = new FormData(e.currentTarget)
              run("sync", { start: data.get("start"), end: data.get("end") })
            }}
          >
            <label className="field caption">
              С<input name="start" type="date" className="input" required />
            </label>
            <label className="field caption">
              По
              <input name="end" type="date" className="input" required />
            </label>
            <button className="btn" disabled={!agree || action.busy}>
              <RefreshCw size={15} />
              Загрузить за период
            </button>
          </form>
        )}
      </details>
      <Progress state={action}>{(r) => <Evidence label="Сведения об операции" value={r} open />}</Progress>
    </>
  )
}
export function Directory({ s }: { s: Status }) {
  const [error, setError] = useState("")
  const [waiting, set] = useState(false)
  const pick = async () => {
    set(true)
    setError("")
    try {
      const v = await request<{ path: string }>("directory", "POST")
      if (v.path && v.path !== s.path) location.reload()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      set(false)
    }
  }
  return (
    <>
      <div className="line">
        <p className="caption">Папка хранения · свободно {number(Math.floor(s.free_bytes / 1e8) / 10)} ГБ</p>
        <div className="between mt-1 flex-wrap">
          <code className="break-all">{s.path}</code>
          {!s.active && (
            <button className="btn" disabled={waiting} onClick={pick}>
              <FolderOpen size={16} />
              {waiting ? "Ожидаю выбора…" : "Выбрать папку"}
            </button>
          )}
        </div>
      </div>
      {error && <Problem retry={pick}>{error}</Problem>}
    </>
  )
}
export function Backup({ s }: { s: Status }) {
  const backup = useJob("backup")
  const restore = useJob("packages")
  const [consent, set] = useState(false)
  return (
    <details className="line">
      <summary>Личная резервная копия</summary>
      <p className="caption">
        Архив предназначен для переноса между твоими устройствами. Сохрани SHA-256 отдельно от файла. При
        восстановлении сервер проверит целостность копии по этой сумме.
      </p>
      <label className="row my-3">
        <input type="checkbox" checked={consent} onChange={(e) => set(e.target.checked)} />У меня есть право
        переносить и использовать данные.
      </label>
      {s.active && (
        <button
          className="btn"
          disabled={!consent || backup.busy}
          onClick={() => backup.submit(s.active!, { kind: "backup", query: s.active })}
        >
          <Archive size={16} />
          Подготовить копию активной базы
        </button>
      )}
      <Progress state={backup}>
        {(r) => (
          <div className="my-4">
            <p className="caption">SHA-256 · {number(Number(r.bytes))} байт</p>
            <div className="row">
              <code className="break-all">{str(r.sha256)}</code>
              <CopyButton text={str(r.sha256)} />
            </div>
            <a className="btn" href={api + path("backup", { version: backup.task?.title })} download>
              <Download size={16} />
              Сохранить ZIP
            </a>
          </div>
        )}
      </Progress>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          const d = new FormData(e.currentTarget),
            f = d.get("zip")
          if (f instanceof File)
            restore.start(
              "Восстановление личной копии",
              path("restore", { sha256: String(d.get("sha")).toLowerCase() }),
              f,
            )
        }}
      >
        <h3 className="mt-4">Восстановить базу</h3>
        <label className="field mt-2">
          ZIP-архив
          <input type="file" name="zip" required accept=".zip" className="input" />
        </label>
        <label className="field my-2">
          Сохранённая сумма SHA-256
          <input className="input" name="sha" pattern="[a-fA-F0-9]{64}" required />
        </label>
        <button className="btn" disabled={!consent || restore.busy}>
          <Upload size={16} />
          Восстановить
        </button>
      </form>
    </details>
  )
}
interface EngineState {
  targets: { key: string; title: string }[]
  ready: boolean
  can_update: boolean
  can_train: boolean
  reason: string
  auto_score: boolean
  data_date: string | null
  root: string
  available: string[]
  latest_archive: string | null
}
export function Engine() {
  const [useCT, setUseCT] = useState(false)
  const [consent, setConsent] = useState(false)
  const state = useData<EngineState>("engine")
  const [selected, setTargets] = useState<string[]>([])
  const [confirm, setConfirm] = useState(false)
  const [connecting, setConnecting] = useState(false)
  const [connection, setConnection] = useState<{ connected: boolean; missing: string[]; message: string }>()
  const [error, setError] = useState("")
  const task = useJob("engine")
  async function connect() {
    setError("")
    setConnection(undefined)
    setConnecting(true)
    try {
      const c = await request<{ connected: boolean; missing: string[]; message: string }>("engine/setup", "POST")
      setConnection(c)
      if (c.connected) state.reload()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setConnecting(false)
    }
  }
  const labels = { update: "Обновить данные", score: "Пересчитать рейтинги", train: "Переобучить модели" }
  const run = (kind: keyof typeof labels) => {
    setConfirm(false)
    task.submit(labels[kind], {
      kind,
      query: "",
      targets: kind === "update" ? [] : selected,
      use_ct: kind === "update" && useCT,
      consent: kind === "update" && consent && useCT,
    })
  }
  async function preference(v: boolean) {
    setError("")
    try {
      await request("engine", "PUT", { auto_score: v })
      state.reload()
    } catch (e) {
      setError((e as Error).message)
    }
  }
  return (
    <section className="line">
      <h2>Клиническая база и рейтинги</h2>
      <Result state={state}>
        {(s) => (
          <>
            <p className="muted mt-2">
              Для рейтингов нужен полный срез AACT, обработанный MIRA и V2. Обновление данных, применение весов
              CatBoost и обучение запускаются отдельно.
            </p>
            <Facts
              entries={{
                "Папка моделей": <code>{s.root}</code>,
                "Дата активного среза": s.data_date ? date(s.data_date) : "Нет данных",
                "Последний архив AACT": s.latest_archive ? date(s.latest_archive) : "Не найден",
              }}
            />
            {s.reason && <p className="notice my-2">{s.reason}</p>}
            <details className="mt-2">
              <summary>Подключить ранее собранный корпус MIRA + V2</summary>
              <p className="caption mb-3">
                Выбирай только доверенную исследовательскую копию. При работе могут запускаться программы из неё.
                Подтверждение доверия появится в системном диалоге.
              </p>
              <button className="btn" disabled={task.busy || connecting} onClick={connect}>
                <FolderOpen size={16} />
                {connecting ? "Ожидаю выбора…" : "Выбрать папку корпуса"}
              </button>
            </details>
            {connection && (
              <div className="my-2">
                <p className={"notice " + (connection.connected ? "positive" : "warn")}>{connection.message}</p>
                {!!connection.missing?.length && (
                  <Evidence label="Чего не хватает" value={connection.missing} open />
                )}
              </div>
            )}
            {error && <Problem>{error}</Problem>}
            <label className="field max-w-md mt-4">
              Источник обновления
              <select
                className="input"
                disabled={task.busy}
                value={useCT ? "ct" : "aact"}
                onChange={(e) => {
                  setUseCT(e.target.value === "ct")
                  setConsent(false)
                }}
              >
                <option value="aact">Локальный архив AACT</option>
                <option value="ct">AACT и изменения ClinicalTrials.gov</option>
              </select>
            </label>
            {useCT && (
              <div className="my-3">
                <p className="notice warn">
                  Экспериментальное обновление полного среза AACT запросит изменения в ClinicalTrials.gov (около
                  0,1–0,2 ГБ) и запустит локальную MIRA. При несовместимости данных обновление будет отклонено.
                  Новые рейтинги образуют отдельную пробную серию.
                </p>
                <label className="row mt-3">
                  <input
                    type="checkbox"
                    checked={consent}
                    disabled={task.busy}
                    onChange={(e) => setConsent(e.target.checked)}
                  />
                  <span>
                    Я принимаю{" "}
                    <a
                      className="inline-link"
                      href="https://clinicaltrials.gov/about-site/terms-conditions"
                      target="_blank"
                      rel="noreferrer"
                    >
                      условия ClinicalTrials.gov
                    </a>{" "}
                    и разрешаю сетевую загрузку.
                  </span>
                </label>
              </div>
            )}
            <label className="row my-4">
              <input
                type="checkbox"
                checked={s.auto_score}
                disabled={task.busy}
                onChange={(e) => preference(e.target.checked)}
              />
              Пересчитывать рейтинги после обновления данных
            </label>
            <details>
              <summary>Модели для расчёта и обучения · {selected.length || "все"}</summary>
              <p className="caption">Если ни одна модель не отмечена, операция применяется ко всем.</p>
              {s.targets.map((t) => (
                <label className="row my-2" key={t.key}>
                  <input
                    type="checkbox"
                    checked={selected.includes(t.key)}
                    onChange={(e) =>
                      setTargets(e.target.checked ? [...selected, t.key] : selected.filter((k) => k !== t.key))
                    }
                  />
                  {t.title}
                  {s.available.includes(t.key) && <span className="badge positive">Есть веса V2</span>}
                </label>
              ))}
            </details>
            <div className="actions my-3">
              <button
                className="btn"
                disabled={!s.can_update || task.busy || (useCT && !consent)}
                onClick={() => run("update")}
              >
                <RefreshCw size={16} />
                {labels.update}
              </button>
              <button className="btn" disabled={!s.ready || task.busy} onClick={() => run("score")}>
                <Calculator size={16} />
                {labels.score}
              </button>
              <button className="btn" disabled={!s.can_train || task.busy} onClick={() => setConfirm(true)}>
                <Brain size={16} />
                {labels.train}
              </button>
            </div>
            {confirm && (
              <Dialog title="Переобучение с проверкой" close={() => setConfirm(false)}>
                <p className="notice warn">
                  <TriangleAlert size={18} />
                  Обучение по архиву срезов занимает время. Для пересчёта готовыми весами достаточно кнопки
                  «Пересчитать рейтинги».
                </p>
                <p className="my-3">Моделей выбрано · {selected.length || s.targets.length}</p>
                <div className="actions">
                  <button className="btn primary" onClick={() => run("train")}>
                    Запустить обучение
                  </button>
                  <button className="btn" onClick={() => setConfirm(false)}>
                    Отмена
                  </button>
                </div>
              </Dialog>
            )}
          </>
        )}
      </Result>
      <Progress state={task}>{(r) => <Tree value={r} />}</Progress>
    </section>
  )
}
export function InitialSources() {
  return (
    <details className="line">
      <summary>Источники, условия и объёмы загрузки</summary>
      <p className="caption my-2">
        Подключай источники по отдельности. Для некоторых реестров архив нужно получить самостоятельно. Права на
        данные определяются условиями первоисточника.
      </p>
      <Registry />
    </details>
  )
}
