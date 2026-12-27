import { contentApi, ContentError } from './api';
import type { ArticleList, Category, Tag } from './contracts';

/** Which part of the guide list a page shows. */
export type Scope = { kind: 'all' } | { kind: 'category' | 'tag'; slug: string };

export interface Listing {
  status: 200 | 400 | 404 | 503;
  page: number;
  articles: ArticleList['data'];
  meta: ArticleList['meta'];
  categories: Category[];
  /** The category or tag this page is about. Set whenever `status` is 200 and the scope is not "all". */
  subject?: Category | Tag;
}

const SLUG = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const EMPTY = { page: 1, pageSize: 9, pageCount: 1, total: 0 };

/** Page number from the query string: 1 when absent, undefined when it is not a whole number from 1 to 1000. */
export function pageNumber(raw: string | null): number | undefined {
  if (raw === null) return 1;
  return /^[1-9]\d{0,3}$/.test(raw) && Number(raw) <= 1000 ? Number(raw) : undefined;
}

export const isSlug = (value: string): boolean => value.length <= 120 && SLUG.test(value);

export async function loadListing(scope: Scope, rawPage: string | null): Promise<Listing> {
  const page = pageNumber(rawPage);
  const failed = (status: 400 | 404 | 503): Listing => ({ status, page: page ?? 1, articles: [], meta: EMPTY, categories: [] });
  if (page === undefined) return failed(400);
  if (scope.kind !== 'all' && !isSlug(scope.slug)) return failed(404);
  const api = contentApi();
  try {
    const [categories, tags, list] = await Promise.all([
      api.categories(),
      scope.kind === 'tag' ? api.tags() : undefined,
      api.articles({ page, ...(scope.kind === 'category' && { category: scope.slug }), ...(scope.kind === 'tag' && { tag: scope.slug }) }),
    ]);
    const subject = scope.kind === 'all' ? undefined : (tags ?? categories).data.find(item => item.slug === scope.slug);
    // A category without published guides has no page, and neither does a page number past the last one.
    if ((scope.kind !== 'all' && !subject) || page > list.meta.pageCount) return failed(404);
    return { status: 200, page, articles: list.data, meta: list.meta, categories: categories.data, subject };
  } catch (error) {
    return failed(error instanceof ContentError && error.status === 404 ? 404 : 503);
  }
}
