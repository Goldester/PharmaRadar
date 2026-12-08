import { test, expect } from "@playwright/test"
import type { Model, Mol, Page, Study } from "../src/types"
import type { Status } from "../src/settings"
import type { Validation } from "../src/validation"
let status: Status
let models: Model[]
test.beforeAll(async ({ request }) => {
  status = await (await request.get("/api/v1/status")).json()
  models = status.active ? await (await request.get("/api/v1/models")).json() : []
})
test("fresh install starts with storage and source choices", async ({ page }, info) => {
  test.skip(!!status.active, "Requires a fresh home")
  await page.goto("/")
  await expect(page.getByRole("heading", { name: "Начало работы" })).toBeVisible()
  await expect(page.getByRole("button", { name: "Выбрать папку" })).toBeVisible()
  await expect(page.getByRole("button", { name: "Получить выборку" })).toBeEnabled()
  await expect(page.getByRole("button", { name: "Переобучить модели" })).toBeVisible()
  await page.screenshot({ path: info.outputPath("setup.png") })
  await page.getByText("Источники, условия и объёмы загрузки").click()
  await page.getByRole("searchbox").fill("AACT")
  const source = page
    .getByRole("article")
    .filter({ has: page.getByRole("heading", { name: /AACT/ }) })
    .first()
  await source.getByText("Получение данных").click()
  await expect(source.getByRole("button", { name: "Импортировать" })).toBeDisabled()
  await source
    .locator("input[type=file]")
    .setInputFiles({ name: "20260901_flat.zip", mimeType: "application/zip", buffer: Buffer.from("") })
  await expect(source.locator("input[type=date]").first()).toHaveValue("2026-09-01")
})
test("therapy view presents population evidence separately from the four countries", async ({ page }) => {
  // Synthetic API result for a rendering regression; real providers are checked separately.
  await page.route("**/api/v1/jobs", async (route) => {
    expect(route.request().postDataJSON()).toMatchObject({ kind: "therapy", query: "N18", live: false })
    await route.fulfill({ json: {
      id: "synthetic-therapy", status: "done", result: {
        resolution: { selected: { code: "N18", name_ru: "Синтетический пример" } },
        countries: [
          { country: "RU", status: "needs_manual_review", guideline_evidence: [
            { original: "Синтетический класс РФ", evidence_status: "machine_extracted_class" },
          ] },
          { country: "US", status: "found",
            guideline_gap_reason: "Клиническая проверка требуется",
            guideline_coverage: { indexed_reviewed: 0, regulatory_label_evidence: 1 },
            source_status_counts: {
              not_found_in_checked_search: 1,
              needs_manual_review: 1,
              source_unavailable: 1,
              found_metadata_only: 1,
            },
            discovery: { sources: [
              { source: "VA guideline search", status: "not_found_in_checked_search", checked: 4, matched: 0 },
              { source: "DailyMed", status: "needs_manual_review", checked: 0, matched: 0,
                reason: "Source receipt had no explicit status." },
              { source: "Minds public search", status: "source_unavailable", reason: "rights_permission_required" },
              { source: "AAN guideline metadata", status: "found_metadata_only", checked: 1, matched: 0 },
            ] },
            guideline_evidence: [{ original: "Synthetic VA class", section: "Synthetic recommendation", locator: { pdf_page: 6 },
              statement: "Synthetic source statement", strength: "Strong for", review_status: "source_checked_needs_clinical_review" }],
            therapy_evidence: [{ original: "Synthetic FDA label" }],
          },
          { country: "JP", status: "found", guideline_evidence: [{ original: "Synthetic JSN class", section: "CQ 4-5",
            strength: "1A", review_status: "source_checked_needs_clinical_review" }] },
          { country: "CN", status: "source_unavailable" },
        ],
        population_context: {
          literature: { status: "source_unavailable", documents: [] },
          reference_observations: [{ id: "synthetic-reference" }],
          official_statistics: [{ id: "synthetic-statistics", match_scope: "related_group_not_exact" }],
        },
      },
    } })
  })
  await page.goto("/#therapy?q=N18")
  await page.getByRole("button", { name: "Открыть карту" }).click()
  await expect(page.getByRole("heading", { name: "Популяционные данные" })).toBeVisible()
  await expect(page.getByText(/Когортные публикации Europe PMC · 0/)).toBeVisible()
  await expect(page.getByText(/Справочные наблюдения из публикаций · 1/)).toBeVisible()
  await expect(page.getByText(/Официальная статистика · 1/)).toBeVisible()
  await expect(page.getByText("Синтетический класс РФ")).toBeVisible()
  await page.getByRole("button", { name: "США", exact: true }).click()
  await expect(page.getByRole("heading", { name: /Сверено с источником/ })).toBeVisible()
  await expect(page.getByRole("heading", { name: /Показания из инструкций/ })).toBeVisible()
  await expect(page.getByText("Проверенные записи · 0")).toBeVisible()
  await expect(page.getByText("В проверенном поиске совпадений нет · 1")).toBeVisible()
  await expect(page.getByText("Требуется проверка · 1")).toBeVisible()
  await expect(page.getByText("Источник недоступен · 1")).toBeVisible()
  await expect(page.getByText("Найдены только метаданные · 1")).toBeVisible()
  await page.getByText("Проверки источников · 4").click()
  await expect(page.getByText("VA guideline search", { exact: true })).toBeVisible()
  await expect(page.getByText("rights_permission_required")).toBeVisible()
  await expect(page.getByText("Инструкции · 1", { exact: true })).toBeVisible()
  await expect(page.getByText("Клиническая проверка требуется")).toBeVisible()
  await expect(page.getByText("Synthetic source statement")).toBeVisible()
  await expect(page.getByText(/Страница 6 · Strong for/)).toBeVisible()
  await page.getByRole("button", { name: "Япония", exact: true }).click()
  await expect(page.getByText("Synthetic JSN class")).toBeVisible()
  await expect(page.getByText("CQ 4-5 · 1A")).toBeVisible()
})
test("model switch, top filter, export, scores and model passport", async ({ page, request }, info) => {
  const published = models.filter((m) => m.ranking_rows > 0)
  test.skip(!published.length, "Requires a ranking")
  await page.goto("/")
  const model = page.getByLabel("Модель", { exact: true })
  await expect(model.locator("option")).toHaveCount(published.length)
  const risk = published.find((m) => m.risk)
  if (risk) {
    await model.selectOption(risk.model_id)
    await expect(page.getByText("Риск остановки", { exact: true })).toBeVisible()
  }
  const m = published[0]
  await model.selectOption(m.model_id)
  const list: Page<Mol> = await (
    await request.get("/api/v1/ranking", { params: { model_id: m.model_id, limit: 3 } })
  ).json()
  await expect(page.locator("tbody tr").first()).toContainText(list.items[0].display)
  await page.screenshot({ path: info.outputPath("ranking.png") })
  await page.emulateMedia({ colorScheme: "dark" })
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark")
  await page.screenshot({ path: info.outputPath("ranking-dark.png") })
  if (list.total > 50) {
    await page.getByRole("button", { name: "Следующая страница" }).click()
    await expect(page.locator("tbody tr").first().locator("td").first()).toHaveText("51")
  }
  await page.getByRole("button", { name: "Фильтры" }).click()
  await page.getByLabel(/Первые N мест/).fill("3")
  await page.getByRole("button", { name: "Применить" }).click()
  await expect(page.locator("tbody tr")).toHaveCount(Math.min(3, list.total))
  const file = page.waitForEvent("download")
  await page.getByLabel("Экспорт CSV").click()
  expect(await (await file).failure()).toBeNull()
  await page.getByRole("button", { name: "О модели" }).click()
  await expect(page.getByRole("dialog")).toContainText(m.model_id)
  const passport = page.getByRole("dialog")
  const response = page.waitForResponse((res) => res.url().includes("/api/v1/validation?"))
  await passport.getByText("Историческая проверка модели", { exact: true }).click()
  const validation: Validation = await (await response).json()
  if (validation.available) {
    const folds = passport.getByRole("table", { name: "Проверки по датам" })
    if (validation.folds?.length) {
      await expect(folds.locator("tbody tr")).toHaveCount(validation.folds.length)
      await folds.scrollIntoViewIfNeeded()
    }
    const comparison = passport.getByRole("table", { name: "Сравнение V1 и V2" })
    if (validation.comparison?.mean) {
      await expect(comparison.getByText("Сопоставимые · V2")).toBeVisible()
      await comparison.scrollIntoViewIfNeeded()
    } else await expect(comparison).toHaveCount(0)
    await page.screenshot({ path: info.outputPath("validation.png") })
  } else {
    await expect(passport.getByRole("status")).toContainText(validation.reason || "нет локального отчёта")
    await expect(passport.getByRole("table")).toHaveCount(0)
  }
  await page.keyboard.press("Escape")
  await page.locator("tbody a").first().click()
  await expect(page.locator("tbody tr")).toHaveCount(models.length)
  await page.screenshot({ path: info.outputPath("dossier.png") })
  await page
    .getByRole("button", { name: /История позиций/ })
    .first()
    .click()
  await expect(page.getByRole("dialog")).toContainText(/сопоставимых|Выпуск/)
  await page.keyboard.press("Escape")
  // The first request loads the optional Python model runtime from disk.
  test.setTimeout(420000)
  await page
    .getByRole("button", { name: /Объяснить балл/ })
    .first()
    .click()
  await expect(page.getByRole("dialog")).toContainText(status.shap ? "Вклады SHAP" : "409", { timeout: 320000 })
  if (status.shap) await page.screenshot({ path: info.outputPath("explanation.png") })
  await page.keyboard.press("Escape")
})
test("global search opens a molecule, saves it and finds a protocol", async ({ page, request }) => {
  test.skip(!status.molecules || !status.studies, "Requires a local catalog")
  const mol: Page<Mol> = await (await request.get("/api/v1/molecules?limit=1&sort=trials&order=desc")).json()
  const v = mol.items[0]
  await page.goto("/#molecules")
  await page.getByRole("button", { name: "Глобальный поиск" }).click()
  await page.getByRole("dialog").getByRole("searchbox").fill(v.molecule_id)
  await page.getByRole("dialog").getByRole("link").filter({ hasText: v.molecule_id }).first().click()
  await expect(page.getByRole("heading", { name: v.display, exact: true })).toBeVisible()
  await page.getByRole("button", { name: "В избранное " + v.display }).click()
  await page.reload()
  await expect(page.locator("aside")).toContainText(v.display)
  await page.getByRole("button", { name: "Идентификация" }).click()
  await expect(page.getByText("Синонимы и коды")).toBeVisible()
  await page.getByRole("button", { name: "Исследования", exact: true }).click()
  const list: Page<Study> = await (
    await request.get("/api/v1/studies", { params: { limit: 1, molecule_id: v.molecule_id } })
  ).json()
  if (list.total) {
    await page.locator("tbody a").first().click()
    await expect(page.getByRole("heading", { name: list.items[0].nct_id })).toBeVisible()
    await expect(page.getByText("Связанные молекулы")).toBeVisible()
  }
})
test("appearance, keyboard, collapsed rail, mobile navigation and credential privacy", async ({ page }, info) => {
  await page.goto("/#settings?tab=3")
  await page.getByRole("button", { name: "Тёмная" }).click()
  await page.reload()
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark")
  await page.getByRole("button", { name: "Свернуть меню" }).click()
  await page.getByRole("button", { name: "Ключи и API" }).click()
  const add = page.getByRole("button", { name: /Добавить ключ|Заменить/ }).first()
  await expect(page.getByText("openFDA", { exact: false }).first()).toBeVisible()
  if (await add.isVisible()) {
    await add.click()
    const field = page.getByLabel("Новый ключ")
    await expect(field).toHaveAttribute("type", "password")
    await field.fill("unsaved-test-value")
    await page.keyboard.press("Escape")
    await add.click()
    await expect(field).toHaveValue("")
    expect(await page.evaluate(() => JSON.stringify(localStorage))).not.toContain("unsaved-test-value")
    await page.keyboard.press("Escape")
  }
  await page.keyboard.press("Control+k")
  await expect(page.getByRole("dialog")).toBeVisible()
  await page.keyboard.press("Escape")
  await page.setViewportSize({ width: 390, height: 844 })
  await page.getByRole("button", { name: "Открыть меню" }).click()
  await page.getByRole("link", { name: "Радар", exact: true }).click()
  await expect(page.locator("h1:visible")).toHaveCount(1)
  if (models.length) await expect(page.locator("table:visible").first()).toBeVisible()
  expect(await page.locator("main").evaluate((m) => m.scrollWidth - m.clientWidth)).toBeLessThanOrEqual(1)
  await page.screenshot({ path: info.outputPath("mobile.png") })
})
test("therapy stays offline until consent and labels evidence separately", async ({ page }) => {
  await page.goto("/#therapy?q=L20")
  const consent = page.getByRole("checkbox")
  await expect(consent).not.toBeChecked()
  const show = page.getByRole("button", { name: "Открыть карту" })
  await expect(show).toBeEnabled()
  const submitted=page.waitForRequest(r=>r.method()==="POST" && r.url().endsWith("/jobs"))
  await show.click()
  expect((await submitted).postDataJSON()).toMatchObject({kind:"therapy",query:"L20",icd_consent:false,live:false,full_text:false})
  await expect(page.getByText(/Ручной разбор ·|Не удалось установить заболевание/).first()).toBeVisible({timeout:45000})
  if(await page.getByText(/Ручной разбор ·/).count()) {
    await expect(page.getByText(/Инструкции ·/).first()).toBeVisible()
    await expect(page.getByText("Найденные документы").first()).toBeVisible()
  }
})
test("ambiguous therapy search lets the user choose a candidate ID", async ({ page }) => {
  const submitted: Record<string, unknown>[] = []
  const candidate = {
    id: "c34-lung-cancer",
    code: "C34",
    name_ru: "Злокачественное новообразование бронхов и лёгкого",
    name_en: "Malignant neoplasm of bronchus and lung",
  }
  const countries = ["RU", "US", "JP", "CN"].map((country) => ({
    country, status: "needs_manual_review", documents: [], recommendations: [],
  }))
  await page.route("**/api/v1/jobs", async (route) => {
    if (route.request().method() !== "POST") return route.continue()
    const body = route.request().postDataJSON() as Record<string, unknown>
    submitted.push(body)
    const result = body.selection
      ? { resolution: { status: "resolved", selected: candidate, candidates: [candidate] }, countries }
      : { resolution: { status: "ambiguous", selected: null, candidates: [
          candidate,
          { id: "c50-breast-cancer", code: "C50", name_ru: "Злокачественное новообразование молочной железы" },
        ] }, countries: [] }
    await route.fulfill({ json: {
      id: "synthetic-therapy-" + submitted.length,
      status: "done",
      progress: "Готово",
      result,
      error: null,
    } })
  })

  await page.goto("/#therapy?q=malignant%20neoplasm")
  await page.getByRole("button", { name: "Открыть карту" }).click()
  await expect(page.getByText("Есть несколько совпадений. Выбери заболевание.")).toBeVisible()
  await expect(page.getByRole("button", { name: /C34 · Злокачественное новообразование бронхов/ })).toBeVisible()
  await page.getByRole("button", { name: /C34 · Злокачественное новообразование бронхов/ }).click()
  await expect(page.getByRole("heading", { name: /C34 · Злокачественное новообразование бронхов/ })).toBeVisible()
  expect(submitted).toHaveLength(2)
  expect(submitted[0]).toMatchObject({ kind: "therapy", query: "malignant neoplasm" })
  expect(submitted[0].selection).toBeUndefined()
  expect(submitted[1]).toMatchObject({ kind: "therapy", query: "malignant neoplasm", selection: "c34-lung-cancer" })
})

