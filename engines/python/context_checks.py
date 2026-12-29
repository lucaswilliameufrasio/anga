"""Context budget checks on both engines (docs/models.md, "Context budget").

Imported by local.py. Uses only the suite's fake provider and reads what it
received, so the size of a real request is checked, not only the report.
"""

import json
from pathlib import Path

import psycopg

from anga_python import context_budget, portable
from embedding_checks import JAPANESE, SEMANTIC
from model_budget_checks import (
    FAKE,
    accounting,
    advance,
    call,
    canonical,
    checkpoint,
    create,
    database_url,
    event,
    fork,
    post,
    profile,
    require,
    respond_payload,
)

ROOT = Path(__file__).resolve().parents[2]
QUESTION = "Did Joao repay you?"
REPEATED = "Joao said he would repay me."


def verify_fixture():
    fixture = json.loads((ROOT / "packages/fixtures/context-budget.json").read_text())
    for case in fixture["score"]:
        value = context_budget.score(
            case["distance"], case["age_ticks"], case["ticks_per_day"]
        )
        require(value == case["expected"], f"context score {case}")
    for case in fixture["prepare"]:
        ranked = {key: tuple(item) for key, item in case["ranked"].items()}
        candidates = context_budget.prepare(
            case["memories"],
            ranked,
            case["evidence"],
            case["prompt"],
            case["tick"],
            case["ticks_per_day"],
            set(case["outdated"]),
        )
        require(candidates == case["expected"], "context prepare")
    for case in fixture["select"]:
        sent, omitted = context_budget.select(case["candidates"], case["available"])
        require(
            {"sent": sent, "omitted": omitted} == case["expected"],
            f"context select {case['name']}",
        )


def limit(url, run_id, value, expected=200):
    return post(
        url,
        f"/runs/{run_id}/models/context",
        {"version": 1, "run_id": run_id, "token_limit": value},
        expected,
    )


def respond(url, run_id, prompt=QUESTION, expected=200, tick=10, **options):
    payload = {**respond_payload(run_id, **options), "prompt": prompt, "tick": tick}
    return call(url, f"/runs/{run_id}/agents/carlos/respond", payload, expected)[1]


def remember(url, run_id, memory_id, text, tick):
    event_id = "ev-" + memory_id
    base = {"version": 1, "run_id": run_id, "agent_id": "carlos", "source": "direct"}
    perception = {**base, "event_id": event_id, "tick": tick, "text": text}
    post(url, f"/runs/{run_id}/perceptions", perception)
    memory = {
        **base,
        "memory_id": memory_id,
        "kind": "episodic",
        "text": text,
        "evidence": [event_id],
        "importance": 0.4,
        "affect": 0.1,
        "created_tick": tick,
        "pinned": False,
    }
    post(url, f"/runs/{run_id}/memories", memory)


def last_request(fake_model):
    """Prompt bytes and context of the last chat request the provider got."""
    with fake_model.lock:
        messages = fake_model.requests[-1]["messages"]
    texts = []
    for message in messages:
        content = message["content"]
        if isinstance(content, list):
            content = "".join(part.get("text", "") for part in content)
        texts.append(content)
    size = sum(len(text.encode("utf-8")) for text in texts)
    return size, json.loads(texts[-1].split("\nContext: ", 1)[1])


