"""Measure search quality on evals/search: full text only, vectors only, and both combined.

Usage:
    uv run --directory apps/api python -m scripts.evaluate_search [--embed] [--choose] [--write NAME]

Runs the production ranking against the frozen articles in evals/search/corpus.json, inside a transaction on
TEST_DATABASE_URL that is always rolled back. `--embed` calls Gemini (GEMINI_API_KEY) for vectors that are not in
evals/search/vectors.json yet; without vectors only full text is measured. `--choose` prints the threshold grid for the
"dev" questions only. `--write NAME` stores the report in evals/search/results/NAME.json.
"""

import argparse
import asyncio
import base64
import hashlib
import json
import struct
from pathlib import Path

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.config import get_settings
from app.db import database_connection
from app.models import EMBEDDING_DIMENSIONS, Article, AuthorRecord, CategoryRecord, MediaRecord, Principal, PublishedSnapshot, SearchChunk
from app.services import search, search_index
from app.services.embeddings import DOCUMENT_TIMEOUT_S, GeminiEmbedder, document_input, query_input

ROOT = Path(__file__).resolve().parents[3] / 'evals' / 'search'
VECTORS = ROOT / 'vectors.json'
NEVER = 2.0  # no score reaches this, which switches one of the two methods off


class VectorStore:
    """Vectors by model and exact input, committed so that anyone can repeat the measurement without a key."""

    def __init__(self, model: str):
        self.model = model
        stored = json.loads(VECTORS.read_text()) if VECTORS.is_file() else {}
        self.items: dict[str, str] = stored.get('vectors', {}) if stored.get('model') == model else {}

    @staticmethod
    def _key(value: str) -> str:
        return hashlib.sha256(value.encode()).hexdigest()

    def get(self, value: str) -> list[float] | None:
        raw = self.items.get(self._key(value))
        return list(struct.unpack(f'<{EMBEDDING_DIMENSIONS}f', base64.b64decode(raw))) if raw else None

    async def fill(self, values: list[str], embedder: GeminiEmbedder) -> None:
        missing = [value for value in dict.fromkeys(values) if self._key(value) not in self.items]
        for start in range(0, len(missing), 50):
            batch = missing[start : start + 50]
            for value, vector in zip(batch, await embedder.embed(batch, timeout=DOCUMENT_TIMEOUT_S), strict=True):
                self.items[self._key(value)] = base64.b64encode(struct.pack(f'<{EMBEDDING_DIMENSIONS}f', *vector)).decode()
        VECTORS.write_text(json.dumps({'model': self.model, 'dimensions': EMBEDDING_DIMENSIONS, 'vectors': self.items}, indent=0) + '\n')


async def load_corpus(db: AsyncSession) -> None:
    corpus = json.loads((ROOT / 'corpus.json').read_text())
    owner = Principal(username='search-eval', role='service', active=True)
    author = AuthorRecord(slug='search-eval', data={'name': 'Editor', 'bio': ''})
    cover = MediaRecord(public_id='search-eval', asset_id='search-eval', data={})
    db.add_all([owner, author, cover])
    categories: dict[str, CategoryRecord] = {}
    for item in corpus['articles']:
        if item['category'] not in categories:
            categories[item['category']] = CategoryRecord(slug=f'eval-{item["category"].lower()}', data={'name': item['category'], 'description': '', 'order': 0})
            db.add(categories[item['category']])
    await db.flush()
    for item in corpus['articles']:
        article = Article(owner_id=owner.id, slug=item['slug'], draft={})
        db.add(article)
        await db.flush()
        snapshot = PublishedSnapshot(article_id=article.id, revision=1, slug=item['slug'], category_id=categories[item['category']].id, author_id=author.id, cover_media_id=cover.id, data=item)
        db.add(snapshot)
        await db.flush()
        article.published_snapshot_id = snapshot.id
        await search_index.add_snapshot(db, snapshot)


