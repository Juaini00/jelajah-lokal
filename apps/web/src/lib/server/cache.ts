/** Just long enough for a page prefetched on hover to be reused by the click that follows, instead of fetched twice. */
const BROWSER_POLICY = 'public, max-age=30, must-revalidate';
/** Fresh for 1 minute, then served stale for up to 5 more while Vercel refreshes it: the CDN copy is at most 6 minutes old. */
const CDN_POLICY = 'public, max-age=60, stale-while-revalidate=300';

/** Pages opt in once they have rendered complete, valid content. Everything else stays `no-store`. */
export function applyCachePolicy(response: Response, publicPage: boolean): void {
  if (publicPage && response.status === 200 && !response.headers.has('Set-Cookie')) {
    response.headers.set('Cache-Control', BROWSER_POLICY);
    response.headers.set('Vercel-CDN-Cache-Control', CDN_POLICY);
    return;
  }
  response.headers.set('Cache-Control', 'no-store');
  response.headers.delete('Vercel-CDN-Cache-Control');
}
