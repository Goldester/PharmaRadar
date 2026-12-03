import { useContext, useState } from "react"
import { History } from "lucide-react"
import { array } from "./shared"
import {
  ArrowLeft,
  ArrowRight,
  Download,
  ChartNoAxesCombined,
  FlaskConical,
  Info,
  CloudDownload,
} from "lucide-react"
import { Flags, Listing, Passport, StatusBadge, studyPhase } from "./lists"
import { InspectLink } from "./inspector"
import { Progress, useJob } from "./jobs"
import { Evidence, Fold, Tree, term } from "./evidence"
import { features } from "./features"
import {
  api,
  object,
  CopyButton,
  Workspace,
  Result,
  External,
  Facts,
  Tabs,
  useData,
  Dialog,
  str,
  molLink,
  phase,
  date,
  score,
  number,
  path,
  link,
  params,
  update,
  Save,
  Empty,
} from "./shared"
import type { Model, Molecule, Protocol } from "./types"

interface Explanation {
  base: number
  raw: number
  score: number
  features: Array<{ name: string; value: number | null; contribution: number }>
}
function Explain({ m, id }: { m: Model; id: string }) {
  const state = useData<Explanation>(path("explanation", { model_id: m.model_id, id }))
  if (!state.data && !state.error)
    return (
      <p role="status" className="notice">
        Сверяю балл и рассчитываю вклад признаков. Первая загрузка модели с диска может занять несколько минут.
      </p>
    )
  return (
    <Result state={state}>
      {(v) => {
        const ordered = [...v.features].sort((a, b) => Math.abs(b.contribution) - Math.abs(a.contribution))
        const bound = Math.abs(ordered[0]?.contribution || 1)
        return (
          <>
            <p>
              Исходная оценка {number(v.base)}. Вклады признаков сдвинули её до {number(v.raw)}. После
              преобразования балл равен <strong>{score(v.score)}</strong>.
            </p>
            <p className="caption mt-2 mb-4">
              Вклады SHAP показаны на внутренней шкале модели (логарифм шансов). Плюс повышает оценку события,
              минус снижает. Прочерк означает пропуск в данных. Сам пропуск тоже может влиять на прогноз. Вклады не
              устанавливают причину события.
            </p>
            <div className="scrollTable max-h-[42vh]">
              <table>
                <thead>
                  <tr>
                    <th>Признак</th>
                    <th className="num">Значение</th>
                    <th className="num">Вклад</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {ordered.map((f) => (
                    <tr key={f.name}>
                      <td title={f.name}>{features[f.name] || f.name}</td>
                      <td className="num">{number(f.value)}</td>
                      <td className="num">
                        {f.contribution > 0 ? "+" : ""}
                        {number(f.contribution)}
                      </td>
                      <td>
                        <svg width="98" height="10" aria-hidden="true">
                          <line x1="49" x2="49" y2="10" stroke="var(--muted)" />
                          <rect
                            x={49 + 48 * Math.min(f.contribution / bound, 0)}
                            y="2"
                            height="6"
                            rx="2"
                            width={(48 * Math.abs(f.contribution)) / bound}
                            fill={f.contribution > 0 ? (m.risk ? "var(--bad)" : "var(--blue)") : "var(--muted)"}
                          />
                        </svg>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )
      }}
    </Result>
  )
}

function RankHistory({ m, id }: { m: Model; id: string }) {
  const state = useData<{ date: string; rank: number; score: number; version: string }[]>(
    path("history", { id, model_id: m.model_id }),
  )
  return (
    <Result state={state}>
      {(rows) =>
        rows.length < 2 ? (
          <Empty>Для этой молекулы ещё нет двух сопоставимых датированных прогнозов.</Empty>
        ) : (
          <div className="scrollTable">
            <table>
              <thead>
                <tr>
                  <th>Срез</th>
                  <th className="num">Место</th>
                  <th className="num">Балл</th>
                  <th>Выпуск</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={i}>
                    <td>{date(r.date)}</td>
                    <td className="num">{number(r.rank)}</td>
                    <td className="num">{score(r.score)}</td>
                    <td>{r.version}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )
      }
    </Result>
  )
}
function Changes({ data }: { data: unknown }) {
  const rows = array(data).map(object)
  return rows.length ? (
    <details className="line" open>
      <summary>Расхождения идентификации V2 · {rows.length}</summary>
      <p className="caption">
        Изменения относятся к отдельным наблюдениям. Старые оценки автоматически не переносятся.
      </p>
      <div className="scrollTable max-h-96">
        <table>
          <thead>
            <tr>
              <th>Запись</th>
              <th>Прежний ID</th>
              <th>Новый ID</th>
              <th>Метод</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                <td>
                  {str(r.raw)}
                  <div>{!!r.nct_id && <a href={link("study", { id: str(r.nct_id) })}>{str(r.nct_id)}</a>}</div>
                </td>
                <td>{str(r.old_id)}</td>
                <td>{str(r.new_id)}</td>
                <td>{str(r.new_method)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  ) : null
}
function Scores({ v }: { v: Molecule }) {
  const { models } = useContext(Workspace)
  const [shown, set] = useState<{ m: Model; explain: boolean }>()
  const [history, setHistory] = useState<Model>()
  return (
    <Result state={models}>
      {(ms) =>
        !ms.length ? (
          <Empty>В активном пакете нет моделей.</Empty>
        ) : (
          <>
            <p className="caption mb-3">
              Каждая модель оценивает своё событие. Сравнивай баллы только внутри одного выпуска. Это не
              вероятности.
            </p>
            {ms.some((m) => m.normalizer.includes("V1")) && (
              <span className="badge warn">Архив V1 · только для воспроизведения</span>
            )}
            <div className="scrollTable">
              <table className="min-w-[730px]">
                <thead>
                  <tr>
                    <th>Событие</th>
                    <th>Горизонт</th>
                    <th>Дата среза</th>
                    <th className="num">Место</th>
                    <th className="num">Балл</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {ms.map((m) => {
                    const row = v.models.find((x) => x.model_id === m.model_id)
                    return (
                      <tr key={m.model_id} className={params().model_id === m.model_id ? "bg-[var(--hover)]" : ""}>
                        <td>
                          <button
                            className="row text-left font-medium hover:underline"
                            title="Паспорт модели"
                            onClick={() => set({ m, explain: false })}
                          >
                            {m.title}
                            <Info className="muted" size={14} />
                          </button>
                          <Flags model={m} />
                        </td>
                        <td>{m.horizon_months} мес.</td>
                        <td className="muted">{date(m.score_date)}</td>
                        {row?.status === "scored" ? (
                          <>
                            <td className="num">
                              <a
                                href={link("radar", {
                                  model_id: m.model_id,
                                  offset: Math.floor(((row.rank || 1) - 1) / 50) * 50,
                                })}
                                title="Показать страницу рейтинга"
                              >
                                {number(row.rank)}
                              </a>
                            </td>
                            <td className={"num " + (m.risk ? "riskText" : "")} title={str(row.score)}>
                              {score(row.score)}
                            </td>
                            <td className="text-right whitespace-nowrap">
                              <button
                                className="icon"
                                title="История позиций"
                                aria-label={"История позиций · " + m.title}
                                onClick={() => setHistory(m)}
                              >
                                <History size={17} />
                              </button>
                              <button
                                className="icon"
                                title="Объяснить балл"
                                aria-label={"Объяснить балл · " + m.title}
                                onClick={() => set({ m, explain: true })}
                              >
                                <ChartNoAxesCombined size={17} />
                              </button>
                              <InspectLink m={m} id={v.molecule_id} />
                            </td>
                          </>
                        ) : (
                          <td className="text-right muted" colSpan={3}>
                            {row?.status === "ineligible" ? "Модель неприменима" : "Нет оценки"}
                          </td>
                        )}
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
            <p className="caption mt-4">
              Для истории позиций нужны сопоставимые датированные выпуски с одинаковыми правилами идентификации.
              Отдельные прогнозы из исторической проверки с выпущенными рейтингами не сравниваются.
            </p>
            {history && (
              <Dialog title="История позиций" wide close={() => setHistory(undefined)}>
                <h3>
                  {history.title} · {history.horizon_months} мес.
                </h3>
                <RankHistory id={v.molecule_id} m={history} />
              </Dialog>
            )}
            {shown && (
              <Dialog
                title={shown.explain ? "Объяснение балла" : "Паспорт модели"}
                wide
                close={() => set(undefined)}
              >
                {shown.explain ? (
                  <>
                    <h3 className="mb-3">
                      {shown.m.title} · {date(shown.m.score_date)} <Flags model={shown.m} />
                    </h3>
                    <Explain m={shown.m} id={v.molecule_id} />
                    <div className="mt-3">
                      <InspectLink m={shown.m} id={v.molecule_id}>
                        Инспектор модели
                      </InspectLink>
                    </div>
                  </>
                ) : (
                  <Passport m={shown.m} />
                )}
              </Dialog>
            )}
          </>
        )
      }
    </Result>
  )
}

function Tags({ items }: { items: string[] }) {
  return items.length ? (
    <div className="flex flex-wrap gap-2">
      {items.map((s, i) => (
        <span key={i} className="tag break-all">
          {s}
        </span>
      ))}
    </div>
  ) : (
    <>Нет данных</>
  )
}
function Back({ href }: { href: string }) {
  return (
    <button
      className="row caption mb-4 hover:underline"
      onClick={() => {
        if (history.length > 1) history.back()
        else location.hash = href
      }}
    >
      <ArrowLeft size={15} />
      Назад
    </button>
  )
}
export function MoleculePage() {
  const { id, tab } = params()
  const url = path("molecule", { id })
  const refs = useJob("related:"+id)
  const state = useData<Molecule>(url)
  const active = Number(tab) || 0
  const labels = ["Оценки моделей", "Исследования", "Идентификация", "Терапия и рынок", "Источники"]
  return (
    <Result state={state}>
      {(v) => (
        <>
          <Back href="#molecules" />
          <div className="between">
            <div className="row">
              <h1>{v.display}</h1>
              <Save mol={v} />
            </div>
            <a className="btn" href={api + url} download="molecule.json">
              <Download size={16} /> JSON
            </a>
          </div>
          <div className="actions mt-2">
            <span className="muted break-all">{v.molecule_id}</span>
            <CopyButton text={v.molecule_id} />
            {v.phase != null && <span className="badge">Фаза {phase(v.phase)}</span>}
            <span className="badge">
              <FlaskConical size={13} />
              Исследований · {number(v.trials)}
            </span>
          </div>
          <Tabs labels={labels} active={active} select={(tab) => update({ tab })} />
          {active === 0 && <Scores v={v} />}
          {active === 1 && <Listing mode="studies" molecule={v} />}
          {active === 2 && (
            <div className="dossier">
              <Facts
                entries={{
                  "Синонимы и коды": <Tags items={v.aliases} />,
                  Идентификаторы: <Tags items={v.identifiers} />,
                  Спонсоры: v.sponsors.join(" · ") || null,
                  "Механизм действия": str(v.identity.mechanism, "Подтверждённых сведений нет"),
                }}
              />
              <h2 className="mt-6 mb-2">Происхождение записи</h2>
              {!!v.identity.name_reference && (
                <>
                  <p className="notice warn">
                    Название совпало с записью в каталоге V2. Это не подтверждает идентичность вещества. Баллы и
                    связи из той записи не перенесены.
                  </p>
                  <Evidence label="Запись с тем же названием" value={v.identity.name_reference} open />
                </>
              )}
              <Changes data={v.identity.changes_v2} />
              <p className="caption mb-3">
                Здесь приведены сохранённые сведения об идентификации. Синонимы сами по себе не доказывают, что
                записи объединяли.
              </p>
              <Tree value={v.identity} />
            </div>
          )}
          {active === 3 && (
            <div className="dossier">
              <h2>Терапевтические альтернативы и коммерческий потенциал</h2>
              <p className="muted mt-2 mb-4">
                Предварительное досье ищет препараты сравнения, когорты и ценовые ориентиры по каждому показанию.
                Баллы моделей в расчёт не переносятся.
              </p>
              <a href={link("commercial", { q: v.display,mid:id })} className="btn primary">
                Подготовить досье
                <ArrowRight size={16} />
              </a>
              <h3 className="mt-6 mb-1">Заболевания в протоколах</h3>
              <p className="caption mb-3">
                Открой карту терапии, чтобы проверить рекомендации и показания. Само участие в исследовании не
                означает, что показание зарегистрировано.
              </p>
              {v.conditions.length
                ? v.conditions.map((c, i) => (
                    <a key={i} href={link("therapy", { q: c })} className="resultLink">
                      {c}
                      <ArrowRight size={15} />
                    </a>
                  ))
                : "В пакете нет связанных заболеваний."}
            </div>
          )}
          {active === 4 && (
            <div className="dossier">
              <Facts
                entries={{
                  "Источник записи": v.source || null,
                  Протоколы: (
                    <button className="inline-link" onClick={() => update({ tab: 1 })}>
                      Исследования и ссылки на реестр
                    </button>
                  ),
                  Литература: (
                    <a className="inline-link" href={link("sources", { tab: 1, q: v.display })}>
                      Поиск в Europe PMC
                    </a>
                  ),
                  "Условия использования": (
                    <a href="#sources" className="inline-link">
                      Реестр источников
                    </a>
                  ),
                }}
              />
              <Evidence value={v.identity} label="Основания идентификации" />
              <button className="btn my-2" disabled={refs.busy} onClick={()=>refs.submit("Связанные источники",{kind:"related",query:id})}>Найти записи в локальной библиотеке</button>
              <Progress state={refs}>{r=><Tree value={r}/>}</Progress>
            </div>
          )}
        </>
      )}
    </Result>
  )
}
export function StudyPage() {
  const { id, tab } = params()
  const state = useData<Protocol>(path("study", { id }))
  const live = useJob("protocol:" + id)
  const active = Number(tab) || 0
  return (
    <Result state={state}>
      {(v) => (
        <section className="dossier">
          <Back href="#studies" />
          <div className="actions">
            <h1>{v.nct_id}</h1>
            <CopyButton text={v.nct_id} />
            <StatusBadge status={v.status} />
          </div>
          <h2 className="my-3">{v.title}</h2>
          <div className="actions caption">
            <External url={v.url}>Реестр ClinicalTrials.gov</External>
            {/^NCT\d+$/.test(v.nct_id) && <External url={v.url + "?tab=history"}>История редакций</External>}
          </div>
          <Tabs
            labels={["Обзор", "Локальная запись", "Актуальный протокол"]}
            active={active}
            select={(tab) => update({ tab })}
          />
          {active === 0 && (
            <>
              <Facts
                entries={{
                  Фаза: studyPhase(v.phase),
                  Спонсор: v.sponsor || null,
                  "Первая публикация": date(v.posted),
                  Заболевания: v.conditions.join(" · ") || null,
                  Вмешательства: v.interventions.join(" · ") || null,
                }}
              />
              <h2 className="my-4">Связанные молекулы</h2>
              <Changes data={v.record.identity_v2} />
              {v.links.length
                ? v.links.map((m, i) => (
                    <div key={i} className="line">
                      <div className="between">
                        <a className="inline-link" href={molLink(m.molecule_id)}>
                          {m.display}
                        </a>
                        <span className="caption">
                          {m.role
                            ? m.role
                                .split(", ")
                                .map((role) => term(role.toLowerCase()))
                                .join(" · ")
                            : "Роль не указана"}
                        </span>
                      </div>
                      <Evidence label="Основание связи" value={m} />
                    </div>
                  ))
                : "В этом пакете нет связей с каталогом."}
            </>
          )}
          {active === 1 && <Tree value={v.record} />}
          {active === 2 && (
            <>
              <p className="muted mb-4">
                ClinicalTrials.gov вернёт последнюю версию, включая опубликованные результаты. Этот запрос не
                изменит локальный срез или оценки моделей.
              </p>
              <button
                className="btn"
                disabled={live.busy}
                onClick={() => live.submit(v.nct_id, { kind: "protocol", query: v.nct_id })}
              >
                <CloudDownload size={17} />
                Получить из реестра
              </button>
              <Progress state={live}>
                {(r) => (
                  <>
                    <Evidence label="Происхождение" value={r.source} />
                    <Fold label="Запись реестра" open>
                      <Tree value={object(r.record)} />
                    </Fold>
                  </>
                )}
              </Progress>
            </>
          )}
        </section>
      )}
    </Result>
  )
}
