import type { Page } from '@playwright/test'
import { expect, expectAccessible, test } from './fixtures'
import { account, urls } from './stack'

test.use({ baseURL: urls.api })

const field = (page: Page, name: string) => page.locator(`#field-${name}`)
const save = (page: Page) => page.getByRole('button', { name: 'Simpan', exact: true })
const badge = (page: Page) => page.locator('.editor-topbar .badge')
const confirm = (page: Page, name: string | RegExp) => page.getByRole('dialog').getByRole('button', { name }).click()

async function signIn(page: Page) {
  await page.goto('/admin/')
  await page.getByLabel('Nama pengguna').fill(account.username)
  await page.getByLabel('Kata sandi', { exact: true }).fill(account.password)
  await page.getByRole('button', { name: 'Masuk' }).click()
  await expect(page.getByRole('heading', { name: 'Artikel', level: 1 })).toBeVisible()
}

/** A saved draft with only a title and a body; resolves to its public address. */
async function createDraft(page: Page, title: string) {
  await page.getByRole('button', { name: 'Artikel baru' }).click()
  await field(page, 'title').fill(title)
  await page.locator('#field-body .ProseMirror').click()
  await page.keyboard.insertText(`${title}. ${'Kata bermakna untuk uji. '.repeat(40)}`)
  await save(page).click()
  await expect(page.getByText('Draft tersimpan', { exact: true })).toBeVisible()
  return `${urls.site}/panduan/${await field(page, 'slug').inputValue()}`
}

async function deleteDraft(page: Page) {
  await page.getByRole('button', { name: 'Tindakan lain' }).click()
  await page.getByRole('menuitem', { name: 'Hapus draft' }).click()
  await confirm(page, 'Hapus permanen')
  await expect(page.getByRole('heading', { name: 'Artikel', level: 1 })).toBeVisible()
}

test('a wrong password is refused', async ({ page }) => {
  await page.goto('/admin/')
  await expectAccessible(page)
  // Another name on each run: repeated failures would lock the test account for 15 minutes.
  await page.getByLabel('Nama pengguna').fill(`salah-${Date.now()}`)
  await page.getByLabel('Kata sandi', { exact: true }).fill('salah')
  await page.getByRole('button', { name: 'Masuk' }).click()
  await expect(page.getByRole('alert')).toHaveText('Nama pengguna atau kata sandi salah.')
  await expectAccessible(page)
})

test('from an empty draft to a published article, and back', async ({ page, request }) => {
  await signIn(page)
  await expectAccessible(page)
  const url = await createDraft(page, `Uji terbit ${Date.now()}`)
  expect((await request.get(url)).status()).toBe(404)

  // The AI suggests; nothing changes until the editor applies the fields they ticked.
  await page.getByRole('button', { name: 'Usulkan ringkasan, SEO & tag' }).click()
  await expect(page.getByText('Usulan metadata')).toBeVisible()
  await expect(field(page, 'excerpt')).toHaveValue('')
  await expectAccessible(page)
  await page.locator('.ai-field').filter({ hasText: 'Tag' }).getByRole('checkbox').uncheck()
  await page.getByRole('button', { name: 'Terapkan ke draft (2)' }).click()
  await expect(field(page, 'excerpt')).toHaveValue(/Ringkasan uji deterministik/)
  await expect(field(page, 'metaDescription')).not.toHaveValue('')
  await expect(page.locator('#field-tags')).toHaveValue('')
  expect((await request.get(url)).status()).toBe(404)

  // Publishing is refused, with the reasons, until everything is there.
  await page.getByRole('button', { name: /^Terbitkan/ }).click()
  await expect(page.getByRole('alert')).toContainText('syarat terbit belum terpenuhi')
  await field(page, 'categoryDocumentId').selectOption({ index: 1 })
  await field(page, 'authorDocumentId').selectOption({ index: 1 })
  await field(page, 'coverMediaDocumentId').click()
  await page.getByRole('dialog').getByRole('option').first().click()
  await page.getByRole('button', { name: 'Gunakan gambar' }).click()
  await field(page, 'coverAlt').fill('Gambar uji')
  await page.getByRole('button', { name: /^Terbitkan/ }).click()
  // "Simpan & terbitkan", unless autosave was faster.
  await confirm(page, /terbitkan$/i)
  await expect(badge(page)).toHaveText('Terbit')
  const published = await request.get(url)
  expect(published.status()).toBe(200)

  // A later edit stays private until it is published too.
  const newTitle = `Judul baru ${Date.now()}`
  await field(page, 'title').fill(newTitle)
  await save(page).click()
  await expect(badge(page)).toHaveText('Terbit · ada perubahan')
  expect(await (await request.get(url)).text()).not.toContain(newTitle)

  await page.getByRole('button', { name: 'Tindakan lain' }).click()
  await page.getByRole('menuitem', { name: 'Tarik dari publik' }).click()
  await confirm(page, 'Tarik dari publik')
  await expect(badge(page)).toHaveText('Draft')
  expect((await request.get(url)).status()).toBe(404)
  await deleteDraft(page)
})

