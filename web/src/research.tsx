import { useState } from "react"
import { BookOpen, ShieldCheck, Search, ArrowRight } from "lucide-react"
import {
  Facts,
  Tabs,
  External,
  Empty,
  Result,
  Find,
  link,
  date,
  object,
  array,
  number,
  params,
  str,
  update,
  useData,
} from "./shared"
import { Evidence, Tree, term, Fold } from "./evidence"
import { Warnings } from "./commerce"
import { useJob, Progress } from "./jobs"
import type { Source, Obj } from "./types"
import type { Status } from "./settings"
import { SourceActions } from "./manager"
import { Pager, path, useDelayed } from "./shared"
import type { Page } from "./types"

const countries: Record<string, string> = { RU: "Россия", US: "США", JP: "Япония", CN: "Китай" }
const sourceStatusLabels: Record<string, string> = {
  found: "Найдены сведения",
  found_metadata_only: "Найдены только метаданные",
  not_found_in_checked_search: "В проверенном поиске совпадений нет",
  needs_manual_review: "Требуется проверка",
  source_unavailable: "Источник недоступен",
  partial: "Частичный охват",
}
const sourceStatusLabel = (value: unknown) => {
  const key = str(value, "")
  return sourceStatusLabels[key] || (key ? term(key) : "Требуется проверка")
}
function SourceStatusSummary({ page }: { page: Obj }) {
  const counts = object(page.source_status_counts)
  const statuses = Object.entries(counts).filter(([, count]) => Number(count) > 0)
  const receipts = array(object(page.discovery).sources)
    .map(object)
    .filter((receipt) => str(receipt.status, "") !== "not_requested")
  if (!statuses.length && !receipts.length) return null
  return (
    <div className="my-3">
      <h3>Статусы источников</h3>
      {!!statuses.length && <div className="actions">
        {statuses.map(([status, count]) => (
          <span className="badge" key={status}>{sourceStatusLabel(status)} · {str(count, "0")}</span>
        ))}
      </div>}
      {!!receipts.length && <details className="line">
        <summary>Проверки источников · {receipts.length}</summary>
        {receipts.map((receipt, i) => {
          const details = [
            typeof receipt.checked === "number" ? `Проверено: ${receipt.checked}` : null,
            typeof receipt.matched === "number" ? `Совпадений: ${receipt.matched}` : null,
            str(receipt.reason, "") || null,
          ].filter(Boolean).join(" · ")
          return <div className="line" key={`${str(receipt.source, "source")}-${i}`}>
            <div className="actions">
              <strong>{str(receipt.source)}</strong>
              <span className="badge">{sourceStatusLabel(receipt.status)}</span>
            </div>
            {!!details && <p className="caption">{details}</p>}
          </div>
        })}
      </details>}
    </div>
  )
}
function Group({ title, rows }: { title: string; rows: Obj[] }) {
  const [limit,setLimit]=useState(12)
  if (!rows.length) return null
  const sorted=rows.slice().sort((a,b)=>Number(!!b.original)-Number(!!a.original))
  return (
    <div className="my-4">
      <h3>
        {title} · {rows.length}
      </h3>
      {sorted.slice(0,limit).map((v, i) => (
        <div className="line" key={i}>
          <div className="actions">
            <strong>{str(v.original || v.name || array(v.inns).join(", ") || "Назначение требует разбора")}</strong>
            {v.polarity === "negative" && <span className="badge danger">Не рекомендовано</span>}
            {v.source_status === "source_unavailable" && <span className="badge warn">Источник недоступен</span>}
            {!!v.source_url && (
              <External url={str(v.source_url)}>Документ {str(object(v.timing).edition, "")}</External>
            )}
          </div>
          {!!(v.statement || v.fragment || v.excerpt) && <p className="my-1">{str(v.statement || v.fragment || v.excerpt)}</p>}
          <p className="caption">{[
            str(v.section, "Раздел не указан"),
            object(v.locator).pdf_page ? `Страница ${str(object(v.locator).pdf_page)}` : null,
            typeof v.strength === "string" ? v.strength : object(v.strength).uur ? `УУР ${str(object(v.strength).uur)}` : null,
          ].filter(Boolean).join(" · ")}</p>
          {array(v.catalog_links).map(object).map((a,j)=>!!a.molecule_id && <a key={j} className="inline-link mr-2" href={link("molecule",{id:str(a.molecule_id)})}>{str(a.name)}{a.basis==="transliteration_candidate" ? " · кандидат" : ""}</a>)}
          <Evidence label="Когорта, основания и история включения" value={v} />
        </div>
      ))}
      {rows.length>limit && <button className="btn" onClick={()=>setLimit(limit+24)}>Показать ещё · осталось {rows.length-limit}</button>}
    </div>
  )
}
function TherapyReport({ r, select }: { r: Obj; select: (id: string) => void }) {
  const [index, set] = useState(0)
  const resolution = object(r.resolution)
  const disease = object(resolution.selected)
  const pages = array(r.countries).map(object)
  const page = pages[index]
  const recs = array(page?.recommendations).map(object)
  const coverage = object(page?.guideline_coverage)
  const evidence = array(page?.guideline_evidence).map(object)
  const checked = evidence.filter(v => v.review_status === "source_checked_needs_clinical_review")
  const population = object(r.population_context)
  const literature = object(population.literature)
  return (
    <>
      <Warnings report={r} />
      {!resolution.selected ? (
        <>
          <p className="notice warn">
            {resolution.status === "ambiguous"
              ? "Есть несколько совпадений. Выбери заболевание."
              : "Не удалось установить заболевание. Уточни название или код и проверь доступность справочников."}
          </p>
          {array(resolution.candidates)
            .map(object)
            .map((c, i) => (
              <button key={i} className="resultLink" onClick={() => select(str(c.id))}>
                {str(c.code || array(c.codes).join(", "))} · {str(c.name_ru || c.name_en)}
                <ArrowRight size={16} />
              </button>
            ))}
        </>
      ) : (
        <>
          <h2>
            {str(disease.code)} · {str(disease.name_ru || disease.name_en)}
          </h2>
          {!!resolution.scope_warning && (
            <p className="notice warn mt-2">
              Проверь применимость к подтипу заболевания. Сведения могут относиться ко всей группе.
            </p>
          )}
          <Tabs
            labels={pages.map((p) => countries[str(p.country)] || str(p.country))}
            active={index}
            select={set}
          />
          {page && (
            <div key={index} className="tree">
              <span className="badge">{term(page.status)}</span>
              <span className="badge ml-2">Проверенные записи · {str(coverage.indexed_reviewed ?? recs.filter(r=>r.review_status==="indexed_verified").length)}</span>
              <span className="badge ml-2">Инструкции · {str(coverage.regulatory_label_evidence ?? array(page.therapy_evidence).length)}</span>
              <p className="caption mt-2">{number(array(page.documents).length)} документов · {str(r.updated,"").slice(0,10)} {r.mode==="personal_cache" && "· сохранённая карта"}</p>
              {typeof page.scope==="string" && <p className="caption">{page.scope}</p>}
              {typeof page.gap_reason==="string" && <p className="caption">{page.gap_reason}</p>}
              <SourceStatusSummary page={page} />
              {typeof page.guideline_gap_reason==="string" && page.guideline_gap_reason !== page.gap_reason && <p className="caption">{page.guideline_gap_reason}</p>}
              {array(object(page.discovery).sources).map(object).some(x=>x.grls===false) &&
                <p className="notice warn">Для распознавания российских МНН в тексте загрузи выгрузку ГРЛС в разделе «Источники».</p>}
              {typeof r.language_warning==="string" && <p className="notice warn">{r.language_warning}</p>}
              <p className="caption my-2">
                Карта неполная. Отсутствие записи не означает, что терапию не применяют. Извлечение из инструкции
                само по себе не подтверждает действующую регистрацию.
              </p>
              <Group
                title="Проверенные записи рекомендаций"
                rows={recs.filter((v) => v.review_status === "indexed_verified")}
              />
              <Group
                title="Показания из инструкций · нужна проверка"
                rows={array(page.therapy_evidence).map(object)}
              />
              <Group title="Сверено с источником · нужна клиническая проверка" rows={checked} />
              <Group
                title="Извлечённые сведения и расшифровки · нужна проверка"
                rows={[
                  ...recs.filter((v) => v.review_status !== "indexed_verified"),
                  ...evidence.filter(v => v.review_status !== "source_checked_needs_clinical_review"),
                  ...array(page.modality_evidence).map(object),
                ]}
              />
              {!!array(page.related_document_evidence).length && <details className="line" open>
                <summary>Разделы документов по нескольким кодам · {number(array(page.related_document_evidence).length)}</summary>
                <Group title="Применимость к выбранному коду требует проверки" rows={array(page.related_document_evidence).map(object)}/>
              </details>}
              {!!array(page.guideline_candidates).length && <details className="line"><summary>Другие извлечённые разделы · {number(array(page.guideline_candidates).length)}</summary>
                <Group title="Не классифицированы" rows={array(page.guideline_candidates).map(object)}/>
              </details>}
              <details className="line" open={!recs.length}>
                <summary>Найденные документы</summary>
                {array(page.documents).map(object).map((d,i)=><div className="line" key={i}>
                  <External url={str(d.url)}>{str(d.title || d.organization || d.id)}</External>
                  <p className="caption">{str(d.edition)} · {term(d.status)} {str(object(d.official_pdf_check).reason,"")}</p>
                  <Evidence label="Редакция и проверка документа" value={d}/>
                </div>)}
              </details>
              <Evidence label="Документы, кандидаты и границы поиска" value={page} />
            </div>
          )}
          {!!population.literature && <div className="my-4">
            <h3>Популяционные данные</h3>
            <Evidence label={`Когортные публикации Europe PMC · ${array(literature.documents).length} · ${term(literature.status)}`} value={literature} />
            <Evidence label={`Справочные наблюдения из публикаций · ${array(population.reference_observations).length}`} value={population.reference_observations} />
            <Evidence label={`Официальная статистика · ${array(population.official_statistics).length}`} value={population.official_statistics} />
          </div>}
        </>
      )}
      <Evidence label="Идентификация заболевания" value={resolution} />
      <Evidence label="Запросы, даты и ошибки источников" value={r.sources}/>
    </>
  )
}
export function Therapy({ status }: { status?: Status }) {
  const state = useJob("therapy")
  const [live, setLive] = useState(false)
  const [full,setFull]=useState(false)
  const [verify, setVerify]=useState(false)
  const q = params().q || ""
  function submit(query: string, selection?: string) {
    state.submit(query, { kind: "therapy", query, selection, live, icd_consent: live, full_text:full,operation:verify ? "check-documents" : "" })
  }
  return (
    <section className="dossier">
      <h1>Нозологии</h1>
      <p className="muted mt-2 mb-6">
        Карта терапии разделяет проверенные записи, показания из инструкций и сведения, ожидающие клинической
        проверки.
      </p>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          submit(q.trim())
        }}
      >
        <div className="actions">
          <div className="grow basis-64">
            <Find placeholder="Название заболевания или код МКБ-10" value={q} onChange={(q) => update({ q })} />
          </div>
          <button
            className="btn primary"
            disabled={!q.trim() || state.busy}
          >
            Открыть карту
          </button>
        </div>
        <label className="row mt-3 items-start">
          <input type="checkbox" className="mt-1" checked={live} onChange={(e) => setLive(e.target.checked)} />
          <span>
            У меня есть право использовать справочники МКБ-10 ВОЗ (2019) и НСИ. Разрешаю загрузить их и обратиться
            к внешним источникам для личного исследования.
          </span>
        </label>
        {live && <details className="mt-2"><summary>Дополнительные проверки</summary>
          <label className="row my-2"><input type="checkbox" checked={full} onChange={e=>setFull(e.target.checked)}/>Разрешаю загрузку открытых полных текстов рекомендаций в этом поиске</label>
          <label className="row my-2"><input type="checkbox" checked={verify} onChange={e=>setVerify(e.target.checked)}/>Проверить адреса исходного индекса</label>
        </details>}
        {!live && (
          <p className="caption mt-2">
            {status?.reviewed_index === false
              ? "Карта будет собрана из локальных документов. Для поиска в сети нужно согласие."
              : "Без согласия поиск ограничен локальным индексом."}
          </p>
        )}
        {q.trim() && (
          <a href={link("studies", { condition: q.trim() })} className="inline-link inline-block mt-4">
            Найти в показаниях локальных протоколов
          </a>
        )}
      </form>
      <Progress state={state}>
        {(r, id) => <><TherapyReport key={id} r={r} select={(id) => submit(state.task!.title, id)} />
          {live && <button type="button" className="btn" onClick={()=>submit(state.task!.title,str(object(object(r.resolution).selected).id,"")||undefined)}>Повторить с кешем успешных запросов</button>}</>}
      </Progress>
    </section>
  )
}

