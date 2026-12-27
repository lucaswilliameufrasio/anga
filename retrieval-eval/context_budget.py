"""Does a small context still hold what a resident needs to answer?

Runs the engine's own rules (`anga_python.context_budget`) over the synthetic
lives of long_memory.py and compares ways to choose memories under one limit.
No chat model is called: a question counts as covered when every memory it
needs is in the context. Usage, with an OpenAI-compatible embedding server:

    uv run --project engines/python python retrieval-eval/context_budget.py \
        --embeddings-url http://127.0.0.1:18181/v1 --model bge-m3 --dimension 1024

Strategies: `recent` (newest first), `search` (the weights of memory search),
`context-v1` (what a reply uses) and `no-grouping` (context-v1 sending each
repeat). See retrieval-eval/README.md.
"""

import argparse
import json
import math
import sys
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

from anga_python import context_budget, embedding_models
from anga_python.embedding import embed

sys.path.insert(0, str(Path(__file__).resolve().parent))
from long_memory import TICKS_PER_DAY, build

# Bytes kept for the system message, the question and the rest of the context.
FIXED_BYTES = 1000
SEARCH = {"similarity": 0.40, "importance": 0.25, "recency": 0.20, "affect": 0.15}


def unit(vector: list[int]) -> list[float]:
    length = math.sqrt(sum(value * value for value in vector))
    return [value / length for value in vector]


def semantic(texts: list[str], url: str, model: str, dimension: int) -> dict:
    vectors = {}
    unique = sorted(set(texts))
    for start in range(0, len(unique), 64):
        chunk = unique[start : start + 64]
        body = json.dumps({"model": model, "input": chunk, "encoding_format": "float"})
        request = Request(
            url + "/embeddings",
            data=body.encode(),
            headers={"Content-Type": "application/json"},
        )
        with build_opener(ProxyHandler({})).open(request, timeout=300) as response:
            found = embedding_models.parse_provider_response(
                json.load(response), len(chunk), dimension
            )
        if found is None:
            raise SystemExit("the embedding server returned an invalid response")
        vectors.update((text, unit(v)) for text, v in zip(chunk, found, strict=True))
    return vectors


def lexical(texts: list[str]) -> dict:
    vectors = {text: embed(text) for text in set(texts)}
    return {text: unit(v) if v is not None else None for text, v in vectors.items()}


def view(item: dict) -> dict:
    return {
        "memory_id": item["id"],
        "kind": "episodic",
        "source": "direct",
        "text": item["text"],
        "evidence": ["ev-" + item["id"]],
        "created_tick": item["tick"],
        "pinned": False,
    }


def covered(question: dict, sent: list[dict], ids: dict[str, list[str]]) -> bool:
    found: set[str] = set()
    for memory in sent:
        if "times" in memory:
            found.update(ids[memory["text"]])
        else:
            found.add(memory["memory_id"])
    return found.issuperset(question["needed"])


def evaluate(life: dict, vectors: dict, limits: list[int]) -> dict:
    memories = life["memories"]
    views = [view(item) for item in memories]
    ids: dict[str, list[str]] = {}
    for item in memories:
        ids.setdefault(item["text"], []).append(item["id"])
    results: dict = {}
    for question in life["questions"]:
        asked = vectors[question["text"]]
        scores: dict[str, list[float]] = {"recent": [], "search": [], "context-v1": []}
        for item in memories:
            stored = vectors[item["text"]]
            distance = None
            if asked is not None and stored is not None:
                distance = 1.0 - math.sumprod(asked, stored)
            age = life["now"] - item["tick"]
            value = context_budget.score(distance, age, TICKS_PER_DAY)
            similarity = 0.0 if distance is None else 1.0 - distance / 2.0
            scores["context-v1"].append(value)
            scores["recent"].append(float(item["tick"]))
            scores["search"].append(
                SEARCH["similarity"] * similarity
                + SEARCH["importance"] * item["importance"]
                + SEARCH["recency"] * 2.0 ** (-(age / TICKS_PER_DAY) / 3.0)
                + SEARCH["affect"] * item["affect"]
            )
        for name in ("recent", "search", "no-grouping", "context-v1"):
            values = scores["context-v1" if name == "no-grouping" else name]
            # Pinned memories are never grouped, so pinning all of them turns
            # grouping off and keeps the order.
            candidates = [
                {
                    "memory": memory,
                    "score": value,
                    "pinned": name != "context-v1",
                    "required": False,
                }
                for memory, value in zip(views, values, strict=True)
            ]
            for limit in limits:
                available = limit * context_budget.BYTES_PER_TOKEN - FIXED_BYTES
                sent, _ = context_budget.select(candidates, available)
                kinds = results.setdefault(limit, {}).setdefault(name, {})
                kinds.setdefault(question["kind"], []).append(
                    covered(question, sent, ids)
                )
    return results


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--embeddings-url")
    parser.add_argument("--model", default="bge-m3")
    parser.add_argument("--dimension", type=int, default=1024)
    parser.add_argument("--sizes", type=int, nargs="+", default=[300, 1000, 5000])
    parser.add_argument("--limits", type=int, nargs="+", default=[1000, 2000, 4000])
    # Seeds 1 and 2 chose the weights; the reported ones were not used for that.
    parser.add_argument("--seeds", type=int, nargs="+", default=[11, 12, 13])
    args = parser.parse_args()
    report: dict = {"seeds": args.seeds, "models": {}}
    names = ["local-hash-v1"] + ([args.model] if args.embeddings_url else [])
    for name in names:
        sizes = {}
        for size in args.sizes:
            merged: dict = {}
            full = []
            for seed in args.seeds:
                life = build(size, seed)
                texts = [item["text"] for item in life["memories"] + life["questions"]]
                if name == "local-hash-v1":
                    vectors = lexical(texts)
                else:
                    vectors = semantic(
                        texts, args.embeddings_url, args.model, args.dimension
                    )
                total = sum(
                    context_budget.json_size(view(item)) + 1
                    for item in life["memories"]
                )
                full.append(context_budget.estimate_tokens(total + FIXED_BYTES))
                for limit, strategies in evaluate(life, vectors, args.limits).items():
                    for strategy, kinds in strategies.items():
                        for kind, hits in kinds.items():
                            merged.setdefault(limit, {}).setdefault(
                                strategy, {}
                            ).setdefault(kind, []).extend(hits)
            sizes[size] = {
                "everything_estimated_tokens": round(sum(full) / len(full)),
                "limits": {
                    limit: {
                        strategy: {
                            "covered": round(
                                sum(map(sum, kinds.values()))
                                / sum(map(len, kinds.values())),
                                3,
                            ),
                            **{
                                kind: round(sum(hits) / len(hits), 3)
                                for kind, hits in kinds.items()
                            },
                        }
                        for strategy, kinds in strategies.items()
                    }
                    for limit, strategies in merged.items()
                },
            }
        report["models"][name] = sizes
    json.dump(report, sys.stdout, indent=2)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
