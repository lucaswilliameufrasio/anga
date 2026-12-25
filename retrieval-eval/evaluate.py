"""Compare lexical (local-hash-v1) and semantic retrieval on a fixed query set.

Usage (against a running engine; standard library only):

    python3 retrieval-eval/evaluate.py --url http://127.0.0.1:8101 \
        --provider ollama --model nomic-embed-text --dimension 768 \
        [--mode record --cassette eval-1] [--prefix eval]

The script creates two runs of the query set's scenario, one per model, writes
the same memories into both through the HTTP API, asks every query with
`top_k` and prints one JSON report: per model, how many memories and queries
the model could embed, recall at `cutoff`, and mean reciprocal rank. A memory
or query the model rejects counts as not retrievable / a miss. Results depend
entirely on the provider: with the test suite's fake server the numbers only
prove the plumbing, not retrieval quality. See retrieval-eval/README.md.
"""

import argparse
import json
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

HERE = Path(__file__).resolve().parent


def post(url: str, path: str, payload: dict) -> tuple[int, object]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = Request(
        url + path, data=body, headers={"Content-Type": "application/json"}
    )
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=120) as response:
            return response.status, json.load(response)
    except HTTPError as exc:
        return exc.code, None


def require(status: int, result: object, what: str) -> object:
    if status != 200:
        raise SystemExit(f"{what}: HTTP {status}")
    return result


def seed(
    url: str, run_id: str, data: dict, embedding: dict | None, prefix: str = ""
) -> tuple[list[str], str]:
    payload = {
        "version": 1,
        "run_id": run_id,
        "scenario": data["scenario"],
        "branch": data["branch"],
    }
    if embedding is not None:
        payload["embedding"] = embedding
    require(*post(url, "/runs", payload), f"create {run_id}")
    status, view = post(
        url, f"/runs/{run_id}/embeddings/query", {"version": 1, "run_id": run_id}
    )
    model = require(status, view, "embedding query")["embedding_model"]  # type: ignore[index]
    agent = data["agent_id"]
    rejected = []
    for index, memory in enumerate(data["memories"], start=1):
        event_id = f"eval-e{index:02d}"
        perception = {
            "version": 1,
            "run_id": run_id,
            "agent_id": agent,
            "event_id": event_id,
            "tick": 1,
            "source": "direct",
            "text": memory["text"],
        }
        require(*post(url, f"/runs/{run_id}/perceptions", perception), "perception")
        status, _ = post(
            url,
            f"/runs/{run_id}/memories",
            {
                "version": 1,
                "run_id": run_id,
                "memory_id": memory["id"],
                "agent_id": agent,
                "kind": "episodic",
                "text": prefix + memory["text"],
                "source": "direct",
                "evidence": [event_id],
                "importance": 0.5,
                "affect": 0.5,
                "created_tick": 1,
                "pinned": False,
            },
        )
        if status == 422:
            rejected.append(memory["id"])
        else:
            require(status, None, f"memory {memory['id']}")
    return rejected, model


def summary(items: list[dict], cutoff: int) -> dict:
    ranks = [item["first_relevant_rank"] for item in items]
    recall = sum(item["hits_at_cutoff"] / item["relevant"] for item in items)
    return {
        f"recall_at_{cutoff}": round(recall / len(items), 6),
        "mrr": round(sum(1 / rank for rank in ranks if rank) / len(items), 6),
    }


def score(
    url: str, run_id: str, data: dict, rejected: list[str], prefix: str = ""
) -> dict:
    cutoff = data["cutoff"]
    per_query = []
    for query in data["queries"]:
        status, result = post(
            url,
            f"/runs/{run_id}/memories/retrieve",
            {
                "version": 1,
                "run_id": run_id,
                "agent_id": data["agent_id"],
                "tick": data["tick"],
                "query": prefix + query["text"],
                "top_k": data["top_k"],
            },
        )
        if status == 422:
            ranked = None
        else:
            ranked = [
                item["memory_id"]
                for item in require(status, result, "retrieve")["memories"]
            ]  # type: ignore[index]
        relevant = set(query["relevant"])
        hits = 0 if ranked is None else len(relevant.intersection(ranked[:cutoff]))
        rank = None
        for position, memory_id in enumerate(ranked or [], start=1):
            if memory_id in relevant:
                rank = position
                break
        per_query.append(
            {
                "id": query["id"],
                "query_embedded": ranked is not None,
                "top": (ranked or [])[:cutoff],
                "hits_at_cutoff": hits,
                "relevant": len(relevant),
                "first_relevant_rank": rank,
            }
        )
    groups: dict[str, list[dict]] = {}
    for query, item in zip(data["queries"], per_query, strict=True):
        if "group" in query:
            groups.setdefault(query["group"], []).append(item)
    return {
        "memories_indexed": len(data["memories"]) - len(rejected),
        "memories_rejected": rejected,
        "queries_rejected": [
            item["id"] for item in per_query if not item["query_embedded"]
        ],
        **summary(per_query, cutoff),
        "groups": {name: summary(items, cutoff) for name, items in groups.items()},
        "per_query": per_query,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument(
        "--provider", required=True, choices=["openai-compatible", "ollama"]
    )
    parser.add_argument("--model", required=True)
    parser.add_argument("--dimension", required=True, type=int)
    parser.add_argument("--mode", default="live", choices=["live", "record", "replay"])
    parser.add_argument("--cassette", default=None)
    parser.add_argument("--prefix", default="eval")
    parser.add_argument("--queries", default=str(HERE / "queries.json"))
    # Some models (E5) expect task prefixes. The engines do not add them, so
    # they are put into the texts of the semantic run only.
    parser.add_argument("--memory-prefix", default="")
    parser.add_argument("--query-prefix", default="")
    args = parser.parse_args()
    data = json.loads(Path(args.queries).read_text(encoding="utf-8"))
    semantic = {
        "provider": args.provider,
        "model": args.model,
        "dimension": args.dimension,
        "mode": args.mode,
        "cassette_id": args.cassette,
    }
    report = {
        "queries": len(data["queries"]),
        "memories": len(data["memories"]),
        "cutoff": data["cutoff"],
        "models": {},
        "note": "Quality depends on the provider. Against a fake server this only proves the plumbing.",
    }
    for suffix, embedding in (("lexical", None), ("semantic", semantic)):
        run_id = f"{args.prefix}-{suffix}"
        prefixes = ("", "")
        if embedding is not None:
            prefixes = (args.memory_prefix, args.query_prefix)
        rejected, model = seed(args.url, run_id, data, embedding, prefixes[0])
        report["models"][model] = score(args.url, run_id, data, rejected, prefixes[1])
    json.dump(report, sys.stdout, ensure_ascii=False, sort_keys=True, indent=2)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