export function Registry() {
  const state = useData<Source[]>("sources")
  const [q, set] = useState("")
  return (
    <>
      <Find placeholder="Название или категория источника" value={q} onChange={set} />
      <Result state={state}>
        {(sources) => {
          const items = sources.filter((s) =>
            (s.name + " " + s.category + " " + s.id).toLowerCase().includes(q.toLowerCase()),
          )
          return !items.length ? (
            <Empty>Источник не найден.</Empty>
          ) : (
            items.map((s) => (
              <article key={s.id} className="line">
                <div className="between flex-wrap">
                  <h3>{s.name}</h3>
                  <span className="badge">{s.category}</span>
                </div>
                <p className="my-1">{s.coverage}</p>
                <p className="caption">{s.access}</p>
                <div className="actions mt-2 caption">
                  <External url={s.url}>Первоисточник</External>
                  {s.url !== s.terms_url && <External url={s.terms_url}>Условия</External>}
                  {s.credentials?.length > 0 && (
                    <a className="inline-link" href="#settings?tab=2">
                      Настроить ключ
                    </a>
                  )}
                </div>
                <Fold label="Использование и распространение">
                  <Facts
                    entries={{
                      "Дата проверки условий": date(s.checked_at),
                      Распространение: s.redistribution,
                      "Коммерческое использование": s.commercial,
                    }}
                  />
                </Fold>
                <SourceActions s={s} />
              </article>
            ))
          )
        }}
      </Result>
    </>
  )
}
function Literature() {
  const state = useJob("literature")
  const q = params().q || ""
  return (
    <>
      <p className="muted mb-4">Запрос отправляется в Europe PMC. Полные тексты статей не загружаются.</p>
      <form
        className="actions"
        onSubmit={(e) => {
          e.preventDefault()
          state.submit(q.trim(), { kind: "literature", live: true, query: q.trim() })
        }}
      >
        <div className="grow basis-64">
          <Find placeholder="Тема, молекула, NCT или DOI" value={q} onChange={(q) => update({ q })} />
        </div>
        <button className="btn primary" disabled={!q.trim() || state.busy}>
          <Search size={16} />
          Найти
        </button>
      </form>
      <Progress state={state}>
        {(r) => {
          const record = object(r.record)
          const items = array(object(record.resultList).result).map(object)
          return (
            <>
              <Evidence label="Происхождение" value={r.source} />
              {record.hitCount == null ? (
                <Tree value={record} />
              ) : (
                <p className="caption">
                  Показано {items.length} из {number(Number(record.hitCount))} совпадений
                </p>
              )}
              {items.map((item, i) => (
                <article key={i} className="line">
                  <h3>{str(item.title)}</h3>
                  <p className="caption mt-1 mb-2">
                    {[item.authorString, item.journalTitle, item.pubYear].filter(Boolean).join(" · ")}
                  </p>
                  <External
                    url={
                      "https://europepmc.org/article/" +
                      encodeURIComponent(str(item.source)) +
                      "/" +
                      encodeURIComponent(str(item.id))
                    }
                  >
                    Запись Europe PMC
                  </External>
                  <Evidence label="Сведения о публикации" value={item} />
                </article>
              ))}
            </>
          )
        }}
      </Progress>
    </>
  )
}
function Library() {
  const { q = "", source = "", offset = "0" } = params()
  const deferred = useDelayed(q)
  const sources = useData<Source[]>("sources")
  const state = useData<
    Page<{ id: string; date: string; source: string; title: string; url?: string; record: Obj }>
  >(path("library", { q: deferred, source, offset, limit: 30 }))
  return (
    <>
      <div className="actions">
        <div className="grow basis-64">
          <Find placeholder="Поиск в локальной библиотеке" value={q} onChange={(q) => update({ q, offset: 0 })} />
        </div>
        <Result state={sources}>
          {(items) => (
            <select
              aria-label="Источник"
              className="input w-auto max-w-62"
              value={source}
              onChange={(e) => update({ source: e.target.value, offset: 0 })}
            >
              <option value="">Все источники</option>
              {items.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          )}
        </Result>
      </div>
      <Result state={state}>
        {(r) => (
          <>
            {!r.items.length && (
              <Empty>Записей нет. Проверь запрос или загрузи документы на вкладке «Реестр».</Empty>
            )}
            {r.items.map((item, i) => (
              <article className="line" key={i}>
                <h3>{item.title}</h3>
                <p className="caption my-1">
                  {item.source} · {item.id} · {date(item.date)}
                </p>
                <External url={item.url}>Первоисточник</External>
                <Evidence label="Сохранённые сведения" value={item.record} />
              </article>
            ))}
            {!!r.total && (
              <Pager total={r.total} offset={Number(offset)} limit={30} change={(offset) => update({ offset })} />
            )}
          </>
        )}
      </Result>
    </>
  )
}
export function Sources() {
  const check = useJob("coverage")
  const active = Number(params().tab) || 0
  return (
    <div className="dossier">
      <div className="between">
        <h1>Источники</h1>
        <a className="btn" href="#settings">
          <BookOpen size={16} />
          Управление
        </a>
      </div>
      <Tabs
        labels={["Реестр", "Публикации", "Локальная библиотека"]}
        active={active}
        select={(tab) => update({ tab })}
      />
      {active===2 && <section className="line">
        <button className="btn" disabled={check.busy} onClick={()=>check.submit("Сверка источников",{kind:"coverage"})}>Сверить библиотеку с каталогом</button>
        <p className="caption my-2">Учитываются однозначные названия, упоминания NCT и кандидаты по транслитерации. Упоминание исследования само по себе не подтверждает связь с конкретным препаратом. Остальные записи сохраняются в библиотеке. Привязка по МКБ-10 выполняется отдельно на карте терапии.</p>
        <Progress state={check}>{r=><><p>{str(r.catalog,"Сначала собери каталог")}</p>
          <table><thead><tr><th>Источник</th><th>Записей</th><th>Есть связь</th><th>Без связи</th></tr></thead>
            <tbody>{array(r.sources).map(object).map((s,i)=><tr key={i}><td>{str(s.name)}</td><td>{str(s.total)}</td><td>{str(s.linked)}</td><td>{str(s.remaining)}</td></tr>)}</tbody></table></>}</Progress>
      </section>}
      {active === 0 ? (
        <>
          <p className="notice mb-4">
            <ShieldCheck size={17} />
            Лицензия кода не распространяется на сторонние данные. Для загрузки, анализа и передачи записи
            действуют условия её источника.
          </p>
          <Registry />
        </>
      ) : active === 1 ? (
        <Literature />
      ) : (
        <Library />
      )}
    </div>
  )
}
