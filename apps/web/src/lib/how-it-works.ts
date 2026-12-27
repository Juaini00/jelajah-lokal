import { SOURCE_URL } from './maker';

export type Lang = 'id' | 'en';
type Pair = { title: string; text: string };

export interface HowItWorks {
  title: string; description: string; switchTo: { label: string; href: string; lang: Lang };
  eyebrow: string; heading: string; lead: string; madeBy: string; role: string; source: string;
  facts: { value: string; label: string }[];
  details: string;
  problem: { eyebrow: string; heading: string; body: string[] };
  flow: { eyebrow: string; heading: string; body: string; alt: string; steps: string[]; details: string[]; labels: DiagramLabels };
  decisions: { eyebrow: string; heading: string; items: (Pair & { why: string; detail: string })[] };
  demo: DemoText;
  video: { heading: string; label: string };
  bugs: { eyebrow: string; heading: string; intro: string; labels: { symptom: string; cause: string; fix: string; test: string }; items: { title: string; symptom: string; cause: string; fix: string; test: string; links: { label: string; href: string }[] }[]; more: string };
  numbers: { eyebrow: string; heading: string; intro: string; columns: [string, string, string]; rows: [string, string, string][]; counts: { value: string; label: string }[]; note: string; link: string };
  limits: { eyebrow: string; heading: string; missingTitle: string; missing: string[]; nextTitle: string; next: string[] };
  maker: { eyebrow: string; heading: string; body: string; code: string };
}

export interface DiagramLabels {
  reader: string; editor: string; agent: string; astro: string; api: string;
  postgres: string; cloudinary: string; gemini: string;
  published: string; publish: string; propose: string;
}

export interface DemoText {
  eyebrow: string; heading: string; body: string; badge: string; note: string;
  draft: string; words: string; fields: { excerpt: string; metaDescription: string; tags: string };
  before: string; suggestion: string; after: string;
  suggest: string; choose: string; apply: string; reset: string; group: string;
  ready: string; applied: string; none: string; changed: string; unchanged: string;
  live: string; noscript: string;
}

const blob = (path: string) => `${SOURCE_URL}/blob/main/${path}`;

const applyTests = [
  { label: '15-apply-idempotent-retry.bru', href: blob('tests/bruno/06-editorial/15-apply-idempotent-retry.bru') },
  { label: '16-apply-conflicting-retry-rejected.bru', href: blob('tests/bruno/06-editorial/16-apply-conflicting-retry-rejected.bru') },
];
const deleteTests = [
  { label: '11-category-delete-referenced-rejected.bru', href: blob('tests/bruno/05-articles/11-category-delete-referenced-rejected.bru') },
];
const record = blob('docs/verification.md');

