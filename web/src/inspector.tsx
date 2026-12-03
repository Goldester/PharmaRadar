import { useContext, useState, type ReactNode } from "react"
import {
  ArrowLeft,
  ArrowRight,
  Check,
  ChevronLeft,
  ChevronRight,
  Download,
  GitBranch,
  FlaskConical,
  Info,
  ListTree,
} from "lucide-react"
import {
  Workspace,
  Result,
  path,
  link,
  api,
  params,
  update,
  useData,
  Problem,
  Empty,
  Facts,
  Find,
  Dialog,
  date,
  number,
  score,
  Tabs,
  Pager,
  molLink,
  str,
} from "./shared"
import { features } from "./features"
import { Evidence, term } from "./evidence"
import { Flags, Passport } from "./lists"
import { DecisionTree, compact, type TreeTrace } from "./tree-view"
import type { Model, Molecule, Page, Obj } from "./types"

type Feature = { name: string; value: number | null; source_value: number | null; contribution: number }
type Step = {
  index: number
  depth: number
  leaf: number
  leaf_value: number
  contribution: number
  raw: number
  score: number
  features: string[]
}
type Report = {
  features: Feature[]
  base: number
  raw: number
  score: number
  bias: number
  scale: number
  trees: Step[]
  max_error: number
  tolerance: number
  errors: Record<string, number>
  score_tolerance: number
}
type EvidenceList = Page<{ nct_id: string; role: string; as_of?: string; fields: Obj; used: boolean | null }> & {
  name: string
  definition: string
  fields: string[]
  value: number | null
  notes: string[]
}
const keys = () => ({ id: params().id, model_id: params().model_id })
const name = (key: string) => features[key] || key
const signed = (x: number) => (x > 0 ? "+" : "") + compact(x)
const matches = (key: string, query: string) =>
  (name(key) + " " + key).toLowerCase().includes(query.trim().toLowerCase())
const explain = (feature: string) => update({ feature })
const openTree = (index: number) => update({ tab: 2, index })
function Select({
  values,
  value,
  change,
}: {
  values: Record<string, string>
  value: string
  change: (s: string) => void
}) {
  return (
    <select
      aria-label="Сортировка"
      className="input w-auto"
      value={value}
      onChange={(e) => change(e.target.value)}
    >
      {Object.entries(values).map(([k, v]) => (
        <option key={k} value={k}>
          {v}
        </option>
      ))}
    </select>
  )
}
const sorts = { abs: "По модулю вклада", up: "Сначала повышающие", down: "Сначала понижающие" }
function compare(a: number, b: number, sort: string) {
  return sort === "up" ? b - a : sort === "down" ? a - b : Math.abs(b) - Math.abs(a)
}
function FeatureName({ field }: { field: string }) {
  return (
    <button className="text-left hover:underline" onClick={() => explain(field)}>
      <span className="font-medium">{name(field)}</span>
      {name(field) !== field && <span className="block caption">{field}</span>}
    </button>
  )
}
function Delta({ value, max, risk }: { value: number; max: number; risk: boolean }) {
  const len = max === 0 ? 0 : (48 * value) / max
  return (
    <div className="row justify-end" title={String(value)}>
      {signed(value)}
      <svg width="98" height="12" aria-hidden="true">
        <line x1="49" x2="49" y2="12" stroke="var(--muted)" />
        <rect
          x={49 + Math.min(len, 0)}
          y="2"
          height="8"
          rx="2"
          width={Math.abs(len)}
          fill={value > 0 ? (risk ? "var(--bad)" : "var(--blue)") : "var(--muted)"}
        />
      </svg>
    </div>
  )
}
function Origins({ field }: { field: string }) {
  const [offset, set] = useState(0)
  const limit = 15
  const evidence = useData<EvidenceList>(path("inspector/feature", { ...keys(), feature: field, limit, offset }))
  return (
    <Dialog title="Происхождение признака" close={() => update({ feature: undefined })} wide>
      <h3>{name(field)}</h3>
      <span className="caption">{field}</span>
      <Result state={evidence}>
        {(r) => (
          <>
            <p className="mt-3">{r.definition}</p>
            <Facts
              entries={{
                Значение: str(r.value, "Пропуск"),
                "Поля источника": r.fields.join(", ") || "Не указаны",
              }}
            />
            {r.notes.map((n, i) => (
              <p key={i} className="caption mt-2">
                {n}
              </p>
            ))}
            {r.items.some((v) => v.used == null) && (
              <p className="caption mt-2">
                «В выборке» означает, что протокол участвовал в выборке. Вклад отдельного NCT в агрегат не
                рассчитывается.
              </p>
            )}
            {!r.total ? (
              <Empty>Для этого признака не сохранились исходные строки протоколов.</Empty>
            ) : (
              <>
                <div className="max-h-[36vh] overflow-y-auto mt-4">
                  {r.items.map((v, i) => (
                    <article className="line" key={offset + i}>
                      <div className="actions">
                        <a className="inline-link" href={link("study", { id: v.nct_id })}>
                          {v.nct_id}
                        </a>
                        <span className="caption">
                          {term(v.role?.toLowerCase())}
                          {v.as_of ? " · данные на " + date(v.as_of) : ""}
                        </span>
                        <span className="badge">
                          {v.used === true ? "Учтён" : v.used === false ? "Не учтён" : "В выборке"}
                        </span>
                      </div>
                      <Evidence label="Значения в источнике" value={v.fields} />
                    </article>
                  ))}
                </div>
                <Pager offset={offset} limit={limit} total={r.total} change={set} />
              </>
            )}
          </>
        )}
      </Result>
    </Dialog>
  )
}