test("scenario envelopes are routed to the reviewed scenario engine", async ({ page }) => {
  await page.goto("/#commercial?tab=1")
  let submitted: Record<string, unknown> | undefined
  await page.route("**/api/v1/jobs", async (route) => {
    submitted = route.request().postDataJSON()
    await route.fulfill({ json: { id: "scenario-job", status: "queued", progress: "Ожидание", result: null, error: null } })
  })
  await page.route("**/api/v1/jobs/scenario-job", async (route) => route.fulfill({
    json: { id: "scenario-job", status: "done", progress: "Готово", result: { schema: "pharmaradar.commercial.scenarios.v1", cases: {} }, error: null },
  }))
  const envelope = {
    schema: "pharmaradar.commercial.scenarios.v1",
    cases: { pessimistic: { candidate: {} }, base: { candidate: {} }, optimistic: { candidate: {} } },
  }
  await page.getByRole("textbox", { name: "Пакет проверки" }).fill(JSON.stringify(envelope))
  await page.getByRole("button", { name: "Проверить и рассчитать" }).click()
  await expect.poll(() => submitted).toMatchObject({ kind: "finance", operation: "scenarios", payload: JSON.stringify(envelope), demo_profile: false })
  await expect(page.getByRole("link", { name: "Скачать XLSX" })).toBeVisible()
})

