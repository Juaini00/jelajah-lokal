# Search evaluation

How well the search on `/cari` finds the right article, and how often it shows something when it should show nothing.

## Data

- `corpus.json`: the 10 published articles, copied from the live site on 2026-12-27. Frozen, so results stay comparable when articles change.
- `queries.json`: 60 Indonesian questions, each with the articles that would be a good answer. Some questions have more than one.

| Kind | dev | test |
|---|---|---|
| Same words (`kata sama`) | 3 | 4 |
| Synonyms and descriptions (`sinonim`) | 10 | 10 |
| Everyday language (`sehari-hari`) | 5 | 4 |
| Typos (`salah ketik`) | 4 | 4 |
| No answer exists (`tanpa jawaban`) | 8 | 8 |

Thresholds were chosen on `dev` only. `test` was not used for any choice. All questions were written by Claude, before any result was seen, not collected from real visitors.

## Results, 2026-12-27

On the 30 `test` questions, with the production ranking (`app/services/search.py`):

| Method | Recall@3 | MRR | Result shown for a question without an answer |
|---|---|---|---|
| Words only | 0.864 (19 of 22) | 0.864 | 0.125 (1 of 8) |
| Meaning only | not tested | not tested | not tested |
| Combined | not tested | not tested | not tested |

The two rows are empty because no Gemini key was available. The similarity threshold in the code (`MIN_SIMILARITY`) is therefore a placeholder, and search by meaning must stay off until it has been chosen from real vectors.

On `dev`, words only reached Recall@3 0.636 (14 of 22), MRR 0.583 and no false result. The gap between the two halves shows how rough 22 questions are: one question moves Recall@3 by 0.045.

Words only failed on these `test` questions:

- "budaya suku Batak", "makanan yang ditusuk dan dibakar", "kalau ditolak warga harus gimana": nothing shown.
- "harga tiket pesawat ke Bali": shows the Jakarta Old Town article, which mentions museum tickets.

Threshold choice for words, on `dev`: 0.35 was the lowest value without a false result.

| Threshold | Recall@3 | MRR | False results |
|---|---|---|---|
| 0.25 | 0.727 | 0.663 | 0.375 |
| 0.30 | 0.682 | 0.606 | 0.125 |
| **0.35** | 0.636 | 0.583 | 0 |
| 0.40 | 0.591 | 0.538 | 0 |

Full output: [results/2026-12-27-text-only.json](results/2026-12-27-text-only.json).

## Run it

Needs a migrated, empty PostgreSQL as `TEST_DATABASE_URL`. Everything happens in one transaction that is rolled back.

```bash
uv run --directory apps/api python -m scripts.evaluate_search                  # words, plus vectors when vectors.json exists
uv run --directory apps/api python -m scripts.evaluate_search --embed --choose # makes the vectors and prints the thresholds for dev
```

`--embed` sends the 30 sections and 60 questions to Gemini once (`GEMINI_API_KEY`) and stores the vectors in `vectors.json`, so later runs need no key. Then set `MIN_SIMILARITY` from the `dev` table, run again with `--write`, and update this page and `/cara-dibuat`.
