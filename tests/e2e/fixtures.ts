import AxeBuilder from '@axe-core/playwright'
import { expect, test as base, type Page } from '@playwright/test'

const rules = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa', 'best-practice']
const pixel = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=', 'base64')

export const test = base.extend({
  page: async ({ page }, use) => {
    // No photos from the network. Any other host is a mistake.
    await page.route(url => url.hostname !== '127.0.0.1', route => (new URL(route.request().url()).hostname === 'res.cloudinary.com' ? route.fulfill({ contentType: 'image/png', body: pixel }) : route.abort()))
    const errors: string[] = []
    page.on('pageerror', error => errors.push(error.message))
    page.on('console', message => { if (/Content.Security.Policy/i.test(message.text())) errors.push(message.text()) })
    await use(page)
    expect(errors, 'script errors and blocked content').toEqual([])
  },
})

export async function expectAccessible(page: Page) {
  // Colours are only right once animations have ended.
  await page.waitForFunction(() => document.getAnimations().every(animation => animation.playState !== 'running'))
  const { violations } = await new AxeBuilder({ page }).withTags(rules).analyze()
  expect(violations.map(({ id, nodes }) => `${id}: ${nodes.map(node => node.target.join(' ')).join(', ')}`)).toEqual([])
}

export { expect }
