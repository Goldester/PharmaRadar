import {test, expect, type Page} from "@playwright/test"
import {spawn, execFileSync, type ChildProcess} from "node:child_process"
import {writeFileSync, readFileSync} from "node:fs"
import {join} from "node:path"
import {fileURLToPath} from "node:url"

const root=process.env.PHARMARADAR_RELEASE_ROOT||fileURLToPath(new URL("../../",import.meta.url))
const python=process.env.PHARMARADAR_PYTHON||"python"
let server:ChildProcess|undefined
let url=""

test.beforeAll(async()=>{
  await new Promise<void>((resolve,reject)=>{
    let output=""
    const child=spawn(python,["-m","workspace_tests.test_b_browser_server","serve"],{cwd:root,stdio:["ignore","pipe","pipe"]})
    server=child
    const timeout=setTimeout(()=>{child.kill();reject(Error("Fixture server timeout: "+output.slice(-4000)))},30000)
    child.stdout?.on("data",b=>{
      output+=String(b)
      const m=output.match(/B_CARD_URL=(http:\/\/127\.0\.0\.1:\d+)/)
      if(m){url=m[1];clearTimeout(timeout);resolve()}
    })
    child.stderr?.on("data",b=>{output+=String(b)})
    child.once("error",err=>{clearTimeout(timeout);reject(err)})
    child.once("exit",code=>{clearTimeout(timeout);reject(Error("Fixture server exited "+code+": "+output.slice(-4000)))})
  })
  await expect.poll(async()=>{
    try{return (await fetch(url+"/api/v1/status")).status}catch{return 0}
  },{timeout:20000}).toBe(200)
})
test.afterAll(async()=>{
  const child=server
  if(!child||child.exitCode!==null)return
  await new Promise<void>(resolve=>{
    const timer=setTimeout(()=>{child.kill("SIGKILL");resolve()},5000)
    child.once("exit",()=>{clearTimeout(timer);resolve()})
    child.kill()
  })
})

type Row={path:string;group:string;field:string;value:unknown;unit:string|null;status:string;dates:string;links:string;reason:unknown;context:string}
type Projection={cards:{index:number;rows:Row[]}[]}
const shown=(v:unknown)=>v==null?"Не установлено":typeof v==="object"?JSON.stringify(v):String(v)

const displayedStatus=(value:string)=>({
  needs_manual_review:"Требуется проверка",
  source_unavailable:"Источник недоступен",
  not_found_in_checked_edition:"В проверенной редакции не найдено",
} as Record<string,string>)[value]||value

