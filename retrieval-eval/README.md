# Retrieval evaluation: lexical vs semantic

A small, honest comparison of `local-hash-v1` with a semantic embedding model
on the same memories ([docs/embeddings.md](../docs/embeddings.md)).

- `queries.json`: 14 memories of one resident (English, Portuguese, two with no
  ASCII letters) and 12 queries with hand-written relevance labels. Several
  queries share no word with their relevant memories on purpose
  ("weather damage by the sea" → the storm memory), and two queries have no
  ASCII letters.
- `bilingual.json`: 48 memories (24 Portuguese, 24 English) and 40 queries in
  five groups of 8: same language, across languages, and queries that repeat
  words of their memory. Labels were written before any model was run.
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

## Results with a real model (2026-12-25)

`bge-m3` (MIT, 1024 dimensions) on the CPU with llama.cpp's `llama-server`,
against the lexical default. Python and Rust produced identical reports, kept
in [results/](results).

| Set | Model | Recall@3 | MRR |
|---|---|---|---|
| `queries.json` | `local-hash-v1` | 0.472 | 0.522 |
| `queries.json` | `bge-m3` | 1.000 | 0.958 |
| `bilingual.json` | `local-hash-v1` | 0.225 | 0.241 |
| `bilingual.json` | `bge-m3` | 0.975 | 0.969 |

Recall@3 per group of `bilingual.json` (query language to memory language):

| Model | pt-pt | en-en | pt-en | en-pt | shared words |
|---|---|---|---|---|---|
| `local-hash-v1` | 0.000 | 0.000 | 0.000 | 0.125 | 1.000 |
| `bge-m3` | 1.000 | 1.000 | 1.000 | 0.875 | 1.000 |

The lexical default finds a memory only when the query repeats its words.
`bge-m3` missed one query in the top 3: "injury while preparing seafood"
ranked the cut finger fourth. One text took about 19 ms with 8 threads, and
repeated and batched requests returned the same vectors on this machine.

To repeat it, with the model file in `$MODELS`:

```sh
# bge-m3-q8_0.gguf from huggingface.co/ggml-org/bge-m3-Q8_0-GGUF, SHA-256
# aa473d51f451a22f0fcf39ba3330c14bed38a385712b1113440f69df4047a173
docker run --rm -p 127.0.0.1:18181:8080 -v "$MODELS:/m:ro" \
  ghcr.io/ggml-org/llama.cpp@sha256:0bdbfe8a95b3dfb83830697b688eaf14dbd2ca890eab3eb88626d7d42e28d1e9 \
  -m /m/bge-m3-q8_0.gguf --embeddings --pooling cls -t 8 -ub 2048 -b 2048
ANGA_OPENAI_BASE_URL=http://127.0.0.1:18181/v1 ANGA_MODEL_TIMEOUT_SECONDS=60 make local
python3 retrieval-eval/evaluate.py --url http://127.0.0.1:8101 \
  --provider openai-compatible --model bge-m3 --dimension 1024 \
  --prefix eval-bge --queries retrieval-eval/bilingual.json
```

**`multilingual-e5-small` was not measured through Angá.** One community GGUF
conversion does not load in this llama.cpp, and another carries the wrong
tokenizer and turns most words into "unknown", so its scores were discarded.
The original ONNX model, run outside Angá, reached recall@3 0.847 on
`queries.json` and 0.750 on `bilingual.json`, with and without its
`query: ` / `passage: ` prefixes. It was weak from Portuguese to English
(0.125). The engines do not add such prefixes; `--query-prefix` and
`--memory-prefix` put them into the semantic run's texts for experiments.

These sets give every memory the same importance, emotion and age, so only
similarity decides. In a real run those weigh 60% of the score
([memory.md](../docs/memory.md)) and an important memory can come first for any
question.

Limits: both sets are small, the sentences are short and one author wrote both
the texts and the labels. The results compare these models on these sets; they
do not predict quality in long runs.

## Context budget (2026-12-27)

