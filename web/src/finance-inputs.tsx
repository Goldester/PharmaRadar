import {useState} from "react"
import type {Obj} from "./types"

type Path=(string|number)[]
type Option=[string,string]
const record=(v:unknown):Obj=>v!==null&&typeof v==="object"&&!Array.isArray(v)?v as Obj:{}
const list=(v:unknown):unknown[]=>Array.isArray(v)?v:[]
const string=(v:unknown)=>typeof v==="string"||typeof v==="number"?String(v):""
const get=(root:unknown,path:Path):unknown=>path.reduce<unknown>((v,k)=>typeof k==="number"?list(v)[k]:record(v)[k],root)
function put(root:Obj,path:Path,value:unknown):Obj {
  const copy=structuredClone(root)
  let node:Obj|unknown[]=copy
  for(let i=0;i<path.length-1;i++){
    const k=path[i], next=path[i+1]
    if(Array.isArray(node)){
      const j=Number(k)
      if(node[j]===null||typeof node[j]!=="object")node[j]=typeof next==="number"?[]:{}
      node=node[j] as Obj|unknown[]
    }else{
      const key=String(k)
      if(node[key]===null||typeof node[key]!=="object")node[key]=typeof next==="number"?[]:{}
      node=node[key] as Obj|unknown[]
    }
  }
  const k=path[path.length-1]
  if(Array.isArray(node))node[Number(k)]=value
  else if(value===undefined)delete node[String(k)]
  else node[String(k)]=value
  return copy
}
const kinds:Option[]=[["chronic","Хроническое"],["staged","Поэтапное"],["one_time","Однократное"],["acute","Острые эпизоды"],["prevention","Профилактика"]]
const owners:Option[]=[["izvarino","Изварино"],["manufacturing_partner","Производственный партнёр"]]
const statuses:Option[]=[["missing","Нет данных"],["scenario","Сценарий"],["estimate","Оценка"],["verified","Проверено"]]
const common:Option[]=[["access_fraction","Доступ, доля 0–1"],["share_fraction","Доля назначений, 0–1"],["units_per_month","Единиц терапии в месяц / за курс"],["duration_months","Длительность, целых месяцев"],["net_price_per_unit","Цена нетто за единицу терапии"],["variable_cost_per_unit","Переменные затраты на единицу"],["royalty_fraction","Роялти, доля 0–1"],["fixed_annual_cost","Постоянные затраты за год"]]
const longitudinal:Option[]=[["monthly_discontinuation_fraction","Прекращение терапии в месяц, доля 0–1"]]
const population:Option[]=[["existing_eligible","Подходящие пациенты к запуску, человек"],["new_eligible_annual","Новые подходящие пациенты, человек/год"]]
const catBase="clinical_development regulatory cmc technology_transfer_fee manufacturing_service commercialization tax working_capital other".split(" ")
const catPartner="technology_transfer technology_transfer_revenue capex materials labor utilities quality_release manufacturing_revenue tax working_capital other".split(" ")
const choices=(xs:string[]):Option[]=>xs.map(x=>[x,x])
const categories=(owner:string,route:string)=>choices(owner==="manufacturing_partner"?catPartner:catBase.concat(route==="license_in"?["license_upfront","license_milestone","royalty"]:route==="rights_acquisition"?["rights_acquisition","acquisition_milestone"]:[]))
const pending={status:"missing",value:null,missing_reason:""}
type Edit=(path:Path,value:unknown)=>void
function TextField({label,value,change,kind="text",required=false}:{label:string;value:unknown;change:(v:string)=>void;kind?:string;required?:boolean}){
  return <label className="choose"><span>{label}</span><input aria-label={label} className="input" type={kind} value={string(value)} onChange={e=>change(e.target.value)} required={required}/></label>
}
function NumberField({label,value,change,min=0,max,step="any",required=false}:{label:string;value:unknown;change:(v:number|null)=>void;min?:number;max?:number;step?:string;required?:boolean}){
  return <label className="choose"><span>{label}</span><input aria-label={label} className="input" type="number" min={min} max={max} step={step} required={required} value={string(value)} onChange={e=>change(e.target.value===""?null:e.target.valueAsNumber)}/></label>
}
function Choice({label,value,options,change,empty="Не выбрано",required=false}:{label:string;value:unknown;options:Option[];change:(v:string)=>void;empty?:string;required?:boolean}){
  const current=string(value)
  return <label className="choose"><span>{label}</span><select aria-label={label} className="input" value={current} required={required} onChange={e=>change(e.target.value)}>
    <option value="">{empty}</option>{current&&!options.some(([k])=>k===current)&&<option value={current}>{current} (из пакета)</option>}
    {options.map(([k,v])=><option value={k} key={k}>{v}</option>)}</select></label>
}
function EvidenceField({label,value,change,scenarioOnly=false,min=0,max,step="any"}:{label:string;value:unknown;change:(v:Obj)=>void;scenarioOnly?:boolean;min?:number;max?:number;step?:string}){
  const ev=record(value), status=string(ev.status)||"missing"
  const edit=(key:string,v:unknown)=>change({...ev,status,value:ev.value??null,[key]:v})
  return <div className="line my-2" aria-label={label}>
    <strong>{label}</strong>
    <Choice label={label+" · статус"} value={status} options={scenarioOnly?[statuses[1]]:statuses} change={v=>{
      if(!v)return
      // Preserve only provenance relevant to the new status. Never create a value.
      const next:Obj={...ev,status:v,value:v==="missing"?null:ev.value??null}
      for(const k of ["source","method","source_date","assumption","missing_reason"])delete next[k]
      if(v==="missing")next.missing_reason=""
      change(next)
    }}/>
    {status==="missing"?<TextField label={label+" · причина отсутствия"} value={ev.missing_reason} change={v=>edit("missing_reason",v)}/>
      :<><NumberField label={label+" · значение"} value={ev.value} change={v=>edit("value",v)} min={min} max={max} step={step}/>
      {status==="scenario"?<TextField label={label+" · обоснование сценария"} value={ev.assumption} change={v=>edit("assumption",v)}/>
        :<><TextField label={label+" · источник / локатор"} value={ev.source} change={v=>edit("source",v)}/>
          <TextField label={label+" · метод"} value={ev.method} change={v=>edit("method",v)}/>
          <TextField label={label+" · дата источника"} value={ev.source_date} change={v=>edit("source_date",v)}/></>}</>}
  </div>
}
const literatureParameter:Record<string,string>={existing_eligible:"prevalence",new_eligible_annual:"annual_incidence",access_fraction:"treatment_access",duration_months:"treatment_duration"}
const reviewText:Option[]=[["reviewer","Эксперт источника"],["reviewed_at","Дата проверки"],["population","Популяция"],["geography","География (ISO alpha-2 / WORLD)"],["period","Период"],["denominator","Знаменатель"],["unit","Единица источника"],["method","Метод оценки"],["source_locator","Локатор в источнике"],["metric_definition","Определение показателя"],["cohort_evidence","Подтверждение когорты"],["geography_evidence","Подтверждение географии"],["denominator_evidence","Подтверждение знаменателя"],["period_evidence","Подтверждение периода"]]
function SourceReview({field,label,value,candidates,change}:{field:string;label:string;value:unknown;candidates:Obj[];change:(v:Obj)=>void}){
  const r=record(value), matching=candidates.filter(x=>x.parameter===literatureParameter[field]&&x.status==="candidate"&&x.usable_in_model===false&&string(x.id))
  const selected=matching.find(x=>x.id===r.candidate_id)
  const checks:Option[]=[["source_checked","Источник проверен"],["cohort_match","Соответствие целевой когорте подтверждено"],...(["existing_eligible","new_eligible_annual"].includes(field)?[["direct_eligible_count","Прямое число подходящих пациентов"] as Option]:[]),...(field==="new_eligible_annual"?[["annual_period","Годовой поток подтверждён"] as Option]:[])]
  const edit=(key:string,v:unknown)=>change({...r,[key]:v})
  return <details open><summary>{label} · проверка публикации</summary>
    <Choice label={label+" · кандидат источника"} value={r.candidate_id} options={matching.map(x=>[string(x.id),string(x.raw_value)+" · "+string(x.id)])} change={v=>change({candidate_id:v})}/>
    {selected&&<div className="notice"><div>{string(selected.raw_value)}</div><p>{string(selected.quote)}</p><p>{string(selected.url)}</p></div>}
    <p className="caption">Число из публикации определяет сервер после проверки всех признаков; ручное числовое значение здесь не вводится.</p>
    {reviewText.map(([key,title])=><TextField key={key} label={label+" · "+title} value={r[key]} kind={key==="reviewed_at"?"date":"text"} change={v=>edit(key,v)}/>)}
    {string(r.geography).toUpperCase()!=="RU"&&<TextField label={label+" · основание переноса на РФ"} value={r.transfer_rationale} change={v=>edit("transfer_rationale",v)}/>}
    {checks.map(([key,title])=><label key={key} className="row my-2"><input type="checkbox" checked={r[key]===true} onChange={e=>edit(key,e.target.checked)}/>{title}</label>)}
  </details>
}
function validateReview(field:string,value:unknown,candidates:Obj[]){
  const r=record(value)
  if(!string(r.candidate_id)||reviewText.some(([key])=>!string(r[key]).trim())||r.source_checked!==true||r.cohort_match!==true)throw Error(field+": завершите проверку публикации или удалите решение.")
  if(!candidates.some(x=>x.id===r.candidate_id&&x.parameter===literatureParameter[field]&&x.status==="candidate"&&x.usable_in_model===false))throw Error(field+": выбранный кандидат отсутствует или не соответствует показателю.")
  const geo=string(r.geography).toUpperCase()
  if(!/^(?:[A-Z]{2}|WORLD)$/.test(geo)||! /^\d{4}-\d{2}-\d{2}$/.test(string(r.reviewed_at)))throw Error(field+": проверьте географию и дату.")
  if(geo!=="RU"&&!string(r.transfer_rationale).trim())throw Error(field+": требуется основание переноса.")
  const units:Record<string,string>={existing_eligible:"persons",new_eligible_annual:"persons/year",access_fraction:"fraction",duration_months:"months"}
  if(r.unit!==units[field])throw Error(field+": требуется единица "+units[field])
  if(["existing_eligible","new_eligible_annual"].includes(field)&&(geo!=="RU"||r.direct_eligible_count!==true))throw Error(field+": требуется прямой российский счёт подходящей когорты.")
  if(field==="new_eligible_annual"&&r.annual_period!==true)throw Error(field+": не подтверждён годовой поток.")
}
function validateEvidence(value:unknown,label:string){
  const e=record(value)
  if(!Object.keys(e).length)throw Error(label+": требуется объект доказательства либо удаление входа.")
  const st=e.status
  if(st==="missing"){
    if(e.value!==null||!string(e.missing_reason).trim())throw Error(label+": укажи причину отсутствия; значение должно быть пустым.")
  }else if(!["verified","estimate","scenario"].includes(String(st))||typeof e.value!=="number"||!Number.isFinite(e.value)){
    throw Error(label+": требуется конечное числовое значение и допустимый статус.")
  }else if(st==="scenario"?!string(e.assumption).trim():!(string(e.source).trim()&&string(e.method).trim())){
    throw Error(label+": требуется обоснование сценария либо источник и метод.")
  }
}
// The preliminary dossier and scenario assumptions are displayed separately from the editable,
 // signed financial inputs. No source status is promoted and no approval is implied.