async function verifyCard(page:Page,projection:Projection,index:number){
  const card=page.getByRole("region",{name:"Коммерческая карточка"})
  await expect(card).toBeVisible()
  const rows=projection.cards.find(c=>c.index===index)!.rows
  const groups=[...new Set(rows.map(r=>r.group))]
  const ordered=groups.flatMap(g=>rows.filter(r=>r.group===g))
  const rendered=await card.locator("tbody tr").evaluateAll(trs=>trs.map(tr=>{
    const cells=[...tr.querySelectorAll("td")]
    return {path:tr.getAttribute("data-path"),field:cells[0].textContent,value:cells[1].textContent,
      unit:cells[2].textContent,status:cells[3].textContent,dates:cells[4].textContent,
      links:[...cells[5].querySelectorAll("a")].map(a=>a.getAttribute("href")),
      context:cells[6].querySelector("pre")?.textContent}
  }))
  expect(rendered).toEqual(ordered.map(r=>({path:r.path,field:r.field,value:shown(r.value),unit:r.unit||"—",
    status:displayedStatus(r.status),dates:r.dates||"—",links:r.links.split("\n").filter(x=>/^https?:\/\//.test(x)),context:r.context})))
  return card
}

async function exportAndCompare(page:Page,projection:Projection,outputPath:(s:string)=>string){
  const xlsx=outputPath("downloaded.xlsx"), json=outputPath("projection.json")
  const card=page.getByRole("region",{name:"Коммерческая карточка"})
  const pending=page.waitForEvent("download")
  await card.getByRole("link",{name:"Скачать XLSX (все показания)"}).click()
  const download=await pending
  expect(download.suggestedFilename()).toMatch(/\.xlsx$/)
  await download.saveAs(xlsx)
  writeFileSync(json,JSON.stringify(projection),"utf8")
  const output=execFileSync(python,["-m","workspace_tests.test_b_browser_server","check",xlsx,json],{cwd:root,encoding:"utf8"})
  expect(output).toContain("XLSX parity:")
}

for(const [name,expected] of [
  ["ралинепаг",[120,120,36,null,468,163800000]],
  ["дупилумаб",[1000,500,100,0,1300,123000]],
] as const){
  test("real API + browser + downloaded workbook: "+name,async({page},info)=>{
    await page.goto(url+"/#commercial")
    await page.getByRole("textbox",{name:"Вещество"}).fill(name)
    const response=page.waitForResponse(r=>/\/api\/v1\/jobs\/[^/]+\/card$/.test(r.url())&&r.ok())
    await page.getByRole("button",{name:"Собрать досье"}).click()
    const projection:Projection=await (await response).json()
    await expect(page.getByRole("region",{name:"Коммерческая карточка"})).toBeVisible()
    expect(projection.cards[0].rows.filter(r=>r.group.endsWith(" · base")).map(r=>r.value)).toEqual(expected)
    await verifyCard(page,projection,0)
    if(name==="ралинепаг"){
      expect(projection.cards.length).toBe(2)
      await page.getByRole("combobox",{name:"Показание и опорный протокол"}).selectOption("1")
      await expect(page.getByRole("region",{name:"Коммерческая карточка"})).toBeVisible()
      await verifyCard(page,projection,1)
    }
    await exportAndCompare(page,projection,s=>info.outputPath(s))
  })
}

test("real ranking Top-3 -> batch -> individual XLSX despite one failed molecule",async({page},info)=>{
  await page.goto(url+"/#radar?top=3")
  const panel=page.getByRole("region",{name:"Коммерческий анализ Top-N"})
  await panel.getByRole("button",{name:/Отправить Top-N/}).click()
  await expect(panel.getByText("Ошибка сбора",{exact:false})).toBeVisible()
  await expect(panel.getByRole("button",{name:"Открыть · ралинепаг"})).toBeVisible()
  await expect(panel.getByRole("button",{name:"Открыть · дупилумаб"})).toBeVisible()
  await expect(panel.getByText("Предварительное досье",{exact:true})).toHaveCount(2)
  const response=page.waitForResponse(r=>/\/api\/v1\/jobs\/[^/]+\/card\?item=2$/.test(r.url())&&r.ok())
  await panel.getByRole("button",{name:"Открыть · дупилумаб"}).click()
  const projection:Projection=await (await response).json()
  const card=page.getByRole("region",{name:"Коммерческая карточка"})
  await expect(card).toBeVisible()
  expect(projection.cards[0].rows.find(r=>r.group==="Происхождение рейтинга"&&r.field==="rank")?.value).toBe(3)
  expect(projection.cards[0].rows.find(r=>r.group==="Происхождение рейтинга"&&r.field==="score_date")?.value).toBe("2026-01-01")
  await verifyCard(page,projection,0)
  await exportAndCompare(page,projection,s=>info.outputPath(s))
})


test("two expert forms, stale identity rejection and no finance bypass",async({page})=>{
  await page.goto(url+"/#commercial?tab=1")
  const editor=page.getByRole("textbox",{name:"Пакет проверки"})
  // Isolated test-only packet intentionally lacks the data needed by finance.
  const packet={schema_version:1,candidate:{label:"synthetic",indication:"Synthetic condition",nct:"NCT00000001",
    registry_match:{source:{sha256:"synthetic"}},discovery:{cohort:{age:"adult"}},
    review_decisions:{nct:"NCT00000001",assumptions:{}},identity_review:{status:"pending"},review:{status:"pending"}},
    patient_forecast:{inputs:{eligible:null}}}
  await editor.fill(JSON.stringify(packet))
  const panel=page.getByRole("region",{name:"Формы экспертных подтверждений"})
  const identity=panel.locator("form").nth(0), commercial=panel.locator("form").nth(1)
  const fill=async(form:typeof identity,name:string)=>{
    await form.getByLabel("Эксперт").fill(name)
    await form.getByLabel("Дата проверки").fill("2026-01-01")
    await form.getByLabel("Обоснование").fill("Synthetic check")
  }
  await expect(commercial.getByRole("button")).toBeDisabled()
  await fill(identity,"Test reviewer A")
  await identity.getByLabel("Источник / локатор доказательства").fill("synthetic locator")
  for(const box of await identity.getByRole("checkbox").all())await box.check()
  await identity.getByRole("button").click()
  await expect(commercial.getByRole("button")).toBeEnabled()
  let saved=JSON.parse(await editor.inputValue())
  expect(saved.candidate.identity_review.approved_evidence_sha256).toMatch(/^[a-f0-9]{64}$/)
  expect(saved.candidate.review.status).toBe("pending")
  saved.candidate.discovery.cohort.age="changed"
  await editor.fill(JSON.stringify(saved))
  await fill(commercial,"Test reviewer B")
  await commercial.getByRole("checkbox").check()
  await commercial.getByRole("button").click()
  await expect(page.getByRole("alert")).toContainText("устарело")
  expect(JSON.parse(await editor.inputValue()).candidate.review.status).toBe("pending")
  // Reapprove the changed identity; then commercial review can be recorded.
  await fill(identity,"Test reviewer A")
  await identity.getByLabel("Источник / локатор доказательства").fill("synthetic locator")
  for(const box of await identity.getByRole("checkbox").all())await box.check()
  await identity.getByRole("button").click()
  await expect.poll(async()=>JSON.parse(await editor.inputValue()).candidate.identity_review.approved_evidence_sha256).not.toBe(saved.candidate.identity_review.approved_evidence_sha256)
  await fill(commercial,"Test reviewer B")
  await commercial.getByRole("checkbox").check()
  await commercial.getByRole("button").click()
  await expect.poll(async()=>JSON.parse(await editor.inputValue()).candidate.review.status).toBe("approved")
  const approved=JSON.parse(await editor.inputValue())
  expect(approved.candidate.review.approved_input_sha256).toMatch(/^[a-f0-9]{64}$/)
  expect(approved.patient_forecast.inputs.eligible).toBeNull()
  await page.getByRole("button",{name:"Проверить и рассчитать"}).click()
  await expect(page.getByRole("alert")).toBeVisible()
  await expect(page.getByRole("heading",{name:/Пациенты и сценарная выручка/})).toHaveCount(0)
})


test("README launch from clean unpacked ZIP uses the packaged client without overrides",async({page,request})=>{
  const normal=process.env.PHARMARADAR_ZIP_URL
  test.skip(!normal,"Set PHARMARADAR_ZIP_URL to run installed-package acceptance")
  const url=normal!
  const html=readFileSync(join(root,"pharmaradar","static","index.html"))
  const actual=await request.get(url+"/")
  expect(actual.ok()).toBeTruthy()
  expect(await actual.body()).toEqual(html)
  for(const [,asset] of html.toString("utf8").matchAll(/(?:src|href)="(\/assets\/[\w.-]+\.(?:js|css))"/g)){
    const response=await request.get(url+asset)
    expect(response.ok()).toBeTruthy()
    expect(await response.body()).toEqual(readFileSync(join(root,"pharmaradar","static",asset.slice(1))))
  }
  const status=await (await request.get(url+"/api/v1/status")).json()
  expect(status.active).toBeNull()
  expect(await (await request.get(url+"/api/v1/models")).json()).toEqual([])
  await page.goto(url+"/")
  await expect(page.getByRole("heading",{name:"Начало работы"})).toBeVisible()
  await page.getByRole("link",{name:"Коммерческий анализ",exact:true}).click()
  await expect(page.getByRole("textbox",{name:"Вещество"})).toBeVisible()
  await page.getByRole("button",{name:"Проверка и расчёт"}).click()
  await page.getByRole("textbox",{name:"Пакет проверки"}).fill(JSON.stringify({candidate:{label:"synthetic",nct:"NCT00000001",indication:"Test"}}))
  await expect(page.getByRole("region",{name:"Формы экспертных подтверждений"})).toBeVisible()
})


test("incomplete scenario package shows the exact route-draft blocker",async({page})=>{
  await page.goto(url+"#commercial?tab=1")
  const editor=page.getByRole("textbox",{name:"Пакет проверки"})
  await editor.fill(JSON.stringify({
    schema:"pharmaradar.commercial.route_comparison.v1",
    conditional_policy:"pharmaradar.conditional_stress_grid.v1",
    status:"blocked",
    readiness:{reason:"Не хватает обязательной цены нетто.",calculation_blockers:[
      {scenario:"base",field:"manufacturer_net_rub_per_pack",reason:"Нет проверенной цены нетто производителя."}
    ]},
    blockers:[
      {scenario:"base",field:"manufacturer_net_rub_per_pack",reason:"Нет проверенной цены нетто производителя."}
    ],
    routes:{}
  }))
  const alert=page.getByRole("alert",{name:"Блокировка финансового расчёта"})
  await expect(alert).toBeVisible()
  await expect(alert).toContainText("Финансовый расчёт заблокирован")
  await expect(alert).toContainText("Базовый")
  await expect(alert).toContainText("manufacturer_net_rub_per_pack")
  await expect(alert).toContainText("Нет проверенной цены нетто производителя.")
})

test("numeric route scenarios with both approvals stay blocked when readiness is false",async({page})=>{
  await page.goto(url+"#commercial?tab=1")
  const scenarioNames=["pessimistic","base","optimistic"] as const
  const routeNames=["development","licensing","localization","rights_acquisition"] as const
  const numericInputs={
    existing_eligible:[100,120,140],
    new_eligible_annual:[10,20,30],
    access_fraction:[0.5,0.6,0.7],
    share_fraction:[0.1,0.15,0.2],
    units_per_month:[1,1,1],
    duration_months:[6,9,12],
    net_price_per_unit:[5000,10000,15000],
    variable_cost_per_unit:[1000,1000,1000],
    royalty_fraction:[0.05,0.05,0.05],
    fixed_annual_cost:[1000000,1000000,1000000],
    monthly_discontinuation_fraction:[0.1,0.05,0.02],
  } as const
  const units:Record<string,string>={
    existing_eligible:"patients",new_eligible_annual:"patients/year",
    access_fraction:"fraction",share_fraction:"fraction",units_per_month:"units/month",
    duration_months:"months",net_price_per_unit:"RUB/unit",variable_cost_per_unit:"RUB/unit",
    royalty_fraction:"fraction",fixed_annual_cost:"RUB/year",
    monthly_discontinuation_fraction:"fraction",
  }
  const cases=Object.fromEntries(scenarioNames.map((scenario,index)=>[
    scenario,{
      candidate:{
        identity_review:{status:"approved",approved_evidence_sha256:"a".repeat(64)},
        review:{status:"approved",approved_input_sha256:"b".repeat(64)},
      },
      patient_forecast:{inputs:Object.fromEntries(Object.entries(numericInputs).map(([field,values])=>[
        field,{status:"scenario",value:values[index],unit:units[field],assumption:"Synthetic QA input",
          method:"Browser regression fixture",confidence:"very_low",provenance_tier:"stress",
          usable_in_financial_model:true,scenario_id:scenario},
      ]))},
      cashflow_model:{cash_flows:[{
        id:"qa-upfront",owner:"izvarino",category:"license_upfront",direction:"outflow",year:0,
        amount:{status:"scenario",value:100000,unit:"RUB",assumption:"Synthetic QA cash flow",
          method:"Browser regression fixture",confidence:"very_low",provenance_tier:"stress",
          usable_in_financial_model:true},
      }]},
    },
  ]))
  const routes=Object.fromEntries(routeNames.map(route=>[route,{cases}]))
  const blockers=[{
    scenario:"base",field:"manufacturer_net_rub_per_pack",
    reason:"Нет проверенной цены нетто производителя.",
  }]
  const packet={
    schema:"pharmaradar.commercial.route_comparison.v1",
    conditional_policy:"pharmaradar.conditional_stress_grid.v1",
    status:"blocked",
    readiness:{
      status:"partial",can_calculate_npv:false,
      reason:"Проверка QA: расчёт запрещён, несмотря на заполненные входы и оба подтверждения.",
      calculation_blockers:blockers,
    },
    blockers,routes,
  }
  // The fixture intentionally contains numeric inputs for all 12 route/scenario
  // combinations and both approvals. Only the authoritative readiness gate is false.
  const editor=page.getByRole("textbox",{name:"Пакет проверки"})
  await editor.fill(JSON.stringify(packet))
  const alert=page.getByRole("alert",{name:"Блокировка финансового расчёта"})
  await expect(alert).toBeVisible()
  await expect(alert).toContainText("Финансовый расчёт заблокирован")
  await expect(alert).toContainText("Проверка QA: расчёт запрещён")
  await expect(alert).toContainText("Базовый")
  await expect(alert).toContainText("manufacturer_net_rub_per_pack")
  await expect(alert).toContainText("Нет проверенной цены нетто производителя.")
  await expect(page.getByRole("link",{name:"Скачать XLSX",exact:true})).toHaveCount(0)
  await expect(page.getByRole("heading",{name:/Пациенты и сценарная выручка/})).toHaveCount(0)
})

test("very_low confidence is rendered as Очень низкая in the conditional route draft",async({page})=>{
  await page.goto(url+"#commercial?tab=1")
  const editor=page.getByRole("textbox",{name:"Пакет проверки"})
  const packet={
    schema:"pharmaradar.commercial.route_comparison.v1",
    conditional_policy:"pharmaradar.conditional_stress_grid.v1",
    status:"draft",
    conditional_notice:"Synthetic QA fixture; not a commercial conclusion.",
    routes:{development:{cases:{base:{
      candidate:{review_decisions:{kind:"chronic"}},
      patient_forecast:{inputs:{
        existing_eligible:{value:100,unit:"patients",status:"scenario",confidence:"very_low",
          provenance_tier:"stress",assumption:"Synthetic low-confidence input"},
      }},
      integration:{treatment_unit:"pack"},
      cashflow_model:{discount_rate:{},events:[],cash_flows:[]},
    }}}},
  }
  await editor.fill(JSON.stringify(packet))
  await page.getByText("Разработка",{exact:true}).click()
  await page.getByText("Базовый",{exact:true}).click()
  const table=page.locator("table").filter({hasText:"Исходная условная когорта"})
  await expect(table).toContainText("Очень низкая")
})

test("structured assumptions preserve identity and invalidate only commercial approval",async({page})=>{
  await page.goto(url+"/#commercial?tab=1")
  const editor=page.getByRole("textbox",{name:"Пакет проверки"})
  const packet={schema_version:1,candidate:{label:"synthetic",indication:"Synthetic condition",nct:"NCT00000001",
    registry_match:{source:{sha256:"synthetic"}},discovery:{cohort:{nct:"NCT00000001"},evidence_candidates:[]},
    review_decisions:{kind:"chronic",nct:"NCT00000001",reviews:{},assumptions:{}},
    identity_review:{status:"approved",approved_evidence_sha256:"identity-original"},
    review:{status:"approved",approved_input_sha256:"commercial-original"}},
    patient_forecast:{inputs:{base_year:{status:"scenario",value:2027,assumption:"Synthetic year"},horizon_years:{status:"scenario",value:5,assumption:"Synthetic horizon"}}},
    integration:{currency:"RUB",treatment_unit:"pack",price_basis:"per_treatment_unit",launch_event_id:"commercial_launch"},
    cashflow_model:{currency:"RUB",base_year:2026,horizon_years:6,money_basis:"nominal",discount_rate_basis:"nominal",
      routes:{izvarino:"license_in",manufacturing_partner:null},tax_treatment:{izvarino:"pre_tax",manufacturing_partner:"pre_tax"},
      discount_rate:{izvarino:{status:"missing",value:null,missing_reason:"Synthetic missing discount"},manufacturing_partner:{status:"missing",value:null,missing_reason:"Not modelled"}},
      events:[{id:"commercial_launch",parent_event_id:null,year:1,conditional_probability:{status:"missing",value:null,missing_reason:"Not established"}}],cash_flows:[]},
    cashflow_coverage:{izvarino:{status:"incomplete"},manufacturing_partner:{status:"not_modelled"}},
    unrelated:{keep:"unchanged"}}
  await editor.fill(JSON.stringify(packet))
  const panel=page.getByRole("region",{name:"Финансовые предпосылки"})
  await expect(panel).toBeVisible()
  const access="Доступ, доля 0–1"
  await panel.getByLabel(access+" · статус",{exact:true}).selectOption("scenario")
  await panel.getByLabel(access+" · значение",{exact:true}).fill("0")
  await expect(page.getByRole("button",{name:"Проверить и рассчитать"})).toBeDisabled()
  await expect(editor).toBeDisabled()
  await panel.getByRole("button",{name:"Применить финансовые предпосылки"}).click()
  await expect(panel.getByRole("alert")).toContainText("обоснование")
  await panel.getByLabel(access+" · обоснование сценария",{exact:true}).fill("Synthetic zero access")
  await panel.getByText("Денежные потоки по владельцам",{exact:true}).click()
  await panel.getByRole("button",{name:"Добавить денежный поток"}).click()
  await panel.getByLabel("Поток 1 · ID",{exact:true}).fill("test-cost")
  await panel.getByLabel("Поток 1 · владелец",{exact:true}).selectOption("izvarino")
  await panel.getByLabel("Поток 1 · категория",{exact:true}).selectOption("license_upfront")
  await panel.getByLabel("Поток 1 · направление",{exact:true}).selectOption("outflow")
  await panel.getByLabel("Поток 1 · год",{exact:true}).fill("0")
  await panel.getByLabel("Поток 1 · валюта",{exact:true}).fill("RUB")
  await panel.getByLabel("Поток 1 · сумма · причина отсутствия",{exact:true}).fill("No term sheet")
  await panel.getByRole("button",{name:"Применить финансовые предпосылки"}).click()
  await expect(editor).toBeEnabled()
  const saved=JSON.parse(await editor.inputValue())
  expect(saved.patient_forecast.inputs.access_fraction).toMatchObject({
    status:"scenario",value:0,assumption:"Synthetic zero access",unit:"fraction",
    confidence:"low",provenance_tier:"manual_scenario",usable_in_financial_model:true,
    scenario_id:"base",intake_scenario:"base",method:"User-entered scenario assumption."
  })
  expect(saved.cashflow_model.cash_flows[0]).toMatchObject({id:"test-cost",owner:"izvarino",category:"license_upfront",year:0,amount:{status:"missing",value:null,missing_reason:"No term sheet"}})
  expect(saved.candidate.identity_review).toEqual(packet.candidate.identity_review)
  expect(saved.candidate.discovery).toEqual(packet.candidate.discovery)
  expect(saved.candidate.review).toEqual({status:"pending"})
  expect(saved.unrelated).toEqual(packet.unrelated)
  await panel.getByLabel(access+" · значение",{exact:true}).fill("0.5")
  await panel.getByRole("button",{name:"Отменить правки предпосылок"}).click()
  expect(JSON.parse(await editor.inputValue())).toEqual(saved)
})


test("ordinary README process: upload pending packet, fill forms, approve, calculate, export XLSX and reject stale finance",async({page},info)=>{
  test.setTimeout(180_000)
  const normal=process.env.PHARMARADAR_ZIP_URL
  test.skip(!normal,"Set PHARMARADAR_ZIP_URL to run installed-package acceptance")
  await page.goto(normal+"/#commercial?tab=1")
  const nct="NCT00000001", label="Synthetic only", indication="Synthetic condition"
  // Fabricated source receipts are deliberately test-only and never stored in
  // the distributable profile or represented as evidence for a real molecule.
  const source={url:"https://clinicaltrials.gov/api/v2/studies/"+nct,retrieved_at:"2026-01-01T00:00:00Z",sha256:"a".repeat(64)}
  const missing=(reason:string)=>({status:"missing",value:null,missing_reason:reason})
  const packet={schema_version:1,candidate:{nct,label,indication,molecule_id:null,ranking_provenance:null,
    selection_provenance:{schema:"pharmaradar.commercial.direct_selection.v1",source:"user_query",query:label,nct,indication,draft_sha256:"b".repeat(64),search_terms:[label],registry_source:source,cohort_source:source},
    registry_match:{nct,exact_match:true,matched_search_terms:[label],matched_interventions:[label],matched_intervention_types:["DRUG"],conditions:[indication],source},
    discovery:{cohort:{nct,source,conditions:[indication],interventions:[{type:"DRUG",name:label}]},review_triage:{focus_condition:indication},evidence_candidates:[]},
    review_decisions:{kind:null,nct,reviews:{},assumptions:{}},identity_review:{status:"pending"},review:{status:"pending"}},
    patient_forecast:{inputs:{}},integration:{currency:null,treatment_unit:null,price_basis:null,launch_event_id:"commercial_launch"},
    cashflow_model:{currency:null,base_year:null,horizon_years:null,money_basis:null,discount_rate_basis:null,routes:{izvarino:null,manufacturing_partner:null},tax_treatment:{izvarino:null,manufacturing_partner:null},
      discount_rate:{izvarino:missing("Not supplied"),manufacturing_partner:missing("Not modelled")},
      events:[{id:"commercial_launch",parent_event_id:null,year:null,conditional_probability:missing("Not supplied")}],cash_flows:[]},
    cashflow_coverage:{izvarino:{status:"incomplete"},manufacturing_partner:{status:"not_modelled"}}}
  await page.getByLabel("Открыть пакет для проверки").setInputFiles({name:"synthetic-pending.json",mimeType:"application/json",buffer:Buffer.from(JSON.stringify(packet))})
  const editor=page.getByRole("textbox",{name:"Пакет проверки"})
  const panel=page.getByRole("region",{name:"Финансовые предпосылки"})
  const approvals=page.getByRole("region",{name:"Формы экспертных подтверждений"})
  const identity=approvals.locator("form").nth(0), commercial=approvals.locator("form").nth(1)
  const approve=async(form:typeof identity,who:string,first=false)=>{
    await form.getByLabel("Эксперт").fill(who)
    await form.getByLabel("Дата проверки").fill("2026-01-01")
    await form.getByLabel("Обоснование").fill("Synthetic only")
    if(first)await form.getByLabel("Источник / локатор доказательства").fill("Synthetic locator")
    for(const box of await form.getByRole("checkbox").all())await box.check()
    await form.getByRole("button").click()
  }
  await approve(identity,"Synthetic reviewer A",true)
  await expect.poll(async()=>JSON.parse(await editor.inputValue()).candidate.identity_review.status).toBe("approved")
  const identityDigest=JSON.parse(await editor.inputValue()).candidate.identity_review.approved_evidence_sha256
  const select=async(name:string,value:string)=>panel.getByLabel(name,{exact:true}).selectOption(value)
  const fill=async(name:string,value:string)=>panel.getByLabel(name,{exact:true}).fill(value)
  const evidence=async(name:string,value:number)=>{
    await select(name+" · статус","scenario")
    await fill(name+" · значение",String(value))
    await fill(name+" · обоснование сценария","Synthetic only")
  }
  await select("Тип спроса","chronic")
  for(const [name,value] of [
    ["Первый полный год лечения",2027],["Горизонт прогноза, лет",2],
    ["Подходящие пациенты к запуску, человек",120],["Новые подходящие пациенты, человек/год",0],
    ["Доступ, доля 0–1",1],["Доля назначений, 0–1",1],["Единиц терапии в месяц / за курс",1],
    ["Длительность, целых месяцев",12],["Цена нетто за единицу терапии",10],
    ["Переменные затраты на единицу",0],["Роялти, доля 0–1",0],["Постоянные затраты за год",0],
    ["Прекращение терапии в месяц, доля 0–1",0],
  ] as const)await evidence(name,value)
  await panel.getByText("Единицы, валюта и горизонт денежных потоков",{exact:true}).click()
  await fill("Валюта прогноза (ISO, например RUB)","RUB")
  await fill("Единица терапии (например упаковка)","pack")
  await select("База цены","per_treatment_unit")
  await fill("Валюта денежных потоков (ISO)","RUB")
  await fill("Базовый год денежных потоков","2026")
  await fill("Горизонт денежных потоков","3")
  await select("База денежных потоков","nominal")
  await select("База ставки дисконтирования","nominal")
  await panel.getByText("Маршруты и полнота затрат обеих сторон",{exact:true}).click()
  await select("Маршрут · Изварино","license_in")
  await evidence("Ставка дисконтирования · Изварино",.1)
  for(const owner of ["Изварино","Производственный партнёр"]){
    await select("Налоги · "+owner,"pre_tax")
    await select("Полнота потоков · "+owner,owner==="Изварино"?"complete":"not_modelled")
    await fill("Проверяющий · "+owner,"Synthetic reviewer")
    await fill("Дата проверки · "+owner,"2026-01-01")
    await fill("Обоснование полноты · "+owner,"Synthetic only")
  }
  await panel.getByText("События и вероятности",{exact:true}).click()
  await fill("Год события 1","1")
  await evidence("Условная вероятность события 1",1)
  await panel.getByText("Денежные потоки по владельцам",{exact:true}).click()
  await panel.getByRole("button",{name:"Добавить денежный поток"}).click()
  await fill("Поток 1 · ID","synthetic-upfront")
  await select("Поток 1 · владелец","izvarino")
  await select("Поток 1 · категория","license_upfront")
  await select("Поток 1 · направление","outflow")
  await fill("Поток 1 · год","0")
  await fill("Поток 1 · валюта","RUB")
  await evidence("Поток 1 · сумма",100)
  await panel.getByRole("button",{name:"Применить финансовые предпосылки"}).click()
  await expect(editor).toBeEnabled()
  const saved=JSON.parse(await editor.inputValue())
  expect(saved.candidate.identity_review.approved_evidence_sha256).toBe(identityDigest)
  expect(saved.candidate.review.status).toBe("pending")
  await approve(commercial,"Synthetic reviewer B")
  await expect.poll(async()=>JSON.parse(await editor.inputValue()).candidate.review.status).toBe("approved")
  await page.getByRole("button",{name:"Проверить и рассчитать"}).click()
  await expect(page.getByRole("heading",{name:/Пациенты и сценарная выручка/})).toBeVisible({timeout:15000})
  const table=page.getByRole("table").filter({has:page.getByRole("columnheader",{name:"Выручка",exact:true})})
  expect(await table.locator("tbody tr").count()).toBe(3)
  expect(await table.locator("tbody tr td:last-child").evaluateAll(cells=>cells.map(c=>c.getAttribute("title")))).toEqual(["7800","6600","0"])
  await expect(page.getByRole("heading",{name:"Изварино Фарма"})).toBeVisible()
  await expect(page.getByText(/12[\s\u00a0]?445,45/).first()).toBeVisible()
  const uiRevenue=await table.locator("tbody tr td:last-child").evaluateAll(cells=>cells.map(c=>c.getAttribute("title")))
  const financeXlsx=page.getByRole("link",{name:"Скачать XLSX"}).last()
  await expect(financeXlsx).toBeVisible()
  const [financeDownload]=await Promise.all([page.waitForEvent("download"),financeXlsx.click()])
  expect(financeDownload.suggestedFilename()).toMatch(/\.xlsx$/i)
  const workbook=info.outputPath("ordinary-finance.xlsx")
  await financeDownload.saveAs(workbook)
  const parity=execFileSync(python,["-c",String.raw`
import json,math,sys
from openpyxl import load_workbook
book=load_workbook(sys.argv[1],data_only=True)
required={"Итог","Воронка","Сценарии","Годовой прогноз","Денежные потоки","Подтверждения"}
assert required.issubset(book.sheetnames), sorted(required-set(book.sheetnames))
annual=[row for row in book["Годовой прогноз"].iter_rows(min_row=2,values_only=True) if row[0]=="Досье · Базовый"]
actual=[float(row[8]) for row in annual if row[8] is not None]
expected=[float(value) for value in json.loads(sys.argv[2])]
assert actual==expected, (actual,expected)
# This finance-only packet has no preliminary indication funnel; card/funnel XLSX parity is checked above.
assert book["Воронка"].max_row==1
scenarios=[row for row in book["Сценарии"].iter_rows(min_row=2,values_only=True) if row[0]=="Досье · Базовый" and row[2]=="Изварино"]
assert len(scenarios)==1 and math.isclose(scenarios[0][5],12445.454545454544,rel_tol=0,abs_tol=1e-8), scenarios
gates={row[2]:row[3] for row in book["Подтверждения"].iter_rows(min_row=2,values_only=True) if row[1]=="Базовый"}
assert gates.get("Идентичность")=="Подтверждено" and gates.get("Коммерческие предпосылки")=="Подтверждено", gates
print("Ordinary UI/XLSX parity: revenue=7800,6600,0; NPV=12445.454545; approvals=identity/commercial")
`,workbook,JSON.stringify(uiRevenue)],{cwd:root,encoding:"utf8"})
  expect(parity).toContain("Ordinary UI/XLSX parity: revenue=7800,6600,0; NPV=12445.454545; approvals=identity/commercial")
  // A later edit cannot silently reuse the old signed financial inputs.
  await fill("Цена нетто за единицу терапии · значение","20")
  await expect(page.getByRole("heading",{name:/Пациенты и сценарная выручка/})).toHaveCount(0)
  await expect(page.getByRole("link",{name:"Скачать XLSX",exact:true})).toHaveCount(0)
  await expect(page.getByText("Предыдущий расчёт относится к прежним предпосылкам.",{exact:false})).toBeVisible()
  await panel.getByRole("button",{name:"Применить финансовые предпосылки"}).click()
  await expect.poll(async()=>JSON.parse(await editor.inputValue()).candidate.review.status).toBe("pending")
  await page.getByRole("button",{name:"Проверить и рассчитать"}).click()
  await expect(page.getByRole("alert")).toContainText("Расчёт отклонён",{timeout:15000})
})


test("changing literature candidate discards attestations and never auto-promotes a number",async({page})=>{
  await page.goto(url+"/#commercial?tab=1")
  const label="Подходящие пациенты к запуску, человек"
  const candidate=(id:string,raw_value:string)=>({id,raw_value,parameter:"prevalence",status:"candidate",usable_in_model:false,quote:"Synthetic "+raw_value,url:"https://europepmc.org/article/MED/00000000"})
  const packet={schema_version:1,candidate:{nct:"NCT00000001",indication:"Synthetic condition",label:"Synthetic only",review_decisions:{kind:"chronic",nct:"NCT00000001",reviews:{},assumptions:{}},discovery:{cohort:{nct:"NCT00000001"},evidence_candidates:[candidate("a","100 patients"),candidate("b","200 patients")]},review:{status:"pending"}},
    patient_forecast:{inputs:{}},cashflow_model:{discount_rate:{izvarino:{status:"missing",value:null,missing_reason:"Missing"},manufacturing_partner:{status:"missing",value:null,missing_reason:"Not modelled"}},events:[],cash_flows:[]}}
  const editor=page.getByRole("textbox",{name:"Пакет проверки"})
  await editor.fill(JSON.stringify(packet))
  const panel=page.getByRole("region",{name:"Финансовые предпосылки"})
  await panel.getByRole("button",{name:"Проверить публикацию · "+label,exact:true}).click()
  await panel.getByLabel(label+" · кандидат источника",{exact:true}).selectOption("a")
  await panel.getByLabel(label+" · Эксперт источника",{exact:true}).fill("Synthetic reviewer")
  await panel.getByLabel("Источник проверен",{exact:true}).check()
  await panel.getByLabel("Соответствие целевой когорте подтверждено",{exact:true}).check()
  await panel.getByLabel(label+" · кандидат источника",{exact:true}).selectOption("b")
  await expect(panel.getByLabel("Источник проверен",{exact:true})).not.toBeChecked()
  await expect(panel.getByLabel("Соответствие целевой когорте подтверждено",{exact:true})).not.toBeChecked()
  await expect(panel.getByLabel(label+" · Эксперт источника",{exact:true})).toHaveValue("")
  await panel.getByRole("button",{name:"Применить финансовые предпосылки"}).click()
  await expect(panel.getByRole("alert")).toContainText("завершите проверку")
  await panel.getByRole("button",{name:"Отменить правки предпосылок"}).click()
  expect(JSON.parse(await editor.inputValue())).toEqual(packet)
})


for(const [name,blocker] of [["цимелотан","identity"],["юмифлоксан","registry/indication"]] as const){
  test("no fabricated NCT: diagnostic card and workbook "+name,async({page},info)=>{
    await page.goto(url+"/#commercial")
    await page.getByRole("textbox",{name:"Вещество"}).fill(name)
    const response=page.waitForResponse(r=>/\/api\/v1\/jobs\/[^/]+\/card$/.test(r.url())&&r.ok())
    await page.getByRole("button",{name:"Собрать досье"}).click()
    const projection=await (await response).json()
    expect(projection.diagnostic).toBe(true)
    expect(projection.cards[0].nct).toBeNull()
    expect(projection.cards[0].rows.find((r:Row)=>r.field==="Первый блокер").value).toBe(blocker)
    expect(projection.cards[0].rows.filter((r:Row)=>r.group==="Воронка не построена").map((r:Row)=>r.value)).toEqual(Array(6).fill(null))
    await verifyCard(page,projection,0)
    await exportAndCompare(page,projection,s=>info.outputPath(s))
    await expect(page.getByRole("button",{name:"Подготовить для проверки"})).toHaveCount(0)
  })
}