When a run limits the context of a reply
([models.md](../docs/models.md#context-budget)), are the memories needed for
the answer still in it? `long_memory.py` builds deterministic lives of about
300, 1,000 and 5,000 memories in Portuguese and English, each with 52 questions: an
old fact asked in other words, the same across languages, the newest version
of a fact that changed, what happened yesterday, and "how many times". Each
question was also asked and remembered before, up to 20 times.
`context_budget.py` applies the engine's own rules. A question is covered when
**all** the memories it needs are sent, or counted in a repeat.

Share of questions covered, with `bge-m3`:

| Memories | All of them (est. tokens) | Limit | Newest first | Search weights | Without grouping | `context-v1` |
|---|---|---|---|---|---|---|
| 300 | 25,299 | 1,000 | 0.115 | 0.205 | 0.885 | 0.955 |
| 300 | 25,299 | 2,000 | 0.173 | 0.365 | 1.000 | 1.000 |
| 300 | 25,299 | 4,000 | 0.269 | 0.660 | 1.000 | 1.000 |
| 1,000 | 80,590 | 1,000 | 0.071 | 0.179 | 0.385 | 0.891 |
| 1,000 | 80,590 | 2,000 | 0.154 | 0.353 | 0.929 | 1.000 |
| 1,000 | 80,590 | 4,000 | 0.154 | 0.628 | 1.000 | 1.000 |
| 5,000 | 401,064 | 1,000 | 0.090 | 0.154 | 0.006 | 0.846 |
| 5,000 | 401,064 | 2,000 | 0.154 | 0.346 | 0.013 | 1.000 |
| 5,000 | 401,064 | 4,000 | 0.154 | 0.429 | 0.699 | 1.000 |

`context-v1` with the default `local-hash-v1`:

| Memories | Limit 1,000 | Limit 2,000 | Limit 4,000 |
|---|---|---|---|
| 300 | 0.154 | 0.308 | 0.494 |
| 1,000 | 0.103 | 0.160 | 0.308 |
| 5,000 | 0.058 | 0.141 | 0.218 |

- Choosing by meaning decides the result. The lexical default is weak at any
  limit tested.
- The weights of memory search (40% similarity) are wrong for this job:
  importance, emotion and recency fill the space with unrelated memories.
- Remembered questions match a question better than its answer. Without
  grouping they filled the context.
- A first idea, dropping repeats, scored zero on "how many times". Sending one
  with its count keeps that answer.

Seeds 1 and 2 were used to choose the weights; the table uses seeds 11, 12 and
13. Data per kind of question is in
[results/context-budget.json](results/context-budget.json).

Limits: texts come from templates by one author, so real lives will be harder.
Coverage is not answer quality: see the next section.

```sh
# with the bge-m3 server above
uv run --project engines/python python retrieval-eval/context_budget.py \
  --embeddings-url http://127.0.0.1:18181/v1
```

## Answers of a chat model (2026-12-28)

Having the right memories is not answering right. `answers.py` sends the
prompt the engines build to a local model and grades each answer with
expressions written before any run. Qwen3.5-9B (Apache-2.0, Q4_K_M, reasoning
off, temperature 0), seed 11, 52 questions per row, limit of 2,000 estimated
tokens:

| Memories | Context | Right | Outdated | Wrong | "I don't know" | Mean input tokens |
|---|---|---|---|---|---|---|
| 300 | none | 0% | 0% | 0% | 100% | 155 |
| 300 | newest first | 23% | 2% | 23% | 52% | 1,291 |
| 300 | everything | 79% | 8% | 13% | 0% | 17,002 |
| 300 | **`context-v1`** | **94%** | 2% | 4% | 0% | 1,283 |
| 5,000 | `context-v1` | 81% | 6% | 12% | 2% | 1,322 |

- With 300 memories, `context-v1` was right in 9 questions where sending
  everything was not, and the opposite happened once (exact sign test,
  p = 0.02). Four of the nine are "how often" questions, where `times` gives
  the count and the full list leaves the model to count.
- Coverage at this limit was complete in the measurement above, so what is
  left looks like reading errors: an older version of a fact, the wrong day
  for "yesterday", or, with 5,000 memories, "20 times", which is the count of
  the repeated question and not of the event.
- The model often filled `loan_belief` with a loan nobody asked about: in 22
  of 48 unrelated questions with `context-v1`, 10 with everything and 3 with
  the newest. The engine records that field in the dialogue and does not turn
  it into a belief.
- 2 of the 260 answers would be refused by the engine as invalid.

Limits: one small model, one seed and template sentences. The rows compare
ways to fill the context; they do not grade Angá. All answers are in
[results/answers-qwen3.5-9b.jsonl](results/answers-qwen3.5-9b.jsonl).

### Presenting the memories better: `context-v2`

`context-v2` chooses memories the same way and changes how they are read: each
one says `days_ago`, copies of the question are left out, and the system
message explains `days_ago`, `times`, memories that disagree and when to fill
`loan_belief`. The text was tuned on seed 21 only. Seeds 31, 32 and 33 were
then answered once by each version, 156 questions per row:

| Memories | `context-v1` | `context-v2` | Only v1 right | Only v2 right | p (exact sign test) |
|---|---|---|---|---|---|
| 300 | 94% | 91% | 7 | 3 | 0.34 |
| 1,000 | 76% | 93% | 5 | 31 | 0.00001 |
| 5,000 | 79% | 94% | 7 | 29 | 0.0003 |

| Question | `context-v1` | `context-v2` |
|---|---|---|
| old fact | 105/108 | 104/108 |
| asked in the other language | 106/108 | 106/108 |
| fact that changed | 85/108 | 82/108 |
| how many times | 45/72 | 72/72 |
| yesterday | 48/72 | 69/72 |

- The gain is all in counts and dates. **Facts that changed did not improve**:
  the model still often answers with an old home, job or debt, although it is
  told that the smaller `days_ago` is true now. With 300 memories there is no
  gain, and the small drop is within chance.
- A loan nobody asked about fell from 138 to 10 of 432 unrelated answers.
- Answers the engine would refuse fell from 16 to 4 of 468.
- The input did not grow: 1,245 to 1,280 tokens on average.

All answers are in
[results/answers-qwen3.5-9b-v2.jsonl](results/answers-qwen3.5-9b-v2.jsonl).

Marking replaced memories with `outdated: true` was tried next, on seeds 41 to
43, and **did not help**: 85 of 108 right about facts that changed, against 87
without it. It was not adopted
([superseded-facts.md](../docs/superseded-facts.md)). On those lives
`context-v2` was right in 442 of the 468 questions of the kinds above (94%),
and in 34 of 108 new questions about the value just before the current one.

### Repeating it

With the `bge-m3` server above and
`Qwen3.5-9B-Q4_K_M.gguf` from `unsloth/Qwen3.5-9B-GGUF` (SHA-256
`03b74727a860a56338e042c4420bb3f04b2fec5734175f4cb9fa853daf52b7e8`):

```sh
llama-server -m Qwen3.5-9B-Q4_K_M.gguf --port 18182 -c 32768 -np 1 --reasoning-budget 0
uv run --project engines/python python retrieval-eval/answers.py \
  --chat-url http://127.0.0.1:18182/v1 --embeddings-url http://127.0.0.1:18181/v1 \
  --cells 300:context-v2 1000:context-v2 5000:context-v2 --seeds 31 32 33 \
  --out answers.jsonl
```

The `context-v1` rows and the first table need the code of commit `626f225`.

## A long life in a real run (2027-01-02)

The lives above are written straight into the prompt, with the same sentences
every time. `long_run.py` lets a 60-day town pass in the Python engine instead:
loans, hires, sales, moves, rumors and 19 conversations whose answers become
memories. Noemi ends with about 410 memories and answers 44 questions (22 in
two languages) on the last day. Same chat and embedding models, seeds 1 to 3,
132 questions per row:

| Limit | Speaker in the text | Right | Saw or did it | Was told | Refused | Memories sent |
|---|---|---|---|---|---|---|
| 2,000 | no (engine today) | 92 | 88/96 | **4/36** | 0 | 12 |
| 4,000 | no | 94 | 85/96 | 9/36 | 2 | 33 |
| 8,000 | no | 88 | 78/96 | 10/36 | 4 | 73 |
| 2,000 | yes | 108 | 90/96 | 18/36 | 1 | 12 |
| 4,000 | yes | **112** | 86/96 | **26/36** | 2 | 33 |
| 8,000 | yes | 97 | 76/96 | 21/36 | 7 | 72 |

- **A resident does not know who said what.** A message becomes a memory with
  its text only: "They took me on at the ferry", from nobody. Writing "Tomas
  told me:" in front gained 16 answers at 2,000 and lost none
  (exact sign test, p = 0.00003).
- **4,000 is not proven better than 2,000** once the speaker is named, and
  8,000 is worse (2 gained, 17 lost): this model gets lost in the longer list.
- **Valid answers are refused for their wrapping.** With every memory (seed 1,
  23,500 tokens, about 25 s per answer), 23 of 44 answers were refused, 14 were
  right and 7 wrong. In another run without a limit, 13 of 15
  answers looked at came inside a Markdown code block, which the engine rejects
  with `502`; in an automatic conversation that rolls the whole tick back.
- **Her own earlier answers did no measurable harm**: 92 right with the 19
  conversations and 93 without them. She does repeat an old "I don't know".
- Loan memories say "on day 185" for tick 185, which was day 46.

Limits: one town, one resident, one small model, the Python engine only. The
story is the same in every seed; the routine around it and the early questions
change. Answers are graded by expressions, and a sample was read by hand. All
rows are in [results/long-run-qwen3.5-9b.jsonl](results/long-run-qwen3.5-9b.jsonl).
The command is at the top of `long_run.py`.

## Result with the fake provider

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
MRR is expected from 8 hashed dimensions.