def verify_engine(url, db, fake_model):
    result = {}
    create(url, "cx-life", 10)
    for value in (999, 1_000_001, True, 1500.5, "2000"):
        limit(url, "cx-life", value, 422)
    limit(url, "cx-missing", 2000, 404)
    body = {"version": 1, "run_id": "cx-life", "token_limit": 2000}
    call(url, "/runs/cx-other/models/context", body, 409)
    for index in range(60):
        text = f"I walked along the harbor and counted {index} boats."
        remember(url, "cx-life", f"walk{index:02d}", text, 1 + index % 9)
    for index in range(12):
        remember(url, "cx-life", f"asked{index:02d}", QUESTION, 1 + index % 9)
        remember(url, "cx-life", f"late{index:02d}", REPEATED, 1 + index % 9)

    before = respond(url, "cx-life", **FAKE_MODEL)
    size, context = last_request(fake_model)
    everything = {item["memory_id"] for item in context["memories"]}
    require(
        "context" not in before and "memories_omitted" not in context,
        "a run without a limit changed",
    )
    require(size > 4000 and len(everything) >= 84, "expected every memory")

    limit(url, "cx-life", 2000)
    require(accounting(url, "cx-life")["context_token_limit"] == 2000, "limit view")
    limited = respond(url, "cx-life", **FAKE_MODEL)
    size, context = last_request(fake_model)
    used = limited["context"]
    sent = context["memories"]
    require(size <= 4000, f"context of {size} bytes is above the limit")
    require(
        used["token_limit"] == 2000
        and used["estimated_tokens"] == (size + 1) // 2
        and used["memories_sent"] == len(sent)
        and used["memories_omitted"] == context["memories_omitted"] > 0,
        f"context report wrong: {used!r}",
    )
    require(
        sum(item.get("times", 1) for item in sent) + context["memories_omitted"]
        == len(everything),
        "sent and omitted memories do not add up",
    )
    evidence = context["loan_belief"]["evidence_memory_id"]
    require(evidence in {item["memory_id"] for item in sent}, "evidence left out")
    late = [item for item in sent if item["text"] == REPEATED]
    require(
        len(late) == 1 and late[0]["times"] == 12 and late[0]["first_tick"] == 1,
        f"repeated memory not grouped: {late!r}",
    )
    require(
        all(item["text"] != QUESTION for item in sent),
        "the question came back as a memory",
    )
    require(
        all(item["days_ago"] == 10 - item["created_tick"] for item in sent),
        "days_ago wrong",
    )
    order = [(item["created_tick"], item["memory_id"]) for item in sent]
    require(order == sorted(order), "memories are not in time order")
    result["limited"] = limited
    result["context"] = context

    # The smallest limit with the longest question: only what is required.
    limit(url, "cx-life", 1000)
    long = respond(url, "cx-life", prompt="repay? " * 571, **FAKE_MODEL)
    _, context = last_request(fake_model)
    require(
        [item["memory_id"] for item in context["memories"]] == [evidence]
        and long["context"]["estimated_tokens"] > 1000,
        "a question above the limit must keep only the evidence",
    )
    result["long"] = long
    # Text the lexical model cannot index falls back to recency.
    result["unindexed"] = respond(url, "cx-life", prompt=JAPANESE, **FAKE_MODEL)
    result["offline"] = respond(url, "cx-life", model="local-policy-v1")
    recorded = respond(
        url, "cx-life", model="fake-model", mode="record", cassette_id="cx-cas"
    )
    replayed = respond(
        url, "cx-life", model="fake-model", mode="replay", cassette_id="cx-cas"
    )
    require(
        replayed["from_cassette"] is True
        and replayed["context"] == recorded["context"]
        and replayed["request_digest"] == recorded["request_digest"],
        "limited reply did not replay",
    )
    limit(url, "cx-life", None)
    after = respond(url, "cx-life", **FAKE_MODEL)
    require(after == before, "clearing the limit did not restore the request")

    # Automatic replies in a semantic run, checkpoints and forks.
    post(
        url,
        "/runs",
        {
            "version": 1,
            "run_id": "cx-tick",
            "scenario": "forgotten-debt",
            "branch": "receipt",
            "embedding": {**SEMANTIC, "cassette_id": "cx-embed"},
        },
    )
    advance(url, "cx-tick", 5)
    require("model_context" not in checkpoint(url, "cx-tick", 5)["snapshot"], "leak")
    profile(url, "cx-tick", "carlos", **FAKE)
    limit(url, "cx-tick", 1000)
    advance(url, "cx-tick", 9)
    fork(url, "cx-tick", "cx-fork", 9)
    require(accounting(url, "cx-fork")["context_token_limit"] == 1000, "fork limit")
    for run_id in ("cx-tick", "cx-fork"):
        advance(url, run_id, 10)
        size, context = last_request(fake_model)
        require(
            size <= 2000 and "memories_omitted" in context, "tick ignored the limit"
        )
    parent, child = (checkpoint(url, run_id, 10) for run_id in ("cx-tick", "cx-fork"))
    require(
        parent["snapshot"]["model_context"]
        == {"revision": "context-v3", "token_limit": 1000}
        and parent["state_digest"] == child["state_digest"],
        "limit missing from the checkpoint or fork differs",
    )
    dialogue = event(parent["snapshot"], "reply_question_carlos")
    require(dialogue["loan_belief"] == "paid", f"limited reply wrong: {dialogue!r}")
    result["tick"] = parent
    result["outdated"] = verify_outdated(url, fake_model)
    verify_portable(db)
    return result


