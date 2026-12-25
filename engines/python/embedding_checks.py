"""Integration checks for optional semantic embedding models (docs/memory.md).

Imported by local.py. `FakeEmbeddings` answers `/v1/embeddings` inside the
suite's fake OpenAI-compatible server (loopback only, no real provider). The
checks run the same sequence on both engines and compare the results.
"""

import hashlib
import json
import math
import re
import subprocess
import sys
import threading
from pathlib import Path

import psycopg

from anga_python import embedding_models, portable
from dist_checks import create_database
from subsystem_checks.client import advance, canonical, post

ROOT = Path(__file__).resolve().parents[2]
SEMANTIC = {
    "provider": "openai-compatible",
    "model": "fake-embed",
    "dimension": 8,
    "mode": "record",
    "cassette_id": "emb-cassette",
}
KEY = "openai-compatible:fake-embed:8"
LEXICAL = "local-hash-v1"
JAPANESE = "市場で魚を買った"


class FakeEmbeddings:
    """Deterministic fake vectors: a hash of Unicode word tokens.

    Not semantic at all: similar texts only score alike when they share words.
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.requests = []
        self.down = False
        self.flaky_failures = 0

    def vector(self, text, dimension):
        values = [0.0] * dimension
        for token in re.findall(r"\w+", text.lower()):
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            for index in range(dimension):
                values[index] += digest[index] / 127.5 - 1.0
        norm = math.sqrt(sum(value * value for value in values)) or 1.0
        return [value / norm for value in values]

    def count(self, model=None):
        with self.lock:
            return sum(1 for item in self.requests if model in (None, item["model"]))

    def serve(self, handler, raw):
        try:
            body = json.loads(raw.decode("utf-8"))
            model = str(body["model"])
            texts = body["input"]
            texts = [texts] if isinstance(texts, str) else list(texts)
        except ValueError, KeyError, TypeError:
            handler.send_json(400, {"error": {"message": "invalid request"}})
            return
        with self.lock:
            self.requests.append(
                {"model": model, "inputs": texts, "path": handler.path}
            )
            fail = self.down
            if model == "flaky-embed" and self.flaky_failures > 0:
                self.flaky_failures -= 1
                fail = True
        if fail:
            handler.send_json(503, {"error": {"message": "transient"}})
            return
        dimension = 9 if model == "wide-embed" else 8
        data = [
            {
                "object": "embedding",
                "index": index,
                "embedding": self.vector(text, dimension),
            }
            for index, text in enumerate(texts)
        ]
        tokens = sum(len(text) for text in texts)
        handler.send_json(
            200,
            {
                "object": "list",
                "data": data,
                "model": model,
                "usage": {"prompt_tokens": tokens, "total_tokens": tokens},
            },
        )


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def create(url, run_id, embedding=None, expected=200, branch="receipt"):
    payload = {
        "version": 1,
        "run_id": run_id,
        "scenario": "forgotten-debt",
        "branch": branch,
    }
    if embedding is not None:
        payload["embedding"] = embedding
    return post(url, "/runs", payload, expected)


def models(url, run_id, expected=200):
    return post(
        url,
        f"/runs/{run_id}/embeddings/query",
        {"version": 1, "run_id": run_id},
        expected,
    )


def backfill(url, run_id, embedding, limit=None, expected=200):
    payload = {"version": 1, "run_id": run_id, "embedding": embedding}
    if limit is not None:
        payload["limit"] = limit
    return post(url, f"/runs/{run_id}/embeddings/backfill", payload, expected)


def retrieve(url, run_id, agent, query, tick=10, model=None, expected=200):
    payload = {
        "version": 1,
        "run_id": run_id,
        "agent_id": agent,
        "tick": tick,
        "query": query,
        "top_k": 10,
    }
    if model is not None:
        payload["embedding_model"] = model
    return post(url, f"/runs/{run_id}/memories/retrieve", payload, expected)


def add_memory(url, run_id, memory_id, agent, text, expected=200):
    event_id = f"ev-{memory_id}"
    post(
        url,
        f"/runs/{run_id}/perceptions",
        {
            "version": 1,
            "run_id": run_id,
            "agent_id": agent,
            "event_id": event_id,
            "tick": 1,
            "source": "direct",
            "text": "seen",
        },
    )
    return post(
        url,
        f"/runs/{run_id}/memories",
        {
            "version": 1,
            "run_id": run_id,
            "memory_id": memory_id,
            "agent_id": agent,
            "kind": "episodic",
            "text": text,
            "source": "direct",
            "evidence": [event_id],
            "importance": 0.5,
            "affect": 0.2,
            "created_tick": 1,
            "pinned": False,
        },
        expected,
    )


def vectors(db, run_id):
    with psycopg.connect(db) as conn:
        rows = conn.execute(
            "SELECT memory_id, embedding_model, embedding::text FROM memory_embeddings "
            "WHERE run_id=%s ORDER BY memory_id, embedding_model",
            (run_id,),
        ).fetchall()
    return [list(row) for row in rows]


def verify_fixture():
    fixture = json.loads(
        (ROOT / "packages/fixtures/embedding-quantization.json").read_text()
    )
    for case in fixture["scalars"]:
        check(embedding_models.quantize(float(case["input"])) == case["expected"], case)
    for case in fixture["vectors"]:
        result = embedding_models.quantize_vector(case["input"], case["dimension"])
        check(result == case["expected"], case)
    for case in fixture["digests"]:
        config = {**case, "mode": "live", "cassette_id": None}
        check(
            embedding_models.request_digest(config, case["text"]) == case["digest"],
            case,
        )
        check(embedding_models.model_key(config) == case["model_key"], case)
    print("python: embedding quantization fixture OK")


def verify_validation(url):
    bad = [
        {"provider": LEXICAL, "model": LEXICAL, "dimension": 8},
        {"provider": "openai-compatible", "model": LEXICAL, "dimension": 8},
        {**SEMANTIC, "mode": "live"},
        {**SEMANTIC, "cassette_id": None},
        {**SEMANTIC, "provider": "paid-cloud"},
        {**SEMANTIC, "dimension": 0},
        {**SEMANTIC, "dimension": 4097},
        {**SEMANTIC, "dimension": 8.0},
        {**SEMANTIC, "extra": 1},
        {**SEMANTIC, "model": ""},
    ]
    for config in bad:
        create(url, "emb-bad", config, expected=422)
    explicit = {"provider": LEXICAL, "model": LEXICAL, "dimension": 32}
    create(url, "emb-lex", explicit)
    create(url, "emb-lex")
    check(models(url, "emb-lex")["embedding_model"] == LEXICAL, "explicit lexical")
    create(url, "emb-lex", SEMANTIC, expected=409)
    models(url, "missing-run", expected=404)
    post(url, "/runs/emb-lex/embeddings/query", {"version": 1, "run_id": "x"}, 409)
    retrieve(url, "emb-lex", "maria", "debt", model=KEY, expected=404)
    retrieve(url, "emb-lex", "maria", "debt", model="bad key", expected=422)
    backfill(url, "emb-lex", SEMANTIC, limit=0, expected=422)
    backfill(url, "missing-run", SEMANTIC, expected=404)
    backfill(url, "emb-lex", {**explicit, "dimension": 8}, expected=422)
    add_memory(url, "emb-lex", "lex-ja", "maria", JAPANESE, expected=422)
    retrieve(url, "emb-lex", "maria", JAPANESE, expected=422)


def verify_engine(url, db, fake):
    """One engine's full sequence; returns comparable results."""
    out = {}
    verify_validation(url)
    out["create"] = create(url, "emb-rec", SEMANTIC)
    check(create(url, "emb-rec", SEMANTIC) == out["create"], "idempotent create")
    create(url, "emb-rec", {**SEMANTIC, "dimension": 16}, expected=409)
    create(url, "emb-rec", expected=409)
    before = fake.count()
    advance(url, "emb-rec", 10)
    requests = fake.requests[before:]
    with psycopg.connect(db) as conn:
        texts = conn.execute(
            "SELECT count(DISTINCT text), count(DISTINCT created_tick), count(*) "
            "FROM memories WHERE run_id='emb-rec'"
        ).fetchone() or (0, 0, 0)
    check(texts[2] > 0, "semantic run wrote memories")
    check(
        len(requests) <= texts[1], f"one batched request per tick at most: {requests}"
    )
    check(
        sum(len(item["inputs"]) for item in requests) == texts[0], "texts embedded once"
    )
    check(
        max(len(item["inputs"]) for item in requests) > 1, "a tick batches its memories"
    )
    check({item["path"] for item in requests} == {"/v1/embeddings"}, "embeddings path")
    out["models_after_ticks"] = models(url, "emb-rec")
    check(
        out["models_after_ticks"]["models"][0]["missing"] == 0, "every memory embedded"
    )
    out["retrieve"] = retrieve(url, "emb-rec", "carlos", "Did Joao repay the loan?")
    check(
        out["retrieve"]["embedding_model"] == KEY and out["retrieve"]["memories"],
        "ranked",
    )
    retrieve(url, "emb-rec", "carlos", "debt", model=LEXICAL, expected=404)

    # Text the lexical model rejects works with the semantic one.
    out["japanese"] = add_memory(url, "emb-rec", "rec-ja", "maria", JAPANESE)
    check(out["japanese"]["embedding_model"] == KEY, "semantic non-ASCII memory")
    out["japanese_query"] = retrieve(url, "emb-rec", "maria", "魚を買った")

    # Resumable backfill of local-hash-v1; maria's Japanese memory cannot join it.
    first = backfill(
        url, "emb-rec", {"provider": LEXICAL, "model": LEXICAL, "dimension": 32}, 2
    )
    check(first["embedded"] == 2 and not first["complete"], f"partial backfill {first}")
    check(first["unembeddable"] == ["rec-ja"], "unembeddable reported")
    retrieve(url, "emb-rec", "carlos", "debt", model=LEXICAL, expected=409)
    steps = [first]
    while not steps[-1]["complete"]:
        steps.append(
            backfill(
                url,
                "emb-rec",
                {"provider": LEXICAL, "model": LEXICAL, "dimension": 32},
                2,
            )
        )
    again = backfill(
        url, "emb-rec", {"provider": LEXICAL, "model": LEXICAL, "dimension": 32}
    )
    check(again["embedded"] == 0 and again["complete"], "backfill is idempotent")
    out["backfill"] = steps + [again]
    backfill(
        url,
        "emb-rec",
        {
            "provider": LEXICAL,
            "model": LEXICAL,
            "dimension": 32,
            "mode": "record",
            "cassette_id": "x",
        },
        expected=422,
    )
    backfill(
        url, "emb-rec", {**SEMANTIC, "mode": "live", "cassette_id": None}, expected=409
    )
    out["lexical_retrieve"] = retrieve(
        url, "emb-rec", "carlos", "Did Joao repay the loan?", model=LEXICAL
    )
    check(
        out["lexical_retrieve"]["embedding_model"] == LEXICAL, "lexical after backfill"
    )
    retrieve(url, "emb-rec", "maria", "debt", model=LEXICAL, expected=409)
    out["models_after_backfill"] = models(url, "emb-rec")

    # Replay reproduces the vectors offline with no HTTP call.
    replay = {**SEMANTIC, "mode": "replay"}
    create(url, "emb-rep", replay)
    before = fake.count()
    advance(url, "emb-rep", 10)
    out["replay_query"] = retrieve(url, "emb-rep", "carlos", "Did Joao repay the loan?")
    check(fake.count() == before, "replay made no HTTP call")
    recorded = [
        row for row in vectors(db, "emb-rec") if row[1] == KEY and row[0] != "rec-ja"
    ]
    check(vectors(db, "emb-rep") == recorded, "replay stores the recorded vectors")
    ranked = [
        [item["memory_id"], item["score"]] for item in out["replay_query"]["memories"]
    ]
    check(
        ranked
        == [[item["memory_id"], item["score"]] for item in out["retrieve"]["memories"]],
        "replay ranking",
    )
    retrieve(url, "emb-rep", "carlos", "a query nobody recorded", expected=404)

    # Forks inherit the model, the registered backfill model and the vectors.
    post(
        url,
        "/runs/emb-rec/fork",
        {"version": 1, "run_id": "emb-rec", "fork_run_id": "emb-fork", "tick": 10},
    )
    out["fork_models"] = models(url, "emb-fork")
    parent = {(row[0], row[1]): row[2] for row in vectors(db, "emb-rec")}
    forked = vectors(db, "emb-fork")
    check(
        forked and all(parent[(row[0], row[1])] == row[2] for row in forked),
        "fork vectors",
    )
    check(out["fork_models"]["embedding_model"] == KEY, "fork inherits model")

    # A provider failure inside a tick rolls the whole tick back; retry works.
    create(url, "emb-fail", {**SEMANTIC, "mode": "live", "cassette_id": None})
    advance(url, "emb-fail", 5)
    with psycopg.connect(db) as conn:
        count_before = conn.execute(
            "SELECT count(*) FROM memories WHERE run_id='emb-fail'"
        ).fetchone()
    fake.down = True
    try:
        advance(url, "emb-fail", 6, expected=502)
    finally:
        fake.down = False
    state = post(url, "/runs/emb-fail/state", {"version": 1, "run_id": "emb-fail"})
    with psycopg.connect(db) as conn:
        count_after = conn.execute(
            "SELECT count(*) FROM memories WHERE run_id='emb-fail'"
        ).fetchone()
    check(
        state["current_tick"] == 5 and count_before == count_after,
        "failed tick rolled back",
    )
    advance(url, "emb-fail", 6)
    out["fail_models"] = models(url, "emb-fail")
    check(
        out["fail_models"]["models"][0]["missing"] == 0, "retried tick fully embedded"
    )

    # Transient 503 is retried; a wrong dimension is a 502; Ollama wire works.
    fake.flaky_failures = 1
    create(
        url,
        "emb-flaky",
        {**SEMANTIC, "model": "flaky-embed", "mode": "live", "cassette_id": None},
    )
    advance(url, "emb-flaky", 2)
    check(fake.flaky_failures == 0, "flaky failure served")
    create(
        url,
        "emb-wide",
        {**SEMANTIC, "model": "wide-embed", "mode": "live", "cassette_id": None},
    )
    advance(url, "emb-wide", 1, expected=502)
    create(
        url,
        "emb-ollama",
        {**SEMANTIC, "provider": "ollama", "mode": "live", "cassette_id": None},
    )
    advance(url, "emb-ollama", 2)
    out["ollama_models"] = models(url, "emb-ollama")

    # Stale backfill after new memories: explicit 409 until backfill resumes.
    advance(url, "emb-fork", 10)
    add_memory(
        url, "emb-fork", "fork-late", "carlos", "Carlos counted the coins again."
    )
    retrieve(url, "emb-fork", "carlos", "coins", model=LEXICAL, expected=409)
    out["fork_backfill"] = backfill(
        url, "emb-fork", {"provider": LEXICAL, "model": LEXICAL, "dimension": 32}
    )
    retrieve(url, "emb-fork", "carlos", "coins", model=LEXICAL)
    out["vectors"] = {
        run: vectors(db, run) for run in ("emb-rec", "emb-rep", "emb-fork", "emb-fail")
    }
    return out


