import type { APIRoute } from 'astro';
import { contentApi } from '../lib/server/api';
import { canonical, xml } from '../lib/server/seo';

const STATIC_PATHS = ['/', '/panduan', '/tentang', '/cara-dibuat', '/en/how-it-works'];

export const GET: APIRoute = async ({ locals }) => {
  let entries;
  try {
    entries = (await contentApi().sitemapEntries()).data;
  } catch {
    // A sitemap without the guides would tell search engines they are gone. 503 makes them keep the last one
    // (the middleware adds Retry-After and no-store).
    return new Response('Peta situs sementara tidak tersedia.\n', { status: 503, headers: { 'Content-Type': 'text/plain; charset=utf-8' } });
  }
  locals.cacheable = true;
  const urls = [
    ...STATIC_PATHS.map(path => `<url><loc>${xml(canonical(path))}</loc></url>`),
    ...entries.map(entry => `<url><loc>${xml(canonical(`/panduan/${entry.slug}`))}</loc><lastmod>${xml(entry.updatedAt)}</lastmod></url>`),
  ].join('');
  const body = `<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">${urls}</urlset>`;
  return new Response(body, { headers: { 'Content-Type': 'application/xml; charset=utf-8' } });
};
