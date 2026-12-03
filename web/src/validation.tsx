import { Fold } from "./evidence"
import { Result, useData, path, date, number } from "./shared"

const measures = { ap: "AP ↑", hits100: "События в топ-100", brier: "Брайер ↓" } as const
const columns = {
  date: "Дата проверки",
  train_rows: "Обучение",
  train_labels_through: "Исходы по",
  rows: "Проверка",
  positive: "События",
  ...measures,
} as const
const populations = {
  full_v1: "Все · V1",
  full_v2: "Все · V2",
  same_v1: "Сопоставимые · V1",
  same_v2: "Сопоставимые · V2",
} as const
const changes = {
  v1: "Строк V1",
  v2: "Строк V2",
  removed: "Ушло",
  added: "Добавилось",
  features_changed: "Другие признаки",
  outcome_changed: "Другой исход",
} as const

type Value = string | number | null | undefined
type Row = Record<string, Value>
type Comparison = {
  mean?: Partial<Record<keyof typeof populations, Row>>
} & Partial<Record<keyof typeof changes, number>>
export type Validation = { available: boolean; reason?: string; folds?: Row[]; comparison?: Comparison | null }

function printable(field: string, value: Value) {
  if (value == null) return "—"
  if (typeof value === "string") return field === "date" || field === "train_labels_through" ? date(value) : value
  if (field === "ap" || field === "brier")
    return value.toLocaleString("ru-RU", { minimumFractionDigits: 4, maximumFractionDigits: 5 })
  if (field === "hits100") return value.toLocaleString("ru-RU", { maximumFractionDigits: 2 })
  return number(value)
}

function Records({ rows, fields, title }: { rows: Row[]; fields: Record<string, string>; title: string }) {
  const visible = Object.keys(fields).filter((k) => rows.some((row) => row[k] != null))
  if (!visible.length) return null
  return (
    <div className="scrollTable my-2" tabIndex={0}>
      <table aria-label={title} className="text-[13px]">
        <thead>
          <tr>
            {visible.map((key) => (
              <th key={key} scope="col" className={"px-2 " + (key === "sample" ? "" : "num")}>
                {fields[key]}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              {visible.map((key) => (
                <td
                  key={key}
                  className={"p-2 " + (key === "sample" ? "font-medium whitespace-nowrap" : "num")}
                  title={r[key] == null ? "Не указано" : String(r[key])}
                >
                  {printable(key, r[key])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function Compare({ data }: { data: Comparison }) {
  const rows = Object.entries(populations).flatMap(([k, label]) => {
    const metrics = data.mean?.[k as keyof typeof populations]
    return metrics ? [{ sample: label, ...metrics }] : []
  })
  const counts: Row = Object.fromEntries(Object.keys(changes).map((k) => [k, data[k as keyof typeof changes]]))
  return (
    <>
      {!!rows.length && (
        <>
          <h3 className="mt-5">V1 и V2 · средние по общим датам</h3>
          <Records fields={{ sample: "Строки проверки", ...measures }} rows={rows} title="Сравнение V1 и V2" />
          <p className="caption">
            «Все» включает строки каждой версии. У сопоставимых строк совпадают дата, ID молекулы и наблюдаемый
            исход (y). Признаки при этом могут различаться. Изменение состава выборки влияет на метрики. Разность
            средних сама по себе не доказывает превосходство модели.
          </p>
        </>
      )}
      {Object.values(counts).some((v) => v != null) && (
        <>
          <h3 className="mt-5">Изменения обучающей выборки</h3>
          <Records fields={changes} rows={[counts]} title="Изменения обучающей выборки" />
          <p className="caption">
            Одна строка — молекула на одну дату. У одной и той же строки могли измениться и признаки, и исход.
          </p>
        </>
      )}
    </>
  )
}
function ValidationPanel({ id }: { id: string }) {
  const state = useData<Validation>(path("validation", { model_id: id }))
  return (
    <Result state={state}>
      {(v) =>
        !v.available ? (
          <p className="notice" role="status">
            {v.reason || "Для этих весов нет локального отчёта о проверке."}
          </p>
        ) : (
          <section>
            <p className="caption">
              AP (средняя точность) показывает, насколько высоко модель ставит молекулы, у которых затем произошло
              событие. Чем выше AP на одной выборке, тем лучше. Эффективность препарата эта метрика не оценивает.
            </p>
            <p className="caption mt-2">
              Топ-100 показывает число событий на первых ста местах. При равных баллах на границе возможны дробные
              значения. Оценка Брайера — средний квадрат разности балла и исхода (0 или 1). Чем она ниже, тем
              меньше ошибка.
            </p>
            {!!v.folds?.length && (
              <>
                <h3 className="mt-4">Проверки по датам · {v.folds.length}</h3>
                <p className="caption mt-1">
                  Обучение и проверка указаны в строках. «Исходы по» — последняя дата доступности исходов в
                  обучении. Прогнозные окна разных проверок могут пересекаться.
                </p>
                <Records fields={columns} rows={v.folds} title="Проверки по датам" />
              </>
            )}
            {v.comparison && <Compare data={v.comparison} />}
          </section>
        )
      }
    </Result>
  )
}
export function ValidationDetails({ id }: { id: string }) {
  return (
    <Fold label="Историческая проверка модели">
      <ValidationPanel id={id} />
    </Fold>
  )
}
