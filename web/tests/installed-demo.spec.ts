import { expect, test } from "@playwright/test"

test("installed demo journey: dated radar, US L20, Retatrutide dossier, revenue scenarios, four routes and XLSX", async ({ page }) => {
  test.skip(process.env.PHARMARADAR_INSTALLED_DEMO !== "1", "Requires the extracted standalone demo application")
  test.setTimeout(240_000)

  await page.goto("/#radar")
  await expect(page.getByText("05.12.2026", { exact: true })).toBeVisible()
  await expect(page.locator("tbody tr").first()).toContainText("Retatrutide")

  await page.goto("/#therapy?q=L20")
  await page.getByRole("button", { name: "Открыть карту" }).click()
  await expect(page.getByRole("heading", { name: "Популяционные данные" })).toBeVisible({ timeout: 60_000 })
  await page.getByRole("button", { name: "США", exact: true }).click()
  await expect(page.getByText("L20")).toBeVisible()
  await expect(page.getByText(/DEMO ONLY/)).toBeVisible()

  await page.goto("/#molecules")
  await page.getByRole("button", { name: "Глобальный поиск" }).click()
  const search = page.getByRole("dialog").getByRole("searchbox")
  await search.fill("Retatrutide")
  await page.getByRole("dialog").getByRole("link").filter({ hasText: "Retatrutide" }).first().click()
  await expect(page.getByRole("heading", { name: "Retatrutide", exact: true })).toBeVisible()

  await page.getByRole("button", { name: "Терапия и рынок", exact: true }).click()
  await page.getByRole("link", { name: "Подготовить досье" }).click()
  await page.getByText("Уточнить показание и протокол").click()
  await page.getByLabel("Показание").fill("ожирение")
  await page.getByRole("button", { name: "Собрать досье" }).click()

  const cohort = page.getByText("Когорта и клинические данные")
  await expect(cohort).toBeVisible({ timeout: 90_000 })
  await cohort.click()
  await expect(page.getByText("NCT99999999")).toBeVisible()
  await page.getByText("Популяция, цены и сценарии").click()
  await expect(page.getByText("Выручка коммерческого досье · не NPV")).toBeVisible()
  await expect(page.getByText("Сценарии выручки за период · не NPV")).toBeVisible()
  await expect(page.getByText("Пессимистичный", { exact: true })).toBeVisible()
  await expect(page.getByText("Базовый", { exact: true })).toBeVisible()
  await expect(page.getByText("Оптимистичный", { exact: true })).toBeVisible()

  await page.getByRole("button", { name: "Проверка и расчёт" }).click()
  await page.getByRole("button", { name: "Загрузить пример" }).click()
  const editor = page.getByRole("textbox", { name: "Пакет проверки" })
  await expect(editor).toHaveValue(/Retatrutide/, { timeout: 60_000 })
  await page.getByRole("button", { name: "Проверить и рассчитать" }).click()

  await expect(page.getByRole("heading", { name: /NPV финансовых маршрутов/ })).toBeVisible({ timeout: 120_000 })
  for (const route of ["Разработка", "Лицензирование", "Локализация", "Покупка прав"]) {
    await expect(page.getByText(route, { exact: true })).toBeVisible()
  }
  await expect(page.getByRole("link", { name: "Скачать XLSX" })).toBeVisible()
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("link", { name: "Скачать XLSX" }).click(),
  ])
  expect(download.suggestedFilename()).toMatch(/\.xlsx$/i)
})