def verify_evaluation(url, engine):
    done = subprocess.run(
        [
            sys.executable,
            str(ROOT / "retrieval-eval/evaluate.py"),
            "--url",
            url,
            "--provider",
            "openai-compatible",
            "--model",
            "fake-embed",
            "--dimension",
            "8",
            "--prefix",
            "eval-fake",
        ],
        capture_output=True,
        check=True,
        text=True,
    )
    report = json.loads(done.stdout)
    lexical = report["models"][LEXICAL]
    semantic = report["models"][KEY]
    check(lexical["memories_rejected"] == ["m13", "m14"], f"{engine}: lexical rejects")
    check(
        lexical["queries_rejected"] == ["q08", "q11"],
        f"{engine}: lexical query rejects",
    )
    check(
        semantic["memories_rejected"] == [] and semantic["queries_rejected"] == [],
        "semantic",
    )
    return report


def verify_portable_vectors(instances):
    """Export/import carries memory_embeddings, model rows and cassettes."""
    db = instances["python"][1]
    document = portable.load_document(
        portable.canonical_bytes(portable.export_document(db, ROOT, ["emb-fork"]))
    )
    check("memory_embeddings" in document["tables"], "export carries vectors")
    check("embedding_cassettes" in document["tables"], "export carries cassettes")
    check(
        not any(name.startswith("memory_embeddings_") for name in document["columns"]),
        "no partitions",
    )
    target = create_database(db, "anga_embedding_import")
    portable.import_document(target, ROOT, document)
    for run in ("emb-rec", "emb-fork"):
        check(vectors(target, run) == vectors(db, run), f"imported vectors for {run}")
    with psycopg.connect(target) as conn, psycopg.connect(db) as source:
        query = "SELECT memory_id, embedding::text FROM memories WHERE run_id='emb-fork' ORDER BY memory_id"
        check(
            conn.execute(query).fetchall() == source.execute(query).fetchall(),
            "lexical column",
        )
    print("python: portable export/import carries semantic vectors")


