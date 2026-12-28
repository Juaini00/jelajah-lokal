import json
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, Protocol

import httpx
from fastapi import Depends

from app.config import Settings, get_settings

if TYPE_CHECKING:
    from google.genai import types

COUNT_TIMEOUT_MS = 5000


class GeminiError(Exception):
    pass


class GeminiTimeout(GeminiError):
    pass


class GeminiRateLimited(GeminiError):
    pass


class GeminiProviderError(GeminiError):
    pass


class GeminiInvalidOutput(GeminiError):
    pass


@dataclass(frozen=True)
class Generation:
    data: dict
    input_tokens: int | None = None
    output_tokens: int | None = None


PROMPT_TEMPLATE = (
    'Anda adalah asisten editorial Jelajah Lokal. Berdasarkan isi artikel berikut (bahasa Indonesia), '
    'hasilkan metadata ringkas dan akurat tanpa klaim operasional baru. Jangan menambahkan informasi yang '
    'tidak ada pada teks.\n\nArtikel:\n{text}'
)

RESPONSE_SCHEMA = {
    'type': 'OBJECT',
    'properties': {
        'excerpt': {'type': 'STRING'},
        'metaDescription': {'type': 'STRING'},
        'suggestedTags': {'type': 'ARRAY', 'items': {'type': 'STRING'}},
    },
    'required': ['excerpt', 'metaDescription', 'suggestedTags'],
}

REVIEW_KINDS = ['harga', 'jadwal', 'kontak', 'lokasi', 'lainnya']

REVIEW_PROMPT_TEMPLATE = (
    'Anda adalah pemeriksa editorial Jelajah Lokal. Anda TIDAK menulis ulang artikel dan TIDAK menambahkan fakta.\n'
    'Tugas:\n'
    '1. claims: temukan kalimat dalam artikel yang memuat informasi yang bisa berubah atau perlu diverifikasi editor '
    'sebelum terbit — harga/tarif (harga), jam buka/jadwal/musim (jadwal), kontak/reservasi (kontak), '
    'akses/lokasi/kondisi jalan (lokasi), atau klaim faktual spesifik lain (lainnya). Isi "quote" dengan kutipan '
    'PERSIS kata demi kata dari artikel (maksimal 200 karakter, jangan parafrase). "note" menjelaskan singkat apa yang '
    'perlu dicek. Maksimal 6 klaim; kosongkan bila tidak ada.\n'
    '2. gaps: maksimal 4 informasi praktis yang belum dibahas namun berguna bagi pembaca (mis. akses, waktu terbaik, '
    'etika setempat, keselamatan). "suggestion" berupa saran apa yang perlu ditambahkan editor, bukan fakta baru.\n'
    '3. summary: satu kalimat penilaian kesiapan artikel.\n'
    'Gunakan bahasa Indonesia.\n\nArtikel:\n{text}'
)

REVIEW_SCHEMA = {
    'type': 'OBJECT',
    'properties': {
        'summary': {'type': 'STRING'},
        'claims': {
            'type': 'ARRAY',
            'items': {
                'type': 'OBJECT',
                'properties': {
                    'quote': {'type': 'STRING'},
                    'kind': {'type': 'STRING', 'enum': REVIEW_KINDS},
                    'note': {'type': 'STRING'},
                },
                'required': ['quote', 'kind', 'note'],
            },
        },
        'gaps': {
            'type': 'ARRAY',
            'items': {
                'type': 'OBJECT',
                'properties': {
                    'topic': {'type': 'STRING'},
                    'suggestion': {'type': 'STRING'},
                },
                'required': ['topic', 'suggestion'],
            },
        },
    },
    'required': ['summary', 'claims', 'gaps'],
}


class GeminiClient(Protocol):
    async def count_tokens(self, text: str) -> int: ...

    async def generate_metadata(self, text: str) -> Generation: ...

    async def generate_review(self, text: str) -> Generation: ...


def _provider_error(exc: Exception) -> GeminiError:
    """Map by exception type and status code. Message text is unreliable: "generateContent" contains "rate"."""
    from google.genai import errors

    if isinstance(exc, (TimeoutError, httpx.TimeoutException)) or (isinstance(exc, errors.APIError) and exc.code == 504):
        return GeminiTimeout(type(exc).__name__)
    if isinstance(exc, errors.APIError) and exc.code == 429:
        return GeminiRateLimited(type(exc).__name__)
    return GeminiProviderError(type(exc).__name__)


class RealGeminiClient:
    def __init__(self, settings: Settings, http_options: 'types.HttpOptions | None' = None):
        from google import genai

        self._settings = settings
        self._client = genai.Client(api_key=settings.gemini_api_key.get_secret_value(), http_options=http_options).aio
        self._model = settings.gemini_model

    async def count_tokens(self, text: str) -> int:
        from google.genai import types

        try:
            config = types.CountTokensConfig(http_options=types.HttpOptions(timeout=COUNT_TIMEOUT_MS))
            result = await self._client.models.count_tokens(model=self._model, contents=text, config=config)
        except Exception as exc:
            raise _provider_error(exc) from exc
        return int(result.total_tokens)

    async def generate_metadata(self, text: str) -> Generation:
        return await self._generate(PROMPT_TEMPLATE.format(text=text), RESPONSE_SCHEMA, self._settings.ai_max_output_tokens)

    async def generate_review(self, text: str) -> Generation:
        return await self._generate(REVIEW_PROMPT_TEMPLATE.format(text=text), REVIEW_SCHEMA, self._settings.ai_review_max_output_tokens)

    async def _generate(self, prompt: str, schema: dict, max_output_tokens: int) -> Generation:
        from google.genai import types

        try:
            response = await self._client.models.generate_content(
                model=self._model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type='application/json',
                    response_schema=schema,
                    max_output_tokens=max_output_tokens,
                    temperature=0.2,
                    http_options=types.HttpOptions(timeout=self._settings.ai_timeout_ms),
                ),
            )
        except Exception as exc:
            raise _provider_error(exc) from exc
        text_out = getattr(response, 'text', None)
        if not text_out:
            raise GeminiInvalidOutput('Empty provider response')
        try:
            payload = json.loads(text_out)
        except ValueError as exc:
            raise GeminiInvalidOutput('Provider response was not valid JSON') from exc
        if not isinstance(payload, dict) or not all(k in payload for k in schema['required']):
            raise GeminiInvalidOutput('Provider response missing required fields')
        usage = response.usage_metadata
        if usage is None:
            return Generation(payload)
        # Thinking tokens are billed as output.
        output = (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)
        return Generation(payload, usage.prompt_token_count, output)


@lru_cache
def _cached_client(model: str, api_key: str) -> RealGeminiClient:
    return RealGeminiClient(get_settings())


def get_gemini_client(settings: Settings = Depends(get_settings)) -> GeminiClient:
    return _cached_client(settings.gemini_model, settings.gemini_api_key.get_secret_value())
