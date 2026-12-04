import { useState } from "react"
import { request } from "./shared"
import { PreliminaryCard } from "./preliminary-card"
import { ReviewForms } from "./review-forms"
import { FinanceInputs } from "./finance-inputs"
import { ArrowRight, Upload, ShieldCheck, Download } from "lucide-react"
import { Facts, CopyButton, Tabs, update, api, str, number, params, object, array, Problem, External } from "./shared"
import { Evidence, Fold, Tree, term } from "./evidence"
import { Progress, original, useJob } from "./jobs"
import type { Obj } from "./types"

function diagnostics(report: unknown, result = new Set<string>()): Set<string> {
  if (report && typeof report === "object") {
    const o = object(report)
    if (o.error || o.status === "source_unavailable" || o.status === "error")
      result.add(str(o.query || o.name || o.id, "") + " " + str(o.error || o.reason, "Ошибка источника"))
    Object.values(report).forEach((v) => diagnostics(v, result))
  }
  return result
}
export function Warnings({ report }: { report: Obj }) {
  const messages = Array.from(diagnostics(report))
  return messages.length ? (
    <div className="notice warn my-3">
      <Fold label="Часть источников вернула ошибки. Нельзя считать выборку полной.">
        {messages.map((s) => (
          <p key={s} className="my-2">
            {s}
          </p>
        ))}
      </Fold>
    </div>
  ) : null
}

function Prices({data}:{data:Obj}) {
  const [page,setPage]=useState(0)
  const [term,setTerm]=useState("")
  const observations=array(data.observations ?? data.rows).map(object)
  const rows=observations.filter(x=>[x.brand,x.registration,x.decision,x.presentation].join(" ").toLowerCase().includes(term.toLowerCase()))
  if(!observations.length)return null
  return <>
    <p className="caption my-2">Номеров в выдаче · {str(data.registry_numbers, String(array(data.rows).length))}. Разные версии под одним номером · {str(data.conflicting_versions,"0")}. Для них автоматический выбор цены выключен.</p>
    <input className="input w-full" aria-label="Поиск по ценам" placeholder="Бренд, дозировка, номер РУ или решение" value={term} onChange={e=>{setPage(0);setTerm(e.target.value)}}/>
    {rows.slice(page*12,page*12+12).map((x,i)=><div className="line" key={i}>
      <div className="between"><strong>{str(x.brand)}</strong><strong>{str(x.ceiling_raw)} ₽</strong></div>
      <p>{str(x.presentation)}</p>
      <p className="caption">{str(x.status_label)} · {str(x.effective_raw)} · РУ {str(x.registration)} · {str(x.decision)}</p>
      <External url={str(x.registry_url)}>Запись {str(x.registry_id)}</External>
    </div>)}
    <div className="actions my-2">
      <button className="btn" disabled={!page} onClick={()=>setPage(page-1)}>Назад</button>
      <span>{Math.min(rows.length,page*12+1)}–{Math.min(rows.length,(page+1)*12)} из {rows.length}</span>
      <button className="btn" disabled={rows.length<=(page+1)*12} onClick={()=>setPage(page+1)}>Далее</button>
    </div>
  </>
}

