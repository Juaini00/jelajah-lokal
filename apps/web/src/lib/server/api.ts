import type { components } from '../../../../../contracts/api';
import type { ArticleList, Categories, DraftPreview, PublicArticleDetail, SitemapEntries, Tags } from './contracts';

export class ContentError extends Error {
  readonly status: number;
  readonly code: string;
  constructor(status: number, code: string) {
    super('Published content is unavailable');
    this.status = status;
    this.code = code;
  }
}

/** Total time one page may spend on the API, retries and sequential requests included. */
const PAGE_BUDGET_MS = 8000;
const MAX_ATTEMPTS = 2;
const RETRY_DELAY_MS = 150;
const RETRY_JITTER_MS = 150;
/** Do not start a retry that has too little time left to be useful. */
const MIN_ATTEMPT_MS = 500;
const RETRY_STATUSES = [502, 503, 504];

function apiOrigin(): URL {
  const origin = new URL(process.env.API_URL || 'http://127.0.0.1:8000');
  if (!['http:', 'https:'].includes(origin.protocol) || origin.username || origin.password || origin.search || origin.hash || origin.pathname !== '/') {
    throw new ContentError(503, 'CONTENT_CONFIGURATION');
  }
  return origin;
}

function requestSettings(): { origin: URL; token: string; timeout: number } {
  const token = process.env.API_CONTENT_TOKEN;
  const timeout = Number(process.env.API_REQUEST_TIMEOUT_MS || 5000);
  if (!token || !Number.isInteger(timeout) || timeout < 1 || timeout > 5000) throw new ContentError(503, 'CONTENT_CONFIGURATION');
  return { origin: apiOrigin(), token, timeout };
}

function log(level: 'warn' | 'error', event: string, fields: Record<string, unknown>): void {
  console[level](JSON.stringify({ timestamp: new Date().toISOString(), level, component: 'web', event, ...fields }));
}

async function attemptRequest(path: string, headers: Record<string, string>, valid: (value: unknown) => boolean, deadline: number): Promise<{ value: unknown } | { failure: ContentError; retryable: boolean }> {
  let settings;
  try {
    settings = requestSettings();
  } catch {
    return { failure: new ContentError(503, 'CONTENT_CONFIGURATION'), retryable: false };
  }
  const remaining = deadline - Date.now();
  if (remaining < 1) return { failure: new ContentError(503, 'CONTENT_TIMEOUT'), retryable: false };
  try {
    const response = await fetch(new URL(path, settings.origin), {
      headers: { ...headers, Authorization: `Bearer ${settings.token}`, Accept: 'application/json' },
      cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(Math.min(settings.timeout, remaining)),
    });
    if (!response.ok) {
      let code = 'CONTENT_UNAVAILABLE';
      try { const envelope = await response.json(); if (typeof envelope?.error?.code === 'string') code = envelope.error.code; } catch { /* Non-JSON upstream failure remains a service error. */ }
      const status = [400, 404, 429].includes(response.status) ? response.status : 503;
      return { failure: new ContentError(status, code), retryable: RETRY_STATUSES.includes(response.status) };
    }
    const text = await response.text();
    try {
      const value: unknown = JSON.parse(text);
      if (valid(value)) return { value };
    } catch { /* Reported below as an invalid response. */ }
    return { failure: new ContentError(503, 'CONTENT_INVALID_RESPONSE'), retryable: false };
  } catch (error) {
    const timedOut = error instanceof DOMException && error.name === 'TimeoutError';
    return { failure: new ContentError(503, timedOut ? 'CONTENT_TIMEOUT' : 'CONTENT_UNAVAILABLE'), retryable: true };
  }
}

async function request<T>(path: string, valid: (value: unknown) => boolean, deadline: number, headers: Record<string, string> = {}): Promise<T> {
  const correlationId = crypto.randomUUID();
  for (let attempt = 1; ; attempt++) {
    const started = Date.now();
    const result = await attemptRequest(path, headers, valid, deadline);
    if ('value' in result) {
      if (attempt > 1) log('warn', 'cms.fetch.recovered', { correlationId, attempt, durationMs: Date.now() - started });
      return result.value as T;
    }
    const delay = RETRY_DELAY_MS + Math.random() * RETRY_JITTER_MS;
    const willRetry = result.retryable && attempt < MAX_ATTEMPTS && deadline - Date.now() - delay >= MIN_ATTEMPT_MS;
    log(willRetry ? 'warn' : 'error', 'cms.fetch.failed', { correlationId, attempt, willRetry, durationMs: Date.now() - started, errorCode: result.failure.code });
    if (!willRetry) throw result.failure;
    await new Promise(resolve => setTimeout(resolve, delay));
  }
}