test("route comparison envelopes are routed to the reviewed route engine", async ({ page }) => {
  await page.goto("/#commercial?tab=1")
  let submitted: Record<string, unknown> | undefined
  await page.route("**/api/v1/jobs", async (route) => {
    submitted = route.request().postDataJSON()
    await route.fulfill({ json: { id: "route-job", status: "queued", progress: "Ожидание", result: null, error: null } })
  })
  await page.route("**/api/v1/jobs/route-job", async (route) => route.fulfill({
    json: { id: "route-job", status: "done", progress: "Готово", result: {
      schema: "pharmaradar.commercial.route_comparison.v1",
      basis: { currency: "RUB" },
      routes: { development: { status: "modelled", scenarios: {
        pessimistic: { feasibility: { status: "reviewed_positive", missing_evidence: [], blocking_evidence: [] }, perspectives: { izvarino: { expected_npv: 900 }, manufacturing_partner: { status: "not_modelled" } } },
        base: { feasibility: { status: "reviewed_positive", missing_evidence: [], blocking_evidence: [] }, perspectives: { izvarino: { expected_npv: 1000 }, manufacturing_partner: { status: "not_modelled" } } },
        optimistic: { feasibility: { status: "reviewed_positive", missing_evidence: [], blocking_evidence: [] }, perspectives: { izvarino: { expected_npv: 1100 }, manufacturing_partner: { status: "not_modelled" } } },
      } } },
      refusal: { status: "not_modelled" },
      decision: {
        first_route_to_study: "development", first_route_expected_npv: 1000,
        first_route_reason: "Highest base-case Izvarino NPV among reviewed-positive routes.",
        scenario_priority: { pessimistic: "development", base: "development", optimistic: "development" },
        break_even: { development: {
          status: "lower_bound", break_even_net_price_per_unit: 80, price_unit: "RUB/patient_month",
          break_even_population_inputs: [{ field: "existing_eligible", current_value: 100, break_even_value: 40, unit: "patients" }],
          blockers: ["patient_forecast.inputs.variable_cost_per_unit"], next_action: "Add missing costs.",
        } },
        sensitivity_drivers: { development: ["patient_forecast.inputs.net_price_per_unit"] },
        route_blockers: { development: { status: "available", blockers: [], next_action: "Keep reviewed evidence current." } },
      },
      calculations: {},
    }, error: null },
  }))
  const envelope = { schema: "pharmaradar.commercial.route_comparison.v1", routes: { development: { cases: {} } } }
  await page.getByRole("textbox", { name: "Пакет проверки" }).fill(JSON.stringify(envelope))
  await page.getByRole("button", { name: "Проверить и рассчитать" }).click()
  await expect.poll(() => submitted).toMatchObject({ kind: "finance", operation: "route-comparison", payload: JSON.stringify(envelope), demo_profile: false })
  await expect(page.getByRole("heading", { name: "Какой маршрут изучать первым" })).toBeVisible()
  await expect(page.getByRole("heading", { name: "Цена и когорта безубыточности" })).toBeVisible()
  await expect(page.getByText("existing_eligible: 40 patients")).toBeVisible()
  await expect(page.getByText("Параметры, меняющиеся между сценариями")).toBeVisible()
})

