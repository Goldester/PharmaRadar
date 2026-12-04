import {test, expect, type Page} from "@playwright/test"
import {spawn, execFileSync, type ChildProcess} from "node:child_process"
import {writeFileSync} from "node:fs"
import {fileURLToPath} from "node:url"

const root=fileURLToPath(new URL("../../",import.meta.url))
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
    status:r.status,dates:r.dates||"—",links:r.links.split("\n").filter(x=>/^https?:\/\//.test(x)),context:r.context})))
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
