import type { Block, Inline, Writing, WritingKey } from './types'

export interface Change { kind: 'same' | 'removed' | 'added'; text: string }

/** Above this many table cells a passage is shown as replaced instead of being compared word by word. */
const MAX_CELLS = 4_000_000

/** Longest common subsequence of two token lists, as a list of changes. */
function compare(before: string[], after: string[]): Change[] {
  let start = 0
  while (start < before.length && start < after.length && before[start] === after[start]) start++
  let end = 0
  while (end < before.length - start && end < after.length - start && before[before.length - 1 - end] === after[after.length - 1 - end]) end++
  const a = before.slice(start, before.length - end)
  const b = after.slice(start, after.length - end)
  const middle: Change[] = []
  if ((a.length + 1) * (b.length + 1) > MAX_CELLS) {
    middle.push({ kind: 'removed', text: a.join('') }, { kind: 'added', text: b.join('') })
  } else {
    const width = b.length + 1
    const lengths = new Uint16Array((a.length + 1) * width)
    for (let i = a.length - 1; i >= 0; i--) {
      for (let j = b.length - 1; j >= 0; j--) lengths[i * width + j] = a[i] === b[j] ? lengths[(i + 1) * width + j + 1] + 1 : Math.max(lengths[(i + 1) * width + j], lengths[i * width + j + 1])
    }
    let i = 0
    let j = 0
    while (i < a.length || j < b.length) {
      if (i < a.length && j < b.length && a[i] === b[j]) { middle.push({ kind: 'same', text: a[i] }); i++; j++ }
      else if (i < a.length && (j === b.length || lengths[(i + 1) * width + j] >= lengths[i * width + j + 1])) middle.push({ kind: 'removed', text: a[i++] })
      else middle.push({ kind: 'added', text: b[j++] })
    }
  }
  return join([{ kind: 'same', text: before.slice(0, start).join('') }, ...middle, { kind: 'same', text: before.slice(before.length - end).join('') }])
}

/** One entry per run of the same kind, what was removed before what replaced it. */
function join(changes: Change[]): Change[] {
  const out: Change[] = []
  let removed = ''
  let added = ''
  const flush = () => {
    if (removed) out.push({ kind: 'removed', text: removed })
    if (added) out.push({ kind: 'added', text: added })
    removed = added = ''
  }
  changes.forEach((change, index) => {
    if (change.kind === 'removed') removed += change.text
    else if (change.kind === 'added') added += change.text
    else if (change.text) {
      // A lone space between two changed words is part of the change, or every word becomes its own fragment.
      if ((removed || added) && /^ +$/.test(change.text) && changes[index + 1] && changes[index + 1].kind !== 'same') { removed += change.text; added += change.text; return }
      flush()
      const last = out[out.length - 1]
      if (last?.kind === 'same') last.text += change.text
      else out.push({ ...change })
    }
  })
  flush()
  return out
}

const lines = (text: string) => text.match(/[^\n]*\n|[^\n]+$/g) ?? []
const words = (text: string) => text.match(/\s+|[\p{L}\p{N}]+(?:[-’'][\p{L}\p{N}]+)*|[^\s\p{L}\p{N}]/gu) ?? []

/** Word by word; long texts are matched by line first, so only changed paragraphs need the detailed comparison. */
export function diffWords(before: string, after: string): Change[] {
  const out: Change[] = []
  const rows = compare(lines(before), lines(after))
  for (let i = 0; i < rows.length; i++) {
    const next = rows[i + 1]
    if (rows[i].kind === 'removed' && next?.kind === 'added') { out.push(...compare(words(rows[i].text), words(next.text))); i++ }
    else out.push(rows[i])
  }
  return out
}

const inline = (items: Inline[]): string => items.map(item => {
  if (item.type === 'link') return `${item.children.map(child => child.text).join('')} (${item.url})`
  const mark = `${item.bold ? '**' : ''}${item.italic ? '_' : ''}`
  return mark ? mark + item.text + [...mark].reverse().join('') : item.text
}).join('')

/** The body as readable text in which formatting, links and photos can be compared too. */
export const bodyAsText = (blocks: Block[]) => blocks.map(block => {
  switch (block.type) {
    case 'heading': return `${'#'.repeat(block.level)} ${inline(block.children)}`
    case 'quote': return `> ${inline(block.children)}`
    case 'list': return block.items.map((item, i) => `${block.ordered ? `${i + 1}.` : '•'} ${inline(item)}`).join('\n')
    case 'image': return `[Foto: ${block.alt}]${block.caption ? ` ${block.caption}` : ''}`
    default: return inline(block.children)
  }
}).join('\n\n')

/** `names` gives the title of a category, author or photo by its id. */
export function fieldAsText(content: Writing, key: WritingKey, names: (id: string) => string | undefined): string {
  const value = content[key]
  if (key === 'body') return bodyAsText(content.body)
  if (key === 'tags') return content.tags.join(', ')
  if (key === 'sourceLinks') return content.sourceLinks.map(link => `${link.label}: ${link.url}${link.accessedAt ? ` (diakses ${link.accessedAt})` : ''}`).join('\n')
  if (typeof value === 'boolean') return value ? 'Ya' : 'Tidak'
  if (!value) return ''
  return key.endsWith('DocumentId') ? names(String(value)) ?? 'Sudah dihapus' : String(value)
}
