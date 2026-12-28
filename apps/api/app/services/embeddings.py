"""Text embeddings through the official Gemini SDK. Only gemini-embedding-2 style prompts are used (no task_type)."""

import asyncio
from functools import lru_cache
from typing import Protocol

from fastapi import Depends

from app.config import Settings, get_settings
from app.models import EMBEDDING_DIMENSIONS
from app.services.gemini import GeminiInvalidOutput, _provider_error

# A visitor waits for this one; without a vector the search still answers from the text index.
QUERY_TIMEOUT_S = 3.0
DOCUMENT_TIMEOUT_S = 30.0


def query_input(query: str) -> str:
    return f'task: search result | query: {query}'


def document_input(title: str, heading: str, text: str) -> str:
    return f'title: {f"{title} – {heading}" if heading else title} | text: {text}'


class Embedder(Protocol):
    async def embed(self, inputs: list[str], *, timeout: float) -> list[list[float]]: ...


class GeminiEmbedder:
    def __init__(self, settings: Settings):
        from google import genai

        self._client = genai.Client(api_key=settings.gemini_api_key.get_secret_value()).aio
        self._model = settings.search_embedding_model

    async def embed(self, inputs: list[str], *, timeout: float) -> list[list[float]]:
        from google.genai import types

        try:
            async with asyncio.timeout(timeout):
                response = await self._client.models.embed_content(
                    model=self._model,
                    # One Content per input: a plain list of strings would come back as a single combined vector.
                    contents=[types.Content(parts=[types.Part(text=value)]) for value in inputs],
                    config=types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIMENSIONS),
                )
        except Exception as exc:
            raise _provider_error(exc) from exc
        vectors = [item.values or [] for item in response.embeddings or []]
        if len(vectors) != len(inputs) or any(len(vector) != EMBEDDING_DIMENSIONS for vector in vectors):
            raise GeminiInvalidOutput('Unexpected number or size of embeddings')
        return vectors


@lru_cache
def _cached_embedder(_model: str, _api_key: str) -> GeminiEmbedder:
    return GeminiEmbedder(get_settings())


def get_embedder(settings: Settings = Depends(get_settings)) -> Embedder | None:
    """None when search by meaning is off."""
    if not settings.search_semantic_enabled or not settings.gemini_api_key.get_secret_value():
        return None
    return _cached_embedder(settings.search_embedding_model, settings.gemini_api_key.get_secret_value())
