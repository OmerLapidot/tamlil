import { expect, test } from '@playwright/test'

test('validate-and-edit flow', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name: /הקלטה 1/ }).click()

  // transcript loads
  const rows = page.locator('.seg-row')
  await expect(rows.first()).toBeVisible()

  // click a timestamp deep in the file → player seeks
  const ts = rows.nth(10).locator('.ts-btn')
  const label = await ts.textContent()
  await ts.click()
  await expect
    .poll(() => page.locator('audio').evaluate((a: HTMLAudioElement) => a.currentTime))
    .toBeGreaterThan(5) // seeked well past the start
  expect(label).toBeTruthy()

  // edit text and autosave
  // Include a per-run token so the new text always differs from whatever is
  // currently on disk (the app only autosaves on an actual change, and this
  // test mutates the same fixture file on every run — see restore step in
  // the brief).
  const editedText = `טקסט בדיקה ערוך ${Date.now()}`
  const textEl = rows.nth(0).locator('.seg-text')
  await textEl.click()
  await textEl.fill(editedText)
  await textEl.press('Enter')
  await expect(page.getByText('נשמר ✓')).toBeVisible({ timeout: 10_000 })

  // survives reload
  await page.reload()
  await page.getByRole('button', { name: /הקלטה 1/ }).click()
  await expect(page.locator('.seg-text').first()).toHaveText(editedText)

  // export downloads a DOCX
  await page.getByRole('button', { name: 'ייצוא' }).click()
  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: 'הורדה' }).click()
  expect((await download).suggestedFilename()).toContain('docx')
})