def measure(questions: list[dict], results: dict[str, list[str]]) -> dict:
    answerable = [q for q in questions if q['expected']]
    unanswerable = [q for q in questions if not q['expected']]

    def rank_of(question: dict) -> int | None:
        return next((i for i, slug in enumerate(results[question['id']], start=1) if slug in question['expected']), None)

    ranks = {q['id']: rank_of(q) for q in answerable}
    kinds = {}
    for kind in dict.fromkeys(q['kind'] for q in answerable):
        group = [ranks[q['id']] for q in answerable if q['kind'] == kind]
        kinds[kind] = {'found': sum(1 for r in group if r and r <= 3), 'total': len(group)}
    return {
        'recallAt3': round(sum(1 for r in ranks.values() if r and r <= 3) / len(answerable), 3),
        'mrr': round(sum(1 / r for r in ranks.values() if r) / len(answerable), 3),
        'falseAnswerRate': round(sum(1 for q in unanswerable if results[q['id']]) / len(unanswerable), 3),
        'answerable': len(answerable),
        'unanswerable': len(unanswerable),
        'foundByKind': kinds,
        'failures': [
            {'query': q['query'], 'kind': q['kind'], 'shown': results[q['id']]} for q in questions if (results[q['id']] if not q['expected'] else not (ranks[q['id']] and ranks[q['id']] <= 3))
        ],
    }


async def evaluate(args: argparse.Namespace) -> dict:
    settings = get_settings()
    questions = json.loads((ROOT / 'queries.json').read_text())
    store = VectorStore(settings.search_embedding_model)
    url, connect_args = database_connection(settings.test_database_url.get_secret_value())
    engine = create_async_engine(url, connect_args=connect_args)
    try:
        async with AsyncSession(engine) as db:
            if (await db.execute(select(func.count()).select_from(SearchChunk))).scalar_one():
                raise SystemExit('The test database already holds search sections; run this on an empty one.')
            await load_corpus(db)
            chunks = (await db.execute(select(SearchChunk))).scalars().all()
            documents = {chunk.id: document_input(chunk.title, chunk.heading, chunk.text) for chunk in chunks}
            queries = {q['id']: query_input(search.normalize(q['query'])) for q in questions}
            if args.embed:
                await store.fill([*documents.values(), *queries.values()], GeminiEmbedder(settings))
            vectors = {key: store.get(value) for key, value in queries.items()}
            complete = all(vectors.values()) and all(store.get(value) for value in documents.values())
            if complete:
                for chunk in chunks:
                    chunk.embedding, chunk.model, chunk.dimensions = store.get(documents[chunk.id]), store.model, EMBEDDING_DIMENSIONS
                await db.flush()

            async def run(mode: str, split: str, min_text: float, min_similarity: float) -> dict:
                results = {}
                for q in questions:
                    if q['split'] == split:
                        hits = await search.rank(
                            db,
                            search.normalize(q['query']),
                            None if mode == 'text' else vectors[q['id']],
                            store.model,
                            min_text=NEVER if mode == 'vector' else min_text,
                            min_similarity=min_similarity,
                        )
                        results[q['id']] = [hit.slug for hit in hits]
                return measure([q for q in questions if q['split'] == split], results)

            modes = ['text', 'vector', 'combined'] if complete else ['text']
            if args.choose:
                for mode in modes:
                    for value in [x / 100 for x in range(20, 85, 5)] if mode == 'text' else [x / 100 for x in range(40, 90, 2)]:
                        row = await run(mode, 'dev', value if mode == 'text' else search.MIN_TEXT_SCORE, value if mode != 'text' else NEVER)
                        print(mode, value, row['recallAt3'], row['mrr'], row['falseAnswerRate'])
            report = {
                'articles': (await db.execute(select(func.count()).select_from(Article).where(Article.draft == text("'{}'::jsonb")))).scalar_one(),
                'sections': len(chunks),
                'questions': len(questions),
                'model': store.model if complete else None,
                'thresholds': {'text': search.MIN_TEXT_SCORE, 'similarity': search.MIN_SIMILARITY if complete else None},
                'splits': {split: {mode: await run(mode, split, search.MIN_TEXT_SCORE, search.MIN_SIMILARITY) for mode in modes} for split in ('dev', 'test')},
            }
            await db.rollback()
    finally:
        await engine.dispose()
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--embed', action='store_true')
    parser.add_argument('--choose', action='store_true')
    parser.add_argument('--write', metavar='NAME')
    args = parser.parse_args()
    report = asyncio.run(evaluate(args))
    output = json.dumps(report, ensure_ascii=False, indent=2)
    if args.write:
        (ROOT / 'results').mkdir(exist_ok=True)
        (ROOT / 'results' / f'{args.write}.json').write_text(output + '\n')
    print(output)


if __name__ == '__main__':
    main()