function Draft({
  r,
  id,
  disabled,
  prepare,
  prepareDefinition,
}: {
  r: Obj
  id: string
  disabled: boolean
  prepare: (id: string, indication: string, nct: string) => void
  prepareDefinition: (query: string, indication: string, payload: Obj) => void
}) {
  const rows = array(r.indication_dossiers).map(object)
  const [index, set] = useState(0)
  const row = rows[index]
  const choice = r.status === "identity_resolution_required"
  const identity = object(r.identity_resolution)
  const alternative = object(row?.therapeutic_alternatives)
  const candidates = array(alternative.candidates).map(object)
  return (
    <>
      <span className="badge warn">{choice ? "Требуется уточнение" : "Предварительно · не утверждено"}</span>
      <Warnings report={r} />
      {choice && (
        <>
          <p className="mt-3">
            Не получилось однозначно определить вещество. Проверь кандидатов и повтори поиск с точным названием или
            ChEMBL ID.
          </p>
          <div className="actions mt-3">
            {[...array(object(identity.chembl).exact), ...array(identity.russian_name_candidates)]
              .map(object)
              .map((c, i) => (
                <button
                  className="btn"
                  key={i}
                  onClick={() => {
                    update({ q: str(c.chembl_id || c.inn, "") })
                    document.getElementById("draft-query")?.focus()
                  }}
                >
                  {str(c.preferred_name || c.inn)} {str(c.chembl_id, "")}
                </button>
              ))}
          </div>
        </>
      )}
      <Evidence label="Идентификация и синонимы" value={r.identity_resolution} open={choice} />
      {!!identity.molecule_id && <p className="caption">Каталог · {str(identity.catalog)} · {str(identity.molecule_id)} · протоколов {array(identity.local_studies).length}</p>}
      {identity.russian_inn_basis==="transliteration_search_only" && <p className="caption">Русское написание для поиска предположительное. Совпадение с российским МНН не подтверждено.</p>}
      {typeof identity.reason==="string" && <p>{identity.reason}</p>}
      {!!r.library && <Evidence label="Связанные записи локальной библиотеки" value={r.library}/>}
      {!!object(r.ru_source_bundle).registration && <Evidence label="ГРЛС · сведения из импортированной выгрузки" value={object(r.ru_source_bundle).registration}/>}
      {!!r.access && <Evidence label="Круг добра · проверка перечней" value={r.access}/>}
      {!!r.sources && <Evidence label="Запросы, даты и ошибки источников" value={r.sources}/>}
      {array(r.russian_market_evidence).map(object).map((m,i)=>{
        const prices=object(object(m.result).price_registry)
        return <details className="line" key={i}><summary>{m.role==="target" ? "Вещество" : "Препарат сравнения"} · {str(m.query)} · строк цен {str(prices.observed ?? array(prices.rows).length)}</summary>
          <p className="caption">{str(prices.reason || prices.error,"Реестр предельных цен без НДС. Сопоставление формы и упаковки требует проверки.")}</p>
          <Prices data={prices}/>
          <Evidence label="Квитанции, привязка к ГРЛС и импортированные страницы" value={m}/>
        </details>
      })}
      {!choice && !row && (
        <p className="notice">
          В проверенных записях нет протокола, подходящего для досье. Проверь охват поиска и ошибки источников.
        </p>
      )}
      {!row && <PreliminaryCard id={id} index={0} prepareDefinition={prepareDefinition} disabled={disabled} />}
      {row && (
        <div className="my-4">
          <label className="choose">
            <span className="caption">Показание и опорный протокол</span>
            <select value={index} onChange={(e) => set(Number(e.target.value))}>
              {rows.map((item, i) => (
                <option value={i} key={i}>
                  {str(item.indication)} · {str(item.anchor_nct)}
                </option>
              ))}
            </select>
          </label>
          <div key={index} className="tree mt-3">
            {row.error ? (
              <Problem>{str(row.error)}</Problem>
            ) : (
              <>
                <Evidence label="Когорта и клинические данные" value={row.discovery} />
                <Evidence label="Разделы локальной карты терапии" value={row.local_therapy_maps}/>
                <Fold label="Терапевтические альтернативы">
                  <p className="caption my-2">
                    Роли относятся к конкретной когорте. Совпадение показания или регистрация не подтверждают
                    взаимозаменяемость.
                  </p>
                  {candidates.length ? (
                    candidates.map((c, i) => (
                      <Fold
                        key={i}
                        label={
                          <>
                            {str(c.name)}{" "}
                            <span className="muted">
                              · {term(c.role)} · {term(c.applicability)}
                            </span>
                          </>
                        }
                      >
                        <Tree value={c} />
                      </Fold>
                    ))
                  ) : (
                    <p>В этом срезе альтернативы не установлены.</p>
                  )}
                  <Evidence label="Границы поиска и источники" value={row.therapeutic_alternatives} />
                </Fold>
                <Fold label="Популяция, цены и сценарии">
                  <p className="caption my-2">
                    Ценовой ориентир для другой упаковки или препарата не задаёт цену нетто. Когорты разных
                    показаний не суммируются.
                  </p>
                  <Tree value={row.preliminary_potential} />
                </Fold>
                <PreliminaryCard id={id} index={index} prepareDefinition={prepareDefinition} disabled={disabled} />
              </>
            )}
            <Evidence label="Все сведения по показанию" value={row} />
            {!row.error && !!row.discovery && (
              <button
                className="btn my-4"
                disabled={disabled}
                onClick={() => prepare(id, str(row.indication), str(row.anchor_nct))}
              >
                Подготовить для проверки
                <ArrowRight size={15} />
              </button>
            )}
          </div>
        </div>
      )}
      {!!r.indication_inventory && <Evidence label="Все найденные контексты и охват реестра" value={r.indication_inventory}/>}
      {!!r.deferred_indication_contexts && <Evidence label="Отложенные контексты и причины" value={r.deferred_indication_contexts}/>}
      <Evidence label="Полное досье и источники" value={r} />
    </>
  )
}
function formatted(v: unknown) {
  return typeof v === "number" ? number(v) : str(v)
}
function FinanceReport({ r }: { r: Obj }) {
  const currency = str(object(r.integration).currency)
  const views = object(object(r.cashflow).perspectives)
  const forecast = object(r.patient_forecast)
  return (
    <>
      <span className={"badge " + (r.status === "complete" ? "positive" : "warn")}>
        {r.status === "complete" ? "Полный расчёт" : "Расчёт с пропусками"}
      </span>
      <h2 className="mt-4">Пациенты и выручка</h2>
      <p className="caption my-2">
        Прогноз при заданных предпосылках. Денежные показатели в {currency}. Дробная численность означает ожидаемое
        количество.
      </p>
      <div className="scrollTable">
        <table>
          <thead>
            <tr>
              <th>Год</th>
              <th>Пациенты к концу года</th>
              <th>Курсы</th>
              <th>Единицы терапии</th>
              <th>Выручка</th>
            </tr>
          </thead>
          <tbody>
            {array(forecast.annual_schedule)
              .map(object)
              .map((year, i) => (
                <tr key={i}>
                  <td>{str(year.calendar_year)}</td>
                  {[
                    "active_patients_year_end",
                    "treatment_courses",
                    "treatment_units",
                    "gross_net_price_revenue",
                  ].map((k) => (
                    <td className="num" key={k} title={str(year[k])}>
                      {formatted(year[k])}
                    </td>
                  ))}
                </tr>
              ))}
          </tbody>
        </table>
      </div>
      {Object.entries(views).map(([owner, val]) => {
        const m = object(object(val).metrics)
        return (
          <div key={owner} className="mt-4">
            <h3>
              {owner === "izvarino"
                ? "Изварино Фарма"
                : owner === "manufacturing_partner"
                  ? "Контрактный производитель"
                  : owner}
            </h3>
            <Facts
              entries={{
                "Ожидаемый NPV": formatted(m.expected_npv),
                "Поступления (PV)": formatted(m.expected_inflows_pv),
                "Результат P10 / P50 / P90": [m.npv_p10, m.npv_p50, m.npv_p90].map(formatted).join(" / "),
                "Число сценариев": formatted(m.scenario_count),
              }}
            />
            <Evidence label="Показатели и допущения" value={val} />
          </div>
        )
      })}
      <Evidence label="Результат с исходными данными и ограничениями" value={r} />
    </>
  )
}
function readPayload(text: string) {
  let parsed: unknown
  try {
    parsed = JSON.parse(text)
  } catch {
    throw new Error("Проверь синтаксис JSON. Сервер ещё не получил данные.")
  }
  if (!object(parsed).candidate) throw new Error("В документе нет поля candidate. Загрузи пакет для проверки.")
  return object(object(parsed).candidate)
}
export function Commerce({ text, setText }: { text: string; setText: (s: string) => void }) {
  const tab = Number(params().tab) || 0
  const draft = useJob("draft"),
    review = useJob("review"),
    finance = useJob("finance"),
    cohortDefinitionReview = useJob("cohort-definition-review"),
    cohortDefinitionImport = useJob("source:europe_pmc:cohort-definition-import")
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  const [hashes, setHashes] = useState<Obj>()
  const [financeDirty, setFinanceDirty] = useState(false)
  const [submittedFinance, setSubmittedFinance] = useState<string>()
  const edit = (s: string) => {
    setText(s)
    setFinanceDirty(false)
    setHashes(undefined)
    setError("")
  }
  async function run(fn: () => Promise<void>) {
    setBusy(true)
    setError("")
    try {
      await fn()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  function prepare(id: string, indication: string, nct: string) {
    void run(async () => {
      const payload = await original(id)
      review.submit(indication + " · " + nct, { kind: "review", query: "", indication, nct, payload })
    })
  }
  function prepareDefinition(query: string, indication: string, payload: Obj) {
    cohortDefinitionReview.submit("Определение когорты · " + indication, {
      kind: "review", query, indication, operation: "cohort-definition-review", payload,
    })
  }
  const open = (id: string) =>
    run(async () => {
      const raw = await original(id)
      if (text && !confirm("Заменить текст в редакторе? Сохрани нужные правки перед заменой.")) return
      edit(raw)
      update({ tab: 1 })
    })
  const calculate = (hash: boolean) =>
    run(async () => {
      if (financeDirty) throw new Error("Примени или отмени финансовые предпосылки.")
      const c = readPayload(text)
      if (hash) {
        const response = await fetch(api + "digests", {
          method: "POST",
          body: text,
          headers: { "Content-Type": "application/json", "X-PharmaRadar": "1" },
          redirect: "error",
        })
        if (!response.ok)
          throw new Error("Сервер не смог проверить структуру документа (" + response.status + ").")
        setHashes(await response.json())
        return
      }
      setSubmittedFinance(text)
      finance.submit("Расчёт · " + str(c.label) + " · " + str(c.indication) + " · " + str(c.nct), {
        kind: "finance",
        query: "",
        payload: text,
      })
    })
  function download() {
    const url = URL.createObjectURL(new Blob([text], { type: "application/json" }))
    const a = document.createElement("a")
    a.href = url
    a.download = "review.json"
    a.click()
    setTimeout(() => URL.revokeObjectURL(url), 500)
  }
  return (
    <section className="dossier">
      <h1>Коммерческий анализ</h1>
      <Tabs
        labels={["Предварительное досье", "Проверка и расчёт"]}
        active={tab}
        select={(tab) => {
          if (financeDirty && !confirm("Отменить неприменённые финансовые правки?")) return
          setFinanceDirty(false)
          update({ tab })
          setError("")
        }}
      />
      {error && <Problem>{error}</Problem>}
      {tab === 0 && (
        <>
          <p className="muted mb-4">
            Выбери вещество. Досье разделит показания и покажет, какие сведения о когортах, доступности и ценах ещё
            нужно проверить.
          </p>
          <form
            onSubmit={(e) => {
              e.preventDefault()
              const data = new FormData(e.currentTarget)
              const q = (params().q || "").trim(),
                indication = String(data.get("indication") || "").trim(),
                nct = String(data.get("nct") || "").trim()
              draft.submit(q, {
                kind: "commercial",
                  query: params().mid || q,
                live: data.has("live"),
                full_text: data.has("full_text"),
                max_indications: Number(data.get("max_indications") || 3),
                indication: indication || undefined,
                nct: nct || undefined,
              })
            }}
          >
            <div className="actions">
              <input
                className="input grow basis-64"
                aria-label="Вещество"
                id="draft-query"
                maxLength={150}
                placeholder="МНН, название, код или ChEMBL ID"
                required
                value={params().q || ""}
                onChange={(e) => update({ q: e.target.value,mid:"" })}
              />
              <button className="btn primary" disabled={draft.busy || !params().q?.trim()}>
                Собрать досье
              </button>
            </div>
            <label className="row mt-3">
              <input name="live" type="checkbox" />
              Разрешить обращения к внешним источникам
            </label>
            <p className="caption mt-1">Без сети доступны только ранее загруженные ответы источников.</p>
            <label className="row mt-2"><input name="full_text" type="checkbox" /> Проверять доступные полные тексты публикаций с разрешённой лицензией</label>
            <p className="caption">До трёх статей на показание; извлечённые числа требуют проверки когорты, периода и знаменателя.</p>
            <details>
              <summary>Уточнить показание, протокол и глубину анализа</summary>
              <label className="choose"><span>Максимум подробно исследуемых показаний (1–10)</span><input className="input" type="number" name="max_indications" min={1} max={10} defaultValue={3}/></label>
              <p className="caption">Не предел числа найденных показаний; остальные остаются в перечне исследования.</p>
              <div className="grid gap-3 sm:grid-cols-2">
                <input
                  name="indication"
                  className="input"
                  placeholder="Точное показание в реестре"
                  aria-label="Показание"
                />
                <input
                  name="nct"
                  className="input"
                  placeholder="Номер NCT"
                  pattern="NCT[0-9]{8}"
                  aria-label="Номер NCT"
                />
              </div>
            </details>
          </form>
          <Progress state={draft}>
            {(r, id) => <>
              <Draft key={id} r={r} id={id} disabled={busy || review.busy || cohortDefinitionReview.busy || cohortDefinitionImport.busy} prepare={prepare} prepareDefinition={prepareDefinition}/>
              {array(r.sources).some(x=>!!object(x).error) && <button className="btn my-3" disabled={busy} type="button"
                onClick={()=>draft.submit(str(r.molecule), {kind:"commercial",query:object(r.identity_resolution).query,
                    indication:r.requested_indication,nct:r.requested_nct,live:true,operation:"retry-missing"})}>
                Повторить неудавшиеся сетевые запросы</button>}
            </>}
          </Progress>
          <Progress state={cohortDefinitionReview}>
            {(result, id) => (
              <div className="actions my-3">
                <button className="btn" onClick={() => open(id)} disabled={busy}>
                  Открыть подготовленный JSON
                </button>
                <button className="btn primary" disabled={busy || cohortDefinitionImport.busy}
                  onClick={() => cohortDefinitionImport.start(
                    "Импорт определения целевой популяции",
                    "source-import?source=europe_pmc&consent=true",
                    new File([JSON.stringify(result)], "cohort-definition.json", {type:"application/json"}),
                  )}>
                  Импортировать в локальную библиотеку
                </button>
              </div>
            )}
          </Progress>
          <Progress state={cohortDefinitionImport}>
            {(result) => (
              <div className="notice my-3">
                <strong>Определение сохранено в локальную библиотеку.</strong>
                <Evidence label="Квитанция локального импорта" value={result}/>
                <p className="caption">Пересоберите досье, чтобы применить определение. Оно не подтверждает регистрацию показания и не является финансовым одобрением.</p>
              </div>
            )}
          </Progress>
          <Progress state={review}>
            {(_, id) => (
              <button className="btn primary" onClick={() => open(id)} disabled={busy}>
                Открыть пакет проверки
                <ArrowRight size={15} />
              </button>
            )}
          </Progress>
        </>
      )}
      {tab === 1 && (
        <>
          <h2>Две независимые проверки</h2>
          <ol className="list-decimal pl-5 mt-3 space-y-2">
            <li>
              Уточни вещество, форму, роль в протоколе и показание. Подтверждение эксперта с хешем сведений
              вносится в <code>candidate.identity_review</code>.
            </li>
            <li>
              Укажи источники, когорту, цену, доступность и затраты обеих сторон. После первого подтверждения
              пересчитай хеши. Хеш всех предпосылок и второе решение внеси в <code>candidate.review</code>.
            </li>
          </ol>
          <p className="notice my-4">
            <ShieldCheck size={18} />
            Расчёт блокируется без двух явных подтверждений. При изменении проверенных сведений прежний хеш
            перестанет подходить. Оценки CatBoost не подставляются в сценарии.
          </p>
          <div className="actions mb-3">
            <label className="btn cursor-pointer focus-within:outline">
              <Upload size={16} />
              Открыть JSON
              <input
                type="file"
                aria-label="Открыть пакет для проверки"
                className="sr-only"
                accept=".json"
                disabled={busy || financeDirty || finance.busy}
                onChange={(e) => {
                  const file = e.target.files?.[0]
                  e.target.value = ""
                  if (file && (!text || confirm("Заменить текст в редакторе?")))
                    void run(async () => {
                      edit(await file.text())
                    })
                }}
              />
            </label>
            {review.job?.status === "done" && (
              <button disabled={busy || financeDirty || finance.busy} className="btn" onClick={() => open(review.job!.id)}>
                Открыть последний пакет
              </button>
            )}
            {text && (
              <button className="btn" disabled={financeDirty} onClick={download}>
                <Download size={16} />
                Сохранить JSON
              </button>
            )}
          </div>
          <FinanceInputs text={text} disabled={busy || finance.busy} onDirty={setFinanceDirty} apply={packet=>edit(JSON.stringify(packet, null, 2))}/>
          <ReviewForms text={text} disabled={busy || finance.busy || financeDirty} submit={(gate, record) => void run(async () => {
            const packet = JSON.parse(text)
            const result = await request<Obj>("review-approval", "POST", {packet, gate, record})
            edit(JSON.stringify(result, null, 2))
          })} />
          <textarea
            aria-label="Пакет проверки"
            className="input h-72 font-mono text-sm"
            placeholder="JSON пакета для проверки"
            spellCheck={false}
            value={text}
            disabled={busy || financeDirty || finance.busy}
            onChange={(e) => edit(e.target.value)}
          />
          <p className="caption mt-1">
            Перед закрытием или перезагрузкой страницы сохрани правки в файл. Браузер не записывает их на диск
            автоматически.
          </p>
          <div className="actions my-4">
            <button className="btn" disabled={busy || !text || financeDirty} onClick={() => calculate(true)}>
              Вычислить SHA-256
            </button>
            <button
              className="btn primary"
              disabled={busy || !text || finance.busy || financeDirty}
              onClick={() => calculate(false)}
            >
              Проверить и рассчитать
            </button>
          </div>
          {hashes &&
            ["identity_sha256", "candidate_sha256"].map((key, i) => (
              <div key={key} className="line">
                <div className="caption">
                  {i ? "review.approved_input_sha256" : "identity_review.approved_evidence_sha256"}
                </div>
                <div className="row">
                  <code>{str(hashes[key])}</code>
                  <CopyButton text={str(hashes[key])} />
                </div>
              </div>
            ))}
          {finance.job?.status === "done" && (financeDirty || submittedFinance !== text) ? (
            <p className="notice warn" role="status">Предыдущий расчёт относится к прежним предпосылкам. Примени правки, получи подтверждение и рассчитай заново.</p>
          ) : <Progress state={finance}>{(r) => <FinanceReport r={r} />}</Progress>}
        </>
      )}
    </section>
  )
}
