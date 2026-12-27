// Read-only check of the live site after a deploy: node scripts/smoke.mjs <site> <api>
const [site, api] = process.argv.slice(2);
if (!site || !api) throw new Error('Usage: node scripts/smoke.mjs https://site https://api');

const ATTEMPTS = 5;
const PAUSE_MS = 10_000;

async function get(url) {
  const started = Date.now();
  const response = await fetch(url, { redirect: 'manual', signal: AbortSignal.timeout(15_000) });
  const body = await response.text();
  console.log(response.status, `${Date.now() - started} ms`, url);
  if (response.status !== 200) throw new Error(`${url} answered ${response.status}`);
  return body;
}

function expect(condition, message) {
  if (!condition) throw new Error(message);
}

async function check() {
  for (const path of ['/healthz', '/readyz']) expect(JSON.parse(await get(api + path)).status === 'ok', `${path} is not ok`);
  expect(/<h1[\s>]/.test(await get(`${site}/`)), 'The home page has no heading');
  const article = (await get(`${site}/panduan`)).match(/href="(\/panduan\/[a-z0-9-]+)"/)?.[1];
  expect(article, 'The list shows no article');
  expect((await get(site + article)).includes(`<link rel="canonical" href="${site}${article}"`), 'The article has the wrong canonical address');
  expect((await get(`${site}/sitemap.xml`)).includes(`<loc>${site}${article}</loc>`), 'The sitemap lacks the article');
}

// A sleeping API or a deploy that is still spreading gets some time; a real fault stays.
for (let attempt = 1; ; attempt += 1) {
  try {
    await check();
    console.log('OK');
    break;
  } catch (error) {
    console.error(`Attempt ${attempt} of ${ATTEMPTS}: ${error.message}`);
    if (attempt === ATTEMPTS) process.exit(1);
    await new Promise(resolve => setTimeout(resolve, PAUSE_MS));
  }
}