test('two people editing one draft: nothing is overwritten', async ({ page, browser }) => {
  await signIn(page)
  await createDraft(page, `Uji konflik ${Date.now()}`)
  const other = await (await browser.newContext({ baseURL: urls.api, storageState: await page.context().storageState() })).newPage()
  await other.goto(page.url())
  await field(other, 'excerpt').fill('Ringkasan dari orang lain.')
  await save(other).click()
  await expect(other.getByText('Draft tersimpan', { exact: true })).toBeVisible()
  await other.context().close()

  await field(page, 'regionLabel').fill('Lombok, NTB')
  await save(page).click()
  const dialog = page.getByRole('dialog', { name: 'Artikel diubah di tempat lain' })
  await expect(dialog).toContainText('Diubah di server — diambil')
  await expect(dialog).toContainText('Diubah oleh Anda — dipertahankan')
  await expectAccessible(page)
  await dialog.getByRole('button', { name: 'Gabungkan' }).click()
  await expect(field(page, 'excerpt')).toHaveValue('Ringkasan dari orang lain.')
  await expect(field(page, 'regionLabel')).toHaveValue('Lombok, NTB')
  await save(page).click()
  await expect(page.locator('.save-state')).toContainText('Tersimpan')
  await deleteDraft(page)
})

test('a draft saves itself, and never over a newer version', async ({ page, browser }) => {
  await signIn(page)
  await createDraft(page, `Uji otomatis ${Date.now()}`)
  const state = page.locator('.save-state')

  // A space at the end is the middle of a sentence: saving must not take it away.
  await field(page, 'excerpt').pressSequentially('Pagi di ')
  await expect(state).toContainText('Belum disimpan')
  await expect(state).toContainText('Tersimpan', { timeout: 8000 })
  await field(page, 'excerpt').pressSequentially('danau.')
  await expect(field(page, 'excerpt')).toHaveValue('Pagi di danau.')
  await expect(state).toContainText('Tersimpan', { timeout: 8000 })

  const other = await (await browser.newContext({ baseURL: urls.api, storageState: await page.context().storageState() })).newPage()
  await other.goto(page.url())
  await expect(field(other, 'excerpt')).toHaveValue('Pagi di danau.')
  await field(other, 'excerpt').fill('Versi orang lain.')
  await save(other).click()
  await expect(other.getByText('Draft tersimpan', { exact: true })).toBeVisible()

  await field(page, 'excerpt').pressSequentially(' Indah.')
  await expect(page.getByText('Draft ini diubah di tempat lain')).toBeVisible({ timeout: 8000 })
  await expect(field(page, 'excerpt')).toHaveValue('Pagi di danau. Indah.')
  await other.reload()
  await expect(field(other, 'excerpt')).toHaveValue('Versi orang lain.')
  await other.context().close()
  await page.getByRole('button', { name: 'Tinjau', exact: true }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Gabungkan' }).click()
  await save(page).click()
  await expect(state).toContainText('Tersimpan')
  await deleteDraft(page)
})

test('an old version comes back as a draft, and a preview link shows it', async ({ page, request }) => {
  await signIn(page)
  const title = `Uji riwayat ${Date.now()}`
  const url = await createDraft(page, title)
  await field(page, 'title').fill(`${title} baru`)
  await field(page, 'excerpt').fill('Ringkasan baru.')
  await save(page).click()
  await expect(page.locator('.save-state')).toContainText('Tersimpan')

  await page.getByRole('link', { name: 'Lihat semua versi' }).click()
  await expect(page.getByRole('heading', { name: 'Riwayat draft' })).toBeVisible()
  await expect(page.locator('.word-diff ins').first()).toContainText('baru')
  await expectAccessible(page)
  await page.getByRole('button', { name: /^Disimpan r2/ }).click()
  await page.getByLabel('Tampilkan').selectOption('current')
  await expect(page.locator('.word-diff del').first()).toContainText('baru')
  await page.getByRole('button', { name: 'Pulihkan' }).click()
  await confirm(page, 'Pulihkan sebagai draft')
  await expect(field(page, 'title')).toHaveValue(title)
  await expect(field(page, 'excerpt')).toHaveValue('')
  await expect(badge(page)).toHaveText('Draft')

  await page.getByRole('button', { name: 'Pratinjau', exact: true }).click()
  const link = await page.getByLabel('Tautan pratinjau').inputValue()
  const answer = await request.get(link)
  expect([answer.status(), answer.headers()['cache-control'], answer.headers()['x-robots-tag'], answer.headers()['referrer-policy']]).toEqual([200, 'no-store', 'noindex, nofollow', 'no-referrer'])
  expect((await answer.text()).replaceAll(link.split('/').pop()!, '')).toHaveLength((await answer.text()).length)
  expect((await request.get(`${link.slice(0, -1)}${link.endsWith('A') ? 'B' : 'A'}`)).status()).toBe(404)
  expect((await request.get(url)).status()).toBe(404)
  const preview = await page.context().newPage()
  await preview.goto(link)
  await expect(preview.getByRole('heading', { name: title, level: 1 })).toBeVisible()
  await expect(preview.getByText('Pratinjau draft r4')).toBeVisible()
  await expectAccessible(preview)
  await preview.close()
  await page.getByRole('dialog').getByRole('button', { name: 'Tutup' }).click()
  await deleteDraft(page)

  await page.getByRole('link', { name: 'Aktivitas' }).click()
  await expect(page.getByRole('row').filter({ hasText: title }).filter({ hasText: 'Draft dihapus' })).toBeVisible()
  await expectAccessible(page)
})

test('an agent key is shown once and can be revoked', async ({ page }) => {
  await signIn(page)
  await page.getByRole('link', { name: 'Kunci agen' }).click()
  await page.getByRole('button', { name: 'Buat kunci' }).first().click()
  const name = `uji-${Date.now()}`
  await page.getByLabel('Nama agen').fill(name)
  await expectAccessible(page)
  await page.getByRole('dialog').getByRole('button', { name: 'Buat kunci' }).click()
  const secret = await page.getByLabel('Kunci agen', { exact: true }).inputValue()
  expect(secret).toMatch(/^jlmcp_.{43}$/)
  await page.getByRole('button', { name: 'Sudah saya simpan' }).click()
  const row = page.getByRole('row').filter({ hasText: name })
  await expect(row).toContainText('Aktif')
  await expect(page.getByText(secret)).toHaveCount(0)
  await row.getByRole('button', { name: /^Cabut kunci/ }).click()
  await confirm(page, 'Cabut kunci')
  await expect(row).toContainText('Dicabut')
  await expectAccessible(page)
})
