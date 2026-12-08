import {useEffect,useState} from 'react'
import {api} from './shared'
import {term} from './evidence'
type Row = {group:string;field:string;value:unknown;unit:string|null;status:string;dates:string;links:string;reason:unknown;path:string;context:string}
type Projection = {molecule?:string;test_fixture?:boolean;diagnostic?:boolean;cards:{index:number;rows:Row[]}[]}
const show=(value:unknown)=>value===null||value===undefined?'Не установлено':typeof value==='object'?JSON.stringify(value):String(value)
export function PreliminaryCard({id,index,item}:{id:string;index:number;item?:number}) {
  const [data,setData]=useState<Projection>(); const [error,setError]=useState('')
  const endpoint=api+'jobs/'+encodeURIComponent(id)+'/card'
  const suffix=item===undefined?'':'?item='+item
  useEffect(()=>{let current=true; const ctl=new AbortController();setData(undefined);setError('');fetch(endpoint+suffix,{signal:ctl.signal,redirect:'error'}).then(r=>{if(!r.ok)throw Error('Карточка недоступна');return r.json()}).then(x=>{if(current)setData(x)}).catch(e=>{if(current)setError(String(e.message))});return()=>{current=false;ctl.abort()}},[endpoint,suffix])
  const card=data?.cards.find(c=>c.index===index)
  if(error)return <p role="alert">{error}</p>
  if(!data)return <p>Подготавливается представление карточки</p>
  if(!card)return <p>Нет данных по выбранному показанию</p>
  return <section aria-label="Коммерческая карточка">
    <h2>Коммерческая карточка{data.molecule?' · '+data.molecule:''}</h2><p>{data.diagnostic?'Диагностика поиска · показание и когорта не установлены.':'Предварительно · не утверждено.'} Не использовать в финансовой модели.</p>
    {data.test_fixture&&<p className="notice warn">СИНТЕТИЧЕСКИЙ ТЕСТ — НЕ ДАННЫЕ РЫНКА</p>}
    <a className="btn" href={endpoint+'.xlsx'+suffix} download>Скачать XLSX (все показания)</a>
    {Array.from(new Set(card.rows.map(r=>r.group))).map(group=><div key={group}><h3>{group}</h3><div className="scrollTable"><table><thead><tr>{['Показатель','Значение','Единица','Статус','Дата','Источники','Ограничение'].map(x=><th key={x}>{x}</th>)}</tr></thead><tbody>{card.rows.filter(r=>r.group===group).map((r,i)=><tr key={r.path+':'+i} data-path={r.path}><td>{r.field}</td><td>{show(r.value)}</td><td>{r.unit||'—'}</td><td>{term(r.status)}</td><td>{r.dates||'—'}</td><td>{r.links.split('\n').filter(x=>/^https?:\/\//.test(x)).map(x=><div key={x}><a href={x} target="_blank" rel="noreferrer">{x}</a></div>)}</td><td>{show(r.reason)}<details><summary>Происхождение</summary><pre>{r.context}</pre></details></td></tr>)}</tbody></table></div></div>)}
  </section>
}
