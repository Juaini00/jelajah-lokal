import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { Writing } from '../src/lib/types'
import { bodyText, codePoints, countWords, labelFor, publishChecklist, safeUrl, saveIssues, slugify, tagIssue } from '../src/lib/validation'

const paragraph = (value: string): Writing['body'][number] => ({ type: 'paragraph', children: [{ type: 'text', text: value, bold: false, italic: false }] })
const empty: Writing = {
  title: '', slug: '', body: [], excerpt: '', metaDescription: '', tags: [], categoryDocumentId: null, authorDocumentId: null, coverMediaDocumentId: null, coverAlt: '',
  coverCaption: '', imageCredit: '', imageSourceUrl: '', sourceLinks: [], informationCheckedAt: null, operationalClaims: false, regionLabel: '', featured: false,
}
const ready: Writing = {
  ...empty, title: 'Pagi di tepi danau', slug: 'pagi-di-tepi-danau', body: [paragraph('kata '.repeat(150))], excerpt: 'x'.repeat(50), metaDescription: 'y'.repeat(70),
  categoryDocumentId: 'c', authorDocumentId: 'a', coverMediaDocumentId: 'm', coverAlt: 'Danau',
}
const fields = (change: Partial<Writing>) => saveIssues({ ...empty, ...change }).map(issue => issue.field)
const missing = (change: Partial<Writing>) => publishChecklist({ ...ready, ...change }).filter(item => !item.ok).map(item => item.field)

test('an empty draft can be saved but not published', () => {
  expect(saveIssues(empty)).toEqual([])
  expect(missing(empty)).toEqual(['title', 'slug', 'categoryDocumentId', 'authorDocumentId', 'body', 'excerpt', 'metaDescription', 'coverMediaDocumentId', 'coverAlt'])
})

test('a complete article can be saved and published', () => {
  expect(saveIssues(ready)).toEqual([])
  expect(missing({})).toEqual([])
})

test.each<[Partial<Writing>, string[]]>([
  [{ title: 'x'.repeat(121) }, ['title']],
  [{ title: '<b>Danau' }, ['title']],
  [{ slug: 'Danau Toba' }, ['slug']],
  [{ slug: 'danau--toba' }, ['slug']],
  [{ excerpt: 'x'.repeat(241) }, ['excerpt']],
  [{ metaDescription: 'x'.repeat(161) }, ['metaDescription']],
  [{ imageSourceUrl: 'javascript:alert(1)' }, ['imageSourceUrl']],
  [{ tags: ['danau', 'Danau'] }, ['tags']],
  [{ sourceLinks: [{ label: ' ', url: '' }] }, ['sourceLinks.0.label', 'sourceLinks.0.url']],
  [{ body: [paragraph('x'.repeat(20_001))] }, ['body']],
  [{ body: [paragraph('klik onclick=x')] }, ['body']],
  [{ body: [paragraph('a'), { type: 'image', mediaDocumentId: 'm', alt: '', caption: 'x'.repeat(241) }] }, ['body.1.image.alt', 'body.1.image.caption']],
])('the server would refuse %o', (change, expected) => expect(fields(change)).toEqual(expected))

test.each<[Partial<Writing>, string[]]>([
  [{ title: 'Danau' }, ['title']],
  [{ body: [paragraph('kata '.repeat(149))] }, ['body']],
  [{ excerpt: 'x'.repeat(49) }, ['excerpt']],
  [{ metaDescription: 'x'.repeat(161) }, ['metaDescription']],
  [{ coverAlt: '  ' }, ['coverAlt']],
  [{ operationalClaims: true }, ['informationCheckedAt']],
  [{ operationalClaims: true, informationCheckedAt: '2026-12-01' }, []],
])('publishing needs %o fixed', (change, expected) => expect(missing(change)).toEqual(expected))

test('lengths count characters, not UTF-16 units', () => {
  expect(codePoints('🏝️é')).toBe(3)
  expect(fields({ title: '🏝'.repeat(120) })).toEqual([])
})

test('words are counted like the API does', () => {
  expect(countWords('Pelan-pelan saja, 3 kali 2026 Jum’at')).toBe(4)
  expect(bodyText([paragraph('a'), { type: 'image', mediaDocumentId: 'm', alt: 'b', caption: '' }, { type: 'list', ordered: false, items: [[{ type: 'text', text: 'c', bold: false, italic: false }]] }])).toBe('a\nc')
})

test.each([
  ['Pagi di Danau Toba!', 'pagi-di-danau-toba'],
  ['  Café & kopi  ', 'cafe-kopi'],
  ['???', ''],
  [`${'a'.repeat(119)} b`, 'a'.repeat(119)],
])('the slug of %s', (title, slug) => expect(slugify(title)).toBe(slug))

test.each([
  ['https://contoh.test/a', true],
  ['http://contoh.test', true],
  ['https://a:b@contoh.test', false],
  ['https://contoh.test/a b', false],
  ['ftp://contoh.test', false],
  ['contoh.test', false],
])('address %s', (value, ok) => expect(safeUrl(value)).toBe(ok))

test('tags', () => {
  expect(tagIssue(['danau', 'pagi'])).toBe('')
  expect(tagIssue(['a'])).toContain('2–30')
  expect(tagIssue(['aa', 'bb', 'cc', 'dd', 'ee', 'ff'])).toContain('Maksimal 5')
})

test('field names are shown in Indonesian', () => {
  expect(labelFor('sourceLinks.1.url')).toBe('Sumber #2 · URL')
  expect(labelFor('body.0.image.alt')).toBe('Isi artikel · blok 1 · teks alternatif')
})

beforeEach(() => { vi.useFakeTimers() })
afterEach(() => { vi.useRealTimers(); vi.unstubAllEnvs() })

test("today is the editor's own date, not the UTC date", () => {
  vi.stubEnv('TZ', 'Asia/Makassar')
  vi.setSystemTime('2026-12-26T18:00:00Z') // 02:00 on the 27th in Makassar
  expect(fields({ informationCheckedAt: '2026-12-27' })).toEqual([])
  expect(fields({ informationCheckedAt: '2026-12-28' })).toEqual(['informationCheckedAt'])
})
