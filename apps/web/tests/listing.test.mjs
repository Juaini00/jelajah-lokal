import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { registerHooks } from 'node:module';
import { after, before, beforeEach, test } from 'node:test';

// Astro's sources import each other without file extensions.
registerHooks({ resolve: (specifier, context, next) => next(/^\.\.?\/[a-z/]+$/.test(specifier) && context.parentURL?.endsWith('.ts') ? `${specifier}.ts` : specifier, context) });

const card = {
  documentId: 'a', slug: 'danau', title: 'Danau & kabut <pagi>', excerpt: 'Ringkasan', category: { name: 'Destinasi', slug: 'destinasi' }, author: { name: 'Editor', slug: 'editor' },
  cover: { url: 'https://res.cloudinary.com/x/image/upload/a.jpg', alt: 'Danau', width: 10, height: 10 }, publishedAt: '2026-10-08T03:00:00Z', readingTimeMinutes: 2, featured: false,
};
const categories = { data: [{ name: 'Destinasi', slug: 'destinasi', description: '', articleCount: 12 }] };
const list = { data: [card], meta: { page: 1, pageSize: 9, pageCount: 2, total: 12 } };
const missing = { status: 404, body: { error: { code: 'NOT_FOUND' } } };

let api;
let paths;
const server = createServer((request, response) => {
  paths.push(request.url);
  const answer = api[request.url.split('?')[0].split('/').pop()] ?? missing;
  response.writeHead(answer.status ?? 200, { 'Content-Type': 'application/json' });
  response.end(JSON.stringify(answer.body ?? answer));
});
let loadListing;
let rss;
let sitemap;

before(async () => {
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  Object.assign(process.env, { API_URL: `http://127.0.0.1:${server.address().port}`, API_CONTENT_TOKEN: 'token', SITE_URL: 'https://contoh.test', API_REQUEST_TIMEOUT_MS: '1000' });
  console.warn = console.error = () => {};
  ({ loadListing } = await import('../src/lib/server/listing.ts'));
  ({ GET: rss } = await import('../src/pages/rss.xml.ts'));
  ({ GET: sitemap } = await import('../src/pages/sitemap.xml.ts'));
});
after(() => { server.closeAllConnections(); server.close(); });
beforeEach(() => {
  paths = [];
  api = { articles: list, categories, tags: { data: [{ name: 'danau', slug: 'danau', articleCount: 2 }] }, 'sitemap-entries': { data: [{ slug: 'danau', updatedAt: '2026-10-07T00:00:00Z' }] } };
});

test('a category page shows that category only', async () => {
  const listing = await loadListing({ kind: 'category', slug: 'destinasi' }, '2');
  assert.deepEqual([listing.status, listing.page, listing.subject.name], [200, 2, 'Destinasi']);
  assert.ok(paths.some(path => /articles\?page=2.*category=destinasi/.test(path)));
});

test('unknown categories, unknown tags and pages past the end are 404', async () => {
  assert.equal((await loadListing({ kind: 'category', slug: 'lain' }, null)).status, 404);
  assert.equal((await loadListing({ kind: 'tag', slug: 'lain' }, null)).status, 404);
  assert.equal((await loadListing({ kind: 'all' }, '3')).status, 404);
  paths = [];
  assert.equal((await loadListing({ kind: 'tag', slug: 'A b' }, null)).status, 404);
  assert.deepEqual(paths, []);
});

for (const page of ['0', '01', '-1', '1.5', 'x', '1001', '']) {
  test(`page "${page}" is a bad request`, async () => assert.equal((await loadListing({ kind: 'all' }, page)).status, 400));
}

test('an API failure is a 503, not an empty list', async () => {
  api.categories = { status: 500, body: {} };
  assert.equal((await loadListing({ kind: 'all' }, null)).status, 503);
});

test('an API without tag pages: no tag page, and a complete sitemap', async () => {
  delete api.tags;
  delete categories.data[0].articleCount;
  assert.equal((await loadListing({ kind: 'all' }, null)).status, 200);
  assert.equal((await loadListing({ kind: 'tag', slug: 'danau' }, null)).status, 404);
  const response = await sitemap({ locals: {} });
  const body = await response.text();
  assert.equal(response.status, 200);
  assert.match(body, /\/kategori\/destinasi</);
  assert.doesNotMatch(body, /\/topik\//);
});

test('the feed is escaped, absolute and cacheable', async () => {
  const locals = {};
  const response = await rss({ locals });
  const body = await response.text();
  assert.equal(locals.cacheable, true);
  assert.match(body, /<title>Danau &amp; kabut &lt;pagi&gt;<\/title><link>https:\/\/contoh\.test\/panduan\/danau<\/link>/);
  assert.match(body, /<pubDate>Thu, 08 Oct 2026 03:00:00 GMT<\/pubDate>/);
});

test('the feed is a 503, never empty, when the API fails', async () => {
  api.articles = { status: 500, body: {} };
  const locals = {};
  assert.equal((await rss({ locals })).status, 503);
  assert.equal(locals.cacheable, undefined);
});