type RecordValue = Record<string, unknown>;
const record = (value: unknown): value is RecordValue => typeof value === 'object' && value !== null && !Array.isArray(value);
const slug = (value: unknown): value is string => typeof value === 'string' && /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(value) && value.length <= 120;
const string = (value: unknown): value is string => typeof value === 'string';
const date = (value: unknown): boolean => string(value) && Number.isFinite(Date.parse(value));
const integer = (value: unknown): value is number => typeof value === 'number' && Number.isInteger(value) && value >= 0;
function cover(value: unknown): boolean {
  return record(value) && string(value.url) && string(value.alt) && integer(value.width) && value.width > 0 && integer(value.height) && value.height > 0;
}
function card(value: unknown): boolean {
  return record(value) && string(value.documentId) && slug(value.slug) && string(value.title) && string(value.excerpt) && record(value.category) && string(value.category.name) && slug(value.category.slug) && record(value.author) && string(value.author.name) && slug(value.author.slug) && cover(value.cover) && date(value.publishedAt) && integer(value.readingTimeMinutes) && typeof value.featured === 'boolean';
}
function searchHit(value: unknown): boolean {
  return record(value) && slug(value.slug) && string(value.title) && record(value.category) && string(value.category.name) && string(value.snippet)
    && (value.section === null || (record(value.section) && string(value.section.heading) && string(value.section.anchor) && /^[a-z0-9-]{1,80}$/.test(value.section.anchor)));
}
const name = (value: unknown): boolean => record(value) && string(value.name) && slug(value.slug);
function articleText(data: RecordValue): boolean {
  return Array.isArray(data.body) && string(data.metaDescription) && Array.isArray(data.tags) && data.tags.every(string) && Array.isArray(data.sourceLinks) && data.sourceLinks.every(item => record(item) && string(item.label) && string(item.url) && (item.accessedAt === null || date(item.accessedAt))) && (data.informationCheckedAt === null || date(data.informationCheckedAt)) && ['coverCaption', 'imageCredit', 'imageSourceUrl', 'regionLabel'].every(key => string(data[key])) && date(data.updatedAt);
}
export interface ContentApi {
  articles(query?: { page?: number; pageSize?: number; category?: string; tag?: string; featured?: boolean }): Promise<ArticleList>;
  categories(): Promise<Categories>;
  tags(): Promise<Tags>;
  article(slug: string): Promise<{ data: PublicArticleDetail }>;
  sitemapEntries(): Promise<SitemapEntries>;
  /** `token` comes from a signed preview link; the API decides whether it still opens anything. */
  preview(token: string): Promise<{ data: DraftPreview }>;
  /** `visitor` is a hash from visitorKey(), never an address. */
  search(query: string, visitor?: string): Promise<components['schemas']['PublicSearch']>;
}

/** Create one per page render: every call made through it shares a single time budget. */
export function contentApi(budgetMs = PAGE_BUDGET_MS): ContentApi {
  const deadline = Date.now() + budgetMs;
  return {
    articles(query = {}) {
      const params = new URLSearchParams({ page: String(query.page || 1), pageSize: String(query.pageSize || 9) });
      if (query.category) params.set('category', query.category);
      if (query.tag) params.set('tag', query.tag);
      if (query.featured !== undefined) params.set('featured', String(query.featured));
      return request(`/api/public/articles?${params}`, value => record(value) && Array.isArray(value.data) && value.data.every(card) && record(value.meta) && ['page', 'pageSize', 'pageCount', 'total'].every(key => integer(value.meta && (value.meta as RecordValue)[key])), deadline);
    },
    categories() {
      return request('/api/public/categories', value => record(value) && Array.isArray(value.data) && value.data.every(item => record(item) && string(item.name) && slug(item.slug) && string(item.description) && (item.articleCount === undefined || integer(item.articleCount))), deadline);
    },
    tags() {
      return request('/api/public/tags', value => record(value) && Array.isArray(value.data) && value.data.every(item => record(item) && string(item.name) && slug(item.slug) && integer(item.articleCount)), deadline);
    },
    article(articleSlug) {
      return request(`/api/public/articles/${encodeURIComponent(articleSlug)}`, value => {
        if (!record(value) || !record(value.data) || !card(value.data)) return false;
        const data = value.data;
        return articleText(data) && (data.linkedTags === undefined || (Array.isArray(data.linkedTags) && data.linkedTags.every(name)));
      }, deadline);
    },
    sitemapEntries() {
      return request('/api/public/sitemap-entries', value => record(value) && Array.isArray(value.data) && value.data.every(item => record(item) && slug(item.slug) && date(item.updatedAt)), deadline);
    },
    preview(token) {
      return request('/api/public/preview', value => {
        if (!record(value) || !record(value.data)) return false;
        const data = value.data;
        return articleText(data) && string(data.title) && string(data.excerpt) && (data.category === null || name(data.category)) && (data.author === null || name(data.author)) && (data.cover === null || cover(data.cover)) && (data.publishedAt === null || date(data.publishedAt)) && integer(data.readingTimeMinutes) && integer(data.revision) && date(data.expiresAt);
      }, deadline, { 'X-Preview-Token': token });
    },
    search(query, visitor) {
      return request(`/api/public/search?${new URLSearchParams({ q: query })}`, value => record(value) && Array.isArray(value.data) && value.data.every(searchHit) && record(value.meta) && string(value.meta.query) && (value.meta.mode === 'hybrid' || value.meta.mode === 'text'), deadline, visitor ? { 'X-Visitor-Key': visitor } : {});
    },
  };
}