test("financial submission cannot bypass review", async ({ page }) => {
  await page.goto("/#commercial?tab=1")
  await page
    .getByRole("textbox", { name: "Пакет проверки" })
    .fill('{"schema_version":1,"candidate":{"label":"incomplete"}}')
  await page.getByRole("button", { name: "Проверить и рассчитать" }).click()
  await expect(page.getByRole("alert")).toBeVisible()
  await expect(page.getByRole("heading", { name: /Пациенты и сценарная выручка/ })).toHaveCount(0)
})


test("finance assumption editor preserves annual evidence profiles and invalidates the old approval", async ({ page }) => {
  await page.goto("/#commercial?tab=1")
  const packet = {
    schema_version: 1,
    candidate: {
      label: "Synthetic only",
      indication: "Synthetic condition",
      nct: "NCT00000001",
      review_decisions: { kind: "chronic", nct: "NCT00000001", reviews: {}, assumptions: {} },
      review: { status: "approved", reviewer: "Synthetic", reviewed_at: "2026-01-01", rationale: "Synthetic", approved_input_sha256: "stale" },
    },
    patient_forecast: { inputs: {
      base_year: { status: "verified", value: 2027, source: "Synthetic", method: "Synthetic" },
      horizon_years: { status: "verified", value: 2, source: "Synthetic", method: "Synthetic" },
      access_fraction_by_year: [
        { status: "scenario", value: 0.2, assumption: "Synthetic year 0" },
        { status: "scenario", value: 0.3, assumption: "Synthetic year 1" },
        { status: "scenario", value: 0.4, assumption: "Synthetic year 2" },
      ],
      share_fraction_by_year: [
        { status: "scenario", value: 0.5, assumption: "Synthetic share year 0" },
        { status: "scenario", value: 0.5, assumption: "Synthetic share year 1" },
        { status: "scenario", value: 0.5, assumption: "Synthetic share year 2" },
      ],
    } },
    integration: { currency: "RUB", treatment_unit: "pack", price_basis: "per_treatment_unit", launch_event_id: "launch" },
    cashflow_model: {
      currency: "RUB", base_year: 2027, horizon_years: 2, money_basis: "nominal", discount_rate_basis: "nominal",
      tax_treatment: { izvarino: "pre_tax", manufacturing_partner: "pre_tax" },
      routes: { izvarino: "license_in", manufacturing_partner: null },
      discount_rate: {
        izvarino: { status: "missing", value: null, missing_reason: "Synthetic missing" },
        manufacturing_partner: { status: "missing", value: null, missing_reason: "Synthetic missing" },
      },
      events: [{ id: "launch", parent_event_id: null, year: 0, conditional_probability: { status: "missing", value: null, missing_reason: "Synthetic missing" } }],
      cash_flows: [],
    },
    cashflow_coverage: {
      izvarino: { status: "incomplete", reviewer: "", reviewed_at: "", rationale: "Synthetic" },
      manufacturing_partner: { status: "not_modelled", reviewer: "", reviewed_at: "", rationale: "Synthetic" },
    },
  }
  const editor = page.getByRole("textbox", { name: "Пакет проверки" })
  await editor.fill(JSON.stringify(packet, null, 2))
  await expect(page.getByRole("region", { name: "Финансовые предпосылки" })).toBeVisible()
  await page.getByLabel("Доступ, доля 0–1 · год 1 · значение").fill("0.45")
  await page.getByRole("button", { name: "Применить финансовые предпосылки" }).click()
  const applied = JSON.parse(await editor.inputValue())
  expect(applied.patient_forecast.inputs.access_fraction_by_year.map((x: any) => x.value)).toEqual([0.2, 0.45, 0.4])
  expect(applied.patient_forecast.inputs.share_fraction_by_year).toHaveLength(3)
  expect(applied.candidate.review).toEqual({ status: "pending" })
  await expect(editor).toBeEnabled()
})

