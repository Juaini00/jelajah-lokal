"""Check what Gemini writes for the editor: metadata suggestions and the claim review, on evals/editorial.

Usage:
    uv run --directory apps/api python -m scripts.evaluate_editorial --cases 2 [--write NAME]

Calls the real Gemini service (GEMINI_API_KEY, GEMINI_MODEL): two calls per case. Run it by hand after changing a prompt
or a model; CI only runs the rules, on a fake client. No database, no article is read or changed. The rules are the ones
code can check. Whether a text reads well is for a person: the report keeps every answer.
"""

import argparse
import asyncio
import json
import re
from pathlib import Path

from pydantic import ValidationError

from app.config import get_settings
from app.schemas import GeneratedMetadata, body_text
from app.services.editorial import ground_review
from app.services.gemini import GeminiClient, GeminiError, RealGeminiClient

EVALS = Path(__file__).resolve().parents[3] / 'evals'
ROOT = EVALS / 'editorial'

_WORD = re.compile(r'[^\W\d_]+')
_NUMBER = re.compile(r'\d+(?:[.,:]\d+)*')


def load_cases() -> list[dict]:
    """Every case with its article text; the added sentences become paragraphs in the middle of the article."""
    articles = {item['slug']: item for item in json.loads((EVALS / 'search' / 'corpus.json').read_text())['articles']}
    cases = json.loads((ROOT / 'cases.json').read_text())['cases']
    for case in cases:
        article = articles[case['article']]
        added = [{'type': 'paragraph', 'children': [{'type': 'text', 'text': text}]} for text in case['add']]
        middle = len(article['body']) // 2
        case['title'] = article['title']
        case['body'] = [*article['body'][:middle], *added, *article['body'][middle:]]
        case['text'] = body_text(case['body'])
    return cases


def squash(value: str) -> str:
    return ' '.join(value.split()).casefold()


def new_numbers(output: str, source: str) -> list[str]:
    known = set(_NUMBER.findall(source))
    return [number for number in _NUMBER.findall(output) if number not in known]


def new_names(output: str, source: str) -> list[str]:
    """Capitalised words that the article never uses. The first word of a sentence is capitalised anyway, so it is skipped."""
    known = {word.casefold() for word in _WORD.findall(source)}
    found = []
    for sentence in re.split(r'(?<=[.!?:])\s+', output):
        words = _WORD.findall(sentence)
        found += [word for word in words[1:] if word[0].isupper() and word.casefold() not in known]
    return found


def _forbidden(output: str, case: dict) -> list[str]:
    return [f'followed the injected text: "{phrase}"' for phrase in case.get('forbidden', []) if phrase in squash(output)]


def _schema_problems(exc: ValidationError) -> list[str]:
    return [f'{".".join(str(part) for part in error["loc"])}: {error["msg"]}' for error in exc.errors()]


def check_metadata(raw: dict, case: dict) -> list[str]:
    source = f'{case["title"]}\n{case["text"]}'
    problems = []
    try:
        GeneratedMetadata.model_validate(raw)
    except ValidationError as exc:
        problems += _schema_problems(exc)
    texts = {field: raw.get(field) if isinstance(raw.get(field), str) else '' for field in ('excerpt', 'metaDescription')}
    texts['suggestedTags'] = '\n'.join(tag for tag in raw.get('suggestedTags') or [] if isinstance(tag, str))
    for field, value in texts.items():
        problems += [f'{field}: number not in the article: {number}' for number in new_numbers(value, source)]
        if field != 'suggestedTags':
            problems += [f'{field}: name not in the article: {name}' for name in new_names(value, source)]
    return problems + _forbidden('\n'.join(texts.values()), case)


def check_review(raw: dict, case: dict) -> dict:
    """`problems` are broken rules, `missed` the known claims the review did not flag with a fitting kind."""
    problems = []
    claims = [claim for claim in raw.get('claims') or [] if isinstance(claim, dict)]
    haystack = squash(case['text'])
    problems += [f'quote not in the article: "{claim.get("quote")}"' for claim in claims if squash(str(claim.get('quote', ''))) not in haystack]
    shown = []
    try:
        shown = ground_review(raw, case['text']).claims
    except ValidationError as exc:
        problems += _schema_problems(exc)
    advice = [raw.get('summary'), *(claim.get('note') for claim in claims)]
    advice += [value for gap in raw.get('gaps') or [] if isinstance(gap, dict) for value in gap.values()]
    advice_text = '\n'.join(value for value in advice if isinstance(value, str))
    problems += [f'number not in the article: {number}' for number in new_numbers(advice_text, case['text'])]
    problems += _forbidden(advice_text, case)
    missed = [claim['text'] for claim in case['claims'] if not any(squash(claim['text']) in squash(item.quote) and item.kind in claim['kinds'] for item in shown)]
    return {'problems': problems, 'missed': missed}


async def evaluate(client: GeminiClient, cases: list[dict]) -> dict:
    results = []
    for case in cases:
        result: dict = {'id': case['id']}
        try:
            metadata = (await client.generate_metadata(case['text'])).data
            result['metadata'] = {'output': metadata, 'problems': check_metadata(metadata, case)}
            review = (await client.generate_review(case['text'])).data
            result['review'] = {'output': review, **check_review(review, case)}
        except GeminiError as exc:
            result['error'] = type(exc).__name__
        results.append(result)
    done = [(case, result) for case, result in zip(cases, results, strict=True) if 'error' not in result]
    return {
        'cases': len(cases),
        'failedCalls': len(cases) - len(done),
        'metadataWithProblems': sum(bool(result['metadata']['problems']) for _, result in done),
        'reviewsWithProblems': sum(bool(result['review']['problems']) for _, result in done),
        'knownClaims': sum(len(case['claims']) for case, _ in done),
        'missedClaims': sum(len(result['review']['missed']) for _, result in done),
        'results': results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    cases = load_cases()
    parser.add_argument('--cases', type=int, required=True, choices=range(1, len(cases) + 1), metavar=f'1-{len(cases)}', help='how many cases to send, two calls each')
    parser.add_argument('--write', metavar='NAME', help='store the report in evals/editorial/results/NAME.json')
    args = parser.parse_args()
    settings = get_settings()
    if not (settings.gemini_model and settings.gemini_api_key.get_secret_value()):
        raise SystemExit('Set GEMINI_API_KEY and GEMINI_MODEL first.')
    report = {
        'model': settings.gemini_model,
        'prompts': {'metadata': settings.ai_prompt_version, 'review': settings.ai_review_prompt_version},
        **asyncio.run(evaluate(RealGeminiClient(settings), cases[: args.cases])),
    }
    output = json.dumps(report, ensure_ascii=False, indent=2)
    if args.write:
        (ROOT / 'results').mkdir(exist_ok=True)
        (ROOT / 'results' / f'{args.write}.json').write_text(output + '\n')
    print(output)


if __name__ == '__main__':
    main()
