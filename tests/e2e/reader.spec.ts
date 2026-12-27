import { expect, expectAccessible, test } from './fixtures'
import { urls } from './stack'

test.use({ baseURL: urls.site })

test('from the home page to an article', async ({ page }) => {
  await page.goto('/')
  await expectAccessible(page)
  await page.getByRole('navigation').getByRole('link', { name: 'Panduan', exact: true }).first().click()
  await expect(page).toHaveURL('/panduan')
  await expectAccessible(page)
  const card = page.locator('main article').first()
  const title = (await card.getByRole('heading').innerText()).trim()
  await card.getByRole('link').first().click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(title)
  await expect(page).toHaveURL(/\/panduan\/[a-z0-9-]+$/)
  await expectAccessible(page)
})

test('filtering by category', async ({ page }) => {
  await page.goto('/panduan')
  await page.getByRole('link', { name: /^Kuliner/ }).first().click()
  await expect(page).toHaveURL('/kategori/kuliner')
  await expect(page.getByRole('heading', { level: 1 })).toContainText('Kuliner')
  const cards = page.locator('main article')
  await expect(cards).not.toHaveCount(0)
  for (const text of await cards.allInnerTexts()) expect(text).toMatch(/kuliner/i)
  await expectAccessible(page)
})

test('searching, with and without a result', async ({ page }) => {
  await page.goto('/panduan')
  await page.getByRole('searchbox').fill('sate')
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL('/cari?q=sate')
  await expect(page.locator('main').getByRole('link', { name: /sate/i }).first()).toBeVisible()
  await expectAccessible(page)
  await page.getByRole('searchbox').fill('zzqqxxyy')
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL('/cari?q=zzqqxxyy')
  await expect(page.locator('main article, main ol li')).toHaveCount(0)
  await expectAccessible(page)
})

for (const path of ['/panduan/tidak-ada', '/kategori/tidak-ada', '/tidak-ada']) {
  test(`${path} is a 404 page`, async ({ page }) => {
    const response = await page.goto(path)
    expect(response?.status()).toBe(404)
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
    await expect(page.locator('meta[name=robots]')).toHaveAttribute('content', /noindex/)
    await expectAccessible(page)
  })
}

test.describe('when the API is down', () => {
  test.use({ baseURL: urls.siteWithoutApi })
  for (const path of ['/', '/panduan', '/panduan/apa-saja', '/cari?q=sate']) {
    test(`${path} is a 503 page without invented content`, async ({ page }) => {
      const response = await page.goto(path)
      expect(response?.status()).toBe(503)
      expect(response?.headers()['cache-control']).toContain('no-store')
      await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
      await expect(page.locator('main article')).toHaveCount(0)
      await expectAccessible(page)
    })
  }
})

test.describe('without JavaScript', () => {
  test.use({ javaScriptEnabled: false })
  test('articles and search still work', async ({ page }) => {
    await page.goto('/panduan')
    await page.locator('main article').first().getByRole('link').first().click()
    await expect(page.locator('main p').first()).toBeVisible()
    await page.goto('/panduan')
    await page.getByRole('searchbox').fill('sate')
    await page.getByRole('searchbox').press('Enter')
    await expect(page).toHaveURL('/cari?q=sate')
    await expect(page.locator('main').getByRole('link', { name: /sate/i }).first()).toBeVisible()
  })
})
