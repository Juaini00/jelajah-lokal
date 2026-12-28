import { defineMiddleware } from 'astro:middleware';
import { applyCachePolicy } from './lib/server/cache';
import { applySecurityHeaders } from './lib/server/security';
import { indexable } from './lib/server/seo';

export const onRequest = defineMiddleware(async (context, next) => {
  const response = await next();
  applyCachePolicy(response, context.locals.cacheable === true);
  applySecurityHeaders(response.headers);
  const preview = context.url.pathname.startsWith('/pratinjau/');
  // The address is the key to the draft, so links on the page must not pass it on.
  if (preview) response.headers.set('Referrer-Policy', 'no-referrer');
  if (preview || !indexable() || response.status >= 400) response.headers.set('X-Robots-Tag', 'noindex, nofollow');
  if (response.status === 503) response.headers.set('Retry-After', '60');
  return response;
});
