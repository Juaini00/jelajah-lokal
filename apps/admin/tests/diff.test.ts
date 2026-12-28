import { expect, test } from 'vitest'
import { bodyAsText, diffWords, fieldAsText } from '../src/lib/diff'
import type { Writing } from '../src/lib/types'

const show = (before: string, after: string) => diffWords(before, after).map(({ kind, text }) => (kind === 'same' ? text : kind === 'removed' ? `[-${text}-]` : `[+${text}+]`)).join('')
const without = (skip: string, before: string, after: string) => diffWords(before, after).filter(change => change.kind !== skip).map(change => change.text).join('')

test.each([
  ['Pagi yang tenang.', 'Pagi yang tenang.', 'Pagi yang tenang.'],
  ['Pagi yang tenang di danau.', 'Pagi yang ramai di danau.', 'Pagi yang [-tenang-][+ramai+] di danau.'],
  ['Danau Toba', 'Danau Toba, Sumatra', 'Danau Toba[+, Sumatra+]'],
  ['satu dua tiga empat', 'lima enam tiga empat', '[-satu dua-][+lima enam+] tiga empat'],
  ['', 'Baru', '[+Baru+]'],
  ['Lama', '', '[-Lama-]'],
  ['Satu.\n\nDua lama.\n\nTiga.', 'Satu.\n\nDua baru.\n\nTiga.', 'Satu.\n\nDua [-lama-][+baru+].\n\nTiga.'],
])('%j → %j', (before, after, expected) => expect(show(before, after)).toBe(expected))

test('no text is lost or invented, also in a long rewrite', () => {
  const text = (seed: number) => Array.from({ length: 3000 }, (_, i) => `kata${(i * seed) % 97}`).join(' ')
  for (const [a, b] of [[text(3), text(5)], ['a b\nc  d\n', 'a  b\nx d'], ['“Ayo!” – kata Ani', 'Ayo, kata Ani?']]) {
    expect(without('added', a, b)).toBe(a)
    expect(without('removed', a, b)).toBe(b)
  }
})

test('formatting, links and photos show up in the text of a body', () => {
  const run = (text: string, bold = false) => ({ type: 'text' as const, text, bold, italic: false })
  expect(bodyAsText([
    { type: 'heading', level: 2, children: [run('Rute')] },
    { type: 'paragraph', children: [run('Naik '), run('perahu', true), { type: 'link', url: 'https://a.test/', children: [run('sini')] }] },
    { type: 'list', ordered: true, items: [[run('Satu')], [run('Dua')]] },
    { type: 'image', mediaDocumentId: 'm', alt: 'Danau', caption: '' },
  ])).toBe('## Rute\n\nNaik **perahu**sini (https://a.test/)\n\n1. Satu\n2. Dua\n\n[Foto: Danau]')
})

test('a deleted category is named as such', () => {
  const content = { categoryDocumentId: 'x', featured: true, authorDocumentId: null } as Writing
  expect(fieldAsText(content, 'categoryDocumentId', () => undefined)).toBe('Sudah dihapus')
  expect(fieldAsText(content, 'categoryDocumentId', () => 'Pantai')).toBe('Pantai')
  expect(fieldAsText(content, 'authorDocumentId', () => undefined)).toBe('')
  expect(fieldAsText(content, 'featured', () => undefined)).toBe('Ya')
})