export const HOW_IT_WORKS: Record<Lang, HowItWorks> = {
  id: {
    title: 'Cara dibuat — Jelajah Lokal',
    description: 'Bagaimana Juaini membangun Jelajah Lokal: AI yang hanya boleh mengusulkan, editor yang memegang kendali, bug nyata yang diperbaiki, dan angka yang terukur.',
    switchTo: { label: 'Read in English', href: '/en/how-it-works', lang: 'en' },
    eyebrow: 'Cara situs ini dibuat',
    heading: 'AI boleh membantu. Editor yang memutuskan.',
    lead: 'Jelajah Lokal adalah situs panduan wisata sekaligus ruang kerja redaksinya. AI mengusulkan ringkasan, deskripsi, dan tag. Manusia memilih mana yang dipakai dan kapan artikel terbit.',
    madeBy: 'Dibuat oleh', role: 'software engineer', source: 'Kode sumber',
    facts: [
      { value: '0', label: 'cara bagi AI untuk menerbitkan artikel' },
      { value: '5', label: 'tool untuk agen AI, tanpa terbit dan hapus' },
      { value: '0,08 s', label: 'waktu respons beranda, diukur dari Amerika Serikat' },
    ],
    details: 'Rincian teknis',
    problem: {
      eyebrow: 'Masalahnya', heading: 'Bantuan AI tanpa kehilangan kendali.',
      body: [
        'Menulis ringkasan, deskripsi untuk mesin pencari, dan tag memakan waktu, dan AI bisa mempercepatnya. Tetapi redaksi tidak bisa menyerahkan kendali. Satu kalimat karangan yang langsung terbit bisa merusak kepercayaan pembaca.',
        'Jadi pertanyaannya bukan "bisakah AI menulis ini?", melainkan "bagaimana AI membantu tanpa pernah bisa mengubah apa yang dibaca orang?". Jawabannya ada di susunan sistemnya, bukan hanya di instruksi untuk AI.',
      ],
    },
    flow: {
      eyebrow: 'Alurnya', heading: 'Semua lewat satu pintu.',
      body: 'Pembaca, editor, dan agen AI tidak pernah menyentuh database secara langsung. Semuanya melewati satu API yang memeriksa siapa boleh melakukan apa.',
      alt: 'Diagram alur. Pembaca membuka situs Astro, yang hanya meminta artikel terbit dari FastAPI. Editor masuk ke FastAPI dan dapat menerbitkan. Agen MCP terhubung ke FastAPI dan hanya dapat mengusulkan. FastAPI menyimpan artikel di PostgreSQL, foto di Cloudinary, dan meminta usulan metadata dari Gemini.',
      steps: [
        'Pembaca membuka halaman. Astro menyusunnya di server dan hanya meminta artikel yang sudah terbit.',
        'Editor masuk ke ruang kerja privat, menulis draf, lalu menerbitkan saat siap.',
        'Saat editor memintanya, API mengirim teks draf ke Gemini dan menerima usulan metadata.',
        'Agen AI dari luar dapat membaca draf dan mengusulkan metadata lewat MCP, tetapi tidak dapat menerbitkan.',
        'Artikel tersimpan di PostgreSQL. Foto tersimpan di Cloudinary dan dikirim langsung ke peramban pembaca.',
      ],
      details: [
        'Situs pembaca: Astro dengan render di server, di Vercel. Halaman yang berhasil disimpan 60 detik di CDN dan boleh dipakai 5 menit lagi sambil diperbarui.',
        'API: FastAPI, SQLAlchemy async, dan Alembic, di FastAPI Cloud. Database: PostgreSQL di Neon.',
        'Editor: React dan Tiptap, disajikan API dari alamat yang sama supaya cookie sesi tidak perlu dibagi antar domain.',
        'Kunci API publik hanya bisa membaca artikel terbit dan tidak pernah sampai ke peramban.',
      ],
      labels: { reader: 'Pembaca', editor: 'Editor', agent: 'Agen MCP', astro: 'Astro', api: 'FastAPI', postgres: 'PostgreSQL', cloudinary: 'Cloudinary', gemini: 'Gemini', published: 'hanya yang terbit', publish: 'tulis dan terbitkan', propose: 'baca dan usulkan' },
    },
    decisions: {
      eyebrow: 'Keputusan penting', heading: 'Tiga batas yang dijaga oleh sistem.',
      items: [
        { title: 'Yang terbit terpisah dari draf', text: 'Saat editor menekan terbit, sistem menyimpan salinan tetap dari artikel itu. Pembaca hanya melihat salinan tersebut.', why: 'Editor bebas mengubah draf, termasuk menerima usulan AI, tanpa risiko perubahan setengah jadi terbaca publik.', detail: 'Tabel PublishedSnapshot tidak pernah diubah setelah dibuat. Artikel menunjuk ke satu snapshot aktif, dan endpoint publik hanya membaca lewat penunjuk itu.' },
        { title: 'AI hanya boleh mengusulkan', text: 'AI mengusulkan ringkasan, deskripsi, dan tag. Editor memilih kolom yang dipakai dan boleh menyuntingnya. AI tidak menulis isi artikel.', why: 'Kesalahan AI berhenti di layar editor. Biayanya juga terkendali karena ada batas pemakaian harian.', detail: 'Hasil Gemini divalidasi panjang dan bentuknya. Kuota harian, kunci idempotensi, dan satu proses AI pada satu waktu disimpan di PostgreSQL. Kalau draf berubah setelah usulan dibuat, penerapannya ditolak.' },
        { title: 'Agen AI mendapat izin sempit', text: 'Agen dari luar, misalnya Claude Code, dapat terhubung lewat MCP. Agen itu mendapat lima kemampuan saja: melihat daftar draf, membaca draf, meminta usulan, menerapkan usulan ke draf, dan melihat sisa kuota.', why: 'Kemampuan yang tidak ada tidak bisa disalahgunakan, termasuk saat agen tertipu oleh teks yang dibacanya.', detail: 'Tool: list_drafts, read_draft, generate_metadata, apply_metadata, read_usage. Setiap permintaan, termasuk initialize, wajib membawa kunci. Tidak ada tool untuk terbit, hapus, SQL, atau berkas.' },
      ],
    },
    demo: {
      eyebrow: 'Coba sendiri', heading: 'Begini editor memakai usulan AI.',
      body: 'Tekan tombolnya, pilih kolom yang kamu setujui, lalu lihat bedanya. Kamu tidak perlu masuk, dan tidak ada yang tersimpan.',
      badge: 'Contoh hasil tersimpan',
      note: 'Usulan di bawah adalah jawaban asli Gemini dari 7 Oktober 2026 yang disimpan. Halaman ini tidak memanggil AI.',
      draft: 'Draf', words: 'kata', fields: { excerpt: 'Ringkasan', metaDescription: 'Deskripsi SEO', tags: 'Tag' },
      before: 'Sebelum', suggestion: 'Usulan AI', after: 'Sesudah',
      suggest: 'Usulkan metadata', choose: 'Pakai usulan ini', apply: 'Terapkan ke draf', reset: 'Ulangi dari awal', group: 'Pilih usulan yang dipakai',
      ready: 'Usulan siap. Pilih kolom yang ingin dipakai.', applied: 'Diterapkan ke draf: {fields}.', none: 'Pilih minimal satu kolom.',
      changed: 'Berubah', unchanged: 'Tetap',
      live: 'Versi yang dibaca publik tidak berubah. Editor masih harus menekan terbit.',
      noscript: 'Tanpa JavaScript, demo ini menampilkan isi sebelum dan usulannya sekaligus.',
    },
    video: { heading: 'Lihat dalam 90 detik.', label: 'Video demo Jelajah Lokal' },
    bugs: {
      eyebrow: 'Bug nyata', heading: 'Yang pernah salah, dan cara memperbaikinya.',
      intro: 'Dua yang pertama ditemukan saat API diuji dari luar, yang ketiga saat editornya dipakai sungguhan.',
      labels: { symptom: 'Gejala', cause: 'Penyebab', fix: 'Perbaikan', test: 'Tes' },
      items: [
        { title: 'Hapus yang mengaku berhasil', symptom: 'Saat kategori yang masih dipakai artikel dihapus, aplikasi menjawab "terhapus", padahal kategorinya masih ada.', cause: 'Database baru menolak penghapusan di langkah terakhir, setelah jawaban "berhasil" telanjur disusun.', fix: 'Penghapusan sekarang dikirim ke database sebelum jawaban disusun. Kalau ditolak, editor melihat alasannya.', test: 'Tes otomatis mencoba menghapus kategori, penulis, dan foto yang masih dipakai, dan ketiganya harus ditolak.', links: deleteTests },
        { title: 'Permintaan ulang yang dianggap bentrok', symptom: 'Kalau permintaan "terapkan" yang sama terkirim dua kali, misalnya karena koneksi terputus, aplikasi melaporkan bentrok, padahal yang pertama sudah berhasil.', cause: 'Setelah berhasil, status permintaan berubah menjadi "diterapkan", dan kode hanya menerima status sebelumnya.', fix: 'Permintaan ulang dengan isi yang sama kini mendapat jawaban yang sama tanpa menulis dua kali. Isi yang berbeda tetap ditolak.', test: 'Dua tes otomatis menjaga keduanya: ulangan yang sama harus berhasil, ulangan yang berbeda harus ditolak.', links: applyTests },
        { title: 'Simpan yang mengosongkan artikel', symptom: 'Editor hanya mengganti judul, lalu isi, kategori, dan ringkasannya hilang. Artikelnya jadi tidak bisa terbit.', cause: 'Editor mengirim hanya kolom yang berubah, sedangkan server menganggap kiriman itu sebagai artikel lengkap.', fix: 'Editor sekarang selalu mengirim seluruh isi draf setiap kali menyimpan.', test: 'Diperiksa dengan mengirim ulang data yang sama ke API: isi, kategori, dan ringkasan tetap ada. Tes otomatis di peramban belum dibuat.', links: [] },
      ],
      more: 'Baca catatan lengkap semua bug',
    },
    numbers: {
      eyebrow: 'Angka', heading: 'Diukur, bukan dikira-kira.',
      intro: 'Semua angka diambil pada 27 Desember 2026, sebelum dan sesudah perbaikan kecepatan.',
      columns: ['Yang diukur', 'Sebelum', 'Sesudah'],
      rows: [
        ['Waktu respons pertama, beranda (p75)', '0,16 detik', '0,08 detik'],
        ['Waktu respons pertama, artikel (p75)', '0,17 detik', '0,07 detik'],
        ['Query database untuk membuka beranda*', '19', '5'],
        ['Query database untuk membuka artikel*', '23', '6'],
        ['Skor Performance Lighthouse beranda, ponsel', '88', '94 dan 99'],
      ],
      counts: [
        { value: '56', label: 'tes backend' },
        { value: '145', label: 'tes alur API dari luar' },
        { value: '22', label: 'tes situs pembaca' },
        { value: '5', label: 'tool MCP' },
      ],
      note: 'Waktu respons diukur dari pantai timur Amerika Serikat, jadi pembaca di Indonesia akan mendapat angka yang lebih besar. *Diukur di komputer lokal.',
      link: 'Cara mengukur dan semua hasilnya',
    },
    limits: {
      eyebrow: 'Batasan', heading: 'Yang belum ada.',
      missingTitle: 'Sekarang',
      missing: [
        'Kunjungan pertama setelah situs lama sepi masih menunggu sekitar 2 detik.',
        'Artikelnya masih sedikit dan kebanyakan pendek.',
        'Editor belum punya pratinjau draf, riwayat revisi, dan simpan otomatis.',
        'Alur di peramban, seperti masuk dan menyimpan draf, belum diuji otomatis.',
        'Kecepatan dari Indonesia belum diukur.',
      ],
      nextTitle: 'Berikutnya',
      next: [
        'Memperbaiki pengalaman membaca dan aksesibilitas.',
        'Pencarian berdasarkan makna: "tempat tenang untuk pagi hari" menemukan artikel danau, walaupun katanya berbeda.',
        'Tes otomatis di peramban dan evaluasi mutu usulan AI.',
      ],
    },
    maker: {
      eyebrow: 'Pembuatnya', heading: 'Juaini, software engineer.',
      body: 'Juaini merancang dan membangun situs ini: halaman pembaca, ruang kerja editor, API, dan server MCP. Kodenya terbuka untuk diperiksa.',
      code: 'Kode sumber',
    },
  },
  en: {
    title: 'How it works — Jelajah Lokal',
    description: 'How Juaini built Jelajah Lokal: AI that can only suggest, an editor who stays in control, real bugs that were fixed, and measured numbers.',
    switchTo: { label: 'Baca dalam bahasa Indonesia', href: '/cara-dibuat', lang: 'id' },
    eyebrow: 'How this site is made',
    heading: 'AI can help. The editor decides.',
    lead: 'Jelajah Lokal ("explore local") is an Indonesian travel guide and the newsroom tool behind it. AI suggests summaries, descriptions and tags. A person chooses what to use and when an article goes live.',
    madeBy: 'Made by', role: 'software engineer', source: 'Source code',
    facts: [
      { value: '0', label: 'ways for AI to publish an article' },
      { value: '5', label: 'tools for AI agents, none to publish or delete' },
      { value: '0.08 s', label: 'home page response time, measured in the US' },
    ],
    details: 'Technical details',
    problem: {
      eyebrow: 'The problem', heading: 'Help from AI, without losing control.',
      body: [
        'Writing summaries, search descriptions and tags takes time, and AI can speed it up. But a newsroom cannot hand over control. One invented sentence that goes straight to readers can cost their trust.',
        'So the question was not "can AI write this?" but "how can AI help without ever being able to change what people read?". The answer is in how the system is built, not only in the instructions given to the AI.',
      ],
    },
    flow: {
      eyebrow: 'The flow', heading: 'Everything goes through one door.',
      body: 'Readers, editors and AI agents never touch the database directly. They all go through one API that checks who may do what.',
      alt: 'Flow diagram. Readers open the Astro site, which asks FastAPI for published articles only. Editors sign in to FastAPI and can publish. MCP agents connect to FastAPI and can only suggest. FastAPI stores articles in PostgreSQL and photos in Cloudinary, and asks Gemini for metadata suggestions.',
      steps: [
        'A reader opens a page. Astro builds it on the server and asks only for published articles.',
        'An editor signs in to a private workspace, writes a draft and publishes when it is ready.',
        'When the editor asks, the API sends the draft text to Gemini and gets suggested metadata back.',
        'An outside AI agent can read drafts and suggest metadata through MCP, but it cannot publish.',
        'Articles are stored in PostgreSQL. Photos are stored in Cloudinary and go straight to the reader\'s browser.',
      ],
      details: [
        'Reader site: server-rendered Astro on Vercel. Successful pages stay in the CDN for 60 seconds, then may be served for 5 more minutes while they refresh.',
        'API: FastAPI, async SQLAlchemy and Alembic on FastAPI Cloud. Database: PostgreSQL on Neon.',
        'Editor: React and Tiptap, served by the API from the same address, so the session cookie never has to cross domains.',
        'The public API key can only read published articles and never reaches the browser.',
      ],
      labels: { reader: 'Reader', editor: 'Editor', agent: 'MCP agent', astro: 'Astro', api: 'FastAPI', postgres: 'PostgreSQL', cloudinary: 'Cloudinary', gemini: 'Gemini', published: 'published only', publish: 'write and publish', propose: 'read and suggest' },
    },
    decisions: {
      eyebrow: 'Key decisions', heading: 'Three limits the system enforces.',
      items: [
        { title: 'What is live is separate from the draft', text: 'When an editor publishes, the system stores a fixed copy of the article. Readers only ever see that copy.', why: 'Editors can change a draft freely, and accept AI suggestions, with no risk of half-finished work reaching the public.', detail: 'PublishedSnapshot rows never change after they are created. An article points to one active snapshot, and the public endpoints read only through that pointer.' },
        { title: 'AI can only suggest', text: 'AI suggests a summary, a description and tags. The editor picks which fields to use and can edit them. AI does not write the article.', why: 'An AI mistake stops at the editor\'s screen. Cost stays under control too, because daily use is capped.', detail: 'Gemini output is checked for length and shape. The daily quota, idempotency keys and a one-at-a-time lease live in PostgreSQL. If the draft changed after the suggestion was made, applying it is refused.' },
        { title: 'AI agents get narrow permissions', text: 'An outside agent, such as Claude Code, can connect through MCP. It gets five abilities: list drafts, read a draft, ask for a suggestion, apply a suggestion to a draft, and check the remaining quota.', why: 'An ability that does not exist cannot be misused, even when an agent is tricked by text it reads.', detail: 'Tools: list_drafts, read_draft, generate_metadata, apply_metadata, read_usage. Every request, including initialize, must carry the key. There is no tool to publish, delete, run SQL or touch files.' },
      ],
    },
    demo: {
      eyebrow: 'Try it', heading: 'How an editor uses a suggestion.',
      body: 'Press the button, choose the fields you agree with and see what changes. No sign-in, and nothing is saved. The sample text is Indonesian, like the site.',
      badge: 'Stored sample output',
      note: 'The suggestion below is a real Gemini answer from 7 October 2026 that was saved. This page does not call any AI.',
      draft: 'Draft', words: 'words', fields: { excerpt: 'Summary', metaDescription: 'SEO description', tags: 'Tags' },
      before: 'Before', suggestion: 'AI suggestion', after: 'After',
      suggest: 'Suggest metadata', choose: 'Use this suggestion', apply: 'Apply to draft', reset: 'Start over', group: 'Choose which suggestions to use',
      ready: 'The suggestion is ready. Choose the fields to use.', applied: 'Applied to the draft: {fields}.', none: 'Choose at least one field.',
      changed: 'Changed', unchanged: 'Unchanged',
      live: 'What the public reads has not changed. The editor still has to publish.',
      noscript: 'Without JavaScript, this demo shows the current text and the suggestion together.',
    },
    video: { heading: 'See it in 90 seconds.', label: 'Jelajah Lokal demo video' },
    bugs: {
      eyebrow: 'Real bugs', heading: 'What went wrong, and how it was fixed.',
      intro: 'The first two were found by testing the API from the outside, the third by really using the editor.',
      labels: { symptom: 'Symptom', cause: 'Cause', fix: 'Fix', test: 'Test' },
      items: [
        { title: 'The delete that claimed success', symptom: 'When a category that articles still used was deleted, the app answered "deleted", but the category was still there.', cause: 'The database refused the delete only at the very last step, after the "success" answer had been prepared.', fix: 'The delete now reaches the database before the answer is prepared. If it is refused, the editor sees why.', test: 'Automated tests try to delete a category, an author and a photo that are in use. All three must be refused.', links: deleteTests },
        { title: 'The retry treated as a conflict', symptom: 'If the same "apply" request arrived twice, for example after a dropped connection, the app reported a conflict, although the first one had worked.', cause: 'After success the request\'s status became "applied", and the code accepted only the earlier status.', fix: 'A retry with the same content now gets the same answer without writing twice. Different content is still refused.', test: 'Two automated tests guard both sides: an identical retry must succeed, a different one must be refused.', links: applyTests },
        { title: 'The save that emptied articles', symptom: 'An editor changed only the title, and the body, category and summary disappeared. The article could no longer be published.', cause: 'The editor sent only the fields that changed, while the server treated them as the complete article.', fix: 'The editor now always sends the whole draft on every save.', test: 'Checked by sending the same data to the API again: body, category and summary stayed. There is no automated browser test for it yet.', links: [] },
      ],
      more: 'Read the full record of every bug',
    },
    numbers: {
      eyebrow: 'Numbers', heading: 'Measured, not guessed.',
      intro: 'All numbers were taken on 27 December 2026, before and after the speed work.',
      columns: ['Measure', 'Before', 'After'],
      rows: [
        ['Time to first byte, home page (p75)', '0.16 s', '0.08 s'],
        ['Time to first byte, article (p75)', '0.17 s', '0.07 s'],
        ['Database queries to open the home page*', '19', '5'],
        ['Database queries to open an article*', '23', '6'],
        ['Lighthouse mobile Performance score, home page', '88', '94 and 99'],
      ],
      counts: [
        { value: '56', label: 'backend tests' },
        { value: '145', label: 'API tests from the outside' },
        { value: '22', label: 'reader site tests' },
        { value: '5', label: 'MCP tools' },
      ],
      note: 'Response times were measured from the US East coast, so readers in Indonesia will see higher numbers. *Measured on a local machine.',
      link: 'How it was measured, and every result',
    },
    limits: {
      eyebrow: 'Limits', heading: 'What is still missing.',
      missingTitle: 'Today',
      missing: [
        'The first visit after a long quiet period still waits about 2 seconds.',
        'There are few articles, and most are short.',
        'The editor has no draft preview, revision history or autosave yet.',
        'Browser flows such as signing in and saving a draft have no automated tests yet.',
        'Speed from Indonesia has not been measured.',
      ],
      nextTitle: 'Next',
      next: [
        'Better reading experience and accessibility.',
        'Search by meaning: "a quiet place for the morning" finds the article about a lake, even though the words differ.',
        'Automated browser tests, and an evaluation of the AI suggestions.',
      ],
    },
    maker: {
      eyebrow: 'The maker', heading: 'Juaini, software engineer.',
      body: 'Juaini designed and built this site: the reader pages, the editor workspace, the API and the MCP server. The code is open to inspect.',
      code: 'Source code',
    },
  },
};

export const VERIFICATION_URL = record;
export const PERFORMANCE_URL = blob('docs/performance.md');