test("financial JSON upload preserves the exact original text for server validation", async ({ page }) => {
  await page.goto("/#commercial?tab=1")
  let submitted: Record<string, unknown> | undefined
  await page.route("**/api/v1/jobs", async (route) => {
    submitted = route.request().postDataJSON()
    await route.fulfill({ json: { id: "raw-finance-job", status: "queued", progress: "Ожидание", result: null, error: null } })
  })
  await page.route("**/api/v1/jobs/raw-finance-job", async (route) => route.fulfill({
    json: { id: "raw-finance-job", status: "done", progress: "Готово", result: { schema: "pharmaradar.commercial.route_comparison.v1", routes: {}, calculations: {} }, error: null },
  }))
  const raw = '{\n  "schema": "pharmaradar.commercial.route_comparison.v1",\n  "routes": { "development": { "cases": {} } }\n}\n'
  await page.getByLabel("Открыть пакет для проверки").setInputFiles({
    name: "route-comparison.json", mimeType: "application/json", buffer: Buffer.from(raw),
  })
  await expect(page.getByRole("textbox", { name: "Пакет проверки" })).toHaveValue(raw)
  await page.getByRole("button", { name: "Проверить и рассчитать" }).click()
  await expect.poll(() => submitted).toMatchObject({
    kind: "finance", operation: "route-comparison", payload: raw, demo_profile: false,
  })
})

