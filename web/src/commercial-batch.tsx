import {useState} from "react"
import {array, object, str, api, request} from "./shared"
import {useJob, Progress} from "./jobs"
import {PreliminaryCard} from "./preliminary-card"
import type {Model, Obj} from "./types"

const statuses:Record<string,string> = {preliminary:"Предварительное досье",partial:"Неполные данные",identity_resolution_required:"Уточнить идентичность",no_indications:"Карточки не сформированы · проверить охват поиска",failed:"Ошибка сбора"}
export function CommercialBatch({model,filters,total}:{model:Model;filters:Obj;total:number}) {
  const batch=useJob("commercial-batch")
  const [live,setLive]=useState(false)
  const top=Number(filters.top)
  const allowed=Number.isInteger(top)&&top>=1&&top<=100&&total>0
  return <section aria-label="Коммерческий анализ Top-N" className="my-3">
    <p className="caption">В пакет входят все позиции текущей выборки с местом ≤ N, включая другие страницы. Рейтинг: {model.score_date}. Лимит 100; балл не используется как коммерческая вероятность.</p>
    <label className="row"><input type="checkbox" checked={live} disabled={batch.busy} onChange={e=>setLive(e.target.checked)}/>Разрешить обращения к внешним источникам для пакета</label>
    <button className="btn primary my-2" disabled={!allowed||batch.busy} onClick={()=>{
      const clean=Object.fromEntries(Object.entries(filters).filter(([,v])=>v!==undefined&&v!==null&&v!==""))
      batch.start("Коммерческий анализ · "+total+" позиций","commercial-batch",{filters:{...clean,top},score_date:model.score_date,model_sha256:model.model_sha256,live})
    }}>Отправить Top-N на коммерческий анализ{allowed?" ("+total+")":""}</button>
    {!allowed&&<p className="caption">Выбери непустой Top-N от 1 до 100.</p>}
    <Progress state={batch}>{(result,id)=><BatchResult key={id} result={result} id={id}/>}</Progress>
  </section>
}
function BatchResult({result,id}:{result:Obj;id:string}) {
  const items=array(result.items).map(object), snapshot=object(result.ranking)
  const [selected,select]=useState(-1), [indication,setIndication]=useState(0)
  const review=useJob("review")
  const [error,setError]=useState(""), [busy,setBusy]=useState(false), [prepared,setPrepared]=useState(false)
  const item=items[selected], raw=object(item?.result)
  const rows=[...array(raw.indication_dossiers).map(object), ...array(object(raw.label_indication_dossiers).dossiers).map(object)]
  const selectedRow=rows[indication]
  return <>
    <p>Выпуск: {str(snapshot.model_id)} · {str(snapshot.score_date)}. Предварительно, не утверждено.</p>
    <div className="scrollTable"><table><thead><tr><th>Место</th><th>Молекула</th><th>Статус</th><th>Результат</th></tr></thead><tbody>
    {items.map((x,i)=><tr key={str(x.molecule_id)}><td>{str(x.rank)}</td><td>{str(x.display)}</td><td>{statuses[str(x.status)]||str(x.status)}{x.error?" · "+str(x.error):""}</td><td>{!!x.result&&<button className="btn" disabled={busy||review.busy} onClick={()=>{select(i);setIndication(0);setError("");setPrepared(false)}}>Открыть · {str(x.display)}</button>}</td></tr>)}
    </tbody></table></div>
    {item&&<section className="my-4"><h3>{str(item.display)}</h3>
      <a className="btn" download href={api+"jobs/"+id+"/batch/"+selected+"/result"}>JSON молекулы</a>
      {rows.length>0&&<label className="choose">Показание<select value={indication} disabled={busy||review.busy} onChange={e=>{setIndication(Number(e.target.value));setPrepared(false)}}>{rows.map((r,i)=><option key={i} value={i}>{str(r.indication)} · {str(r.anchor_nct,"Без NCT")}</option>)}</select></label>}
      <PreliminaryCard id={id} item={selected} index={indication}/>
      {!!selectedRow?.discovery&&!selectedRow.error&&<button className="btn" disabled={busy||review.busy} onClick={async()=>{
        setBusy(true);setError("")
        try{const packet=await request<Obj>("jobs/"+id+"/batch/"+selected+"/result")
          review.submit(str(selectedRow.indication)+" · "+str(selectedRow.anchor_nct),{kind:"review",query:"",indication:selectedRow.indication,nct:selectedRow.anchor_nct,payload:packet});setPrepared(true)
        }catch(e){setError((e as Error).message)}finally{setBusy(false)}
      }}>Подготовить выбранное показание для проверки</button>}
      {error&&<p role="alert">{error}</p>}
      {prepared&&<Progress state={review}>{()=> <a className="btn" href="#commercial?tab=1">Перейти к проверке и расчёту</a>}</Progress>}
    </section>}
  </>
}
