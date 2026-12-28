import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { after, before, test } from 'node:test';
import { outline } from '../src/lib/article.ts';
import { contentApi } from '../src/lib/server/api.ts';
import { visitorKey } from '../src/lib/server/visitor.ts';

for (const { name, blocks, anchors } of JSON.parse(readFileSync(new URL('../../../contracts/anchor-cases.json', import.meta.url)))) {
  test(`heading anchors match the search index: ${name}`, () => assert.deepEqual(outline(blocks).map(item => item.id), anchors));
}

let answer;
let seen;
const server = createServer((request, response) => {
  seen = { url: request.url, headers: request.headers };
  response.writeHead(answer.status, { 'Content-Type': 'application/json' });
  response.end(JSON.stringify(answer.body));
});
before(async () => {
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  process.env.API_URL = `http://127.0.0.1:${server.address().port}`;
  process.env.API_CONTENT_TOKEN = 'secret-token-for-the-search-tests';
  for (const level of ['warn', 'error']) console[level] = () => {};
});
after(() => { server.closeAllConnections(); server.close(); });

const hit = { slug: 'danau', title: 'Danau', category: { name: 'Destinasi', slug: 'destinasi' }, section: { heading: 'Pagi', anchor: 'pagi' }, snippet: 'Kabut.' };

test('sends the query and a hash of the address, never the address', async () => {
  answer = { status: 200, body: { data: [hit, { ...hit, section: null }], meta: { query: 'a & b', mode: 'text' } } };
  const key = visitorKey('203.0.113.9');
  assert.equal((await contentApi().search('a & b', key)).data.length, 2);
  assert.equal(seen.url, '/api/public/search?q=a+%26+b');
  assert.equal(seen.headers['x-visitor-key'], key);
  assert.doesNotMatch(JSON.stringify(seen), /203\.0\.113\.9/);
});

test('refuses a link target that is not an anchor', async () => {
  answer = { status: 200, body: { data: [{ ...hit, section: { heading: 'x', anchor: '"><script>' } }], meta: { query: 'ab', mode: 'text' } } };
  await assert.rejects(contentApi().search('ab'), error => error.code === 'CONTENT_INVALID_RESPONSE');
});

test('tells too many searches apart from a broken service', async () => {
  answer = { status: 429, body: { error: { code: 'SEARCH_RATE_LIMITED' } } };
  await assert.rejects(contentApi().search('ab'), error => error.status === 429);
});

test('the visitor key changes per day and per network, not per device', () => {
  const day = new Date('2026-12-27T10:00:00Z');
  assert.match(visitorKey('203.0.113.9', day), /^[0-9a-f]{64}$/);
  assert.equal(visitorKey('203.0.113.9', day), visitorKey('::ffff:203.0.113.9', day));
  assert.notEqual(visitorKey('203.0.113.9', day), visitorKey('203.0.113.9', new Date('2026-12-28T10:00:00Z')));
  assert.equal(visitorKey('2001:db8::1', day), visitorKey('2001:db8:0:0:ffff::9', day));
  assert.notEqual(visitorKey('2001:db8::1', day), visitorKey('2001:db8:0:1::1', day));
});
