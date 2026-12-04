import { useState, useContext } from "react"
import { CommercialBatch } from "./commercial-batch"
import { Columns3 } from "lucide-react"
import {
  Download,
  Info,
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  ChevronRight,
  SlidersHorizontal,
  X,
  TriangleAlert,
  CalendarDays,
  Search,
} from "lucide-react"
import {
  useData,
  Workspace,
  useDelayed,
  path,
  params,
  update,
  link,
  molLink,
  Save,
  Dialog,
  api,
  Result,
  Empty,
  Pager,
  number,
  date,
  score,
  phase,
  Find,
  Facts,
} from "./shared"
import type { Model, Mol, Page, Study } from "./types"
import type { Status } from "./settings"
import { useJob, Progress } from "./jobs"
import { ValidationDetails } from "./validation"

export function Flags({ model: m }: { model: Model }) {
  return (
    <>
      {m.data_series === "ctgov-overlay-v1" && <span className="badge warn">Экспериментальные данные</span>}
      {m.data_series === "ctgov-direct-v2" && <span className="badge">ClinicalTrials.gov</span>}
      {m.overlay?.encoder_date && !m.overlay?.extended && !m.overlay?.runtime && <a href="#settings" className="badge warn">Ожидают MIRA · {number(m.overlay.pending || 0)} названий · {number(m.overlay.pending_studies || 0)} исследований</a>}
      {m.risk ? (
        <span className="badge danger">
          <TriangleAlert size={13} />
          Риск остановки
        </span>
      ) : m.experimental ? (
        <span className="badge warn">Экспериментальная</span>
      ) : null}
    </>
  )
}
export function Passport({ m }: { m: Model }) {
  return (
    <>
      <h3 className="mb-2">
        {m.title} <Flags model={m} />
      </h3>
      <Facts
        entries={{
          "Целевое событие": m.target_definition,
          Горизонт: m.horizon_months + " мес.",
          "Данные на": date(m.score_date),
          "Выпуск модели": date(m.model_issued_on || m.issued_on),
          "Выпуск рейтинга": date(m.issued_on),
          Идентификатор: m.model_id,
          Нормализатор: m.normalizer || "Версия не указана",
          "Кому выставлен балл": m.risk_set,
          "Как читать балл": m.score_interpretation,
        }}
      />
      {m.overlay?.warning && <p className="notice my-2">{m.overlay.warning}</p>}
      <ValidationDetails id={m.model_id} />
      {m.model_sha256 && (
        <details>
          <summary>Происхождение прогноза</summary>
          <Facts
            entries={{
              "Тип расчёта": m.series_kind === "local_inference" ? "Локальный прогноз" : m.series_kind,
              "Дата обучающих данных": date(m.training_date),
              "SHA-256 весов": m.model_sha256,
              "SHA-256 проверки": m.validation_sha256,
            }}
          />
        </details>
      )}
    </>
  )
}

export function Radar() {
  const { models } = useContext(Workspace)
  return (
    <Result state={models}>
      {(all) => {
        const available = all.filter((m) => m.ranking_rows > 0)
        const { model_id, target } = params()
        const match =
          available.find((m) => m.model_id === model_id) ||
          available.find((m) => m.target + "." + m.horizon_months === target)
        const chosen = match || available[0]
        return chosen ? (
          <>
            {(model_id || target) && !match && (
              <p className="notice warn mb-3">
                В этом срезе нет выбранного прогноза. Открыт первый доступный рейтинг.
              </p>
            )}
            <Listing mode="ranking" models={available} model={chosen} />
          </>
        ) : (
          <>
            <h1>Радар молекул</h1>
            <p className="muted my-3">
              В активной базе нет рейтингов. Выбери сохранённый выпуск или запусти расчёт в настройках. Каталог и
              протоколы доступны отдельно.
            </p>
            <div className="actions">
              <a href="#settings" className="btn primary">
                Данные и расчёт
              </a>
              <a className="btn" href="#molecules">
                Открыть каталог
              </a>
            </div>
          </>
        )
      }}
    </Result>
  )
}

const filters: Record<string, string> = { condition: "Заболевание", sponsor: "Спонсор", top: "Первые места" }

