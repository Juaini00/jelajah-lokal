import assert from 'node:assert/strict';
import { test } from 'vitest';
import { categoryUrl, displayDate, guideUrl, pagedUrl, safeImage, safeLink, tagUrl } from '../src/lib/urls.ts';

for (const [value, expected] of [
  ['https://contoh.test/a?b=1#c', 'https://contoh.test/a?b=1#c'],
  ['http://contoh.test', 'http://contoh.test/'],
  ['javascript:alert(1)', undefined],
  [' JavaScript:alert(1)', undefined],
  ['data:text/html,x', undefined],
  ['https://user:pass@contoh.test/', undefined],
  ['/panduan', undefined],
  ['', undefined],
  [null, undefined],
  [{}, undefined],
]) test(`link ${JSON.stringify(value)}`, () => assert.equal(safeLink(value), expected));

for (const [value, allowed] of [
  ['https://res.cloudinary.com/x/image/upload/a.jpg', true],
  ['http://res.cloudinary.com/x/image/upload/a.jpg', false],
  ['https://res.cloudinary.com:8443/a.jpg', false],
  ['https://res.cloudinary.com.contoh.test/a.jpg', false],
  ['https://contoh.test/res.cloudinary.com/a.jpg', false],
]) test(`image ${value}`, () => assert.equal(safeImage(value), allowed ? value : undefined));

test('a slug cannot leave its path', () => {
  assert.equal(guideUrl('../admin?x#y'), '/panduan/..%2Fadmin%3Fx%23y');
  assert.equal(categoryUrl('a b'), '/kategori/a%20b');
  assert.equal(tagUrl('danau'), '/topik/danau');
});

test('page 1 has no query', () => assert.deepEqual([pagedUrl('/panduan', 1), pagedUrl('/panduan', 3)], ['/panduan', '/panduan?page=3']));

test('dates are Indonesian and do not depend on the server time zone', () => {
  assert.equal(displayDate('2026-12-31T23:30:00Z'), '31 Desember 2026');
  assert.equal(displayDate('2026-08-01'), '1 Agustus 2026');
});
