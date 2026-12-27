export function safeLink(value: unknown): string | undefined {
  if (typeof value !== 'string') return undefined;
  try {
    const url = new URL(value);
    if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password) return undefined;
    return url.href;
  } catch { return undefined; }
}

export function safeImage(value: unknown): string | undefined {
  const link = safeLink(value);
  if (!link) return undefined;
  const url = new URL(link);
  return url.protocol === 'https:' && url.hostname === 'res.cloudinary.com' && !url.port ? url.href : undefined;
}

export function guideUrl(slug: string): string {
  return `/panduan/${encodeURIComponent(slug)}`;
}
export function categoryUrl(slug: string): string {
  return `/kategori/${encodeURIComponent(slug)}`;
}
export function tagUrl(slug: string): string {
  return `/topik/${encodeURIComponent(slug)}`;
}
/** Page 1 has no query, so every page has exactly one address. */
export function pagedUrl(path: string, page: number): string {
  return page > 1 ? `${path}?page=${page}` : path;
}
export function displayDate(value: string): string {
  return new Intl.DateTimeFormat('id-ID', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' }).format(new Date(value));
}