def verify_outdated(url, fake_model):
    """Memories of replaced facts are marked, and only those."""
    run_id = "cx-facts"
    create(url, run_id, 10)

    def believe(subject, predicate, value, memory_id, tick):
        body = {
            "version": 1,
            "run_id": run_id,
            "agent_id": "carlos",
            "subject_id": subject,
            "predicate": predicate,
            "value": value,
            "confidence": 1.0,
            "evidence_memory_id": memory_id,
            "tick": tick,
        }
        found = post(url, f"/runs/{run_id}/beliefs/revise", body)
        require(found["changed"] is True, f"belief not revised: {found!r}")

    def marked(tick):
        found = respond(url, run_id, tick=tick, **FAKE_MODEL)
        _, context = last_request(fake_model)
        require(context["memories_omitted"] == 0, "expected every memory")
        marks = {
            item["memory_id"]: item["outdated"]
            for item in context["memories"]
            if "outdated" in item
        }
        require(set(marks.values()) <= {True}, f"wrong mark {marks!r}")
        return sorted(marks), found

    for memory_id, text, tick in (
        ("olga1", "Olga moved to the blue house.", 2),
        ("olga2", "Olga moved to the stone house.", 6),
        ("rui1", "Rui moved to the blue house.", 2),
        ("rui2", "Rui moved to the stone house.", 4),
        ("rui3", "Rui went back to the blue house.", 6),
        ("vera1", "Vera moved to the harbor to work there.", 2),
        ("vera2", "Vera now works at the school.", 6),
    ):
        remember(url, run_id, memory_id, text, tick)
    believe("olga", "home", "blue", "olga1", 2)
    believe("olga", "home", "stone", "olga2", 6)
    believe("rui", "home", "blue", "rui1", 2)
    believe("rui", "home", "stone", "rui2", 4)
    believe("rui", "home", "blue", "rui3", 6)
    # One memory behind two facts stays current while one of them holds.
    believe("vera", "home", "harbor", "vera1", 2)
    believe("vera", "job", "harbor", "vera1", 2)
    believe("vera", "job", "school", "vera2", 6)
    limit(url, run_id, 100_000)
    now, found = marked(10)
    # The loan was opened, overdue and paid: its memories are never marked.
    require(now == ["olga1", "rui2"], f"wrong memories marked: {now!r}")
    past, _ = marked(5)
    require(past == ["rui1"], f"wrong memories marked in the past: {past!r}")
    return found


def verify_portable(db):
    exported = portable.export_document(db, ROOT, ["cx-tick", "cx-life"])
    rows = exported["tables"]["run_context_limits"]
    require(rows == [{"run_id": "cx-tick", "token_limit": 1000}], f"export {rows!r}")
    names = ("cx_import", "cx_import_bad")
    with psycopg.connect(db, autocommit=True) as conn:
        for name in names:
            conn.execute(f"DROP DATABASE IF EXISTS {name}")
            conn.execute(f"CREATE DATABASE {name}")
    try:
        target = database_url(db, "cx_import")
        document = portable.load_document(portable.canonical_bytes(exported))
        portable.import_document(target, ROOT, document)
        with psycopg.connect(target) as conn:
            row = conn.execute("SELECT * FROM run_context_limits").fetchone()
        require(row == ("cx-tick", 1000), "imported context limit wrong")
        exported["tables"]["run_context_limits"][0]["token_limit"] = 9000
        exported["integrity"]["payload_sha256"] = portable.payload_digest(exported)
        document = portable.load_document(portable.canonical_bytes(exported))
        try:
            portable.import_document(database_url(db, "cx_import_bad"), ROOT, document)
        except portable.PortableError as exc:
            require(exc.code == "digest_mismatch", f"wrong refusal {exc.code}")
        else:
            raise AssertionError("edited context limit was imported")
    finally:
        with psycopg.connect(db, autocommit=True) as conn:
            for name in names:
                conn.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


FAKE_MODEL = {"model": "fake-model"}


def verify_all(instances, fake_model):
    verify_fixture()
    results = {}
    for engine, (url, db) in instances.items():
        results[engine] = verify_engine(url, db, fake_model)
        print(f"{engine}: context budget, repeats, forks and export OK")
    for key, expected in results["python"].items():
        if canonical(expected) != canonical(results["rust"][key]):
            raise AssertionError(
                f"context parity mismatch in {key}: python={canonical(expected)} "
                f"rust={canonical(results['rust'][key])}"
            )
