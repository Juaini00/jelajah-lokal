import type { APIRoute } from 'astro';
import { contentApi } from '../lib/server/api';
import { canonical, xml } from '../lib/server/seo';
import { guideUrl } from '../lib/urls';

/** The API's largest page. A feed is for what is new; the sitemap lists everything. */
const ITEMS = 12;

export const GET: APIRoute = async ({ locals }) => {
  let articles;
  try {
    articles = (await contentApi().articles({ pageSize: ITEMS })).data;
  } catch {
    // An empty feed would look like every guide was removed. The middleware adds Retry-After and no-store.
    return new Response('Umpan RSS sementara tidak tersedia.\n', { status: 503, headers: { 'Content-Type': 'text/plain; charset=utf-8' } });
  }
  locals.cacheable = true;
  const items = articles.map(article => {
    const url = xml(canonical(guideUrl(article.slug)));
    return `<item><title>${xml(article.title)}</title><link>${url}</link><guid isPermaLink="true">${url}</guid><pubDate>${new Date(article.publishedAt).toUTCString()}</pubDate><category>${xml(article.category.name)}</category><description>${xml(article.excerpt)}</description></item>`;
  }).join('');
  const body = `<?xml version="1.0" encoding="UTF-8"?><rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"><channel><title>Jelajah Lokal</title><link>${xml(canonical('/'))}</link><description>Panduan terbaru tentang tempat, rasa, dan budaya lokal.</description><language>id</language><atom:link href="${xml(canonical('/rss.xml'))}" rel="self" type="application/rss+xml"/>${items}</channel></rss>`;
  return new Response(body, { headers: { 'Content-Type': 'application/rss+xml; charset=utf-8' } });
};
