# Retrieval evaluation: lexical vs semantic

A small, honest comparison of `local-hash-v1` with a semantic embedding model
on the same memories ([docs/embeddings.md](../docs/embeddings.md)).

- `queries.json`: 14 memories of one resident (English, Portuguese, two with no
  ASCII letters) and 12 queries with hand-written relevance labels. Several
  queries share no word with their relevant memories on purpose
  ("weather damage by the sea" → the storm memory), and two queries have no
  ASCII letters.
- `evaluate.py`: standard library only. Creates two runs of the set's
  scenario (one per model), writes the memories through `POST /memories`,
  asks every query with `top_k` 10 and prints, per model, the memories and
  queries the model rejected, recall at 3 and mean reciprocal rank (MRR).
  A rejected memory cannot be found; a rejected query scores zero.

```sh
make local   # or any running engine
python3 retrieval-eval/evaluate.py --url http://127.0.0.1:8101 \
  --provider ollama --model nomic-embed-text --dimension 768 --prefix eval-ollama
```

Running it against a real model requires that model to be available to the
engine (for Ollama: pulled by you beforehand); the script and the engines
never download one. Use `--mode record --cassette ID` to keep the vectors
and `--mode replay` to repeat the run offline.

## Result in this repository (fake provider only)

`make test` runs the script against both engines with the suite's fake
OpenAI-compatible server and checks that both engines produce the same
report. The fake "model" hashes Unicode words into 8 numbers; it has no
notion of meaning. Its result:

| Model | Memories indexed | Queries rejected | Recall@3 | MRR |
|---|---|---|---|---|
| `local-hash-v1` | 12 of 14 | 2 (`q08`, `q11`) | 0.472222 | 0.521528 |
| `openai-compatible:fake-embed:8` | 14 of 14 | 0 | 0.472222 | 0.339352 |

This proves the plumbing only: the semantic path accepts every memory and
query (including text with no ASCII letters), and both engines rank
identically. It says nothing about retrieval quality, and the fake's lower
MRR is expected from 8 hashed dimensions. No real semantic model has been
evaluated here.
