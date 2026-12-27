import type { APIRoute } from 'astro';
import { contentApi, ContentError } from '../lib/server/api';
import { canonical, xml } from '../lib/server/seo';
import { categoryUrl, guideUrl, tagUrl } from '../lib/urls';

const STATIC_PATHS = ['/', '/panduan', '/tentang', '/cara-dibuat', '/en/how-it-works'];

export const GET: APIRoute = async ({ locals }) => {
  let entries;
  let listings;
  try {
    const api = contentApi();
    // An API from before the tag pages has no /tags; the sitemap is complete without them then.
    const noTags = (error: unknown) => { if (error instanceof ContentError && error.status === 404) return { data: [] }; throw error; };
    const [guides, categories, tags] = await Promise.all([api.sitemapEntries(), api.categories(), api.tags().catch(noTags)]);
    entries = guides.data;
    listings = [...categories.data.map(item => categoryUrl(item.slug)), ...tags.data.map(item => tagUrl(item.slug))];
  } catch {
    // A sitemap without the guides would tell search engines they are gone. 503 makes them keep the last one
    // (the middleware adds Retry-After and no-store).
    return new Response('Peta situs sementara tidak tersedia.\n', { status: 503, headers: { 'Content-Type': 'text/plain; charset=utf-8' } });
  }
  locals.cacheable = true;
  const urls = [
    ...[...STATIC_PATHS, ...listings].map(path => `<url><loc>${xml(canonical(path))}</loc></url>`),
    ...entries.map(entry => `<url><loc>${xml(canonical(guideUrl(entry.slug)))}</loc><lastmod>${xml(entry.updatedAt)}</lastmod></url>`),
  ].join('');
  const body = `<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">${urls}</urlset>`;
  return new Response(body, { headers: { 'Content-Type': 'application/xml; charset=utf-8' } });
};
