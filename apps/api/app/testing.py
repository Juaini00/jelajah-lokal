"""Test-only harness. Never imported by the production request path (app.main).

Provides a deterministic fake Gemini client and a FastAPI app factory that
overrides the real `get_gemini_client` dependency with it and replaces the
Cloudinary upload call, so acceptance runs need no provider credentials. Used by pytest fixtures and the CI-only `scripts/run_test_harness.py`
launcher for acceptance testing (e.g. Bruno) against deterministic AI output.
Never used by `app.main:app` and never enabled by an environment flag.
"""

from uuid import uuid4

import cloudinary.uploader
from fastapi import FastAPI

from app.main import create_app
from app.services.gemini import Generation, get_gemini_client

FIXTURE_EXCERPT = 'Ringkasan uji deterministik untuk artikel ini, disiapkan khusus oleh rangkaian uji otomatis tanpa memanggil Gemini sungguhan sama sekali.'
FIXTURE_META_DESCRIPTION = 'Deskripsi meta uji deterministik yang dipakai oleh rangkaian pengujian penerimaan otomatis untuk memverifikasi alur asisten editorial end-to-end.'
FIXTURE_TAGS = ['uji-coba', 'deterministik', 'editorial']


class FakeGeminiClient:
    """Deterministic double implementing the GeminiClient protocol."""

    async def count_tokens(self, text: str) -> int:
        return max(1, len(text.split()))

    async def generate_metadata(self, text: str) -> Generation:
        return self._generation(text, {
            'excerpt': FIXTURE_EXCERPT,
            'metaDescription': FIXTURE_META_DESCRIPTION,
            'suggestedTags': list(FIXTURE_TAGS),
        })

    async def generate_review(self, text: str) -> Generation:
        # One claim quoted from the article and one invented sentence, so grounding is exercised.
        quote = ' '.join(text.split()[:6])
        return self._generation(text, {
            'summary': 'Artikel cukup lengkap; periksa klaim yang ditandai sebelum terbit.',
            'claims': [
                {'quote': quote, 'kind': 'lainnya', 'note': 'Pastikan pernyataan ini masih akurat.'},
                {'quote': 'Tiket masuk Rp50.000 per orang.', 'kind': 'harga', 'note': 'Kalimat ini tidak ada di artikel.'},
            ],
            'gaps': [{'topic': 'Akses', 'suggestion': 'Tambahkan cara menuju lokasi.'}],
        })

    @staticmethod
    def _generation(text: str, data: dict) -> Generation:
        return Generation(data, input_tokens=len(text.split()), output_tokens=40)


def fake_upload(_content: bytes, *, folder: str, **_options) -> dict:
    """Stand-in for the Cloudinary upload: no network, no credentials. Size falls back to the real validated image."""
    asset = uuid4().hex
    return {'public_id': f'{folder}/{asset}', 'asset_id': asset, 'secure_url': f'https://res.cloudinary.com/test/image/upload/{folder}/{asset}.jpg'}


def build_test_app() -> FastAPI:
    cloudinary.uploader.upload = fake_upload
    app = create_app()
    app.dependency_overrides[get_gemini_client] = lambda: FakeGeminiClient()
    return app
