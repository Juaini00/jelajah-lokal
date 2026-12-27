import assert from 'node:assert/strict';
import { beforeEach, test } from 'vitest';
import { breadcrumbData, canonical, indexable, jsonLd, siteOrigin, xml } from '../src/lib/server/seo.ts';

beforeEach(() => { Object.assign(process.env, { SITE_URL: 'https://contoh.test', ENVIRONMENT: 'production' }); });

test('JSON-LD cannot close its script element', () => {
  const value = { name: '</script><script>alert(1)</script> & \u2028\u2029' };
  const output = jsonLd(value);
  assert.doesNotMatch(output, /[<>&\u2028\u2029]/);
  assert.deepEqual(JSON.parse(output), value);
});

test('XML text is escaped', () => assert.equal(xml(`<a href="x">'&amp;'</a>`), '&lt;a href=&quot;x&quot;&gt;&apos;&amp;amp;&apos;&lt;/a&gt;'));

test('canonical addresses are absolute, on the public host', () => {
  assert.equal(canonical('/panduan?page=2'), 'https://contoh.test/panduan?page=2');
  assert.deepEqual(breadcrumbData([['Beranda', '/'], ['Panduan', '/panduan']]).itemListElement.map(({ position, item }) => [position, item]), [[1, 'https://contoh.test/'], [2, 'https://contoh.test/panduan']]);
});

for (const value of ['ftp://contoh.test', 'https://contoh.test/jalur', 'https://a:b@contoh.test', 'https://contoh.test/?x=1']) {
  test(`SITE_URL ${value} is refused`, () => {
    process.env.SITE_URL = value;
    assert.throws(siteOrigin);
  });
}

for (const [env, expected] of [
  [{}, true],
  [{ ENVIRONMENT: 'preview' }, false],
  [{ SITE_URL: 'http://contoh.test' }, false],
  [{ SITE_URL: 'https://localhost:4321' }, false],
]) test(`search engines may ${expected ? '' : 'not '}index ${JSON.stringify(env)}`, () => {
  Object.assign(process.env, env);
  assert.equal(indexable(), expected);
});
