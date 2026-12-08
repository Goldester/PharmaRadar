import { expect, test } from "@playwright/test"

test("installed demo journey: dated radar, US L20, Retatrutide dossier, revenue scenarios, four routes and XLSX", async ({ page }) => {
  test.skip(process.env.PHARMARADAR_INSTALLED_DEMO !== "1", "Requires the extracted installed demo application")
  test.setTimeout(360_000)
  page.on("pageerror", (error) => console.log("Browser pageerror:", error.stack || error.message))
  page.on("console", (message) => {
    if (message.type() === "error") console.log("Browser console error:", message.text())
  })
  page.on("requestfailed", (request) =>
    console.log("Browser request failed:", request.url(), request.failure()?.errorText)
  )

  await page.goto("/")
  const origin = new URL(page.url()).origin
  const statusResponse = await page.request.get(origin + "/api/v1/status")
  const modelsResponse = await page.request.get(origin + "/api/v1/models")
  expect(statusResponse.ok()).toBeTruthy()
  expect(modelsResponse.ok()).toBeTruthy()
  const status = await statusResponse.json()
  const models = await modelsResponse.json()
  console.log("Installed demo status:", JSON.stringify({
    demo_profile: status.demo_profile,
    active: status.active,
    packages: status.packages,
  }))
  console.log("Installed demo models:", JSON.stringify(models))
  expect(status.demo_profile).toBe(true)
  expect(status.active).toBe("demo-snapshot-20261205")
  expect(models.some((model: any) =>
    model.model_id === "demo_snapshot_20261205" &&
    model.score_date === "2026-12-05" &&
    model.normalizer === "V2" &&
    model.ranking_rows > 0
  )).toBe(true)

  await page.goto("/#radar")
  const radarText = await page.locator("body").innerText()
  console.log("Installed demo radar content:", radarText.slice(0, 1800))
  const dateSelect = page.getByLabel("Дата среза")
  if (await dateSelect.count()) {
    await expect(dateSelect).toHaveValue("demo-snapshot-20261205")
    await expect(dateSelect.locator("option:checked")).toContainText("05.12.2026")
  } else {
    await expect(page.getByText("Дата среза", { exact: true }).locator(".."))
      .toContainText("05.12.2026")
  }
  await expect(page.locator("tbody tr").first()).toContainText("Retatrutide")

  await page.goto("/#therapy?q=L20")
  await page.getByRole("button", { name: "Открыть карту" }).click()
  await expect(page.getByRole("heading", { name: "Популяционные данные" })).toBeVisible({ timeout: 60_000 })
  await page.getByRole("button", { name: "США", exact: true }).click()
  await expect(page.getByRole("heading", {
    name: "L20 · Atopic dermatitis — DEMO ONLY", exact: true,
  })).toBeVisible()
  await expect(page.getByText(/no clinical recommendation/)).toBeVisible()
  const unverifiedGroup = page.getByRole("heading", {
    name: /Извлечённые сведения и расшифровки · нужна проверка/,
  })
  await expect(unverifiedGroup).toBeVisible()
  await page.getByText("Когорта, основания и история включения").first().click()
  await expect(page.getByText("Требуется проверка", { exact: true }).first()).toBeVisible()

  await page.goto("/#molecules")
  await page.getByRole("button", { name: "Глобальный поиск" }).click()
  const search = page.getByRole("dialog").getByRole("searchbox")
  await search.fill("ретатрутид")
  await page.getByRole("dialog").getByRole("link").filter({ hasText: "Retatrutide" }).first().click()
  await expect(page.getByRole("heading", { name: "Retatrutide", exact: true })).toBeVisible()

  await page.getByRole("button", { name: "Терапия и рынок", exact: true }).click()
  await page.getByRole("link", { name: "Подготовить досье" }).click()
  await page.getByText("Уточнить показание и протокол").first().click()
  await page.getByLabel("Показание").fill("ожирение")
  await page.getByRole("button", { name: "Собрать досье" }).click()

  const cohort = page.getByText("Когорта и клинические данные").first()
  await expect(cohort).toBeVisible({ timeout: 90_000 })
  await cohort.click()
  const protocolSelect = page.getByLabel("Показание и опорный протокол")
  await expect(protocolSelect).toBeVisible()
  await expect(protocolSelect).toHaveValue("0")
  await expect(protocolSelect.locator("option:checked")).toContainText("NCT99999999")
  const card = page.getByRole("region", { name: "Коммерческая карточка" })
  await expect(card).toBeVisible({ timeout: 30_000 })
  await expect(card.locator("tbody tr").first()).toBeVisible()
  await expect(card.getByRole("link", { name: "Скачать XLSX (все показания)" })).toBeVisible()
  await expect(card.getByRole("link", { name: /example\.invalid/ }).first()).toBeVisible()
  const cardXlsx = card.getByRole("link", { name: "Скачать XLSX (все показания)" })
  const [cardDownload] = await Promise.all([
    page.waitForEvent("download"),
    cardXlsx.click(),
  ])
  expect(cardDownload.suggestedFilename()).toMatch(/\.xlsx$/i)

  const population = page.getByText("Популяция, цены и сценарии").first()
  await population.click()
  await expect(page.getByText("Сценарии выручки за период · не NPV").first()).toBeVisible({ timeout: 30_000 })
  for (const scenario of ["Пессимистичный", "Базовый", "Оптимистичный"]) {
    await expect(page.getByText(scenario, { exact: true }).first()).toBeVisible()
  }
  const dossierXlsx = page.getByRole("link", { name: "Скачать XLSX" }).first()
  await expect(dossierXlsx).toBeVisible()
  const [dossierDownload] = await Promise.all([
    page.waitForEvent("download"),
    dossierXlsx.click(),
  ])
  expect(dossierDownload.suggestedFilename()).toMatch(/\.xlsx$/i)

  await page.getByRole("button", { name: "Проверка и расчёт" }).click()
  await page.getByRole("button", { name: "Загрузить пример" }).click()
  await expect(page.getByText("Полный демонстрационный пакет загружен в редактор"))
    .toBeVisible({ timeout: 60_000 })
  const editor = page.getByRole("textbox", { name: "Пакет проверки" })
  await expect(editor).toHaveValue(/"approved_input_sha256"/)
  await expect(editor).toHaveValue(/"approved_evidence_sha256"/)
  // The original server JSON must retain 2.0; JS JSON.stringify would coerce it to 2 and stale the approval hash.
  await expect(editor).toHaveValue(/"baseline_phase": 2\.0/)
  await page.getByRole("button", { name: "Проверить и рассчитать" }).click()

  await expect(page.getByRole("heading", { name: /NPV финансовых маршрутов/ })).toBeVisible({ timeout: 120_000 })
  for (const route of ["Разработка", "Лицензирование", "Локализация", "Покупка прав"]) {
    await expect(page.getByText(route, { exact: true }).first()).toBeVisible()
  }
  await expect(page.getByRole("heading", { name: "Какой маршрут изучать первым" })).toBeVisible()
  await expect(page.getByRole("heading", { name: "Цена и когорта безубыточности" })).toBeVisible()
  await expect(page.getByRole("link", { name: "Скачать XLSX" })).toBeVisible()
  const financeXlsx = page.getByRole("link", { name: "Скачать XLSX" }).last()
  await expect(financeXlsx).toBeVisible()
  const [financeDownload] = await Promise.all([
    page.waitForEvent("download"),
    financeXlsx.click(),
  ])
  expect(financeDownload.suggestedFilename()).toMatch(/\.xlsx$/i)
})