test("revenue contract UI separates protocol-unverified cohort and shows scenario blockers and sources", async ({ page }) => {
  let submitted: Record<string, unknown> | undefined
  const contract = {
    status: "partial_scenarios",
    scope: { territory: "RU", period: "2026" },
    actual_estimate: {
      eligible_patients: {
        value: null, unit: "patients_RU", status: "missing",
        reason: "Protocol applicability has not been verified.",
      },
      annual_manufacturer_revenue: {
        value: null, unit: "RUB_per_52_week_equivalent_year", status: "missing",
        reason: "Missing access, share, pack coefficient and net price.",
      },
    },
    benchmarks: {
      registered_ceiling: { value: null, unit: "RUB_per_pack", status: "missing" },
      protocol_unverified_cohort: {
        value: 800, unit: "patients_RU", status: "benchmark",
        reason: "Candidate cohort is not eligible until protocol criteria are matched.",
        source: [{ url: "https://example.org/dupilumab-cohort", locator: "Table 1" }],
      },
    },
    protocol_applicability: {
      status: "missing", match_status: "partial",
      reason: "Severity and treatment-line criteria remain unresolved.",
      missing_criteria: ["severity", "treatment_line"],
      source: { url: "https://clinicaltrials.gov/study/NCT01859988", locator: "Eligibility criteria" },
    },
    scenario_assumptions: {
      eligible_population_basis: "Source-backed RU cohort; protocol applicability unresolved",
      access_basis: "Explicit scenario input required",
      share_basis: "Explicit scenario input required",
      price_basis: "Manufacturer net price required",
    },
    revenue_scenarios: [{
      scenario_id: "pessimistic",
      status: "blocked",
      manufacturer_revenue: {
        value: null, unit: "RUB_per_52_week_equivalent_year", status: "missing",
        reason: "Blocked by protocol applicability.",
      },
      blocked_by: ["protocol_applicability"],
      first_blocked_stage: "trial_eligibility",
    }],
    first_missing_link: {
      field: "protocol_applicability", stage: "trial_eligibility",
      reason: "The selected study is only partially applicable.",
      required_evidence: "Resolve severity and treatment-line criteria.",
      next_action: "Verify the selected protocol against the source-defined target cohort.",
    },
    limitation: "The unverified cohort candidate is a benchmark, not confirmed eligible patients.",
    usable_in_financial_model: false,
  }
  const dossier = {
    molecule: "Dupilumab",
    status: "preliminary",
    identity_resolution: { molecule_id: "CHEMBL1201585", international_inn_candidate: "dupilumab" },
    indication_dossiers: [{
      indication: "atopic dermatitis",
      anchor_nct: "NCT01859988",
      discovery: {
        cohort: {
          conditions: ["Atopic dermatitis"],
          source: { url: "https://clinicaltrials.gov/study/NCT01859988" },
        },
      },
      therapeutic_alternatives: { candidates: [] },
      preliminary_potential: { revenue_contract: contract },
    }],
  }
  await page.route("**/api/v1/jobs", async (route) => {
    submitted = route.request().postDataJSON()
    await route.fulfill({ json: { id: "dupilumab-dossier-job", status: "queued", progress: "Ожидание", result: null, error: null } })
  })
  await page.route("**/api/v1/jobs/dupilumab-dossier-job", async (route) => route.fulfill({
    json: { id: "dupilumab-dossier-job", status: "done", progress: "Готово", result: dossier, error: null },
  }))
  await page.goto("/#commercial")
  await page.getByRole("textbox", { name: "Вещество" }).fill("дупилумаб")
  await page.getByRole("button", { name: "Собрать досье" }).click()
  await expect.poll(() => submitted).toMatchObject({ kind: "commercial", query: "дупилумаб" })
  const indication = page.getByLabel("Показание и опорный протокол")
  await expect(indication).toBeVisible()
  await expect(indication).toContainText("NCT01859988")
  await page.getByText("Популяция, цены и сценарии").click()
  await expect(page.getByText("Численность целевой когорты (eligible)", { exact: true })).toBeVisible()
  await expect(page.getByText("Непроверенный кандидат когорты")).toBeVisible()
  await expect(page.getByText("800 patients_RU")).toBeVisible()
  await expect(page.getByText("Первый недостающий элемент: Применимость критериев исследования к целевой когорте")).toBeVisible()
  await expect(page.getByText("Требуемое доказательство: Resolve severity and treatment-line criteria.")).toBeVisible()
  await expect(page.getByText("Следующее действие: Verify the selected protocol against the source-defined target cohort.")).toBeVisible()
  await expect(page.getByText("Эти сценарии не передаются в NPV.")).toBeVisible()
  const sources = page.getByText("Источники, даты, локаторы, допущения и пробелы revenue_contract")
  await expect(sources).toBeVisible()
  await sources.click()
  await page.getByText("benchmarks", { exact: true }).click()
  await page.getByText("protocol_unverified_cohort", { exact: true }).click()
  await page.getByText("Источник · 1").click()
  await page.getByText("1.", { exact: true }).click()
  await expect(page.getByText("https://example.org/dupilumab-cohort")).toBeVisible()
})

