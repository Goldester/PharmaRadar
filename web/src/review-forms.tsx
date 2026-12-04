import {object, str} from "./shared"
import type {Obj} from "./types"

const checks = [
  ["molecule_identity_confirmed","Подтверждена идентичность молекулы"],
  ["intervention_identity_confirmed","Подтверждено вмешательство в протоколе"],
  ["indication_match_confirmed","Подтверждено соответствие показанию"],
]
type Submit = (gate:"identity"|"commercial",record:Obj)=>void
export function ReviewForms({text,disabled,submit}:{text:string;disabled:boolean;submit:Submit}) {
  let packet:Obj
  try {packet=object(JSON.parse(text))} catch {return null}
  const candidate=object(packet.candidate)
  if(!candidate.nct || !candidate.indication)return null
  const identity=object(candidate.identity_review), commercial=object(candidate.review)
  return <section aria-label="Формы экспертных подтверждений" className="my-4">
    <p className="caption">Пакет: {str(candidate.label)} · {str(candidate.indication)} · {str(candidate.nct)}. Подтверждения записывают решение эксперта, но не заполняют финансовые предпосылки. Итоговую проверку выполняет сервер.</p>
    <ApprovalForm key={"identity:"+text} gate="identity" status={str(identity.status)} disabled={disabled} submit={submit}/>
    <ApprovalForm key={"commercial:"+text} gate="commercial" status={str(commercial.status)} disabled={disabled||identity.status!=="approved"} submit={submit}/>
  </section>
}
function ApprovalForm({gate,status,disabled,submit}:{gate:"identity"|"commercial";status:string;disabled:boolean;submit:Submit}) {
  const identity=gate==="identity"
  return <form className="line my-3" onSubmit={e=>{
    e.preventDefault();if(disabled)return
    const data=new FormData(e.currentTarget)
    const record:Obj={reviewer:String(data.get("reviewer")||""),reviewed_at:String(data.get("reviewed_at")||""),rationale:String(data.get("rationale")||"")}
    if(identity){record.evidence_locator=String(data.get("evidence_locator")||"");for(const [key] of checks)record[key]=data.has(key)}
    else record.assumptions_confirmed=data.has("assumptions_confirmed")
    submit(gate,record)
  }}>
    <h3>{identity?"1. Идентичность и показание":"2. Коммерческие предпосылки"}</h3>
    <p>Записанный статус: {status}. Актуальность хеша проверяется сервером.</p>
    <fieldset disabled={disabled}>
      <label className="choose">Эксперт<input className="input" name="reviewer" required maxLength={200}/></label>
      <label className="choose">Дата проверки<input className="input" type="date" name="reviewed_at" required/></label>
      <label className="choose">Обоснование<textarea className="input" name="rationale" required maxLength={10000}/></label>
      {identity?<><label className="choose">Источник / локатор доказательства<input className="input" name="evidence_locator" required maxLength={10000}/></label>
      {checks.map(([key,label])=><label key={key} className="row my-2"><input type="checkbox" name={key} required/>{label}</label>)}</>:<label className="row my-2"><input type="checkbox" name="assumptions_confirmed" required/>Проверены когорта, доступ, цена, затраты обеих сторон, единицы и источники.</label>}
      <button className="btn primary my-2">{identity?"Записать первое подтверждение":"Записать второе подтверждение"}</button>
    </fieldset>
  </form>
}
