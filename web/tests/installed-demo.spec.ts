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
  const financeJobResponses: string[] = []
  page.on("response", async (response) => {
    const url = response.url()
    const method = response.request().method()
    if (url.includes("/api/v1/jobs") && !url.includes("/result") &&
        (method === "GET" || (method === "POST" && response.request().postData()?.includes("route-comparison")))) {
      if (method === "POST") {
        const post = response.request().postData() || "{}"
        const requestBody = JSON.parse(post)
        const packet = typeof requestBody.payload === "string" ? JSON.parse(requestBody.payload) : requestBody.payload
        const firstCase = packet?.routes?.development?.cases?.pessimistic
        financeJobResponses.push("POST payload summary: " + JSON.stringify({
          demo_profile: requestBody.demo_profile,
          payload_type: typeof requestBody.payload,
          schema: packet?.schema,
          identity_status: firstCase?.candidate?.identity_review?.status,
          has_identity_digest: Boolean(firstCase?.candidate?.identity_review?.approved_evidence_sha256),
          review_status: firstCase?.candidate?.review?.status,
          has_input_digest: Boolean(firstCase?.candidate?.review?.approved_input_sha256),
        }))
      }
      const body = await response.text().catch(() => "")
      financeJobResponses.push(`${method} ${response.status()} ${url}: ${body.slice(0, 1800)}`)
    }
  })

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
    model.ranking_rows > 0
  )).toBe(true)

  await page.goto("/#radar")
  const radarText = await page.locator("body").innerText()
  console.log("Installed demo radar content:", radarText.slice(0, 1800))
  const snapshotScope = page.getByText("Дата среза").locator("..")
  await expect(snapshotScope).toContainText("05.12.2026", { timeout: 30_000 })
  await expect(page.locator("tbody tr").first()).toContainText("Retatrutide")

  await page.goto("/#therapy?q=L20")
  await page.getByRole("button", { name: "Открыть карту" }).click()
  await expect(page.getByRole("heading", { name: "Популяционные данные" })).toBeVisible({ timeout: 60_000 })
  await page.getByRole("button", { name: "США", exact: true }).click()
  await expect(page.getByRole("heading", { name: "L20 · Atopic dermatitis — DEMO ONLY", exact: true })).toBeVisible()
  await expect(page.getByRole("heading", { name: "L20 · Atopic dermatitis — DEMO ONLY", exact: true })).toContainText("DEMO ONLY")
  await expect(page.getByText("Требуется проверка").first()).toBeVisible()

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
  const [dossierDownload] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("link", { name: "Скачать XLSX" }).first().click(),
  ])
  expect(dossierDownload.suggestedFilename()).toMatch(/\.xlsx$/i)
  await cohort.click()
  const protocolSelect = page.getByLabel("Показание и опорный протокол")
  await expect(protocolSelect).toBeVisible()
  await expect(protocolSelect).toHaveValue("0")
  await expect(protocolSelect).toContainText("NCT99999999")
  await expect(protocolSelect.locator("option:checked")).toHaveText(/NCT99999999/)
  const population = page.getByText("Популяция, цены и сценарии").first()
  await population.click()
  await expect(page.getByText("Сценарии выручки за период · не NPV").first()).toBeVisible({ timeout: 30_000 })
  for (const scenario of ["Пессимистичный", "Базовый", "Оптимистичный"]) {
    await expect(page.getByText(scenario, { exact: true }).first()).toBeVisible()
  }

  await page.getByRole("button", { name: "Проверка и расчёт" }).click()
  await page.getByRole("button", { name: "Загрузить пример" }).click()
  const editor = page.getByRole("textbox", { name: "Пакет проверки" })
  await expect(editor).toHaveValue(/Retatrutide/, { timeout: 60_000 })
  await expect(editor).toHaveValue(/0\.0/)
  await page.getByRole("button", { name: "Проверить и рассчитать" }).click()
  await page.waitForTimeout(15_000)
  console.log("Installed demo finance job responses:", financeJobResponses.join("\\n"))
  console.log("Installed demo finance UI tail:", (await page.locator("body").innerText()).slice(-5000))

  await expect(page.getByRole("heading", { name: /NPV финансовых маршрутов/ })).toBeVisible({ timeout: 240_000 })
  for (const route of ["Разработка", "Лицензирование", "Локализация", "Покупка прав"]) {
    await expect(page.getByText(route, { exact: true }).first()).toBeVisible()
  }
  await expect(page.getByRole("link", { name: "Скачать XLSX" })).toBeVisible()
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("link", { name: "Скачать XLSX" }).click(),
  ])
  expect(download.suggestedFilename()).toMatch(/\.xlsx$/i)
})
