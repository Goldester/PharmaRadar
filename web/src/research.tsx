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
function Group({ title, rows }: { title: string; rows: Obj[] }) {
  return (
    <div className="my-4">
      <h3>
        {title} · {rows.length}
      </h3>
      {!rows.length && <p className="caption mt-1">В проверенных источниках сведений нет.</p>}
      {rows.map((v, i) => (
        <div className="line" key={i}>
          <div className="actions">
            <strong>{str(v.original || v.name || array(v.inns).join(", ") || v.doc_id)}</strong>
            {v.polarity === "negative" && <span className="badge danger">Не рекомендовано</span>}
            {v.source_status === "source_unavailable" && <span className="badge warn">Источник недоступен</span>}
            {!!v.source_url && (
              <External url={str(v.source_url)}>Документ {str(object(v.timing).edition, "")}</External>
            )}
          </div>
          <p className="my-1">{str(v.statement || v.excerpt, "")}</p>
          <Evidence label="Когорта, основания и история включения" value={v} />
        </div>
      ))}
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
              <Group
                title="Автоматически извлечённые сведения · нужна проверка"
                rows={[
                  ...recs.filter((v) => v.review_status !== "indexed_verified"),
                  ...array(page.guideline_evidence).map(object),
                  ...array(page.modality_evidence).map(object),
                ]}
              />
              <Evidence label="Документы, кандидаты и границы поиска" value={page} />
            </div>
          )}
        </>
      )}
      <Evidence label="Идентификация заболевания" value={resolution} />
    </>
  )
}
export function Therapy({ status }: { status?: Status }) {
  const state = useJob("therapy")
  const [live, setLive] = useState(false)
  const q = params().q || ""
  function submit(query: string, selection?: string) {
    state.submit(query, { kind: "therapy", query, selection, live, icd_consent: live })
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
            disabled={!q.trim() || state.busy || (!live && status?.reviewed_index === false)}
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
        {!live && (
          <p className="caption mt-2">
            {status?.reviewed_index === false
              ? "Локальный индекс не установлен. Для внешнего поиска требуется согласие."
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
        {(r, id) => <TherapyReport key={id} r={r} select={(id) => submit(state.task!.title, id)} />}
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
