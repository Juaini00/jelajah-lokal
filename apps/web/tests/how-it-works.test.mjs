import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { registerHooks } from 'node:module';
import { before, test } from 'node:test';
import { applySelection, DEMO_CURRENT, DEMO_SUGGESTION } from '../src/lib/metadata-demo.ts';

registerHooks({ resolve: (specifier, context, next) => next(/^\.\.?\/[a-z/-]+$/.test(specifier) && context.parentURL?.endsWith('.ts') ? `${specifier}.ts` : specifier, context) });

let HOW_IT_WORKS;
let personData;
let websiteData;
before(async () => {
  process.env.SITE_URL = 'https://contoh.test';
  ({ HOW_IT_WORKS } = await import('../src/lib/how-it-works.ts'));
  ({ personData, websiteData } = await import('../src/lib/server/seo.ts'));
});

test('the demo changes only the chosen fields', () => {
  assert.deepEqual(applySelection(DEMO_CURRENT, DEMO_SUGGESTION, ['tags']), { ...DEMO_CURRENT, tags: DEMO_SUGGESTION.tags });
  assert.deepEqual(applySelection(DEMO_CURRENT, DEMO_SUGGESTION, []), DEMO_CURRENT);
});

test('the stored suggestion is within the limits the API enforces', () => {
  assert.ok(DEMO_SUGGESTION.excerpt.length >= 50 && DEMO_SUGGESTION.excerpt.length <= 240);
  assert.ok(DEMO_SUGGESTION.metaDescription.length >= 70 && DEMO_SUGGESTION.metaDescription.length <= 160);
  assert.ok(DEMO_SUGGESTION.tags.split(', ').length <= 5);
});

test('both languages tell the same story and link to files that exist', () => {
  const shape = value => Array.isArray(value) ? value.map(shape) : value && typeof value === 'object' ? Object.fromEntries(Object.entries(value).map(([key, item]) => [key, shape(item)])) : typeof value;
  assert.deepEqual(shape(HOW_IT_WORKS.id), shape(HOW_IT_WORKS.en));
  const numbers = page => page.numbers.rows.map(row => row.slice(1).join(' ').replace(/,/g, '.').match(/[\d.]+/g)).concat(page.numbers.counts.map(count => count.value));
  assert.deepEqual(numbers(HOW_IT_WORKS.id), numbers(HOW_IT_WORKS.en));
  for (const link of HOW_IT_WORKS.id.bugs.items.flatMap(bug => bug.links)) {
    assert.ok(existsSync(new URL(`../../../${link.href.split('/blob/main/')[1]}`, import.meta.url)), link.href);
  }
});

test('structured data names one maker without contact details', () => {
  assert.equal(websiteData()['@type'], 'WebSite');
  assert.equal(websiteData().creator['@id'], personData()['@id']);
  assert.doesNotMatch(JSON.stringify(personData()), /email|telephone|worksFor/);
});
