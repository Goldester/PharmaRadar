import { useEffect, useRef, useState } from "react"
import { PreliminaryCard } from "./preliminary-card"
import { ReviewForms } from "./review-forms"
import { FinanceInputs } from "./finance-inputs"
import { ArrowRight, Upload, ShieldCheck, Download } from "lucide-react"
import { Facts, CopyButton, Tabs, update, api, request, str, number, params, object, array, Problem, External } from "./shared"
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
const confidenceLabel = (value: unknown) => ({
  very_low: "Очень низкая", low: "Низкая", medium: "Средняя", high: "Высокая",
} as Record<string, string>)[str(value)] || str(value)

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

const ROUTE_GUIDE = [
  { title: "Разработка", detail: "Собственная клиническая и регуляторная программа, бюджет, компетенции и свобода действий.", evidence: "Клиническая польза · FTO · бюджет разработки · способность выполнить программу" },
  { title: "Лицензирование", detail: "Входящая лицензия с территориальными правами, авансом, этапными выплатами и роялти.", evidence: "Клиническая польза · права на территорию · term sheet · FTO" },
  { title: "Локализация", detail: "Передача технологии и контрактное производство с отдельной экономикой Изварино и производителя.", evidence: "Права на производство · квалификация площадки · трансфер · договор · CAPEX · себестоимость · потоки партнёра" },
  { title: "Покупка прав", detail: "Приобретение прав с авансом и выплатами по вехам; обязательства и территория учитываются отдельно.", evidence: "Клиническая польза · территориальные права · условия сделки и milestones · FTO" },
  { title: "Отказ от проекта", detail: "Отдельная no-project база. Ноль допустим только при явном подтверждении отсутствия дополнительных обязательств.", evidence: "Остаточные обязательства · выходные платежи · прекращение договора · расходы на закрытие" },
]
function RouteGuide() {
  return (
    <section className="line mt-4">
      <h3>Маршруты и обязательные входы</h3>
      <div className="grid gap-3 md:grid-cols-2 mt-3">
        {ROUTE_GUIDE.map((route) => (
          <div className="panel" key={route.title}>
            <strong>{route.title}</strong>
            <p className="caption my-1">{route.detail}</p>
            <p className="caption"><strong>Проверить:</strong> {route.evidence}</p>
          </div>
        ))}
      </div>
    </section>
  )
}
function DemoPackageLoader({ id, onLoad }: { id: string; onLoad: (s: string) => void }) {
  const loaded = useRef("")
  const [loadedId, setLoadedId] = useState("")
  const [loadError, setLoadError] = useState("")
  const onLoadRef = useRef(onLoad)
  onLoadRef.current = onLoad
  useEffect(() => {
    let active = true
    if (loaded.current === id) return
    loaded.current = id
    setLoadedId("")
    setLoadError("")
    // Keep the server's original JSON bytes: JS JSON.stringify turns 2.0 / 0.0 into
    // integers and changes canonical approval digests.
    original(id).then((raw) => {
      if (!active) return
      onLoadRef.current(raw)
      setLoadedId(id)
    }).catch((error: unknown) => {
      if (!active) return
      loaded.current = ""
      setLoadError(error instanceof Error ? error.message : "Не удалось получить исходный JSON.")
    })
    return () => { active = false }
  }, [id])
  return (
    <p className="caption my-2">
      {loadError
        ? "Не удалось загрузить исходный JSON пакета: " + loadError
        : loadedId === id
          ? "Полный демонстрационный пакет загружен в редактор. Перед расчётом проверьте метку demo_profile и условные предпосылки."
          : "Загружаю исходный JSON финансового пакета…"}
    </p>
  )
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


function CommercialContract({ value }: { value: Obj }) {
  if (value.schema !== "pharmaradar.commercial.interface.v1") return null
  const funnel = object(value.funnel)
  const conclusion = object(value.commercial_conclusion)
  const gates = object(value.review_gates)
  const reconsider = array(value.reconsider_if).map((x) => str(x)).join(" · ")
  return (
    <section className="line mt-4">
      <h3>Коммерческий вывод · предварительно</h3>
      <Facts entries={{
        "Вывод": str(conclusion.action),
        "Статус": str(conclusion.status),
        "Первый блокер": str(value.first_blocked_stage),
        "Ближайшее действие": str(value.next_action),
        "Пересмотреть при": reconsider || "Условие пока не задано",
        "Подтверждение идентичности": str(gates.identity),
        "Подтверждение коммерческих предпосылок": str(gates.commercial),
      }} />
      <Fold label="Воронка пациентов, цены и объёмы">
        <h4>Фактические наблюдения и пробелы</h4>
        <Tree value={funnel.actual} />
        <h4 className="mt-3">Сценарная оценка рынка · не финансовое одобрение</h4>
        <Tree value={funnel.scoped_market} />
        <Evidence label="Цены и зарубежные ориентиры" value={{
          prices: funnel.prices,
          foreign_price_references: funnel.foreign_price_references,
          fixed_course: funnel.fixed_course,
          regimen_exposure: funnel.regimen_exposure,
          published_cohort_funnels: funnel.published_cohort_funnels,
        }} />
      </Fold>
      <h4 className="mt-3">Статус подготовки финансовых сценариев</h4>
      {Object.entries(object(value.scenarios)).map(([name, raw]) => {
        const scenario = object(raw)
        return (
          <div className="line" key={name}>
            <strong>{name === "pessimistic" ? "Пессимистичный" : name === "base" ? "Базовый" : "Оптимистичный"}</strong>
            <span className="badge warn ml-2">{str(scenario.status, "Не подготовлен")}</span>
            <p className="caption">Финансовый прогноз появится после отдельного заполнения и двух подтверждений предпосылок. Сценарная выручка досье выше не является NPV.</p>
          </div>
        )
      })}
      <Evidence label="Регистрация РФ и программы доступа" value={value.registration_access_context} />
      <Evidence label="Маршруты: разработка, лицензирование, локализация и покупка прав; отказ — отдельная база" value={value.route_options} />
      <Evidence label="Сценарная выручка досье · три сценария (не NPV) и когортные оценки" value={{
        reference_scenario_groups: value.reference_scenario_groups,
        historical_cohort_estimates: value.historical_cohort_estimates,
        generic_procurement_references: value.generic_procurement_references,
      }} />
      <p className="caption mt-2">Предварительный контракт не создаёт финансового одобрения. Неизвестные значения остаются неизвестными.</p>
    </section>
  )
}

function XlsxDownload({ id }: { id: string }) {
  return (
    <a className="btn" href={api + "jobs/" + encodeURIComponent(id) + "/result.xlsx"} download>
      <Download size={16} />
      Скачать XLSX
    </a>
  )
}

function revenueFact(raw: unknown) {
  const fact = object(raw)
  if (fact.value === null || fact.value === undefined) return "н/д"
  const unit = str(fact.unit, "")
  return (typeof fact.value === "number" ? number(fact.value) : str(fact.value)) + (unit ? " " + unit : "")
}
function revenueStatus(raw: unknown) {
  const key = str(raw)
  const labels: Record<string, string> = {
    verified: "Подтверждено",
    observed: "Наблюдаемое значение",
    estimate: "Расчётная оценка",
    derived: "Расчётное значение",
    scenario: "Сценарное допущение",
    benchmark: "Ориентир, не подтверждённый факт",
    missing: "Нет данных",
    partial: "Частичные данные",
    partial_scenarios: "Частичные сценарии",
    scenario_ready: "Сценарии рассчитаны",
    protocol_unverified_candidate: "Протокол не подтверждён",
    complete: "Полные данные",
    blocked: "Заблокировано",
    benchmark_only: "Только ориентир",
    needs_evidence: "Нужны доказательства",
  }
  return labels[key] || key || "н/д"
}
function RevenueContractSummary({ value }: { value: unknown }) {
  const contract = object(value)
  if (!Object.keys(contract).length) return null
  const actual = object(contract.actual_estimate)
  const benchmarks = object(contract.benchmarks)
  const benchmark = object(benchmarks.registered_ceiling)
  const protocolCandidate = object(benchmarks.protocol_unverified_cohort)
  const scenarios = array(contract.revenue_scenarios).map(object)
  const scenarioLabels: Record<string, string> = {
    pessimistic: "Пессимистичный",
    base: "Базовый",
    optimistic: "Оптимистичный",
  }
  const missing = object(contract.first_missing_link)
  const protocol = object(contract.protocol_applicability)
  const assumptions = object(contract.scenario_assumptions)
  const missingFieldLabels: Record<string, string> = {
    protocol_applicability: "Применимость критериев исследования к целевой когорте",
    eligible_patients: "Численность целевой когорты",
    access_fraction: "Доля пациентов с доступом к терапии",
    share_fraction: "Доля охвата среди доступных пациентов",
    packs_per_treated_patient_year: "Количество упаковок на пациента за период",
    manufacturer_net_rub_per_pack: "Чистая цена производителя за упаковку",
  }
  const missingStageLabels: Record<string, string> = {
    trial_eligibility: "Проверка критериев исследования",
    eligible_cohort: "Подтверждение когорты",
    market_access: "Доступ к терапии",
    market_share: "Охват лечением",
    regimen_exposure: "Потребление терапии",
    manufacturer_price: "Цена производителя",
  }
  const facts = [
    ["Численность целевой когорты (eligible)", actual.eligible_patients],
    ["Доля доступа", actual.access_fraction],
    ["Доля охвата", actual.share_fraction],
    ["Упаковок на пациента в год", actual.packs_per_treated_patient_year],
    ["Цена производителя нетто", actual.manufacturer_net_rub_per_pack],
    ["Оценка выручки за период", actual.annual_manufacturer_revenue],
  ] as const
  return (
    <section className="line mt-3">
      <h3>Выручка коммерческого досье · не NPV</h3>
      <p className="caption my-2">
        Подтверждённые входы и расчётные оценки, зарегистрированный ценовой benchmark и сценарии показаны раздельно.
        Период указан в контракте; оценка не является прогнозом запуска или денежным потоком финансового маршрута.
      </p>
      <p className="caption">Статус: {revenueStatus(contract.status)} · территория: {str(object(contract.scope).territory)} · период: {str(object(contract.scope).period)}</p>
      {Boolean(protocol.status) && (
        <p className="caption">Применимость критериев исследования: {revenueStatus(protocol.status)} · {str(protocol.reason, "Подробности критериев см. в доказательствах")}{array(protocol.missing_criteria).length ? " · Не закрыто: " + array(protocol.missing_criteria).map(String).join(", ") : ""}</p>
      )}
      {Object.keys(assumptions).length > 0 && (
        <p className="caption">Базы сценариев: когорта — {str(assumptions.eligible_population_basis)}; доступ — {str(assumptions.access_basis)}; охват — {str(assumptions.share_basis)}; цена — {str(assumptions.price_basis)}</p>
      )}
      {Boolean(contract.limitation) && <p className="caption">Ограничение оценки: {str(contract.limitation)}</p>}
      <div className="scrollTable">
        <table>
          <thead><tr><th>Подтверждённый вход / оценка</th><th>Значение</th><th>Статус</th></tr></thead>
          <tbody>{facts.map(([label, raw]) => {
            const fact = object(raw)
            return <tr key={label}><td>{label}</td><td>{revenueFact(raw)}</td><td>{revenueStatus(fact.status)}</td></tr>
          })}</tbody>
        </table>
      </div>
      <p className="caption mt-2">Benchmark · зарегистрированный ceiling: {revenueFact(benchmark)} · {revenueStatus(benchmark.status)}</p>
      {protocolCandidate.value !== null && protocolCandidate.value !== undefined && (
        <div className="notice mt-2">
          <strong>Непроверенный кандидат когорты · {revenueStatus(protocolCandidate.status || "benchmark")}</strong>
          <p className="caption my-1">{revenueFact(protocolCandidate)}. Это ориентир: он не подменяет подтверждённую численность eligible и не используется в NPV.</p>
          {Boolean(protocolCandidate.reason) && <p className="caption">Причина: {str(protocolCandidate.reason)}</p>}
        </div>
      )}
      <h4 className="mt-3">Сценарии выручки за период · не NPV</h4>
      <div className="scrollTable">
        <table>
          <thead><tr><th>Сценарий</th><th>Выручка производителя</th><th>Статус</th><th>Блокирует / причина</th></tr></thead>
          <tbody>{scenarios.map((scenario, i) => {
            const revenue = object(scenario.manufacturer_revenue)
            return <tr key={str(scenario.scenario_id, String(i))}>
              <td>{scenarioLabels[str(scenario.scenario_id)] || str(scenario.scenario_id)}</td>
              <td>{revenueFact(revenue)}</td>
              <td>{revenueStatus(revenue.status || scenario.status)}</td>
              <td>{array(scenario.blocked_by).map(String).join(", ") || str(revenue.reason || scenario.first_blocked_stage, "—")}{array(scenario.blocked_by).length > 0 && Boolean(revenue.reason) ? " · " + str(revenue.reason) : ""}</td>
            </tr>
          })}</tbody>
        </table>
      </div>
      {Boolean(missing.field) && (
        <div className="notice mt-3">
          <strong>Первый недостающий элемент: {missingFieldLabels[str(missing.field)] || str(missing.field)} · {missingStageLabels[str(missing.stage)] || str(missing.stage)}</strong>
          {Boolean(missing.reason) && <p className="caption my-1">Причина: {str(missing.reason)}</p>}
          <p className="caption my-1">Требуемое доказательство: {str(missing.required_evidence)}</p>
          <p className="caption">Следующее действие: {str(missing.next_action)}</p>
        </div>
      )}
      {contract.usable_in_financial_model === false && (
        <p className="caption mt-2">Эти сценарии не передаются в NPV. Для финансового решения нужны отдельно подтверждённые денежные потоки и два SHA-256 подтверждения.</p>
      )}
      <Evidence label="Источники, даты, локаторы, допущения и пробелы revenue_contract" value={contract} />
    </section>
  )
}

function Draft({
  r,
  id,
  disabled,
  prepare,
}: {
  r: Obj
  id: string
  disabled: boolean
  prepare: (id: string, indication: string, nct: string) => void
}) {
  const rows = [...array(r.indication_dossiers).map(object), ...array(object(r.label_indication_dossiers).dossiers).map(object)]
  const [index, set] = useState(0)
  const row = rows[index]
  const choice = r.status === "identity_resolution_required"
  const identity = object(r.identity_resolution)
  const identityChoices = array(identity.identity_choices).map(object)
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
      {r.identity_search_only && <div className="notice my-3"><strong>Клинический поиск выполнен по непроверенным поисковым подсказкам</strong><p className="caption">{str(r.identity_warning, "Транслитерация — поисковая подсказка, а не подтверждение идентичности. Протоколы и показания предварительные; требуется проверка вещества.")}</p></div>}
      {r.identity_search_only && identityChoices.length > 0 && <div className="my-3"><p className="caption">Варианты внешней идентификации · выбери только если узнаёшь вещество; после выбора поиск будет повторён по его идентификатору.</p><div className="actions">{identityChoices.map((c,i)=><button className="btn" key={i} onClick={()=>{update({q:str(c.chembl_id || c.preferred_name)});document.getElementById("draft-query")?.focus()}}>{str(c.preferred_name || c.chembl_id)} {str(c.chembl_id,"")}</button>)}</div></div>}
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
      {row && (
        <div className="my-4">
          <label className="choose">
            <span className="caption">Показание и опорный протокол</span>
            <select value={index} onChange={(e) => set(Number(e.target.value))}>
              {rows.map((item, i) => (
                <option value={i} key={i}>
                  {str(item.indication)} · {str(item.anchor_nct, item.evidence_basis === "label_topic_only" ? "Инструкция · без NCT" : "Без NCT")}
                </option>
              ))}
            </select>
          </label>
          <div key={index} className="tree mt-3">
            {row.error ? (
              <Problem>{str(row.error)}</Problem>
            ) : (
              <>
                {row.evidence_basis === "label_topic_only" && <Evidence label="Фрагменты инструкции · кандидат показания" value={row.label_topics} open />}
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
                  {(() => {
                    const preliminary = object(row.preliminary_potential)
                    const commercial = object(row.commercial_contract)
                    const commercialFunnel = object(commercial.funnel)
                    const revenueContract = preliminary.revenue_contract
                      || object(preliminary.funnel).revenue_contract
                      || commercial.revenue_contract
                      || commercialFunnel.revenue_contract
                    return <RevenueContractSummary value={revenueContract} />
                  })()}
                  <Tree value={row.preliminary_potential} />
                </Fold>
              </>
            )}
            <CommercialContract value={object(row.commercial_contract)} />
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
      <PreliminaryCard id={id} index={row ? index : 0} />
      <Evidence label="Полное досье и источники" value={r} />
    </>
  )
}
function formatted(v: unknown) {
  return typeof v === "number" ? number(v) : str(v)
}
function money(v: unknown, currency: string) {
  if (typeof v !== "number" || !Number.isFinite(v)) return "н/д"
  try {
    return new Intl.NumberFormat("ru-RU", { style: "currency", currency, maximumFractionDigits: 0 }).format(v)
  } catch {
    return number(v) + " " + currency
  }
}
function missingWhy(path: string) {
  const key = path.toLowerCase()
  if (key.includes("discount_rate")) return "Без ставки дисконтирования нельзя привести денежные потоки к единой дате."
  if (key.includes("base_year") || key.includes("horizon_years")) return "Период определяет календарь продаж, затрат и дисконтирования; без него потоки нельзя разместить по годам."
  if (key.includes("currency") || key.includes("money_basis") || key.includes("discount_rate_basis")) return "Валюта и номинальная/реальная база определяют сопоставимость потоков и ставки."
  if (key.includes("tax_treatment")) return "Налоговый режим меняет денежные потоки после налогообложения и NPV."
  if (key.includes("treatment_unit")) return "Единица терапии связывает объём пациентов с упаковками и денежной выручкой; несовпадение единиц искажает объём и может привести к двойному счёту."
  if (key.includes("price_basis")) return "База цены определяет, относится ли цена к пациенту, курсу или SKU/упаковке; без неё нельзя корректно преобразовать объём в поступления."
  if (key.includes("launch_event_id")) return "Событие запуска задаёт год начала продаж и условие поступления выручки; неверная привязка меняет сроки и риск-скорректированную NPV."
  if (key.includes("cashflow_coverage")) return "Подтверждение полноты показывает, что владелец проверил все относящиеся к нему поступления и расходы; пропуски систематически искажают NPV."
  if (key.includes("route_evidence")) return "Доказательство реализуемости подтверждает права, клиническую основу, производственную готовность и условия сделки; отрицательный или отсутствующий факт может заблокировать маршрут."
  if (key.includes("territory") || key.includes("population_id")) return "Территория и определение когорты задают границы рынка; без них нельзя сопоставить численность, доступ и выручку."
  if (key.includes("routes")) return "Маршрут определяет владельца затрат, поступлений и то, чья NPV рассчитывается."
  if (key.includes("conditional_probability")) return "Вероятность события определяет ожидаемые потоки и риск-распределение NPV."
  if (key.includes("eligible") || key.includes("access") || key.includes("share") || key.includes("duration") || key.includes("units_per_month"))
    return "Параметр меняет размер когорты, начала терапии, объём и сроки выручки."
  if (key.includes("net_price") || key.includes("revenue")) return "Параметр меняет денежные поступления и сравнительную привлекательность маршрутов."
  if (key.includes("capex") || key.includes("transfer") || key.includes("production") || key.includes("manufacturing") || key.includes("rights") || key.includes("license") || key.includes("milestone") || key.includes("cost") || key.includes("royalty"))
    return "Параметр меняет инвестиции, затраты владельца, маржу и потребность в финансировании."
  return "Параметр нужен для полноты расчёта; без него соответствующая часть модели остаётся неизвестной."
}
function missingSource(path: string, item: Obj) {
  if (typeof item.source === "string" && item.source) return item.source
  if (typeof item.locator === "string" && item.locator) return item.locator
  const key = path.toLowerCase()
  if (key.includes("discount_rate")) return "Финансовая служба: утверждённая ставка/WACC для валюты, риска и денежной базы."
  if (key.includes("base_year") || key.includes("horizon_years")) return "Утверждённый план запуска, срок прав/патента, бюджетный горизонт и график регуляторных этапов."
  if (key.includes("currency") || key.includes("money_basis") || key.includes("discount_rate_basis")) return "Финансовая политика, казначейство и согласованная база модели."
  if (key.includes("tax_treatment")) return "Налоговая служба: применимый режим и перечень налогов, включённых в потоки."
  if (key.includes("treatment_unit") || key.includes("price_basis")) return "Финансовая модель интеграции, master data SKU/упаковки и утверждённая схема дозирования/отпуска."
  if (key.includes("launch_event_id")) return "Утверждённый график регистрации, запуска и коммерческого старта."
  if (key.includes("cashflow_coverage")) return "Финансовые владельцы обеих сторон: реестр денежных потоков и подтверждение полноты."
  if (key.includes("route_evidence")) return "Юридическая, регуляторная и производственная due diligence; term sheet и подтверждения площадки."
  if (key.includes("territory") || key.includes("population_id")) return "Утверждённый коммерческий scope и источник определения целевой популяции."
  if (key.includes("routes")) return "Утверждённая структура сделки и распределение потоков между владельцами."
  if (key.includes("conditional_probability")) return "История переходов клинических и регуляторных программ; проверенная портфельная статистика."
  if (key.includes("capex") || key.includes("transfer") || key.includes("production") || key.includes("manufacturing"))
    return "Технический трансфер, бюджет площадки, CAPEX, BOM и коммерческое предложение CMO."
  if (key.includes("rights") || key.includes("license") || key.includes("milestone"))
    return "Term sheet, проект договора, юридическая проверка прав и календарь выплат."
  if (key.includes("eligible") || key.includes("access") || key.includes("share"))
    return "Национальные данные когорты, payer/access, эпидемиология и данные о назначениях."
  if (key.includes("price")) return "Подтверждённая цена нетто из договора/тендера; предельная цена не заменяет net price."
  return "Укажи первичный источник, дату наблюдения, метод и локатор."
}
function missingParameters(r: Obj) {
  const rows: { path: string; reason: string; source: string; impact: string }[] = []
  const seen = new Set<string>()
  const add = (path: string, item: Obj) => {
    if (seen.has(path)) return
    seen.add(path)
    rows.push({
      path,
      reason: str(item.missing_reason, missingWhy(path)),
      source: missingSource(path, item),
      impact: missingWhy(path) + " Это может изменить NPV, окупаемость или допустимость маршрута.",
    })
  }
  const visit = (value: unknown, path: string) => {
    if (Array.isArray(value)) {
      value.forEach((item, index) => visit(item, path + "[" + index + "]"))
      return
    }
    if (!value || typeof value !== "object") return
    const item = object(value)
    if (item.status === "missing" && item.value === null) add(path, item)
    Object.entries(item).forEach(([key, child]) => visit(child, path + "." + key))
  }
  visit(r.patient_forecast && object(r.patient_forecast).input_evidence, "patient_forecast.input_evidence")
  visit(object(r.cashflow_model).discount_rate, "cashflow_model.discount_rate")
  visit(object(r.cashflow_model).events, "cashflow_model.events")
  visit(object(r.cashflow_model).cash_flows, "cashflow_model.cash_flows")
  Object.entries(object(object(r.cashflow).perspectives)).forEach(([owner, raw]) => {
    array(object(raw).missing_inputs).forEach((path) => add(String(path), {
      missing_reason: "This owner-side input is absent or not yet reviewed.",
    }))
  })
  array(object(r.cashflow).missing_inputs).forEach((path) => add(String(path), {
    missing_reason: "This financial-model input is absent or not yet reviewed.",
  }))
  return rows
}
function FinanceCase({ r }: { r: Obj }) {
  const currency = str(object(r.integration).currency, "RUB")
  const views = object(object(r.cashflow).perspectives)
  const forecast = object(r.patient_forecast)
  const sku = object(r.sku_finance)
  const candidate = object(r.candidate)
  const identity = object(candidate.identity_review)
  const approval = object(candidate.review)
  const skuYears = array(sku.annual_schedule).map(object)
  return (
    <>
      <span className={"badge " + (r.status === "complete" ? "positive" : "warn")}>
        {r.status === "complete" ? "Полный расчёт" : "Расчёт с пропусками"}
      </span>
      <h2 className="mt-4">Два независимых подтверждения</h2>
      <Facts entries={{
        "Идентичность": str(identity.status),
        "Кто подтвердил идентичность": str(identity.reviewer),
        "Дата подтверждения идентичности": str(identity.reviewed_at),
        "SHA-256 идентичности": str(identity.approved_evidence_sha256),
        "Коммерческие предпосылки": str(approval.status),
        "Кто подтвердил коммерческие предпосылки": str(approval.reviewer),
        "Дата коммерческого подтверждения": str(approval.reviewed_at),
        "SHA-256 коммерческого пакета": str(approval.approved_input_sha256),
      }} />
      {skuYears.length ? (
        <>
          <h2 className="mt-4">Продажи и затраты по SKU</h2>
          <p className="caption my-2">
            Отдельная строка на каждую товарную позицию и год. Значения рассчитаны по подтверждённым предпосылкам;
            пропущенные цены, затраты и объёмы не заменяются нулём.
          </p>
          <div className="scrollTable">
            <table>
              <thead><tr>
                {["Год", "Пациенто-месяцы", "Начала терапии", "Активные на конец года", "SKU",
                  "Упаковок", "Выручка", "Затраты Изварино", "Плата производителю",
                  "Затраты производителя", "Вклад Изварино", "Вклад производителя"].map((x) => <th key={x}>{x}</th>)}
              </tr></thead>
              <tbody>
                {skuYears.flatMap((year, i) => array(year.presentations).map((raw, j) => {
                  const p = object(raw)
                  return <tr key={i + ":" + j}>
                    <td>{str(year.calendar_year)}</td>
                    <td className="num">{formatted(year.patient_months)}</td>
                    <td className="num">{formatted(year.treatment_starts)}</td>
                    <td className="num">{formatted(year.active_patients_year_end)}</td>
                    <td>{str(p.presentation_id)}</td>
                    <td className="num">{formatted(p.forecast_packs)}</td>
                    <td className="num">{formatted(p.revenue)}</td>
                    <td className="num">{formatted(p.variable_cogs)}</td>
                    <td className="num">{formatted(p.manufacturing_fee)}</td>
                    <td className="num">{formatted(p.partner_variable_cogs)}</td>
                    <td className="num">{formatted(p.contribution)}</td>
                    <td className="num">{formatted(p.partner_contribution)}</td>
                  </tr>
                }))}
              </tbody>
            </table>
          </div>
          <Evidence label="Источники цен, затрат и плана отпуска по SKU" value={sku.annual_schedule} />
        </>
      ) : (
        <>
          <h2 className="mt-4">Пациенты и сценарная выручка · не NPV</h2>
          <p className="caption my-2">
            Выручка по годам из модели спроса при заданных предпосылках. Денежные показатели в {currency}; это не NPV и не решение по маршруту. Дробная численность означает ожидаемое количество.
          </p>
          <div className="scrollTable">
            <table>
              <thead><tr><th>Год</th><th>Пациенты к концу года</th><th>Пациенто-месяцы</th><th>Курсы</th><th>Единицы терапии</th><th>Выручка</th></tr></thead>
              <tbody>
                {array(forecast.annual_schedule).map(object).map((year, i) => (
                  <tr key={i}>
                    <td>{str(year.calendar_year)}</td>
                    {["active_patients_year_end", "patient_months", "treatment_courses", "treatment_units", "gross_net_price_revenue"].map((k) => (
                      <td className="num" key={k} title={str(year[k])}>{formatted(year[k])}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Evidence label="Входные данные прогноза и происхождение" value={forecast.input_evidence} />
        </>
      )}
      {Object.entries(views).map(([owner, val]) => {
        const m = object(object(val).metrics)
        return (
          <div key={owner} className="mt-4">
            <h3>{owner === "izvarino" ? "Изварино Фарма" : owner === "manufacturing_partner" ? "Контрактный производитель" : owner}</h3>
            <Facts entries={{
              "Статус": str(object(val).status),
              "NPV": formatted(m.expected_npv),
              "Основа NPV": m.npv_basis === "probability_weighted_event_paths"
                ? "Ожидаемый NPV по заданным вероятностям событий"
                : m.npv_basis === "deterministic_cash_flows" ? "Детерминированные денежные потоки"
                  : "Вероятностная модель неполна",
              "Валюта": currency,
              "Поступления (PV)": formatted(m.expected_inflows_pv),
              "Расходы (PV)": formatted(m.expected_outflows_pv),
              ...(m.probabilistic_model_specified === true ? {
                "P(NPV > 0)": formatted(m.probability_positive_npv),
                "P10 / P50 / P90": [m.npv_p10, m.npv_p50, m.npv_p90].map(formatted).join(" / "),
                "Число вероятностных сценариев": formatted(m.scenario_count),
              } : {}),
            }} />
            <Evidence label="Показатели и допущения" value={val} />
          </div>
        )
      })}
      {missingParameters(r).length > 0 && (
        <section className="line mt-4">
          <h3>Неизвестные параметры · почему важны и где получить</h3>
          <p className="caption">Неизвестное не заменяется нулём. Пока обязательные значения отсутствуют, NPV соответствующего владельца остаётся недоступным.</p>
          <div className="scrollTable">
            <table>
              <thead><tr><th>Параметр</th><th>Почему влияет</th><th>Откуда получить</th><th>Какое решение может изменить</th></tr></thead>
              <tbody>{missingParameters(r).map((item) => (
                <tr key={item.path}><td>{item.path}</td><td>{item.reason}</td><td>{item.source}</td><td>{item.impact}</td></tr>
              ))}</tbody>
            </table>
          </div>
        </section>
      )}
      <Evidence label="Полный результат, финансовая модель и ограничения" value={r} />
    </>
  )
}
function routeFeasibilityStatus(item: Obj) {
  const statuses = Object.values(object(item.scenarios)).map((raw) => str(object(object(raw).feasibility).status, "unknown"))
  if (statuses.includes("blocked")) return "Заблокирован"
  if (statuses.includes("needs_evidence")) return "Нужны данные"
  if (statuses.length && statuses.every((status) => status === "reviewed_positive")) return "Проверен"
  return str(item.status)
}
function routeEvidenceSource(field: string) {
  if (field === "clinical_benefit") return "Клинические результаты, протокол и оценка клинической пользы для выбранного показания."
  if (field === "freedom_to_operate") return "Патентный поиск и письменное заключение юристов по FTO."
  if (field === "development_budget" || field === "development_capability") return "Утверждённый бюджет разработки, план ресурсов и технические компетенции."
  if (field === "territorial_rights" || field === "license_terms" || field === "acquisition_terms") return "Term sheet, договор, подтверждение цепочки прав и территориального объёма."
  if (field === "manufacturing_rights" || field === "site_qualification") return "Документы на производственные права, GMP-аудит и квалификация площадки."
  if (field === "transfer_requirements" || field === "contract_terms") return "План технологического трансфера, проект CMO-договора и коммерческое предложение."
  return "Первичный документ с датой, методом проверки и локатором."
}
function routeEvidenceWhy(field: string) {
  if (field === "clinical_benefit") return "Без подтверждённой клинической пользы инвестиционное сравнение преждевременно."
  if (field === "freedom_to_operate" || field.includes("rights") || field.includes("terms"))
    return "Пробел в правах может исключить маршрут или изменить стоимость и сроки сделки."
  if (field.includes("budget") || field.includes("capability") || field.includes("site") || field.includes("transfer"))
    return "Пробел влияет на реализуемость, сроки, CAPEX и потребность в финансировании."
  return "Параметр определяет допустимость маршрута и может изменить ранжирование."
}
function FinanceReport({ r }: { r: Obj }) {
  const schema = str(r.schema, "")
  if (schema === "pharmaradar.commercial.scenarios.v1") {
    return (
      <section>
        <h2>Три независимо подтверждённых финансовых сценария</h2>
        <p className="caption">Вероятности и веса не назначаются автоматически. Каждый пакет прошёл собственные две проверки.</p>
        {Object.entries(object(r.cases)).map(([name, raw]) => (
          <div className="line my-3" key={name}>
            <h3>{name === "pessimistic" ? "Пессимистичный" : name === "base" ? "Базовый" : "Оптимистичный"}</h3>
            <FinanceCase r={object(raw)} />
          </div>
        ))}
        <Evidence label="Границы сценарного анализа" value={{ weights: r.weights, decision_limit: r.decision_limit }} />
      </section>
    )
  }
  if (schema === "pharmaradar.commercial.route_comparison.v1") {
    const currency = str(object(r.basis).currency, "RUB")
    const routeNames: Record<string, string> = {
      development: "Разработка",
      licensing: "Лицензирование",
      localization: "Локализация",
      rights_acquisition: "Покупка прав",
      no_project: "Отказ / no-project",
    }
    const scenarioNames = ["pessimistic", "base", "optimistic"]
    const scenarioLabels: Record<string, string> = {
      pessimistic: "Пессимистичный",
      base: "Базовый",
      optimistic: "Оптимистичный",
    }
    const routes = object(r.routes)
    const refusal = object(r.refusal)
    const refusalValue = refusal.status === "scenario_assumption" ? refusal.expected_npv : null
    const refusalLabel = refusal.status === "scenario_assumption"
      ? "Условная база"
      : refusal.status === "not_modelled" ? "Не моделируется" : str(refusal.status)
    const routeChecks = Object.fromEntries(Object.entries(routes).map(([route, raw]) => {
      const item = object(raw)
      return [route, Object.fromEntries(Object.entries(object(item.scenarios)).map(([scenario, value]) => [
        scenario, object(value).feasibility,
      ]))]
    }))
    const decision = object(r.decision)
    const firstRoute = str(decision.first_route_to_study, "")
    const breakEven = object(decision.break_even)
    const scenarioPriority = object(decision.scenario_priority)
    const sensitivityDrivers = object(decision.sensitivity_drivers)
    const routeBlockers = object(decision.route_blockers)
    return (
      <section>
        <h2>NPV финансовых маршрутов · {currency}</h2>
        <p className="caption">Единая валюта и горизонт сравнения. NPV Изварино и контрактного производителя показаны раздельно; неизвестные значения — «н/д», не ноль.</p>
        <div className="scrollTable"><table>
          <thead><tr>
            <th>Маршрут</th><th>Реализуемость</th>
            {scenarioNames.flatMap((name) => [
              <th key={name + "-iz"}>{scenarioLabels[name]} · NPV Изварино</th>,
              <th key={name + "-partner"}>{scenarioLabels[name]} · NPV производителя</th>,
            ])}
          </tr></thead>
          <tbody>
            {["development", "licensing", "localization", "rights_acquisition"].map((route) => {
              const item = object(routes[route])
              const scenarios = object(item.scenarios)
              return <tr key={route}>
                <td>{routeNames[route]}</td><td>{routeFeasibilityStatus(item)}</td>
                {scenarioNames.flatMap((name) => {
                  const perspectives = object(object(scenarios[name]).perspectives)
                  return [
                    <td className="num" key={route + name + "iz"}>{money(object(perspectives.izvarino).expected_npv, currency)}</td>,
                    <td className="num" key={route + name + "partner"}>{money(object(perspectives.manufacturing_partner).expected_npv, currency)}</td>,
                  ]
                })}
              </tr>
            })}
            <tr>
              <td>Отказ от проекта · no-project baseline</td><td>{refusalLabel}</td>
              {scenarioNames.flatMap((name) => [
                <td className="num" key={"refusal-" + name}>{money(refusalValue, currency)}</td>,
                <td key={"refusal-partner-" + name}>н/д</td>,
              ])}
            </tr>
          </tbody>
        </table></div>
        <p className="caption mt-2">Отказ показывается как отдельная база, только если явно подтверждено отсутствие дополнительных обязательств. Нулевая база не предполагается автоматически.</p>
        <section className="line mt-4">
          <h3>Какой маршрут изучать первым</h3>
          {firstRoute ? (
            <p><strong>{routeNames[firstRoute] || firstRoute}</strong> · {money(decision.first_route_expected_npv, currency)}. {str(decision.first_route_reason)}</p>
          ) : (
            <p>{str(decision.first_route_reason, "Недостаточно сопоставимых полных маршрутов для приоритета.")}</p>
          )}
          <p className="caption">Приоритет строится по NPV Изварино в базовом сценарии. Это порядок дальнейшей проверки, а не автоматический выбор инвестиции. Денежные потоки производителя остаются отдельными.</p>
          <div className="scrollTable">
            <table>
              <thead><tr><th>Сценарий</th><th>Первый маршрут</th></tr></thead>
              <tbody>{scenarioNames.map((name) => {
                const route = str(scenarioPriority[name], "")
                return <tr key={name}><td>{scenarioLabels[name]}</td><td>{routeNames[route] || "Не определён"}</td></tr>
              })}</tbody>
            </table>
          </div>
          {r.conditional_policy==="pharmaradar.conditional_stress_grid.v1"&&<section className="notice my-4">
            <h3>Условный экономический приоритет · не подтверждение реализуемости</h3>
            <p>{str(r.conditional_notice)}</p>
            <div className="scrollTable"><table><thead><tr><th>Сценарий</th><th>Максимальный условный NPV</th><th>NPV Изварино</th><th>Блокеры</th></tr></thead><tbody>{scenarioNames.map(name=>{
              const first=object(object(object(decision.conditional_scenario_priority)[name]).first)
              return <tr key={name}><td>{scenarioLabels[name]}</td><td>{routeNames[str(first.route,"")]||"Не определён"}</td><td>{money(first.expected_npv,currency)}</td><td>{array(first.blockers).map(x=>String(x)).join("; ")||"—"}</td></tr>
            })}</tbody></table></div>
          </section>}
          <h3 className="mt-4">Цена и когорта безубыточности</h3>
          <p className="caption">Порог рассчитан по дисконтированным денежным потокам Изварино. Если COGS, роялти или постоянные затраты не внесены в ledger, порог является нижней оценкой, а не полной маржой.</p>
          <div className="scrollTable">
            <table>
              <thead><tr><th>Маршрут</th><th>Статус</th><th>Цена нетто для NPV = 0</th><th>Когорта для NPV = 0</th><th>Блокер / действие</th></tr></thead>
              <tbody>{Object.entries(breakEven).map(([route, raw]) => {
                const item = object(raw)
                const cohort = array(item.break_even_population_inputs).map((rawPopulation) => {
                  const population = object(rawPopulation)
                  return str(population.field) + ": " + formatted(population.break_even_value) + " " + str(population.unit)
                }).join("; ")
                const blockers = array(item.blockers).map((value) => String(value)).join("; ")
                const price = item.break_even_net_price_per_unit == null
                  ? "н/д"
                  : money(item.break_even_net_price_per_unit, currency) + " / " + str(item.price_unit)
                return <tr key={route}>
                  <td>{routeNames[route] || route}</td>
                  <td>{str(item.status)}</td>
                  <td className="num">{price}</td>
                  <td>{cohort || "н/д"}</td>
                  <td>{blockers || str(item.next_action)}</td>
                </tr>
              })}</tbody>
            </table>
          </div>
          <Evidence label="Параметры, меняющиеся между сценариями" value={sensitivityDrivers} />
          <Evidence label="Блокеры и действия по маршрутам" value={routeBlockers} />
        </section>
        {Object.entries(routes).some(([_, raw]) => Object.values(object(object(raw).scenarios)).some((scenario) => {
          const feasibility = object(object(scenario).feasibility)
          return array(feasibility.missing_evidence).length > 0 || array(feasibility.blocking_evidence).length > 0
        })) && (
          <section className="line mt-4">
            <h3>Пробелы по правам и реализуемости маршрутов</h3>
            <div className="scrollTable">
              <table>
                <thead><tr><th>Маршрут / сценарий</th><th>Параметр</th><th>Почему влияет</th><th>Откуда получить</th><th>Какое решение меняет</th></tr></thead>
                <tbody>
                  {Object.entries(routes).flatMap(([route, raw]) => Object.entries(object(object(raw).scenarios)).flatMap(([scenario, value]) => {
                    const feasibility = object(object(value).feasibility)
                    return [...array(feasibility.missing_evidence), ...array(feasibility.blocking_evidence)].map((field) => (
                      <tr key={route + scenario + String(field)}>
                        <td>{(routeNames[route] || route) + " · " + scenario}</td>
                        <td>{String(field)}</td>
                        <td>{routeEvidenceWhy(String(field))}</td>
                        <td>{routeEvidenceSource(String(field))}</td>
                        <td>Маршрут может быть исключён из ранжирования или потребовать пересмотра договора, бюджета и срока запуска.</td>
                      </tr>
                    ))
                  }))}
                </tbody>
              </table>
            </div>
          </section>
        )}
        <Evidence label="Проверка прав и реализуемости по каждому маршруту и сценарию" value={routeChecks} />
        <Evidence label="Сопоставимость и ранжирование отдельно по владельцам" value={r.rankings} />
        <Evidence label="Следующее действие и условие пересмотра" value={r.decision} />
        {Object.entries(object(r.calculations)).map(([route, raw]) => (
          <Fold key={route} label={"Подробный расчёт · " + (routeNames[route] || route)}><FinanceReport r={object(raw)} /></Fold>
        ))}
        <Evidence label="Ограничения" value={r.limitations} />
      </section>
    )
  }
  return <FinanceCase r={r} />
}
function ConditionalRouteDraft({text}: {text:string}) {
  let packet: Obj
  try {packet=object(JSON.parse(text))} catch {return null}
  const routes: Record<string,string>={development:"Разработка",licensing:"Лицензирование",localization:"Локализация",rights_acquisition:"Покупка прав"}
  const scenarios: Record<string,string>={pessimistic:"Пессимистичный",base:"Базовый",optimistic:"Оптимистичный"}
  if(packet.status==="blocked"){
    const readiness=object(packet.readiness)
    const blockers=array(packet.blockers).length?array(packet.blockers):array(readiness.calculation_blockers)
    return <section aria-label="Блокировка финансового расчёта" role="alert" className="notice warn my-4">
      <h2>Финансовый расчёт заблокирован</h2>
      <p>{str(readiness.reason)||str(packet.conditional_notice)||"Не все обязательные сценарные входы пригодны для расчёта."}</p>
      {blockers.length>0?<ul>{blockers.map((raw,index)=>{
        const item=object(raw), route=str(item.route), scenario=str(item.scenario)
        const label=[route?(routes[route]||route):"",scenario?(scenarios[scenario]||scenario):"",str(item.field),str(item.reason)].filter(Boolean).join(" · ")
        return <li key={index}>{label}</li>
      })}</ul>:<p>Проверь обязательные численные входы, их единицы, основания и статус пригодности.</p>}
    </section>
  }
  if(packet.conditional_policy!=="pharmaradar.conditional_stress_grid.v1")return null
  const labels: Record<string,string>={existing_eligible:"Исходная условная когорта",new_eligible_annual:"Новые пациенты в год",eligible_episodes_annual:"Эпизоды в год",eligible_due_annual:"Курсы в год",access_fraction:"Доступ",share_fraction:"Доля назначений",units_per_month:"Модельных упаковок в месяц / за курс",duration_months:"Месяцев",monthly_discontinuation_fraction:"Прекращение терапии в месяц",net_price_per_unit:"Цена нетто модельной упаковки, ₽",variable_cost_per_unit:"Переменные затраты на единицу, ₽",royalty_fraction:"Роялти",fixed_annual_cost:"Постоянные затраты в год, ₽",base_year:"Первый год лечения",horizon_years:"Горизонт (индексы 0…N)"}
  return <section aria-label="Условный пакет четырёх маршрутов" className="my-4">
    <h2>Условный пакет четырёх маршрутов · три сценария</h2>
    <p className="notice warn">{str(packet.conditional_notice)}</p>
    <p>Проверь входы всех 12 пакетов и перечни денежных потоков. Источники, исходные пробелы и условные числа не смешиваются. Для редактирования исходных финансовых входов вернись к последнему пакету досье и сформируй сценарии заново.</p>
    {Object.entries(object(packet.routes)).map(([route,option])=><details className="line my-2" key={route}>
      <summary><strong>{routes[route]||route}</strong></summary>
      {Object.entries(object(object(option).cases)).map(([name,raw])=>{
        const item=object(raw), candidate=object(item.candidate), model=object(item.cashflow_model)
        const inputs=object(object(item.patient_forecast).inputs)
        return <details key={name} className="line my-2"><summary>{scenarios[name]||name}</summary>
          <p>Тип спроса: {str(object(candidate.review_decisions).kind)} · {str(object(item.integration).treatment_unit)}</p>
          <div className="scrollTable"><table><thead><tr><th>Параметр</th><th>Значение</th><th>Статус</th><th>Уверенность</th><th>Основание</th></tr></thead><tbody>
            {Object.entries(inputs).map(([field,value])=>{const row=object(value);return <tr key={field}><th scope="row">{labels[field]||field}</th><td>{formatted(row.value)}</td><td>{term(row.status)}</td><td>{confidenceLabel(row.confidence)}</td><td>{str(row.assumption||row.method)}{row.source!=null&&<Evidence label="Источник" value={row.source}/>}</td></tr>})}
          </tbody></table></div>
          <Evidence label="Дисконтирование и вероятность запуска (условные)" value={{discount_rate:model.discount_rate,events:model.events}}/>
          <div className="scrollTable"><table><thead><tr><th>Год модели</th><th>Владелец</th><th>Категория</th><th>Направление</th><th>Сумма, ₽</th><th>Основание</th></tr></thead><tbody>
            {array(model.cash_flows).map(rawFlow=>{const flow=object(rawFlow), amount=object(flow.amount);return <tr key={str(flow.id)}><td>{str(flow.year)}</td><td>{str(flow.owner)}</td><td>{str(flow.category)}</td><td>{str(flow.direction)}</td><td>{formatted(amount.value)}</td><td>{str(amount.assumption)}</td></tr>})}
          </tbody></table></div>
          <p className="caption">Денежные потоки продаж будут добавлены существующим движком из прогноза. Никакие права на маршрут не подтверждены этой сеткой.</p>
        </details>
      })}
    </details>)}
  </section>
}

function readPayload(text: string): { payload: string; operation: string; label: string } {
  let parsed: unknown
  try {
    parsed = JSON.parse(text)
  } catch {
    // Preserve malformed input too: the server owns final JSON/schema validation
    // and can return a line/column diagnostic against the exact uploaded bytes.
    return { payload: text, operation: "", label: "JSON-документ" }
  }
  const payload = object(parsed)
  const schema = str(payload.schema, "")
  if (schema === "pharmaradar.commercial.scenarios.v1")
    return { payload: text, operation: "scenarios", label: "Три финансовых сценария" }
  if (schema === "pharmaradar.commercial.route_comparison.v1")
    return { payload: text, operation: "route-comparison", label: "Сравнение маршрутов" }
  const candidate = object(payload.candidate)
  return { payload: text, operation: "", label: candidate.label ? str(candidate.label) + " · " + str(candidate.indication) : "JSON-документ" }
}

export function Commerce({ text, setText }: { text: string; setText: (s: string) => void }) {
  const tab = Number(params().tab) || 0
  const draft = useJob("draft"),
    review = useJob("review"),
    finance = useJob("finance"),
    demo = useJob("finance-demo")
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  const [financeDirty, setFinanceDirty] = useState(false)
  const [submittedFinance, setSubmittedFinance] = useState<string>()
  const [hashes, setHashes] = useState<Obj>()
  const [demoProfile, setDemoProfile] = useState(false)
  useEffect(() => {
    let active = true
    request<Obj>("status").then((status) => {
      if (active) setDemoProfile(status.demo_profile === true)
    }).catch(() => {
      if (active) setDemoProfile(false)
    })
    return () => { active = false }
  }, [])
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
      const request = readPayload(text)
      if (hash) {
        if (request.operation) {
          throw new Error("Для сценариев вычисли хеши каждого полного пакета отдельно, затем загрузи envelope.")
        }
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
      finance.submit("Расчёт · " + request.label, {
        kind: "finance",
        query: "",
        operation: request.operation,
        payload: request.payload,
        demo_profile: demoProfile,
      })
    })
  const generateRouteDraft = () => run(async () => {
    if (financeDirty) throw new Error("Примени или отмени финансовые предпосылки.")
    const packet = JSON.parse(text)
    if (!confirm("Сформировать 12 условных пакетов? Непроверенные величины будут помечены как сценарная сетка низкой уверенности. Исходный пакет можно открыть заново.")) return
    const result = await request<Obj>("finance-route-draft","POST",packet)
    edit(JSON.stringify(result,null,2))
  })
  let editorPacket: Obj = {}
  try {editorPacket=object(JSON.parse(text))} catch { /* server owns validation */ }
  const canGenerateRouteDraft=!!object(object(object(editorPacket.candidate).research_context).auto_finance_intake).schema && !demoProfile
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
            <details>
              <summary>Уточнить показание и протокол</summary>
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
              <Draft key={id} r={r} id={id} disabled={busy || review.busy} prepare={prepare}/>
              <div className="actions my-2"><XlsxDownload id={id}/></div>
              {array(r.sources).some(x=>!!object(x).error) && <button className="btn my-3" disabled={busy} type="button"
                onClick={()=>draft.submit(str(r.molecule), {kind:"commercial",query:object(r.identity_resolution).query,
                    indication:r.requested_indication,nct:r.requested_nct,live:true,operation:"retry-missing"})}>
                Повторить неудавшиеся сетевые запросы</button>}
            </>}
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
          <div className="between mt-4">
            <h2>Финансовая модель и маршруты</h2>
            {demoProfile && <span className="badge warn">Изолированный демопрофиль</span>}
          </div>
          {demoProfile && (
            <>
              <div className="notice my-3">
                <strong>Демопрофиль · условные данные</strong>
                <p className="caption">Все суммы, когорты, источники и отметки проверки искусственные. Сервер разрешает демоподтверждения только при наличии локального маркера профиля; в рабочем профиле они недействительны.</p>
                <button className="btn primary mt-2" type="button" disabled={demo.busy || busy} onClick={() => demo.submit("Загрузка финансового примера", {
                  kind: "finance", query: "", operation: "demo-package", demo_profile: true,
                })}>Загрузить пример</button>
              </div>
              <Progress state={demo}>{(_, id) => <DemoPackageLoader id={id} onLoad={edit} />}</Progress>
            </>
          )}
          <RouteGuide />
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
            <li>
              Для трёх сценариев используй автоматическую подготовку из досье или загрузи envelope <code>pharmaradar.commercial.scenarios.v1</code> с тремя полными
              независимо подтверждёнными пакетами. Для разработки, лицензирования, локализации и покупки прав используй
              <code> pharmaradar.commercial.route_comparison.v1</code>; отказ от проекта передаётся отдельным no-project baseline. Веса и автоматический выбор маршрута не назначаются.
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
          <textarea
            aria-label="Пакет проверки"
            className="input h-72 font-mono text-sm"
            placeholder="JSON пакета для проверки"
            spellCheck={false}
            value={text}
            disabled={busy || financeDirty || finance.busy}
            onChange={(e) => edit(e.target.value)}
          />
          <FinanceInputs text={text} disabled={busy || finance.busy} onDirty={setFinanceDirty} apply={packet => edit(JSON.stringify(packet, null, 2))} />
          {canGenerateRouteDraft&&<div className="actions my-3"><button className="btn primary" disabled={busy||finance.busy||financeDirty} onClick={()=>void generateRouteDraft()}>Подготовить три сценария и четыре маршрута</button></div>}
          <ConditionalRouteDraft text={text}/>
          <ReviewForms text={text} disabled={busy || finance.busy || financeDirty} submit={(gate, record) => void run(async () => {
            const packet = JSON.parse(text)
            const result = await request<Obj>("review-approval", "POST", { packet, gate, record })
            edit(JSON.stringify(result, null, 2))
          })} />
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
          ) : <Progress state={finance}>{(r, id) => <><FinanceReport r={r} /><div className="actions my-3"><XlsxDownload id={id}/></div></>}</Progress>}
        </>
      )}
    </section>
  )
}