function AutoFinanceIntake({packet}:{packet:Obj}){
  const intake=record(record(record(packet.candidate).research_context).auto_finance_intake)
  if(!intake.schema)return null
  const scenarios=record(intake.scenarios), facts=record(intake.source_inputs)
  const sourceAvailability=record(intake.source_availability)
  const rangeSet=record(intake.scenario_ranges), ranges=record(rangeSet.input_ranges)
  const routeConditions=record(rangeSet.route_conditions), readiness=record(rangeSet.readiness)
  const titles:Record<string,string>={
    eligible_patients:"Подходящая когорта РФ",new_eligible_annual:"Новые подходящие пациенты в год",
    eligible_episodes_annual:"Подходящие эпизоды в год",eligible_due_annual:"Подходящие курсы в год",
    access_fraction:"Доступ",share_fraction:"Доля назначений",
    packs_per_treated_patient_year:"Упаковок на пациента за 52 недели",units_per_course:"Упаковок на курс",
    duration_months:"Длительность курса",monthly_discontinuation_fraction:"Прекращение терапии в месяц",
    manufacturer_net_rub_per_pack:"Цена нетто производителя",net_rub_per_pack:"Сценарная цена нетто",
    registered_ceiling:"Зарегистрированная предельная цена",manufacturer_revenue:"Выручка производителя за 52 недели",
    regulatory:"Регуляторные затраты", "development.clinical_development":"Клиническая разработка",
    "development.product_cogs":"Себестоимость продукта", "development.commercialization":"Коммерциализация",
    "licensing.license_upfront":"Первоначальный лицензионный платёж",
    "licensing.license_milestone":"Лицензионный этапный платёж", "licensing.royalty":"Лицензионное роялти",
    variable_cost_per_unit:"Переменные затраты на единицу", fixed_annual_cost:"Постоянные затраты в год",
    "localization.technology_transfer_fee":"Плата за трансфер технологии",
    "localization.capex":"CAPEX локализации", "localization.manufacturing_service":"Услуга контрактного производства",
    "localization.production_cogs":"Себестоимость производства партнёра",
    "rights_acquisition.rights_acquisition":"Приобретение прав",
    "rights_acquisition.acquisition_milestone":"Этапный платёж за права",
    "rights_acquisition.royalty":"Роялти по приобретённым правам",
    "rights_acquisition.product_cogs":"Себестоимость продукта после приобретения",
    "rights_acquisition.commercialization":"Коммерциализация после приобретения",
  }
  const statusLabels:Record<string,string>={verified:"Проверено",estimate:"Оценка",derived_estimate:"Расчётная оценка",scenario:"Сценарное допущение",scenario_range:"Сценарный диапазон",estimate_range:"Диапазон оценки",missing:"Нет данных",reference_only:"Справочно",observed_not_net:"Наблюдаемая цена, не нетто",benchmark:"Ориентир"}
  const renderValue=(v:unknown)=>string(v)||(v==null?"":JSON.stringify(v))
  const factRows=(entries:Obj)=>Object.entries(entries).map(([key,value])=>{
    const row=record(value), valueText=row.value==null?(row.low!=null&&row.high!=null?[row.low,row.base,row.high].map(renderValue).join(" / "):"Нет данных"):renderValue(row.value)
    const basis=[row.provenance_tier&&("Происхождение: "+renderValue(row.provenance_tier)),row.original_status&&("Исходный статус: "+renderValue(row.original_status)),row.method,row.assumption,row.missing_reason].map(renderValue).filter(Boolean).join(" · ")
    return <tr key={key}><th scope="row">{titles[key]||key}</th><td>{valueText} {renderValue(row.unit)}</td><td>{statusLabels[string(row.status)]||string(row.status)||"Не указано"}</td><td>{renderValue(row.confidence)||"Не указана"}</td><td>{basis||"—"}{row.source!=null&&<details><summary>Источник {renderValue(row.source_date)}</summary><p style={{overflowWrap:"anywhere"}}>{renderValue(row.source)}</p></details>}</td></tr>
  })
  const table=(entries:Obj)=><table><thead><tr><th>Параметр</th><th>Значение</th><th>Статус</th><th>Уверенность</th><th>Основание и источник</th></tr></thead><tbody>{factRows(entries)}</tbody></table>
  const literature=record(sourceAvailability.global_literature)
  const literatureDetail=record(sourceAvailability.global_literature_detail)
  const cohort=record(sourceAvailability.cohort)
  const protocol=record(cohort.protocol_applicability)
  const registration=record(sourceAvailability.registration)
  const evidenceSummary=(value:unknown)=>{
    const item=record(value)
    return [item.status,item.missing_reason,item.reason,item.method,item.source_date,item.error,item.recovery_error]
      .map(renderValue).filter(Boolean).join(" · ") || "Не передано"
  }
  const sourceRows=[
    ["Глобальная литература",[literature.status,literature.source_outcome,literature.error,literature.recovery_error,literatureDetail.source_outcome,literatureDetail.recovery_error].map(renderValue).filter(Boolean).join(" · ")||"Не передан статус"],
    ["Когорта и применимость протокола",[cohort.status,cohort.scope_status,protocol.status,list(protocol.missing_criteria).join(", ")].map(renderValue).filter(Boolean).join(" · ")||"Не передан статус"],
    ["Регистрация",evidenceSummary(registration)],
    ["Доступ",evidenceSummary(sourceAvailability.access)],
    ["Режим и упаковки",evidenceSummary(sourceAvailability.regimen)],
    ["Цена нетто",evidenceSummary(sourceAvailability.price)],
  ]
  return <section aria-label="Автоматические предпосылки из досье" className="my-4">
    <h2>Автоматические предпосылки из досье</h2>
    <h3>Состояние источников</h3>
    <table><thead><tr><th>Область</th><th>Статус и диагностика</th></tr></thead>
      <tbody>{sourceRows.map(([name,detail])=><tr key={name}><th scope="row">{name}</th><td>{detail}</td></tr>)}</tbody>
    </table>
    <p>Предварительные сведения и сценарные предложения. Не являются подтверждённым финансовым расчётом. Требуются два экспертных подтверждения.</p>
    <details open><summary>Фактические входы и пробелы</summary>{table(facts)}</details>
    {Object.keys(ranges).length>0&&<details open><summary>Диапазоны помощника: источники, уверенность и три сценария</summary>
      <p>Готовность: {renderValue(readiness.status)||"не указана"} · минимальная уверенность: {renderValue(readiness.confidence_floor)||"не указана"} · условный NPV: {readiness.can_calculate_npv===true?"допустим после двух подтверждений":"заблокирован"}.</p>
      <p>{renderValue(readiness.reason)||"Требуется экспертная проверка."}</p>
      {list(readiness.calculation_blockers).length>0&&<div role="alert" className="notice warn">
        <strong>Блокеры условного расчёта</strong>
        <ul>{list(readiness.calculation_blockers).map((item,index)=>{
          const blocker=record(item)
          return <li key={index}>{renderValue(blocker.scenario)} · {renderValue(blocker.field)}: {renderValue(blocker.reason)}</li>
        })}</ul>
      </div>}
      {table(ranges)}
      <h3>Осуществимость маршрутов</h3>
      {Object.entries(routeConditions).map(([route,value])=>{
        const feasibility=record(record(value).feasibility), conditions=record(feasibility.conditions)
        const blockers=Object.entries(conditions).filter(([,condition])=>record(condition).status!=="verified").map(([name,condition])=>name+": "+(renderValue(record(condition).missing_reason)||"требуется подтверждение"))
        return <p key={route}>{route}: {renderValue(feasibility.status)||"не указано"}; блокеры: {blockers.join("; ")||"нет заявленных блокеров"}</p>
      })}
    </details>}
    {([["pessimistic","Пессимистичный"],["base","Базовый"],["optimistic","Оптимистичный"]] as Option[]).map(([key,label])=>{
      const scenario=record(scenarios[key])
      return <details key={key}><summary>{label} сценарий (52 недели)</summary>{table({...record(scenario.inputs),manufacturer_revenue:scenario.manufacturer_revenue})}<h3>Предложения для финансового редактора</h3>{table(record(record(scenario.forecast_prefill).inputs))}<p>Не заменяет многолетний прогноз и NPV.</p></details>
    })}
    <p>{renderValue(record(intake.decision).action_text)}</p>
  </section>
}
export function FinanceInputs({text,disabled,apply,onDirty}:{text:string;disabled:boolean;apply:(packet:Obj)=>void;onDirty:(dirty:boolean)=>void}){
  let packet:Obj
  try{packet=record(JSON.parse(text))}catch{return null}
  const candidate=record(packet.candidate)
  if(packet.schema_version!==1||!candidate.nct||!candidate.indication||!packet.patient_forecast||!packet.cashflow_model)return null
  return <><AutoFinanceIntake packet={packet}/><Editor key={text} original={packet} disabled={disabled} apply={apply} onDirty={onDirty}/></>
}
function Editor({original,disabled,apply,onDirty}:{original:Obj;disabled:boolean;apply:(packet:Obj)=>void;onDirty:(dirty:boolean)=>void}){
  const [draft,setDraft]=useState(()=>structuredClone(original))
  const [error,setError]=useState("")
  const dirty=JSON.stringify(draft)!==JSON.stringify(original)
  const change:Edit=(path,value)=>{
    const next=put(draft,path,value)
    setDraft(next);onDirty(JSON.stringify(next)!==JSON.stringify(original));setError("")
  }
  const d:Path=["candidate","review_decisions"], p:Path=["patient_forecast","inputs"], m:Path=["cashflow_model"], c:Path=["cashflow_coverage"], i:Path=["integration"]
  const at=(path:Path)=>get(draft,path)
  const val=(path:Path,v:string)=>change(path,v||null)
  const choice=(path:Path,label:string,options:Option[],empty?:string)=><Choice label={label} value={at(path)} change={v=>val(path,v)} options={options} empty={empty}/>
  const txt=(path:Path,label:string,kind?:string)=><TextField label={label} value={at(path)} change={v=>val(path,v)} kind={kind}/>
  const num=(path:Path,label:string,max?:number,min=0)=><NumberField label={label} value={at(path)} change={v=>change(path,v)} min={min} max={max} step="1"/>
  const ev=(path:Path,label:string,max?:number,min=0,step="any")=><EvidenceField label={label} value={at(path)} change={v=>change(path,v)} max={max} min={min} step={step}/>
  const kind=string(at([...d,"kind"])), model=record(at(m)), inputs=record(at(p)), reviews=record(at([...d,"reviews"])), assumptions=record(at([...d,"assumptions"]))
  const intakePath:Path=["candidate","research_context","auto_finance_intake"]
  const intake=record(at(intakePath)), scenarioRows=record(intake.scenarios)
  const selectedScenario=string(intake.selected_forecast_scenario)||"base"
  const scenarioOptions:Option[]=[["pessimistic","Пессимистичный"],["base","Базовый"],["optimistic","Оптимистичный"]]
  const switchScenario=(name:string)=>{
    if(!scenarioOptions.some(([key])=>key===name)||name===selectedScenario)return
    let next=structuredClone(draft)
    const currentPrefillPath:Path=[...intakePath,"scenarios",selectedScenario,"forecast_prefill","inputs"]
    const currentPrefill=record(get(next,currentPrefillPath))
    const currentInputs=record(get(next,p))
    const storedCurrent={...currentPrefill,...currentInputs}
    next=put(next,currentPrefillPath,storedCurrent)
    const targetPrefill=record(get(next,[...intakePath,"scenarios",name,"forecast_prefill"]))
    if(!kind&&targetPrefill.kind)next=put(next,[...d,"kind"],targetPrefill.kind)
    const proposed=record(targetPrefill.inputs)
    const nextInputs:Obj={...currentInputs}
    for(const key of new Set([...Object.keys(storedCurrent),...Object.keys(proposed)])){
      if(["base_year","horizon_years"].includes(key)&&!(key in proposed))continue
      if(key in proposed)nextInputs[key]=proposed[key]
      else delete nextInputs[key]
    }
    next=put(next,p,nextInputs)
    next=put(next,[...intakePath,"selected_forecast_scenario"],name)
    setDraft(next);onDirty(JSON.stringify(next)!==JSON.stringify(original));setError("")
  }
  const events=list(model.events).map(record), flows=list(model.cash_flows).map(record)
  const activeKind=kind||string(intake.multi_year_forecast&&record(intake.multi_year_forecast).suggested_demand_kind)||"chronic"
  const inputUnits:Record<string,string>={
    existing_eligible:"patients",new_eligible_annual:"patients_per_year",
    eligible_episodes_annual:"episodes_per_year",eligible_due_annual:"courses_per_year",
    access_fraction:"fraction",share_fraction:"fraction",
    units_per_month:["chronic","staged"].includes(activeKind)?"packs_per_active_patient_month":"packs_per_course",
    duration_months:"months",monthly_discontinuation_fraction:"fraction",
    net_price_per_unit:"RUB_per_pack",variable_cost_per_unit:"RUB_per_treatment_unit",
    royalty_fraction:"fraction",fixed_annual_cost:"RUB_per_year",
    base_year:"calendar_year",horizon_years:"years",
    access_fraction_by_year:"fraction",share_fraction_by_year:"fraction",
  }
  const stampEvidence=(value:unknown,scenario:string,unit:string):Obj=>{
    const row=record(value)
    if(row.status==="missing"||row.value==null)return row
    const status=string(row.status)
    const provenance=string(row.provenance_tier)||(status==="scenario"?"manual_scenario":status==="verified"?"direct":"source_estimate")
    const confidence=string(row.confidence)||(status==="scenario"?"low":"medium")
    const method=string(row.method)||(status==="scenario"?"User-entered scenario assumption.":"")
    return {
      ...row,
      ...(string(row.unit)||unit?{unit:string(row.unit)||unit}:{}),
      confidence,provenance_tier:provenance,
      usable_in_financial_model:true,scenario_id:scenario,intake_scenario:scenario,
      ...(method?{method}:{}),
    }
  }
  const stampInputs=(value:Obj,scenario:string):Obj=>{
    const out:Obj={}
    for(const [key,raw] of Object.entries(value)){
      if(Array.isArray(raw))out[key]=raw.map(entry=>stampEvidence(entry,scenario,inputUnits[key]||"fraction"))
      else if(raw!==null&&typeof raw==="object")out[key]=stampEvidence(raw,scenario,inputUnits[key]||"")
      else out[key]=raw
    }
    return out
  }
  // The forecast engine accepts one evidence object per year for both annual profiles.
  const profiles=["access_fraction_by_year","share_fraction_by_year"]
  const profileLabels:Record<string,string>={
    access_fraction_by_year:"Доступ, доля 0–1",
    share_fraction_by_year:"Доля назначений, 0–1",
  }
  const candidates=list(get(draft,["candidate","discovery","evidence_candidates"])).map(record)
  const special:Option[]=kind==="acute"?[["eligible_episodes_annual","Подходящие эпизоды в год"]]:kind==="prevention"?[["eligible_due_annual","Подходящие курсы в год"]]:population
  const fields:Option[]=[["base_year","Первый полный год лечения"],["horizon_years","Горизонт прогноза, лет"],...special,...common,...(["chronic","staged"].includes(kind)?longitudinal:[])]
  const eventOptions=events.filter(x=>string(x.id)).map(x=>[string(x.id),string(x.id)] as Option)
  const discard=()=>{setDraft(structuredClone(original));onDirty(false);setError("")}
  const save=()=>{
    try{
      // Validate edited evidence records only. The authoritative finance engine
      // checks the complete contract including all source reviews and both gates.
      for(const [key,value] of Object.entries(inputs)){
        const annual=profiles.includes(key)
        const entries=annual?list(value):[value]
        if(annual&&(!Array.isArray(value)||entries.length<2||entries.length>31))throw Error(key+": требуется от 2 до 31 годовых значений.")
        if(annual){
          const horizon=record(inputs.horizon_years)
          const years=horizon.status==="missing"||horizon.value==null?null:Number(horizon.value)
          if(years!==null&&entries.length!==years+1)throw Error(key+": число значений должно быть равно горизонту прогноза + 1.")
          if(key.replace("_by_year","") in inputs)throw Error(key+": используй либо скалярное значение, либо профиль по годам, не оба варианта.")
        }
        for(const [index,entry] of entries.entries()){
          validateEvidence(entry,annual?key+"["+index+"]":key)
          const e=record(entry);if(e.status!=="missing"){
            const n=e.value as number
            if(n<0||key.includes("fraction")&&n>1||key==="base_year"&&(!Number.isInteger(n)||n<1900||n>2200)||key==="horizon_years"&&(!Number.isInteger(n)||n<1||n>30)||key==="duration_months"&&(!Number.isInteger(n)||n<1)||key==="units_per_month"&&n<=0)throw Error(key+": значение вне допустимого диапазона.")
          }
        }
        if(key in reviews||key in assumptions)throw Error(key+": значение дублирует решение по источнику или сценарий.")
      }
      for(const [key,value] of Object.entries(assumptions)){validateEvidence(value,key);if(record(value).status!=="scenario")throw Error(key+": допущение должно иметь статус scenario.")}
      for(const [key,value] of Object.entries(reviews))validateReview(key,value,candidates)
      for(const owner of owners.map(([x])=>x))validateEvidence(at([...m,"discount_rate",owner]),"Дисконтирование "+owner)
      for(const [n,row] of events.entries())validateEvidence(row.conditional_probability,"Событие "+(n+1))
      for(const [n,row] of flows.entries())validateEvidence(row.amount,"Денежный поток "+(n+1))
      if(!dirty)return
      // Stamp only values that passed editor validation; unknown values remain missing.
      // Persist the active scenario independently before applying the packet.
      let next=structuredClone(draft)
      const stampedInputs=stampInputs(inputs,selectedScenario)
      next=put(next,p,stampedInputs)
      if(intake.schema){
        const scenarioInputsPath:Path=[...intakePath,"scenarios",selectedScenario,"forecast_prefill","inputs"]
        const existing=record(get(next,scenarioInputsPath))
        next=put(next,scenarioInputsPath,{...existing,...stampedInputs})
      }
      const stampedAssumptions:Obj={}
      for(const [key,value] of Object.entries(assumptions))stampedAssumptions[key]=stampEvidence(value,selectedScenario,inputUnits[key]||"")
      next=put(next,[...d,"assumptions"],stampedAssumptions)
      for(const [owner] of owners){
        const rate=at([...m,"discount_rate",owner])
        next=put(next,[...m,"discount_rate",owner],stampEvidence(rate,selectedScenario,"fraction"))
      }
      for(const [index,event] of events.entries()){
        next=put(next,[...m,"events",index,"conditional_probability"],stampEvidence(event.conditional_probability,selectedScenario,"fraction"))
      }
      for(const [index,flow] of flows.entries()){
        const currency=string(flow.currency)||string(model.currency)||string(at([...i,"currency"]))||"RUB"
        next=put(next,[...m,"cash_flows",index,"amount"],stampEvidence(flow.amount,selectedScenario,currency))
      }
      // The clinical identity bundle is not edited by this form. All changed
      // financial assumptions require a fresh explicit commercial approval.
      next=put(next,["candidate","review"],{status:"pending"})
      apply(next);onDirty(false)
    }catch(e){setError((e as Error).message)}
  }
  return <section aria-label="Финансовые предпосылки" className="my-4">
    <h2>Финансовые предпосылки</h2>
    <p className="caption">Доля 0,2 означает 20%. Автоматически перенесённые числа имеют статус сценария; проверь источники и допущения. Неизвестное значение остаётся пустым. После применения требуется второе подтверждение.</p>
    <fieldset disabled={disabled}>
      {!!intake.schema&&<div className="line my-3">
        <Choice label="Сценарий автоматического заполнения" value={selectedScenario} options={scenarioOptions} change={switchScenario}/>
        <p className="caption">Правки сохраняются отдельно для выбранного сценария. При переключении загружаются его собственные входы; базовый год и горизонт остаются общими. Это выбор входов одного расчёта, не автоматическое сравнение маршрутов.</p>
      </div>}
      <details open><summary>Пациенты, доступ, назначения, цена</summary>
        {choice([...d,"kind"],"Тип спроса",kinds)}
        {!kind&&<p className="caption">Выбери тип спроса для соответствующих единиц популяции.</p>}
        {fields.map(([key,label])=>{
          if((key==="access_fraction"&&"access_fraction_by_year" in inputs)||(key==="share_fraction"&&"share_fraction_by_year" in inputs))return null
          const path=[...p,key]
          const fraction=key.includes("fraction")
          const max=fraction?1:key==="base_year"?2200:key==="horizon_years"?30:undefined
          const min=key==="base_year"?1900:["horizon_years","duration_months"].includes(key)?1:0
          const step=["base_year","horizon_years","duration_months"].includes(key)?"1":"any"
          if(key in reviews)return <div key={key} className="line"><SourceReview field={key} label={label} value={reviews[key]} candidates={candidates} change={v=>change([...d,"reviews",key],v)}/><button type="button" className="btn" onClick={()=>{if(confirm("Удалить решение по источнику?"))change([...d,"reviews",key],undefined)}}>Удалить решение по источнику</button></div>
          if(key in assumptions)return <div key={key}><EvidenceField label={label+" · допущение"} value={assumptions[key]} scenarioOnly max={max} min={min} step={step} change={v=>change([...d,"assumptions",key],v)}/><button type="button" className="btn" onClick={()=>change([...d,"assumptions",key],undefined)}>Удалить допущение {label}</button></div>
          return <div key={key}>{ev(path,label,max,min,step)}{!(key in inputs)&&literatureParameter[key]&&candidates.some(x=>x.parameter===literatureParameter[key]&&x.status==="candidate"&&x.usable_in_model===false)&&<button type="button" className="btn" onClick={()=>change([...d,"reviews",key],{})}>Проверить публикацию · {label}</button>}{key in inputs&&<button type="button" className="btn" onClick={()=>change(path,undefined)}>Убрать вход {label}</button>}</div>
        })}
        {profiles.map(key=>{
          const scalar=key.replace("_by_year","")
          const rows=list(inputs[key]).map(record)
          if(key in inputs)return <div className="line my-3" key={key}>
            <strong>{profileLabels[key]} · профиль по годам</strong>
            <p className="caption">Индекс 0 — базовый год; каждый следующий индекс — следующий год прогноза. Значения должны покрывать весь горизонт.</p>
            {rows.map((entry,index)=><EvidenceField key={index} label={profileLabels[key]+" · год "+index} value={entry} max={1} change={v=>change([...p,key,index],v)}/>)}
            <div className="actions">
              <button type="button" className="btn" disabled={rows.length>=31} onClick={()=>change([...p,key],[...rows,{...pending}])}>Добавить год</button>
              <button type="button" className="btn" disabled={rows.length<=2} onClick={()=>change([...p,key],rows.slice(0,-1))}>Удалить последний год</button>
              <button type="button" className="btn" onClick={()=>change([...p,key],undefined)}>Убрать профиль</button>
            </div>
          </div>
          if(!(scalar in inputs))return <button type="button" className="btn my-2" key={key} onClick={()=>change([...p,key],[{...pending},{...pending}])}>Добавить профиль по годам · {profileLabels[key]}</button>
          return null
        })}
        {Object.keys(inputs).filter(k=>!fields.some(([x])=>x===k)&&!profiles.includes(k)).map(k=><p key={k} className="notice warn">В пакете есть вход другого типа: {k}. <button type="button" className="btn" onClick={()=>change([...p,k],undefined)}>Удалить</button></p>)}
        <p className="caption">Годовые профили заменяют скалярные доли и должны содержать одно доказательство на каждый год (индексы 0–горизонт).</p>
      </details>
      <details><summary>Единицы, валюта и горизонт денежных потоков</summary>
        {txt([...i,"currency"],"Валюта прогноза (ISO, например RUB)")}
        {txt([...i,"treatment_unit"],"Единица терапии (например упаковка)")}
        {choice([...i,"price_basis"],"База цены",[["per_treatment_unit","За единицу терапии"]])}
        {choice([...i,"launch_event_id"],"Событие коммерческого запуска",eventOptions)}
        {txt([...m,"currency"],"Валюта денежных потоков (ISO)")}
        {num([...m,"base_year"],"Базовый год денежных потоков",2200,1900)}
        {num([...m,"horizon_years"],"Горизонт денежных потоков",30,1)}
        {choice([...m,"money_basis"],"База денежных потоков",[["nominal","Номинальная"],["real","Реальная"]])}
        {choice([...m,"discount_rate_basis"],"База ставки дисконтирования",[["nominal","Номинальная"],["real","Реальная"]])}
      </details>
      <details><summary>Маршруты и полнота затрат обеих сторон</summary>
        {owners.map(([owner,label])=><div className="line my-3" key={owner}><h3>{label}</h3>
          {choice([...m,"routes",owner],"Маршрут · "+label,owner==="izvarino"?[["own_development","Собственная разработка"],["license_in","Лицензирование"],["rights_acquisition","Покупка прав"]]:[["contract_manufacturing","Контрактное производство"]],owner==="izvarino"?"Не выбрано":"Не моделируется")}
          {choice([...m,"tax_treatment",owner],"Налоги · "+label,[["pre_tax","До налогов"],["tax_cash_flows_included","Налоговые потоки включены"]])}
          {ev([...m,"discount_rate",owner],"Ставка дисконтирования · "+label,undefined,-0.999999)}
          {choice([...c,owner,"status"],"Полнота потоков · "+label,owner==="izvarino"?[["incomplete","Неполно"],["complete","Полно"]]:[["not_modelled","Не моделируется"],["incomplete","Неполно"],["complete","Полно"]])}
          {txt([...c,owner,"reviewer"],"Проверяющий · "+label)}
          {txt([...c,owner,"reviewed_at"],"Дата проверки · "+label,"date")}
          {txt([...c,owner,"rationale"],"Обоснование полноты · "+label)}
        </div>)}
      </details>
      <details><summary>События и вероятности</summary>
        <p className="caption">Год — индекс от базового года денежных потоков. CatBoost не используется как вероятность.</p>
        {events.map((row,n)=><div className="line my-3" key={n}>
          {txt([...m,"events",n,"id"],"ID события "+(n+1))}
          {choice([...m,"events",n,"parent_event_id"],"Родитель события "+(n+1),eventOptions.filter(([id])=>id!==row.id),"Без родителя")}
          {num([...m,"events",n,"year"],"Год события "+(n+1),30)}
          {ev([...m,"events",n,"conditional_probability"],"Условная вероятность события "+(n+1),1)}
          <button className="btn" type="button" onClick={()=>{if(confirm("Удалить событие? Проверь связанные потоки."))change([...m,"events"],events.filter((_,j)=>j!==n))}}>Удалить событие {n+1}</button>
        </div>)}
        <button className="btn" type="button" disabled={events.length>=16} onClick={()=>change([...m,"events"],[...events,{id:"",parent_event_id:null,year:null,conditional_probability:{...pending}}])}>Добавить событие</button>
      </details>
      <details><summary>Денежные потоки по владельцам</summary>
        <p className="caption">Не вводи выручку от продукта вручную: её создаёт адаптер прогноза. Для внутреннего трансферта нужны две согласованные записи с одним ID. Суммы не переводятся между валютами автоматически.</p>
        {flows.map((row,n)=>{
          const b:Path=[...m,"cash_flows",n], owner=string(row.owner), condition=record(row.conditional_on)
          const prefix="Поток "+(n+1)
          return <div key={n} className="line my-3"><h3>{prefix}</h3>
            {txt([...b,"id"],prefix+" · ID")}
            {choice([...b,"owner"],prefix+" · владелец",owners)}
            {choice([...b,"category"],prefix+" · категория",categories(owner,string(at([...m,"routes","izvarino"]))))}
            {choice([...b,"direction"],prefix+" · направление",[["inflow","Поступление"],["outflow","Расход"]])}
            {num([...b,"year"],prefix+" · год",30)}
            {txt([...b,"currency"],prefix+" · валюта")}
            {ev([...b,"amount"],prefix+" · сумма")}
            <Choice label={prefix+" · условие"} value={condition.event_id} options={eventOptions} empty="Без условия" change={v=>change([...b,"conditional_on"],v?{event_id:v,outcome:condition.outcome??null}:null)}/>
            {!!condition.event_id&&choice([...b,"conditional_on","outcome"],prefix+" · исход",[["success","Успех"],["failure","Неуспех"]])}
            <label className="row"><input type="checkbox" checked={row.internal_transfer===true} onChange={e=>change(b,{...row,internal_transfer:e.target.checked,transaction_id:e.target.checked?row.transaction_id??"":null})}/>{prefix} · внутренний трансферт</label>
            {row.internal_transfer===true&&txt([...b,"transaction_id"],prefix+" · ID трансферта")}
            <button className="btn" type="button" onClick={()=>{if(confirm("Удалить денежный поток?"))change([...m,"cash_flows"],flows.filter((_,j)=>j!==n))}}>Удалить {prefix}</button>
          </div>
        })}
        <button className="btn" type="button" onClick={()=>change([...m,"cash_flows"],[...flows,{id:"",owner:null,category:null,direction:null,year:null,currency:null,amount:{...pending},conditional_on:null,internal_transfer:false,transaction_id:null}])}>Добавить денежный поток</button>
      </details>
      {error&&<p role="alert">{error}</p>}
      <div className="actions my-3">
        <button type="button" className="btn primary" disabled={!dirty} onClick={save}>Применить финансовые предпосылки</button>
        <button type="button" className="btn" disabled={!dirty} onClick={discard}>Отменить правки предпосылок</button>
      </div>
      {dirty&&<p className="notice warn">Есть неприменённые правки. Примени или отмени их перед подтверждением или расчётом.</p>}
    </fieldset>
  </section>
}