function Snapshot({ m }: { m: Model }) {
  const state = useData<Status>("status")
  const job = useJob("packages")
  const choices = state.data?.packages.filter((p) => p.installed && p.models.length > 0) || []
  return (
    <label className="choose">
      <span className="caption">Дата среза</span>
      {choices.length > 1 ? (
        <select
          aria-label="Дата среза"
          title="Меняет активную базу для всех разделов"
          value={state.data!.active || ""}
          disabled={job.busy}
          onChange={(e) => {
            const version = e.target.value
            update({ target: m.target + "." + m.horizon_months, offset: 0 })
            job.start("Выбор версии · " + version, path("activate", { version }))
          }}
        >
          {choices.map((v) => (
            <option key={v.version} value={v.version}>
              {date(v.version === state.data?.active ? m.score_date : v.score_date)} ·{" "}
              {v.data_series === "ctgov-overlay-v1" ? "эксп. · " : v.data_series === "ctgov-direct-v2" ? "CT.gov · " : ""}
              {v.version}
            </option>
          ))}
        </select>
      ) : (
        <span className="row font-semibold">
          <CalendarDays size={16} />
          {date(m.score_date)}
        </span>
      )}
    </label>
  )
}

function Filters({ ranking, close }: { ranking: boolean; close: () => void }) {
  const p = params()
  return (
    <Dialog title="Фильтры" close={close}>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          const data = new FormData(e.currentTarget)
          update({
            condition: String(data.get("condition")).trim(),
            sponsor: String(data.get("sponsor")).trim(),
            top: String(data.get("top") || ""),
            offset: 0,
          })
          close()
        }}
      >
        <label className="field">
          Заболевание
          <input
            className="input"
            name="condition"
            defaultValue={p.condition}
            placeholder="Название в реестре"
            maxLength={160}
          />
        </label>
        <label className="field my-4">
          Спонсор
          <input
            className="input"
            name="sponsor"
            defaultValue={p.sponsor}
            placeholder="Организация"
            maxLength={160}
          />
        </label>
        {ranking && (
          <label className="field">
            Первые N мест в исходном рейтинге
            <input
              className="input"
              name="top"
              type="number"
              min="1"
              max="1000000"
              list="tops"
              defaultValue={p.top}
              placeholder="Весь рейтинг"
            />
            <datalist id="tops">
              {[3, 5, 10, 20].map((n) => (
                <option key={n} value={n} />
              ))}
            </datalist>
          </label>
        )}
        <div className="between mt-6">
          <button
            type="button"
            className="btn"
            onClick={() => {
              update({ condition: "", sponsor: "", top: "", phase: "", offset: 0 })
              close()
            }}
          >
            Сбросить
          </button>
          <button className="btn primary">Применить</button>
        </div>
      </form>
    </Dialog>
  )
}

