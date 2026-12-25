"""One run with every optional feature on at once.

Imported by local.py. The closed ``footbridge`` world remembers hunger, stores
semantic vectors and answers questions under a one-call model budget. Each
feature has its own checks; this one covers what they do to each other across
interventions, forks and exports, on both engines.
"""

import json

import psycopg

import embedding_checks
import model_budget_checks
from anga_python import portable
from subsystem_checks.client import (
    advance,
    canonical,
    check,
    checkpoint,
    fork,
    intervene,
    post,
)

LAST = 24
RUN = "all-on"
CASSETTE = "all-on-cassette"


def question(tick):
    return {
        "tick": tick,
        "id": f"ask_{tick}",
        "kind": "message",
        "speaker": "bia",
        "text": "Are you hungry over there?",
        "visible_to": ["bia", "caua"],
        "expects_reply": True,
        "subject_id": "bia",
    }


def verify_run(url, db):
    post(
        url,
        "/runs",
        {
            "version": 1,
            "run_id": "all-on-base",
            "scenario": "footbridge",
            "branch": "closed",
            "embedding": dict(embedding_checks.SEMANTIC, cassette_id=CASSETTE),
        },
    )
    model_budget_checks.profile(url, "all-on-base", "caua", **model_budget_checks.FAKE)
    model_budget_checks.budget(url, "all-on-base", agent_id="caua", call_limit=1)
    advance(url, "all-on-base", 2)
    # Two questions while Cauã is hungry: the first spends the only call.
    intervene(url, "all-on-base", RUN, 2, [question(7), question(8)])
    advance(url, RUN, LAST)
    end = checkpoint(url, RUN, LAST)
    snapshot = end["snapshot"]
    answered = model_budget_checks.event(snapshot, "reply_ask_7_caua")
    waited = model_budget_checks.event(snapshot, "reply_ask_8_caua")
    check("budget_exhausted" not in answered, f"first reply blocked: {answered}")
    check(waited.get("budget_exhausted") is True, f"second reply free: {waited}")
    # The exhausted budget stops neither the hunger episode nor its vectors.
    memories = {item["memory_id"] for item in snapshot["memories"]}
    need = {"need_caua_satiety_6_caua", "relief_caua_satiety_23_caua"}
    check(need <= memories, f"need memories missing: {sorted(memories)}")
    stored = {
        memory_id
        for memory_id, model, _ in embedding_checks.vectors(db, RUN)
        if model == embedding_checks.KEY
    }
    check(memories <= stored, f"no semantic vector: {sorted(memories - stored)}")
    found = post(
        url,
        f"/runs/{RUN}/memories/retrieve",
        {
            "version": 1,
            "run_id": RUN,
            "agent_id": "caua",
            "tick": LAST,
            "query": "hungry",
            "top_k": 10,
            "ticks_per_day": 24,
            "embedding_model": embedding_checks.KEY,
        },
    )
    check("need_caua_satiety_6_caua" in canonical(found), "hunger not retrieved")
    # A fork after the last question replays the rest to the same state.
    fork(url, RUN, "all-on-fork", 10)
    advance(url, "all-on-fork", LAST)
    again = checkpoint(url, "all-on-fork", LAST)
    check(again["state_digest"] == end["state_digest"], "combined fork diverged")
    return {
        "end": end,
        "found": found,
        "spend": model_budget_checks.accounting(url, RUN)["budget"],
        "vectors": embedding_checks.vectors(db, RUN),
        "fork_vectors": embedding_checks.vectors(db, "all-on-fork"),
    }


def verify_export(db):
    exported = portable.export_document(
        db, model_budget_checks.ROOT, [RUN, "all-on-fork"]
    )
    name = "all_on_import"
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {name}")
        conn.execute(f"CREATE DATABASE {name}")
    try:
        target = model_budget_checks.database_url(db, name)
        portable.import_document(
            target,
            model_budget_checks.ROOT,
            portable.load_document(portable.canonical_bytes(exported)),
        )
        again = portable.export_document(
            target, model_budget_checks.ROOT, [RUN, "all-on-fork"]
        )
        check(again["integrity"] == exported["integrity"], "combined export changed")
    finally:
        with psycopg.connect(db, autocommit=True) as conn:
            conn.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


def verify_all(instances):
    results = {}
    for engine, (url, db) in instances.items():
        results[engine] = json.loads(canonical(verify_run(url, db)))
        verify_export(db)
        print(f"{engine}: needs, semantic vectors and budgets in one run OK")
    for key, value in results["python"].items():
        check(
            canonical(value) == canonical(results["rust"][key]),
            f"combined parity mismatch in {key}",
        )
