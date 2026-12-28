import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { afterAll, beforeAll, beforeEach, test } from 'vitest';
import { contentApi } from '../src/lib/server/api.ts';
import { applyCachePolicy } from '../src/lib/server/cache.ts';

const TOKEN = 'secret-token-that-must-not-be-logged';
let respond;
let hits;
let logs;
const server = createServer((_request, response) => { hits += 1; respond(response, hits); });
const send = (response, status, body) => { response.writeHead(status, { 'Content-Type': 'application/json' }); response.end(JSON.stringify(body)); };
const failure = code => error => error.code === code;

beforeAll(async () => {
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  process.env.API_URL = `http://127.0.0.1:${server.address().port}`;
  process.env.API_CONTENT_TOKEN = TOKEN;
  for (const level of ['warn', 'error']) console[level] = line => logs.push(line);
});
afterAll(() => { server.closeAllConnections(); server.close(); });
beforeEach(() => { hits = 0; logs = []; process.env.API_REQUEST_TIMEOUT_MS = '1000'; });

for (const status of [502, 503, 504]) {
  test(`retries once after ${status} and recovers`, async () => {
    respond = (response, hit) => (hit === 1 ? send(response, status, {}) : send(response, 200, { data: [] }));
    assert.deepEqual(await contentApi().categories(), { data: [] });
    assert.equal(hits, 2);
    const [first, second] = logs.map(line => JSON.parse(line));
    assert.deepEqual([first.attempt, first.willRetry, first.errorCode], [1, true, 'CONTENT_UNAVAILABLE']);
    assert.equal(typeof first.durationMs, 'number');
    assert.deepEqual([second.event, second.attempt], ['cms.fetch.recovered', 2]);
  });
}

test('retries a dropped connection', async () => {
  respond = (response, hit) => (hit === 1 ? response.destroy() : send(response, 200, { data: [] }));
  await contentApi().categories();
  assert.equal(hits, 2);
});

test('gives up after one retry', async () => {
  respond = response => send(response, 503, {});
  await assert.rejects(contentApi().categories(), failure('CONTENT_UNAVAILABLE'));
  assert.equal(hits, 2);
});

for (const status of [400, 401, 404, 429, 500]) {
  test(`does not retry ${status}`, async () => {
    respond = response => send(response, status, { error: { code: 'SOME_CODE' } });
    await assert.rejects(contentApi().categories(), failure('SOME_CODE'));
    assert.equal(hits, 1);
  });
}

test('does not retry an invalid body', async () => {
  respond = response => send(response, 200, { unexpected: true });
  await assert.rejects(contentApi().categories(), failure('CONTENT_INVALID_RESPONSE'));
  assert.equal(hits, 1);
});

test('retries a timeout but never exceeds the page budget', async () => {
  process.env.API_REQUEST_TIMEOUT_MS = '300';
  respond = () => {};
  const started = Date.now();
  await assert.rejects(contentApi(1200).categories(), failure('CONTENT_TIMEOUT'));
  assert.equal(hits, 2);
  assert.ok(Date.now() - started < 1300);
});

test('sequential calls share one budget', async () => {
  process.env.API_REQUEST_TIMEOUT_MS = '5000';
  respond = () => {};
  const api = contentApi(400);
  const started = Date.now();
  await assert.rejects(api.categories());
  await assert.rejects(api.articles());
  assert.ok(Date.now() - started < 600);
  assert.equal(hits, 1);
});

test('never logs the token', async () => {
  respond = response => send(response, 503, {});
  await assert.rejects(contentApi().categories());
  assert.ok(!logs.join('\n').includes(TOKEN));
});

const policy = (publicPage, status = 200, headers = {}) => {
  const response = new Response(null, { status, headers });
  applyCachePolicy(response, publicPage);
  return [response.headers.get('Cache-Control'), response.headers.get('Vercel-CDN-Cache-Control')];
};
test('only complete public pages are cached by the CDN', () => {
  assert.deepEqual(policy(true), ['public, max-age=30, must-revalidate', 'public, max-age=60, stale-while-revalidate=300']);
  for (const result of [policy(false), policy(true, 503), policy(true, 404), policy(true, 200, { 'Set-Cookie': 'a=b' })]) assert.deepEqual(result, ['no-store', null]);
});

const draft = {
  slug: 'danau', title: 'Danau', excerpt: '', metaDescription: '', tags: [], sourceLinks: [], informationCheckedAt: null, operationalClaims: false, coverCaption: '', imageCredit: '', imageSourceUrl: '', regionLabel: '',
  category: null, author: null, cover: null, publishedAt: null, readingTimeMinutes: 1, body: [], updatedAt: '2026-12-28T01:00:00Z', revision: 2, expiresAt: '2026-12-28T02:00:00Z',
};
test('a preview may be incomplete, and its token stays out of addresses and logs', async () => {
  let request;
  server.once('request', incoming => { request = incoming; });
  respond = response => send(response, 200, { data: draft });
  assert.deepEqual((await contentApi().preview('preview-token')).data, draft);
  assert.deepEqual([request.url, request.headers['x-preview-token']], ['/api/public/preview', 'preview-token']);
  respond = response => send(response, 200, { data: { ...draft, expiresAt: undefined } });
  await assert.rejects(contentApi().preview('preview-token'));
  assert.ok(!logs.join('\n').includes('preview-token'));
});
