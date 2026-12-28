// Bound to contracts/implementation.md. Replace these aliases with generated
// contracts/api.d.ts components from the exported OpenAPI schema.
export type TextInline = { type: 'text'; text: string; bold?: boolean; italic?: boolean };
export type Inline = TextInline | { type: 'link'; url: string; children: TextInline[] };
export type Cover = { url: string; alt: string; width: number; height: number };
export type Block =
  | { type: 'paragraph'; children: Inline[] }
  | { type: 'heading'; level: 2 | 3; children: Inline[] }
  | { type: 'quote'; children: Inline[] }
  | { type: 'list'; ordered: boolean; items: Inline[][] }
  | { type: 'image'; mediaDocumentId: string; alt: string; caption?: string; media: Cover };
export type PublicArticleCard = {
  documentId: string; slug: string; title: string; excerpt: string;
  category: { name: string; slug: string }; author: { name: string; slug: string };
  cover: Cover; publishedAt: string; readingTimeMinutes: number; featured: boolean;
};
export type PublicArticleDetail = PublicArticleCard & {
  body: Block[]; metaDescription: string; tags: string[]; linkedTags?: { name: string; slug: string }[];
  sourceLinks: { label: string; url: string; accessedAt: string | null }[];
  informationCheckedAt: string | null; coverCaption: string; imageCredit: string;
  imageSourceUrl: string; regionLabel: string; updatedAt: string;
};
/** What the article layout shows: a published article, or a draft in which some parts can still be missing. */
export type ArticleContent = Omit<PublicArticleDetail, 'documentId' | 'slug' | 'featured' | 'category' | 'author' | 'cover' | 'publishedAt'> & {
  category: PublicArticleCard['category'] | null; author: PublicArticleCard['author'] | null;
  cover: Cover | null; publishedAt: string | null; operationalClaims?: boolean;
};
export type DraftPreview = ArticleContent & { revision: number; expiresAt: string };
export type ArticleList = { data: PublicArticleCard[]; meta: { page: number; pageSize: number; pageCount: number; total: number } };
// `linkedTags` and `articleCount` are optional because the site is deployed before the API: it must also
// work with an API that does not send them yet.
export type Category = { name: string; slug: string; description: string; articleCount?: number };
export type Categories = { data: Category[] };
export type Tag = { name: string; slug: string; articleCount: number };
export type Tags = { data: Tag[] };
export type SitemapEntries = { data: { slug: string; updatedAt: string }[] };
