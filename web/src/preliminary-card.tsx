import {useEffect,useState} from 'react'
import {api} from './shared'
type Row = {group:string;field:string;value:unknown;unit:string|null;status:string;dates:string;links:string;reason:unknown;path:string;context:string}
type Card = {index:number;indication?:string;rows:Row[]}
type Projection = {molecule?:string;test_fixture?:boolean;diagnostic?:boolean;cards:Card[]}
type PrepareDefinition = (query:string,indication:string,payload:Record<string,unknown>)=>void
const show=(value:unknown)=>value===null||value===undefined?'Не установлено':typeof value==='object'?JSON.stringify(value):String(value)
const criteria = [
  ['age','Возраст'],
  ['subtype','Подтип / биомаркер'],
  ['severity','Тяжесть'],
  ['treatment_line','Линия терапии'],
  ['contraindications','Противопоказания'],
] as const
const checks = [
  ['source_checked','Исходный документ и локатор проверены'],
  ['identity_confirmed','Молекула / МНН сверены'],
  ['indication_match_confirmed','Источник относится к выбранному показанию'],
  ['national_ru_scope_confirmed','Территория РФ подтверждена источником'],
  ['clinical_scope_confirmed','Это клиническая пригодность, а не доступ или доля назначений'],
  ['criteria_source_defined','Все пять критериев явно подтверждены источником'],
] as const
const units:Record<string,string> = {
  eligible_prevalent_patients:'patients',
  eligible_new_starts:'patients_per_year',
  eligible_episodes:'episodes_per_year',
  eligible_courses:'courses_per_year',
}
function asRecord(value:unknown):Record<string,unknown>{
  return value&&typeof value==='object'&&!Array.isArray(value)?value as Record<string,unknown>:{}
}
function DefinitionForm({row,molecule,indication,disabled,prepare}:{
  row:Row;molecule:string;indication:string;disabled:boolean;prepare:PrepareDefinition
}) {
  let draft:Record<string,unknown>={}
  try {draft=typeof row.value==='string'?asRecord(JSON.parse(row.value)):asRecord(row.value)} catch {}
  const source=asRecord(draft.source), criteriaDraft=asRecord(draft.criteria)
  return <details className="line my-3">
    <summary>Подготовить определение целевой популяции</summary>
    <p className="caption my-2">Заполняет эксперт по первичному источнику. Значения из возраста участников NCT, текста поиска или другой страны не подставляются автоматически.</p>
    <form aria-label="Определение целевой когорты" onSubmit={event=>{
      event.preventDefault()
      const data=new FormData(event.currentTarget)
      const metric=String(data.get('metric')||'')
      const sourceRecord:Record<string,unknown>={url:String(data.get('source_url')||''),locator:String(data.get('source_locator')||'')}
      const sourceSha=String(data.get('source_sha256')||'').trim()
      if(sourceSha)sourceRecord.sha256=sourceSha
      const payload:Record<string,unknown>={
        schema:'pharmaradar.commercial.target_definition_review.v1',
        inn:String(data.get('inn')||''),
        indication,
        territory:'RU',
        period:String(data.get('period')||''),
        population_id:String(data.get('population_id')||''),
        metric,
        unit:units[metric]||'',
        clinical_scope:'drug_specific_market_eligibility',
        criteria:Object.fromEntries(criteria.map(([key])=>[key,String(data.get(key)||'')])),
        source:sourceRecord,
        source_date:String(data.get('source_date')||''),
        method:String(data.get('method')||''),
        reviewer:String(data.get('reviewer')||''),
        reviewed_at:String(data.get('reviewed_at')||''),
        rationale:String(data.get('rationale')||''),
        checks:Object.fromEntries(checks.map(([key])=>[key,data.has(key)])),
      }
      prepare(molecule,indication,payload)
    }}>
      <fieldset disabled={disabled}>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="choose">Молекула / МНН
            <input className="input" aria-label="Молекула / МНН" name="inn" required maxLength={200} defaultValue={String(draft.inn||molecule)}/>
          </label>
          <label className="choose">Год целевой когорты
            <input className="input" name="period" required pattern="[0-9]{4}" maxLength={4} defaultValue={String(draft.period||'')}/>
          </label>
          <label className="choose">Идентификатор популяции
            <input className="input" name="population_id" required maxLength={200} placeholder="Устойчивый ID целевой популяции"/>
          </label>
          <label className="choose">Метрика
            <select className="input" name="metric" defaultValue={String(draft.metric||'eligible_prevalent_patients')}>
              <option value="eligible_prevalent_patients">Пригодные пациенты на дату</option>
              <option value="eligible_new_starts">Новые начала лечения в год</option>
              <option value="eligible_episodes">Эпизоды в год</option>
              <option value="eligible_courses">Курсы лечения в год</option>
            </select>
          </label>
        </div>
        <p className="caption my-2">Показание: {indication||'не установлено'} · территория: РФ · единица проверяется по метрике · расчётный год должен совпадать с текущим.</p>
        <h4 className="mt-3">Критерии целевой популяции из источника</h4>
        <div className="grid gap-3 sm:grid-cols-2">
          {criteria.map(([key,label])=><label className="choose" key={key}>{label}
            <textarea className="input min-h-16" name={key} required maxLength={4000} defaultValue={String(criteriaDraft[key]||'')}/>
          </label>)}
        </div>
        <h4 className="mt-3">Источник и метод</h4>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="choose">HTTPS URL источника
            <input className="input" name="source_url" type="url" required maxLength={2000} defaultValue={String(source.url||'')}/>
          </label>
          <label className="choose">Локатор: раздел, таблица, страница
            <input className="input" name="source_locator" required maxLength={1000} defaultValue={String(source.locator||'')}/>
          </label>
          <label className="choose">Дата / год источника
            <input className="input" name="source_date" required pattern="(19|20)[0-9]{2}(-[0-9]{2}-[0-9]{2})?" placeholder="YYYY или YYYY-MM-DD" maxLength={10} defaultValue={String(draft.source_date||'')}/>
          </label>
          <label className="choose">Метод извлечения
            <input className="input" name="method" required maxLength={4000} placeholder="Например, экспертная транскрипция из раздела критериев"/>
          </label>
          <label className="choose sm:col-span-2">SHA-256 исходного файла (необязательно)
            <input className="input" name="source_sha256" pattern="[a-fA-F0-9]{64}" maxLength={64} placeholder="64 шестнадцатеричных символа"/>
          </label>
        </div>
        <h4 className="mt-3">Решение эксперта</h4>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="choose">Проверяющий
            <input className="input" name="reviewer" required maxLength={200}/>
          </label>
          <label className="choose">Дата проверки
            <input className="input" name="reviewed_at" type="date" required/>
          </label>
        </div>
        <label className="choose">Обоснование
          <textarea className="input min-h-20" name="rationale" required maxLength={4000}/>
        </label>
        <div className="my-3">
          {checks.map(([key,label])=><label className="row my-2" key={key}>
            <input type="checkbox" name={key} required/>
            {label}
          </label>)}
        </div>
        <button className="btn primary my-2" type="submit">Подготовить пакет определения когорты</button>
      </fieldset>
    </form>
  </details>
}
export function PreliminaryCard({id,index,item,prepareDefinition,disabled=false}:{
  id:string;index:number;item?:number;prepareDefinition?:PrepareDefinition;disabled?:boolean
}) {
  const [data,setData]=useState<Projection>(); const [error,setError]=useState('')
  const endpoint=api+'jobs/'+encodeURIComponent(id)+'/card'
  const suffix=item===undefined?'':'?item='+item
  useEffect(()=>{let current=true; const ctl=new AbortController();setData(undefined);setError('');fetch(endpoint+suffix,{signal:ctl.signal,redirect:'error'}).then(r=>{if(!r.ok)throw Error('Карточка недоступна');return r.json()}).then(x=>{if(current)setData(x)}).catch(e=>{if(current)setError(String(e.message))});return()=>{current=false;ctl.abort()}},[endpoint,suffix])
  const card=data?.cards.find(c=>c.index===index)
  if(error)return <p role="alert">{error}</p>
  if(!data)return <p>Подготавливается представление карточки</p>
  if(!card)return <p>Нет данных по выбранному показанию</p>
  const definitionDrafts=card.rows.filter(r=>r.field==='Черновик определения целевой популяции')
  return <section aria-label="Коммерческая карточка">
    <h2>Коммерческая карточка{data.molecule?' · '+data.molecule:''}</h2><p>{data.diagnostic?'Диагностика поиска · показание и когорта не установлены.':'Предварительно · не утверждено.'} Не использовать в финансовой модели.</p>
    {data.test_fixture&&<p className="notice warn">СИНТЕТИЧЕСКИЙ ТЕСТ — НЕ ДАННЫЕ РЫНКА</p>}
    <a className="btn" href={endpoint+'.xlsx'+suffix} download>Скачать XLSX (все показания)</a>
    {Array.from(new Set(card.rows.map(r=>r.group))).map(group=><div key={group}><h3>{group}</h3><div className="scrollTable"><table><thead><tr>{['Показатель','Значение','Единица','Статус','Дата','Источники','Ограничение'].map(x=><th key={x}>{x}</th>)}</tr></thead><tbody>{card.rows.filter(r=>r.group===group).map((r,i)=><tr key={r.path+':'+i} data-path={r.path}><td>{r.field}</td><td>{r.field==='Черновик определения целевой популяции'?'Форма ниже':show(r.value)}</td><td>{r.unit||'—'}</td><td>{r.status}</td><td>{r.dates||'—'}</td><td>{r.links.split('\n').filter(x=>/^https?:\/\//.test(x)).map(x=><div key={x}><a href={x} target="_blank" rel="noreferrer">{x}</a></div>)}</td><td>{show(r.reason)}<details><summary>Происхождение</summary><pre>{r.context}</pre></details></td></tr>)}</tbody></table></div></div>)}
    {prepareDefinition&&definitionDrafts.map((row,i)=><DefinitionForm key={row.path+':'+i} row={row} molecule={data.molecule||''} indication={card.indication||''} disabled={disabled||Boolean(data.test_fixture)||!card.indication} prepare={prepareDefinition}/>)}
  </section>
}
