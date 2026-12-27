import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { registerHooks } from 'node:module';
import { after, before, test } from 'node:test';
import { applySecurityHeaders } from '../src/lib/server/security.ts';

// Astro's sources import each other without file extensions.
registerHooks({ resolve: (specifier, context, next) => next(/^\.\.?\/[a-z/]+$/.test(specifier) && context.parentURL?.endsWith('.ts') ? `${specifier}.ts` : specifier, context) });

let respond;
let url;
let GET;
const server = createServer((request, response) => { url = request.url; respond(response); });

before(async () => {
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  Object.assign(process.env, { API_URL: `http://127.0.0.1:${server.address().port}`, API_CONTENT_TOKEN: 'token', SITE_URL: 'https://contoh.test', API_REQUEST_TIMEOUT_MS: '1000' });
  console.warn = console.error = () => {};
  ({ GET } = await import('../src/pages/sitemap.xml.ts'));
});
after(() => { server.closeAllConnections(); server.close(); });

test('sitemap is a 503, never a short 200, when the API fails', async () => {
  respond = response => { response.writeHead(500); response.end('{}'); };
  const locals = {};
  const response = await GET({ locals });
  assert.equal(response.status, 503);
  assert.equal(locals.cacheable, undefined);
  assert.doesNotMatch(await response.text(), /urlset/);
});

test('sitemap lists the guides and may be cached', async () => {
  respond = response => { response.writeHead(200, { 'Content-Type': 'application/json' }); response.end(JSON.stringify({ data: url.endsWith('/sitemap-entries') ? [{ slug: 'danau', updatedAt: '2026-10-07T00:00:00Z' }] : [{ name: 'Budaya', slug: 'budaya', description: '', articleCount: 2 }] })); };
  const locals = {};
  const response = await GET({ locals });
  assert.equal(response.status, 200);
  assert.equal(locals.cacheable, true);
  const body = await response.text();
  assert.match(body, /<loc>https:\/\/contoh\.test\/panduan\/danau<\/loc><lastmod>2026-10-07/);
  assert.match(body, /\/kategori\/budaya<.*\/topik\/budaya</);
});

test('the content policy has no inline or eval exception', () => {
  const headers = new Headers();
  applySecurityHeaders(headers);
  const policy = headers.get('Content-Security-Policy');
  assert.doesNotMatch(policy, /unsafe|\*/);
  assert.match(policy, /script-src 'self'(;|$)/);
  assert.match(policy, /frame-ancestors 'none'/);
});
