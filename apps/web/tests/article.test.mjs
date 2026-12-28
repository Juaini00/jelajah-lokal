import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'vitest';
import { inlineText, outline } from '../src/lib/article.ts';

for (const { name, blocks, anchors } of JSON.parse(readFileSync(new URL('../../../contracts/anchor-cases.json', import.meta.url)))) {
  test(`heading anchors match the search index: ${name}`, () => assert.deepEqual(outline(blocks).map(item => item.id), anchors));
}

const text = value => ({ type: 'text', text: value });

test('the text of links is part of the text', () => {
  assert.equal(inlineText([text('Lihat '), { type: 'link', url: 'https://contoh.test', children: [text('danau '), text('pagi')] }, text('.')]), 'Lihat danau pagi.');
});

test('the outline points at the block it came from', () => {
  const blocks = [{ type: 'paragraph', children: [text('a')] }, { type: 'heading', level: 3, children: [text(' Naik perahu ')] }];
  assert.deepEqual(outline(blocks), [{ index: 1, id: 'naik-perahu', text: 'Naik perahu', level: 3 }]);
});

test('broken input gives an empty result, not an error', () => {
  assert.equal(inlineText(undefined), '');
  assert.equal(inlineText([null, { type: 'link' }, { type: 'lain' }]), '');
  assert.deepEqual(outline(null), []);
  assert.deepEqual(outline([null, { type: 'heading', level: 1, children: [text('x')] }, { type: 'heading', level: 2 }]), []);
});