test("demo package is available only when the server confirms the isolated demo profile", async ({ page }) => {
  let isDemoProfile = false
  await page.route("**/api/v1/status*", async (route) => {
    await route.fulfill({
      status: 200,
      headers: { "cache-control": "no-store" },
      json: { demo_profile: isDemoProfile },
    })
  })
  await page.goto("/#commercial?tab=1")
  await expect(page.getByRole("button", { name: "Загрузить пример" })).toHaveCount(0)
  isDemoProfile = true
  await page.reload()
  await expect(page.getByRole("button", { name: "Загрузить пример" })).toBeVisible()
  let submitted: Record<string, unknown> | undefined
  const rawDemo = '{\n  "schema": "pharmaradar.commercial.route_comparison.v1",\n  "demo_profile": true,\n  "demo_disclaimer": "synthetic",\n  "baseline_phase": 2.0,\n  "routes": {}\n}\n'
  const demo = JSON.parse(rawDemo)
  await page.route("**/api/v1/jobs", async (route) => {
    submitted = route.request().postDataJSON()
    await route.fulfill({ json: { id: "demo-package-job", status: "queued", progress: "Ожидание", result: null, error: null } })
  })
  await page.route("**/api/v1/jobs/demo-package-job", async (route) => route.fulfill({
    json: { id: "demo-package-job", status: "done", progress: "Готово", result: demo, error: null },
  }))
  await page.route("**/api/v1/jobs/demo-package-job/result", async (route) => route.fulfill({
    status: 200, contentType: "application/json", body: rawDemo,
  }))
  await page.getByRole("button", { name: "Загрузить пример" }).click()
  await expect.poll(() => submitted).toMatchObject({ kind: "finance", operation: "demo-package", demo_profile: true })
  await expect(page.getByText("Полный демонстрационный пакет загружен в редактор")).toBeVisible()
  const editor = page.getByRole("textbox", { name: "Пакет проверки" })
  await expect(editor).toHaveValue(rawDemo)
  await expect(editor).toHaveValue(/"baseline_phase": 2\.0/)
})
