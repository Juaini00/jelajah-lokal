import { expect, test } from 'vitest'
import { fromDoc, toDoc } from '../src/editor/doc'
import type { Block, TextInline } from '../src/lib/types'

const text = (value: string, style: Partial<TextInline> = {}): TextInline => ({ type: 'text', text: value, bold: false, italic: false, ...style })

const body: Block[] = [
  { type: 'heading', level: 2, children: [text('Naik perahu')] },
  { type: 'paragraph', children: [text('Pagi '), text('tenang', { bold: true }), text(' dan ', { italic: true }), text('sepi', { bold: true, italic: true }), text('.')] },
  { type: 'paragraph', children: [text('Lihat '), { type: 'link', url: 'https://contoh.test/a', children: [text('peta '), text('danau', { bold: true })] }, text(' dulu.')] },
  { type: 'paragraph', children: [text('Baris satu\nbaris dua')] },
  { type: 'heading', level: 3, children: [text('Bekal')] },
  { type: 'list', ordered: false, items: [[text('Air')], [text('Topi', { italic: true })]] },
  { type: 'list', ordered: true, items: [[text('Datang')]] },
  { type: 'quote', children: [text('Pelan-pelan saja.')] },
  { type: 'image', mediaDocumentId: 'm1', alt: 'Danau', caption: 'Pagi hari' },
]

test('opening and saving an article changes nothing', () => expect(fromDoc(toDoc(body))).toEqual(body))

test('an empty article opens with one line to type in, which is not saved', () => {
  expect(toDoc([])).toEqual({ type: 'doc', content: [{ type: 'paragraph' }] })
  expect(fromDoc(toDoc([]))).toEqual([])
  expect(fromDoc({ type: 'doc', content: [...toDoc(body).content!, { type: 'paragraph' }, { type: 'paragraph' }] })).toEqual(body)
})

test('an empty line between paragraphs is kept', () => {
  const blocks: Block[] = [{ type: 'paragraph', children: [text('a')] }, { type: 'paragraph', children: [] }, { type: 'paragraph', children: [text('b')] }]
  expect(fromDoc(toDoc(blocks))).toEqual(blocks)
})

test('neighbouring text in the same style becomes one piece', () => {
  const doc = { type: 'doc', content: [{ type: 'paragraph', content: [{ type: 'text', text: 'Danau ' }, { type: 'text', text: 'Toba' }, { type: 'hardBreak' }, { type: 'text', text: 'pagi' }] }] }
  expect(fromDoc(doc)).toEqual([{ type: 'paragraph', children: [text('Danau Toba\npagi')] }])
})

test('paragraphs inside a quote are joined by a line break', () => {
  const paragraph = (value: string) => ({ type: 'paragraph', content: [{ type: 'text', text: value }] })
  expect(fromDoc({ type: 'doc', content: [{ type: 'blockquote', content: [paragraph('a'), paragraph('b')] }] })).toEqual([{ type: 'quote', children: [text('a\nb')] }])
})

test('nodes the body format does not know are left out', () => {
  expect(fromDoc({ type: 'doc', content: [{ type: 'codeBlock', content: [{ type: 'text', text: 'x' }] }, { type: 'paragraph', content: [{ type: 'text', text: 'a' }] }] })).toEqual([{ type: 'paragraph', children: [text('a')] }])
})
