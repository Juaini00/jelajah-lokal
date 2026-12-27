/**
 * Data and logic of the demo on /cara-dibuat. The suggestion is a real gemini-3.5-flash-lite answer from
 * 2026-10-07 (docs/verification-shots/admin-assistant-result.png); the page never calls the API or Gemini.
 */
export type DemoField = 'excerpt' | 'metaDescription' | 'tags';
export type DemoMetadata = Record<DemoField, string>;

export const DEMO_FIELDS: DemoField[] = ['excerpt', 'metaDescription', 'tags'];

export const DEMO_DRAFT = {
  title: 'Mengenal cerita di balik sepiring sate',
  body: 'Makanan sering menjadi bagian perjalanan yang paling mudah diingat. Namun mengenal sebuah sajian tidak perlu dimulai dari penilaian atau pencarian tempat yang disebut paling terkenal.',
  words: 242,
};

export const DEMO_CURRENT: DemoMetadata = {
  excerpt: 'Sepiring makanan bisa menjadi awal percakapan. Inspirasi mengenal sajian dari bahan dan cara penyajiannya tanpa menyamar sebagai ulasan tempat makan.',
  metaDescription: 'Catatan inspirasi menikmati sate dengan rasa ingin tahu: bertanya tentang bahan, mendengarkan cerita, dan menghormati kesibukan penjual.',
  tags: 'kuliner lokal, sate, cerita makanan',
};

export const DEMO_SUGGESTION: DemoMetadata = {
  excerpt: 'Artikel ini menawarkan cara mendekati pengalaman makan melalui pengamatan sederhana dan apresiasi rasa tanpa harus mencari rekomendasi tempat terkenal.',
  metaDescription: 'Panduan ringkas tentang cara mendekati pengalaman kuliner secara personal dan menghargai makanan melalui pengamatan langsung tanpa klaim operasional.',
  tags: 'kuliner, pengalaman makan, tips perjalanan, etika kuliner',
};

/** Only the chosen fields change, as in the real apply endpoint. */
export function applySelection(current: DemoMetadata, suggestion: DemoMetadata, selected: DemoField[]): DemoMetadata {
  return Object.fromEntries(DEMO_FIELDS.map(field => [field, selected.includes(field) ? suggestion[field] : current[field]])) as DemoMetadata;
}
