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
  const conditional=packet.conditional_policy==="pharmaradar.conditional_stress_grid.v1"
  const cases=conditional?Object.values(object(packet.routes)).flatMap(route=>Object.values(object(object(route).cases)).map(object)):[packet]
  const candidate=object(cases[0]?.candidate)
  if(!candidate.nct || !candidate.indication)return null
  const identityApproved=cases.every(c=>object(object(c.candidate).identity_review).status==="approved")
  const commercialApproved=cases.every(c=>object(object(c.candidate).review).status==="approved")
  return <section aria-label="Формы экспертных подтверждений" className="my-4">
    <p className="caption">Пакет: {str(candidate.label)} · {str(candidate.indication)} · {str(candidate.nct)}. Итоговую проверку выполняет сервер.</p>
    {conditional&&<p className="notice warn">Оба подтверждения относятся ко всем 12 сценарным пакетам. Подтверждение условных предпосылок не устанавливает фактические права, клиническую пригодность, цену или вероятность регистрации.</p>}
    <ApprovalForm key={"identity:"+text} gate="identity" status={identityApproved?"approved":"pending"} disabled={disabled} submit={submit} conditional={conditional}/>
    <ApprovalForm key={"commercial:"+text} gate="commercial" status={commercialApproved?"approved":"pending"} disabled={disabled||!identityApproved} submit={submit} conditional={conditional}/>
  </section>
}
function ApprovalForm({gate,status,disabled,submit,conditional=false}:{gate:"identity"|"commercial";status:string;disabled:boolean;submit:Submit;conditional?:boolean}) {
  const identity=gate==="identity"
  return <form className="line my-3" onSubmit={e=>{
    e.preventDefault();if(disabled)return
    const data=new FormData(e.currentTarget)
    const record:Obj={reviewer:String(data.get("reviewer")||""),reviewed_at:String(data.get("reviewed_at")||""),rationale:String(data.get("rationale")||"")}
    if(identity){record.evidence_locator=String(data.get("evidence_locator")||"");for(const [key] of checks)record[key]=data.has(key)}
    else record.assumptions_confirmed=data.has("assumptions_confirmed")
    if(conditional){record.all_cases_confirmed=data.has("all_cases_confirmed");if(!identity){record.conditional_coverage_confirmed=data.has("conditional_coverage_confirmed");record.no_project_confirmed=data.has("no_project_confirmed")}}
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
      {conditional&&<label className="row my-2"><input type="checkbox" name="all_cases_confirmed" required/>Проверены все 12 условных пакетов: четыре маршрута и три сценария.</label>}
      {conditional&&!identity&&<><label className="row my-2"><input type="checkbox" name="conditional_coverage_confirmed" required/>Проверен перечень денежных потоков обеих сторон в пределах условной модели; реальные договоры не подтверждены.</label><label className="row my-2"><input type="checkbox" name="no_project_confirmed"/>Для условного сравнения явно принять отсутствие дополнительных обязательств при отказе (NPV = 0).</label></>}
      <button className="btn primary my-2">{identity?"Записать первое подтверждение":"Записать второе подтверждение"}</button>
    </fieldset>
  </form>
}