export function Listing({
  mode,
  models,
  model: m,
  molecule,
}: {
  mode: "studies" | "molecules" | "ranking"
  models?: Model[]
  model?: Model
  molecule?: Mol
}) {
  const studies = mode === "studies"
  const activation = useJob("packages")
  const p = params()
  const text = useDelayed(p.q || "")
  const [expanded, setExpanded] = useState(false)
  const [dialog, setDialog] = useState("")
  const sort = p.sort || (m ? "rank" : "display")
  const order = p.order || "asc"
  const limit = 50,
    offset = Number(p.offset) || 0
  const query = {
    q: text,
    phase: p.phase,
    condition: p.condition,
    sponsor: p.sponsor,
    model_id: m?.model_id,
    molecule_id: molecule?.molecule_id,
    ...(studies ? {} : { sort, order }),
    top: m ? p.top : undefined,
  }
  const state = useData<Page<Mol | Study>>(path(mode, { ...query, offset, limit }))
  const used = Object.keys(filters).filter((k) => p[k])
  const head = (name: string, title: string, right = false) => {
    const Icon = sort !== name ? ArrowUpDown : order === "asc" ? ArrowUp : ArrowDown
    return (
      <th
        className={right ? "num" : ""}
        aria-sort={sort !== name ? "none" : order === "asc" ? "ascending" : "descending"}
      >
        <button
          onClick={() =>
            update({
              sort: name,
              order:
                sort === name
                  ? order === "asc"
                    ? "desc"
                    : "asc"
                  : name === "trials" || name === "score"
                    ? "desc"
                    : "asc",
              offset: 0,
            })
          }
        >
          {title}
          <Icon size={12} />
        </button>
      </th>
    )
  }
  const choices =
    models?.filter(
      (model, i, all) =>
        all.findIndex((v) => v.target === model.target && v.horizon_months === model.horizon_months) === i,
    ) || []
  const releases =
    models?.filter((model) => model.target === m?.target && model.horizon_months === m?.horizon_months) || []
  const choose = (id: string) => update({ model_id: id, offset: 0, sort: undefined, order: undefined })
  return (
    <>
      {!molecule && (
        <div className="between mb-5">
          <h1>{m ? "Радар молекул" : studies ? "Исследования" : "Каталог молекул"}</h1>
          {m && (
            <a
              aria-label="Экспорт CSV"
              className="btn"
              href={api + path("ranking.csv", { ...query, q: p.q })}
              download
            >
              <Download size={16} />
              <span className="desktop">Экспорт</span> CSV
            </a>
          )}
        </div>
      )}
      {m && (
        <>
          <div className="grid grid-cols-1 sm:grid-cols-[1fr_205px] gap-3">
            <label className="choose">
              <span className="caption">Модель · прогнозируемое событие</span>
              <select aria-label="Модель" value={releases[0].model_id} onChange={(e) => choose(e.target.value)}>
                {choices.map((v) => (
                  <option key={v.model_id} value={v.model_id}>
                    {v.title} · {v.horizon_months} мес.{v.experimental ? " (эксп.)" : v.risk ? " (риск)" : ""}
                  </option>
                ))}
              </select>
            </label>
            <Snapshot m={m} />
          </div>
          {activation.task?.title.startsWith("Выбор версии") && activation.job?.status !== "done" && (
            <Progress state={activation} />
          )}
          <div className="actions my-3 caption">
            <Flags model={m} />
            <span>
              {m.risk ? "Высокий балл указывает на риск досрочной остановки." : "Балл задаёт порядок в рейтинге."}{" "}
              Это не вероятность.
            </span>
            <button className="row hover:underline" onClick={() => setDialog("model")}>
              <Info size={15} />О модели
            </button>
            {m.normalizer.includes("V1") ? (
              <span className="badge warn">Архив V1</span>
            ) : (
              <span className="ml-auto">
                {m.normalizer} · Модель от {date(m.model_issued_on || m.issued_on)}
              </span>
            )}
          </div>
        </>
      )}
      <div className="actions mt-4 mb-3">
        <div className="grow basis-64">
          <Find
            placeholder={
              m
                ? "Поиск в рейтинге"
                : studies
                  ? "Номер NCT или название протокола"
                  : "Название, синоним или идентификатор"
            }
            value={p.q || ""}
            onChange={(q) => update({ q, offset: 0 })}
          />
        </div>
        <select
          aria-label="Фаза"
          className="input w-auto h-[41px]"
          value={p.phase || ""}
          onChange={(e) => update({ phase: e.target.value, offset: 0 })}
        >
          <option value="">Все фазы</option>
          <option value="0.5">Ранняя I</option>
          {[1, 2, 3, 4].map((n) => (
            <option key={n} value={n}>
              Фаза {phase(n)}
            </option>
          ))}
        </select>
        <button className="btn h-[41px]" onClick={() => setDialog("filters")}>
          <SlidersHorizontal size={16} />
          Фильтры {used.length || ""}
        </button>
        {!studies && (
          <button
            className="btn h-[41px] sm:hidden"
            aria-pressed={expanded}
            aria-label="Все столбцы"
            title="Все столбцы"
            onClick={() => setExpanded(!expanded)}
          >
            <Columns3 size={17} />
          </button>
        )}
      </div>
      {used.length > 0 && (
        <div className="actions my-2">
          {used.map((k) => (
            <button
              className="tag break-all"
              title="Убрать фильтр"
              key={k}
              onClick={() => update({ [k]: undefined, offset: 0 })}
            >
              {filters[k]} · {p[k]}
              <X size={14} />
            </button>
          ))}
        </div>
      )}
      <Result state={state}>
        {(data) => (
          <>
            {m && <CommercialBatch model={m} filters={query} total={data.total} />}
            {data.items.length === 0 ? (
              <Empty>
                <Search size={21} className="mx-auto mb-2" />В этой выборке совпадений нет.
                {m && (
                  <div>
                    <a href={link("molecules", { q: p.q })} className="inline-link">
                      Поискать во всём каталоге
                    </a>
                  </div>
                )}
              </Empty>
            ) : studies ? (
              <Studies rows={data.items as Study[]} />
            ) : (
              <div
                className="scrollTable ranked"
                tabIndex={0}
                aria-label={m ? "Рейтинг" : "Каталог"}
                data-compact={expanded ? undefined : mode}
              >
                <table>
                  <thead>
                    <tr>
                      {m && head("rank", "Место", true)}
                      {head("display", "Молекула")}
                      {head("phase", "Фаза")}
                      <th>Спонсоры</th>
                      {head("trials", "Исследования", true)}
                      {m && head("score", m.risk ? "Балл риска" : "Балл", true)}
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {(data.items as Mol[]).map((v) => (
                      <tr key={v.molecule_id}>
                        {m && <td className="muted num">{number(v.rank)}</td>}
                        <td className="min-w-40 font-semibold">
                          <a href={molLink(v.molecule_id, m?.model_id)} title={v.molecule_id}>
                            {v.display}
                          </a>
                          {m && (
                            <div className="caption font-normal sm:hidden">
                              Балл{m.risk ? " риска" : ""} · {score(v.score)}
                            </div>
                          )}
                        </td>
                        <td>
                          <span className="badge min-w-8 justify-center">{phase(v.phase)}</span>
                        </td>
                        <td>
                          <div className="row" title={v.sponsors.join(", ")}>
                            <span className="truncate max-w-[min(23vw,285px)]">{v.sponsors[0] ?? "—"}</span>
                            {v.sponsors.length > 1 && (
                              <span className="caption">+{number(v.sponsors.length - 1)}</span>
                            )}
                          </div>
                        </td>
                        <td className="num">{number(v.trials)}</td>
                        {m && (
                          <td className={"num " + (m.risk ? "riskText" : "")} title={String(v.score)}>
                            {m.normalizer.includes("V2") ? (
                              <a
                                title="Инспектор модели"
                                aria-label={"Инспектор модели · " + v.display}
                                href={link("inspector", { id: v.molecule_id, model_id: m.model_id })}
                                className="border-b border-dotted border-[var(--muted)]"
                              >
                                {score(v.score)}
                              </a>
                            ) : (
                              score(v.score)
                            )}
                          </td>
                        )}
                        <td className="w-16">
                          <div className="row gap-0">
                            <Save mol={v} />
                            <a
                              aria-label={"Открыть досье " + v.display}
                              href={molLink(v.molecule_id, m?.model_id)}
                              className="icon w-6"
                            >
                              <ChevronRight size={16} />
                            </a>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {(data.total > 0 || offset > 0) && (
              <Pager total={data.total} offset={offset} limit={limit} change={(offset) => update({ offset })} />
            )}
          </>
        )}
      </Result>
      {dialog === "model" && m && (
        <Dialog title="Паспорт модели" wide close={() => setDialog("")}>
          <Passport m={m} />
          <p className="caption mt-4">
            Для динамики мест необходимы сопоставимые выпуски. Прогнозы из исторической проверки сюда не входят.
          </p>
        </Dialog>
      )}
      {dialog === "filters" && <Filters close={() => setDialog("")} ranking={!!m} />}
    </>
  )
}

const statuses: Record<string, string> = {
  RECRUITING: "Идёт набор",
  NOT_YET_RECRUITING: "Набор не начался",
  ACTIVE_NOT_RECRUITING: "Активно, набор закрыт",
  ENROLLING_BY_INVITATION: "По приглашению",
  COMPLETED: "Завершено",
  TERMINATED: "Прекращено",
  SUSPENDED: "Приостановлено",
  WITHDRAWN: "Отменено",
  UNKNOWN: "Неизвестен",
}
export function StatusBadge({ status }: { status: string }) {
  const code = status?.replace(/[, ]+/g, "_").toUpperCase()
  return (
    <span
      className={
        "badge " +
        (code === "RECRUITING" ? "positive" : code === "TERMINATED" || code === "SUSPENDED" ? "danger" : "")
      }
    >
      {statuses[code] || status || "Нет статуса"}
    </span>
  )
}
export const studyPhase = (s: string) =>
  s
    ? s
        .replace(/early[_\s]?phase\s*1/gi, "Ранняя I")
        .replace(/phase\s*([1-4])/gi, (_, p) => phase(Number(p)))
        .replace(/^NA$/, "Неприменима")
    : "—"
function Studies({ rows }: { rows: Study[] }) {
  return (
    <div className="scrollTable max-h-[65vh]" tabIndex={0} aria-label="Протоколы">
      <table className="min-w-[680px]">
        <thead>
          <tr>
            <th className="w-1/2">Протокол</th>
            <th>Фаза</th>
            <th>Статус</th>
            <th>Спонсор</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((v) => (
            <tr key={v.nct_id}>
              <td>
                <a href={link("study", { id: v.nct_id })}>
                  <strong>{v.nct_id}</strong>
                  <span className="line-clamp-2 caption">{v.title}</span>
                </a>
              </td>
              <td>{studyPhase(v.phase)}</td>
              <td>
                <StatusBadge status={v.status} />
              </td>
              <td>{v.sponsor || "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