def verify_all(instances, fake_model):
    fake = fake_model.embeddings
    verify_fixture()
    results = {}
    reports = {}
    for engine, (url, db) in instances.items():
        results[engine] = verify_engine(url, db, fake)
        reports[engine] = verify_evaluation(url, engine)
    if canonical(results["python"]) != canonical(results["rust"]):
        for key in results["python"]:
            if canonical(results["python"][key]) != canonical(results["rust"][key]):
                raise AssertionError(
                    f"embedding parity mismatch at {key}: "
                    f"python={canonical(results['python'][key])[:600]} "
                    f"rust={canonical(results['rust'][key])[:600]}"
                )
        raise AssertionError("embedding parity mismatch")
    if canonical(reports["python"]) != canonical(reports["rust"]):
        raise AssertionError("retrieval evaluation differs between engines")
    verify_portable_vectors(instances)
    print(
        "python/rust: semantic embeddings, replay, backfill, forks and rollback match"
    )
    print(
        "retrieval-eval (fake provider, plumbing only): "
        + json.dumps(
            {
                model: {k: v for k, v in item.items() if k != "per_query"}
                for model, item in reports["python"]["models"].items()
            },
            sort_keys=True,
        )
    )
    return {engine: results[engine]["replay_query"] for engine in results}


def verify_after_restart(instances, fake_model, persisted):
    fake = fake_model.embeddings
    for engine, (url, _db) in instances.items():
        before = fake.count()
        again = retrieve(url, "emb-rep", "carlos", "Did Joao repay the loan?")
        check(
            fake.count() == before, f"{engine}: replay after restart made an HTTP call"
        )
        check(
            canonical(again) == canonical(persisted[engine]),
            f"{engine}: replay after restart",
        )
    print("python/rust: embedding replay identical after restart with no HTTP call")