function Vector({ r, m }: { r: Report; m: Model }) {
  const [sort, setSort] = useState("abs")
  const q = params().vector || ""
  const max = Math.max(...r.features.map((f) => Math.abs(f.contribution)))
  const items = r.features
    .filter((f) => matches(f.name, q))
    .sort((a, b) =>
      sort === "name"
        ? a.name.localeCompare(b.name)
        : sort === "vector"
          ? 0
          : compare(a.contribution, b.contribution, sort),
    )
  return (
    <>
      <p>
        База SHAP <b>{compact(r.base)}</b> плюс вклады всех признаков дают <b>{compact(r.raw)}</b> на шкале логита.
      </p>
      <p className="caption mt-1">
        Плюс повышает оценку события, минус снижает. Пропуск тоже может повлиять на прогноз. Нажми на признак,
        чтобы проверить исходные исследования.
      </p>
      <div className="actions my-4">
        <div className="grow basis-64">
          <Find placeholder="Найти признак" value={q} onChange={(vector) => update({ vector })} />
        </div>
        <Select
          values={{ ...sorts, vector: "Порядок входного вектора", name: "По имени признака" }}
          value={sort}
          change={setSort}
        />
      </div>
      {!items.length ? (
        <Empty>Подходящих признаков нет.</Empty>
      ) : (
        <div className="scrollTable max-h-[55vh]" tabIndex={0}>
          <table className="min-w-[735px]">
            <thead>
              <tr>
                <th>Признак</th>
                <th className="num">Исходное значение</th>
                <th className="num">Вход · float32</th>
                <th className="num">Вклад SHAP</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {items.map((f) => (
                <tr key={f.name}>
                  <td>
                    <FeatureName field={f.name} />
                  </td>
                  <td className="num">{str(f.source_value, "Пропуск")}</td>
                  <td className="num">{str(f.value, "Пропуск")}</td>
                  <td className="num">
                    <Delta value={f.contribution} max={max} risk={m.risk} />
                  </td>
                  <td>
                    <button
                      className="icon"
                      title="Исследования"
                      aria-label={"Исследования · " + f.name}
                      onClick={() => explain(f.name)}
                    >
                      <FlaskConical size={17} />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="caption mt-2">
        {items.length} из {r.features.length} признаков · float32 — формат числа, которое получает CatBoost
      </p>
    </>
  )
}

function Curves({
  r,
  step,
  onSelect,
  risk,
}: {
  r: Report
  step: Step
  onSelect: (i: number) => void
  risk: boolean
}) {
  const count = r.trees.length
  const x = (index: number) => (count === 1 ? 500 : 6 + (988 * index) / (count - 1))
  return (
    <div className="mt-4">
      {(["raw", "score"] as const).map((key) => {
        const series = r.trees.map((v) => v[key])
        const min = Math.min(...series),
          max = Math.max(...series)
        const y = (v: number) => (max === min ? 51 : 94 - (86 * (v - min)) / (max - min))
        const color = key === "raw" ? "var(--muted)" : risk ? "var(--bad)" : "var(--blue)"
        return (
          <div className="mb-3" key={key}>
            <strong>
              {key === "raw" ? "Логит" : "Балл"} · {compact(step[key])}
            </strong>
            <div className="curve">
              <div className="caption flex flex-col justify-between items-end">
                {max !== min ? (
                  <>
                    <span>{compact(max)}</span>
                    <span>{compact(min)}</span>
                  </>
                ) : (
                  compact(min)
                )}
              </div>
              <svg
                viewBox="0 0 1000 102"
                role="img"
                aria-label={"Накопление · " + key}
                preserveAspectRatio="none"
                onClick={(e) => {
                  const rect = e.currentTarget.getBoundingClientRect()
                  const index = Math.round(
                    ((((e.clientX - rect.left) * 1000) / rect.width - 6) / 988) * (count - 1),
                  )
                  onSelect(Math.min(count - 1, Math.max(0, index)))
                }}
              >
                {[8, 51, 94].map((v) => (
                  <line key={v} x1="6" x2="994" y1={v} y2={v} stroke="var(--border)" strokeDasharray="4 4" />
                ))}
                <polyline
                  points={series.map((v, i) => x(i) + "," + y(v)).join(" ")}
                  fill="none"
                  stroke={color}
                  strokeWidth={2}
                  vectorEffect="non-scaling-stroke"
                />
                <line
                  x1={x(step.index)}
                  x2={x(step.index)}
                  y1="0"
                  y2="102"
                  stroke="var(--text)"
                  strokeDasharray="4 2"
                />
                <path
                  d={"M" + x(step.index) + " " + y(step[key]) + "h0.01"}
                  stroke={color}
                  strokeWidth={9}
                  strokeLinecap="round"
                  vectorEffect="non-scaling-stroke"
                />
              </svg>
            </div>
          </div>
        )
      })}
      <div className="curve">
        <span className="caption text-right">Дерево №</span>
        <label className="grid">
          <input
            type="range"
            min={0}
            max={count - 1}
            step={1}
            aria-label="Шаг ансамбля"
            value={step.index}
            onChange={(e) => onSelect(Number(e.target.value))}
          />
          <span className="between caption">
            <span>0</span>
            <span>{count - 1}</span>
          </span>
        </label>
      </div>
    </div>
  )
}
function Ensemble({ r, m, step }: { r: Report; m: Model; step: Step }) {
  const [sort, setSort] = useState("index")
  const q = params().trees || ""
  const items = r.trees
    .filter((t) => !q || t.features.some((f) => matches(f, q)))
    .sort((a, b) => (sort === "index" ? a.index - b.index : compare(a.contribution, b.contribution, sort)))
  return (
    <>
      <div className="between flex-wrap">
        <h2>После дерева № {step.index}</h2>
        <button className="btn" onClick={() => openTree(step.index)}>
          <GitBranch size={16} />
          Посмотреть дерево
          <ArrowRight size={14} />
        </button>
      </div>
      <p className="caption mt-1">
        Обе кривые показывают все деревья в порядке модели. Нажми на график или передвинь ползунок, чтобы выбрать
        шаг.
      </p>
      <Curves step={step} r={r} risk={m.risk} onSelect={(index) => update({ index })} />
      <div className="actions mt-5 mb-2">
        <div className="grow basis-64">
          <Find placeholder="Деревья с признаком" value={q} onChange={(trees) => update({ trees })} />
        </div>
        <Select values={{ index: "Порядок модели", ...sorts }} value={sort} change={setSort} />
      </div>
      <p className="caption">
        В таблице {items.length} из {r.trees.length}. Нумерация с нуля. Вклад уже учитывает масштаб модели.
      </p>
      {!items.length ? (
        <Empty>Признак не найден среди разбиений.</Empty>
      ) : (
        <div className="scrollTable max-h-[45vh]" tabIndex={0} key={q + sort}>
          <table>
            <thead>
              <tr>
                <th>Дерево</th>
                <th>Глубина</th>
                <th>Лист</th>
                <th className="num">Значение листа</th>
                <th className="num">Вклад</th>
                <th className="num">Логит</th>
                <th className="num">Балл</th>
              </tr>
            </thead>
            <tbody>
              {items.map((t) => (
                <tr key={t.index} className={step.index === t.index ? "bg-[var(--hover)]" : ""}>
                  <td>
                    <button
                      className="inline-link"
                      onClick={() => openTree(t.index)}
                      aria-label={"Дерево № " + t.index}
                    >
                      № {t.index}
                    </button>
                  </td>
                  <td>{t.depth}</td>
                  <td>{t.leaf}</td>
                  <td className="num" title={String(t.leaf_value)}>
                    {compact(t.leaf_value)}
                  </td>
                  <td className="num" title={String(t.contribution)}>
                    {signed(t.contribution)}
                  </td>
                  <td className="num" title={String(t.raw)}>
                    {compact(t.raw)}
                  </td>
                  <td className="num" title={String(t.score)}>
                    {score(t.score)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  )
}
function InspectTree({ step, count }: { step: Step; count: number }) {
  const index = step.index
  const state = useData<TreeTrace>(path("inspector/tree", { ...keys(), index }))
  return (
    <>
      <div className="between flex-wrap">
        <form
          className="row gap-1"
          onSubmit={(e) => {
            e.preventDefault()
            openTree(Number(new FormData(e.currentTarget).get("index")))
          }}
        >
          <button
            type="button"
            className="icon"
            disabled={!index}
            aria-label="Предыдущее дерево"
            onClick={() => openTree(index - 1)}
          >
            <ChevronLeft size={16} />
          </button>
          <label className="row font-semibold">
            Дерево №{" "}
            <input
              type="number"
              name="index"
              min="0"
              max={count - 1}
              className="pageNo w-16"
              aria-label="Номер дерева"
              key={index}
              required
              defaultValue={index}
            />
          </label>
          <button
            type="button"
            className="icon"
            disabled={index === count - 1}
            aria-label="Следующее дерево"
            onClick={() => openTree(index + 1)}
          >
            <ChevronRight size={16} />
          </button>
          <button className="btn">Перейти</button>
        </form>
        <span>
          Лист № {step.leaf} · вклад <b>{signed(step.contribution)}</b>
        </span>
      </div>
      <Result state={state}>
        {(t) => (
          <>
            <DecisionTree tree={t} key={t.index} onFeature={explain} />
            <h3 className="mt-6">Путь к листу № {t.leaf}</h3>
            <p className="caption mt-1">
              В симметричном дереве условие одинаково для всех узлов одного уровня. Правая ветвь задаёт бит 1,
              левая — 0. Направление для пропусков задаёт модель.
            </p>
            <div className="scrollTable" tabIndex={0}>
              <table>
                <thead>
                  <tr>
                    <th>Бит</th>
                    <th>Признак</th>
                    <th className="num">Вход</th>
                    <th className="num">Порог</th>
                    <th>Решение</th>
                  </tr>
                </thead>
                <tbody>
                  {t.splits.map((s) => (
                    <tr key={s.bit}>
                      <td>{s.bit}</td>
                      <td>
                        <FeatureName field={s.feature} />
                      </td>
                      <td className="num">{str(s.value, "Пропуск")}</td>
                      <td className="num">{String(s.threshold)}</td>
                      <td className="whitespace-nowrap" title={str(s.missing_route, "")}>
                        {s.value === null ? "Пропуск" : s.go_right ? ">" : "≤"} ·{" "}
                        {s.go_right ? "вправо (1)" : "влево (0)"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="caption my-3">
              Значение листа {step.leaf_value} × масштаб {t.scale} = вклад {step.contribution}.
            </p>
            <details>
              <summary>Все листья · {number(t.leaves.length)}</summary>
              <div className="scrollTable max-h-72">
                <table>
                  <thead>
                    <tr>
                      <th>Лист</th>
                      <th>Значение</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {t.leaves.map((value, i) => (
                      <tr key={i}>
                        <td>{i}</td>
                        <td>{value}</td>
                        <td>{t.leaf === i ? "Выбран моделью" : ""}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          </>
        )}
      </Result>
    </>
  )
}
function Inspection({ r, m }: { r: Report; m: Model }) {
  const p = params(),
    tab = Number(p.tab) || 0
  const step = r.trees[Number(p.index ?? r.trees.length - 1)] || r.trees[0]
  if (!step || r.max_error > r.tolerance)
    return <Problem>Не удалось воспроизвести балл. Инспектор недоступен.</Problem>
  return (
    <>
      <div className="actions my-4">
        <strong className={m.risk ? "riskText" : ""}>Балл · {score(r.score)}</strong>
        <span className="caption">Логит · {compact(r.raw)}</span>
        <span className="badge positive">
          <Check size={13} />
          Балл воспроизведён
        </span>
        <a href={api + path("inspector/report", keys())} download="inspection.json" className="btn ml-auto">
          <Download size={16} />
          Полный JSON
        </a>
      </div>
      <details className="caption">
        <summary>Формула и точность воспроизведения</summary>
        <p>
          Логит = bias + scale × Σ значений выбранных листьев. Смещение (bias) · {r.bias}, масштаб (scale) ·{" "}
          {r.scale}. База SHAP · {r.base}. Это отдельная точка отсчёта для вкладов признаков.
        </p>
        <p>
          Балл = 1 / (1 + exp(−логит)). Максимальное отклонение {r.max_error} при допустимом {r.tolerance}.
          Отклонение балла {r.errors.score} при допустимом {r.score_tolerance}.
        </p>
      </details>
      <Tabs
        labels={["Вектор и SHAP", "Накопление оценки", "Дерево"]}
        active={tab}
        select={(tab) => update({ tab })}
      />
      {tab === 0 ? (
        <Vector r={r} m={m} />
      ) : tab === 1 ? (
        <Ensemble r={r} m={m} step={step} />
      ) : (
        <InspectTree step={step} count={r.trees.length} />
      )}
      {p.feature && <Origins key={p.feature} field={p.feature} />}
    </>
  )
}
export function Inspector() {
  const { id, model_id } = keys()
  const [passport, set] = useState(false)
  const { models } = useContext(Workspace)
  const molecule = useData<Molecule>(path("molecule", { id }))
  const report = useData<Report>(path("inspector", { id, model_id }))
  return (
    <section>
      <a className="row caption hover:underline mb-3" href={molLink(id, model_id)}>
        <ArrowLeft size={16} />К досье · {molecule.data?.display || id}
      </a>
      <h1>Инспектор модели</h1>
      <Result state={models}>
        {(all) => {
          const m = all.find((v) => v.model_id === model_id)
          return !m ? (
            <Problem>Этого выпуска модели нет в активной базе.</Problem>
          ) : (
            <>
              <div className="actions mt-3">
                <h3>
                  {m.title} · {m.horizon_months} мес.
                </h3>
                <Flags model={m} />
                <button className="caption row" onClick={() => set(true)} title="Паспорт модели">
                  <Info size={14} />
                  {date(m.score_date)} · {m.normalizer}
                </button>
              </div>
              <p className="caption mt-1">
                Оценка описывает порядок в этом рейтинге. Она не является вероятностью события. Вклады признаков не
                доказывают причинность.
              </p>
              {passport && (
                <Dialog title="Паспорт модели" wide close={() => set(false)}>
                  <Passport m={m} />
                </Dialog>
              )}
              <Result state={report}>{(r) => <Inspection r={r} m={m} />}</Result>
            </>
          )
        }}
      </Result>
    </section>
  )
}
export function InspectLink({ m, id, children }: { m: Model; id: string; children?: ReactNode }) {
  if (!m.normalizer.includes("V2")) return null
  return (
    <a
      href={link("inspector", { id, model_id: m.model_id })}
      className={children ? "btn" : "icon"}
      aria-label={"Инспектор модели · " + m.title}
      title="Инспектор модели"
    >
      <ListTree size={17} />
      {children}
    </a>
  )
}
