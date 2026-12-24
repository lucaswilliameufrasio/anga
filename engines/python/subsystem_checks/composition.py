"""Same-tick composition, society effects and partial transfers (Phase 16).

Uses the test-only ``probe`` subsystem (resolvable only because ``local.py
--test`` starts the engines with ANGA_TEST_SUBSYSTEMS=1) on
``subsystem-probe``:

- ``compose``: subsystem after core (tick 2), two subsystems plus a step on
  the same pair/resident (tick 3) and core after subsystem (tick 5);
- ``estate``: an estate pays a loan with ``up_to`` transfers, closes it,
  hands over a property, sets a tenant and the borrower departs; the later
  scripted ``repay`` of the closed loan is a no-op instead of a stuck run;
- conflicts roll the tick back (409) and malformed outcomes return 503.
"""

from typing import Any

from .client import (
    advance,
    balances,
    check,
    checkpoint,
    create,
    event_ids,
    fork,
    intervene,
    post,
    state,
)

SCENARIO = "subsystem-probe"


def rows(snapshot: dict[str, Any], key: str, **match: Any) -> list[dict[str, Any]]:
    return [
        item
        for item in snapshot[key]
        if all(item.get(field) == value for field, value in match.items())
    ]


def one(snapshot: dict[str, Any], key: str, **match: Any) -> dict[str, Any]:
    found = rows(snapshot, key, **match)
    check(len(found) == 1, f"{key} {match}: {found}")
    return found[0]


def merges(snapshot: dict[str, Any], **match: Any) -> list[dict[str, Any]]:
    return rows({"m": snapshot.get("cognition_merges", [])}, "m", **match)


def near(value: float, expected: float) -> bool:
    return abs(value - expected) < 1e-9


def total(snapshot: dict[str, Any]) -> int:
    return sum(balances(snapshot).values())


def query(url: str, run_id: str, path: str, **fields: Any) -> Any:
    payload = {"version": 1, "run_id": run_id, **fields}
    return post(url, f"/runs/{run_id}/{path}/query", payload)


def verify_compose(url: str) -> dict[str, Any]:
    create(url, "cmp", SCENARIO, "compose")
    advance(url, "cmp", 8)
    snap2 = checkpoint(url, "cmp", 2)["snapshot"]
    # Subsystem after core: belief replaced, relationship accumulated.
    belief2 = one(
        snap2, "beliefs", agent_id="ana", subject_id="bento", valid_from_tick=2
    )
    check(
        belief2["value"] == "watching" and belief2["evidence_memory_id"] == "obs_1_ana",
        f"later belief replaces same-tick belief: {belief2}",
    )
    rel2 = one(snap2, "relationships", agent_id="ana", target_id="bento")
    check(
        near(rel2["trust"], 0.1) and near(rel2["delta"], 0.1),
        f"relationship deltas accumulate: {rel2}",
    )
    replaced = [item["replaced"] for item in merges(snap2, tick=2)]
    check(
        {
            "value": "open",
            "confidence": 0.9,
            "evidence_memory_id": "loan_1_ana",
            "settles_memory_id": None,
        }
        in replaced,
        f"belief provenance kept: {replaced}",
    )
    check(
        any(
            item.get("evidence_memory_id") == "loan_1_ana" and "trust" in item
            for item in replaced
        ),
        f"relationship provenance kept: {replaced}",
    )
    snap8 = checkpoint(url, "cmp", 8)["snapshot"]
    # Two subsystems (education, probe event) and the probe step at tick 3.
    rel3 = one(
        snap8, "relationships", agent_id="bento", target_id="ana", valid_from_tick=3
    )
    check(
        near(rel3["trust"], 0.35)
        and near(rel3["delta"], 0.35)
        and near(rel3["affection"], 0.03)
        and rel3["evidence_memory_id"] == "obs_1_bento",
        f"cross-subsystem relationship: {rel3}",
    )
    check(
        len(merges(snap8, tick=3, target="relationship", agent_id="bento")) == 2,
        "two superseded relationship contributions at tick 3",
    )
    emo3 = one(snap8, "emotions", agent_id="bento", tick=3)
    check(emo3["appraisal"] == "gift", f"latest appraisal on the row: {emo3}")
    insult = merges(snap8, tick=3, target="emotion")
    check(
        len(insult) == 1 and insult[0]["replaced"]["appraisal"] == "insult",
        f"emotion provenance: {insult}",
    )
    check(
        near(emo3["valence"], round(insult[0]["replaced"]["valence"] + 0.4 * 0.3, 6)),
        f"emotions accumulate from the same-tick value: {emo3} {insult}",
    )
    # Core after subsystem at tick 5: no failure, core contribution is latest.
    emo5 = one(snap8, "emotions", agent_id="ana", tick=5)
    check(
        emo5["appraisal"] == "repayment" and emo5["source_memory_id"] == "repay_1_ana",
        f"core emotion composes after subsystem grief: {emo5}",
    )
    grief = merges(snap8, tick=5, target="emotion")
    check(
        len(grief) == 1 and grief[0]["replaced"]["appraisal"] == "grief",
        f"grief provenance: {grief}",
    )
    check(grief[0]["replaced"]["valence"] < 0, "grief is negative")
    belief5 = one(
        snap8, "beliefs", agent_id="ana", subject_id="bento", valid_from_tick=5
    )
    check(
        belief5["value"] == "paid" and belief5["settles_memory_id"] == "loan_1_ana",
        f"core belief replaces subsystem belief: {belief5}",
    )
    check(
        one(snap8, "beliefs", agent_id="ana", subject_id="bento", valid_from_tick=2)[
            "valid_until_tick"
        ]
        == 5,
        "earlier belief closed at tick 5",
    )
    check(
        rows(snap8, "memory_unpins", memory_id="loan_1_ana")[0]["unpinned_tick"] == 5,
        "loan memory settled",
    )
    check(total(snap8) == 1350, f"balances conserved: {balances(snap8)}")
    queries = {
        "belief": query(
            url,
            "cmp",
            "beliefs",
            agent_id="ana",
            subject_id="bento",
            predicate="loan_status",
            tick=5,
        ),
        "relationship": query(
            url, "cmp", "relationships", agent_id="bento", target_id="ana", tick=3
        ),
        "emotion": query(url, "cmp", "emotions", agent_id="ana", tick=5),
    }
    check(queries["belief"]["belief"]["value"] == "paid", f"query: {queries}")
    # Fork after the merges: same digest at tick 8 as the original run.
    fork(url, "cmp", "cmp-fork", 3)
    advance(url, "cmp-fork", 8)
    original = checkpoint(url, "cmp", 8)["state_digest"]
    forked = checkpoint(url, "cmp-fork", 8)["state_digest"]
    check(original == forked, f"fork digest {forked} != {original}")
    fork5 = checkpoint(url, "cmp-fork", 5)["snapshot"]
    check(
        fork5["cognition_merges"]
        == checkpoint(url, "cmp", 5)["snapshot"]["cognition_merges"],
        "fork restores and continues the merge log",
    )
    return {"compose8": snap8, "compose_queries": queries, "compose_digest": original}


def verify_estate(url: str) -> dict[str, Any]:
    create(url, "est", SCENARIO, "estate")
    advance(url, "est", 3)
    before = checkpoint(url, "est", 3)["snapshot"]
    advance(url, "est", 8)
    snap4 = checkpoint(url, "est", 4)["snapshot"]
    seen = snap4["subsystems"]["probe"]["seen"]
    check(
        [loan["loan_id"] for loan in seen["loans"]] == ["loan_1"]
        and seen["loans"][0]
        == {
            "loan_id": "loan_1",
            "lender_id": "ana",
            "borrower_id": "bento",
            "amount": 100,
            "due_tick": 5,
            "lent_tick": 2,
            "overdue": False,
        },
        f"context loans: {seen['loans']}",
    )
    check(
        [job["job_id"] for job in seen["jobs"]] == ["boat"]
        and [item["property_id"] for item in seen["properties"]] == ["house", "shed"],
        f"context jobs/properties: {seen}",
    )
    after = balances(snap4)
    start = balances(before)
    check(
        after["bento"] == 0
        and after["caio"] == start["caio"] + start["bento"] - 100
        and after["dora"] == 0
        and after["ana"] == start["ana"] + 100 + start["dora"],
        f"estate transfers: {start} -> {after}",
    )
    check(total(snap4) == total(before) == 1350, "balances conserved")
    reports = {
        item["event_id"]: item["payload"]
        for item in snap4["events"]
        if item["kind"] == "probe.transfer"
    }
    check(
        reports["dora_pays"]["requested"] == 80
        and reports["dora_pays"]["amount"] == 50
        and reports["dora_empty"]["amount"] == 0
        and reports["estate_loan_1"]["amount"] == 100,
        f"partial transfer reports: {reports}",
    )
    check(
        snap4["loan_closures"]
        == [
            {"loan_id": "loan_1", "status": "settled", "tick": 4, "subsystem": "probe"}
        ],
        f"first closure wins: {snap4.get('loan_closures')}",
    )
    props = {item["property_id"]: item for item in snap4["properties"]}
    check(props["shed"]["owner_id"] == "caio", f"owner effect: {props}")
    check(
        props["house"]["tenant_id"] == "dora"
        and props["house"]["rent_started_tick"] == 4,
        f"tenant effect: {props}",
    )
    snap8 = checkpoint(url, "est", 8)["snapshot"]
    check("repay_1" in event_ids(snap8), "repay of a closed loan is still recorded")
    check(
        balances(snap8)["bento"] == 0
        and "repay_1_ana" not in {item["memory_id"] for item in snap8["memories"]},
        "repay of a closed loan has no effect",
    )
    later = snap8["subsystems"]["probe"]["seen"]
    check(later["loans"] == [] and later["tick"] == 6, f"closed loan hidden: {later}")
    fork(url, "est", "est-fork", 4)
    advance(url, "est-fork", 8)
    check(
        checkpoint(url, "est-fork", 8)["state_digest"]
        == checkpoint(url, "est", 8)["state_digest"],
        "estate fork digest",
    )
    return {"estate4": snap4, "estate8": snap8}


def probe_event(tick: int, event_id: str, effects: list[Any], **extra: Any) -> dict:
    return {
        "tick": tick,
        "id": event_id,
        "kind": "probe.apply",
        "effects": effects,
        **extra,
    }


def expect_rollback(url: str, fork_id: str, events: list[Any], status: int) -> None:
    intervene(url, "cmp", fork_id, 5, events)
    digest = checkpoint(url, fork_id, 5)["state_digest"]
    advance(url, fork_id, 6, status)
    view = state(url, fork_id)
    check(view["current_tick"] == 5, f"{fork_id}: tick rolled back: {view}")
    checkpoint(url, fork_id, 6, 404)
    check(checkpoint(url, fork_id, 5)["state_digest"] == digest, f"{fork_id} intact")
    advance(url, fork_id, 6, status)


def verify_conflicts(url: str) -> dict[str, Any]:
    transfer = {"type": "transfer", "from": "dora", "to": "ana", "amount": 5000}
    expect_rollback(url, "cf-funds", [probe_event(6, "x_funds", [transfer])], 409)
    unknown = {"type": "activity", "agent": "nobody", "active": False}
    expect_rollback(url, "cf-agent", [probe_event(6, "x_agent", [unknown])], 409)
    loan = {"type": "loan_close", "loan_id": "no_such_loan", "status": "cancelled"}
    expect_rollback(url, "cf-loan", [probe_event(6, "x_loan", [loan])], 409)
    prop = {"type": "property_owner", "property_id": "boat", "owner": "ana"}
    expect_rollback(url, "cf-prop", [probe_event(6, "x_prop", [prop])], 409)
    own = {"type": "property_tenant", "property_id": "house", "tenant": "ana"}
    expect_rollback(url, "cf-own", [probe_event(6, "x_own", [own])], 409)
    report = {
        "type": "transfer",
        "from": "ana",
        "to": "dora",
        "amount": 1,
        "event_id": "obs_1",
    }
    expect_rollback(url, "cf-report", [probe_event(6, "x_report", [report])], 409)
    expect_rollback(url, "cf-fail", [probe_event(6, "x_fail", [], fail=True)], 409)
    # Partial transfer followed by a plain transfer of the rest fails the tick.
    partial = [
        {"type": "transfer", "from": "dora", "to": "ana", "amount": 30, "up_to": True},
        {"type": "transfer", "from": "dora", "to": "ana", "amount": 30},
    ]
    expect_rollback(url, "cf-stale", [probe_event(6, "x_stale", partial)], 409)
    # Malformed outcomes are subsystem bugs: 503 and nothing written.
    expect_rollback(
        url, "bad-type", [probe_event(6, "x_type", [{"type": "nope"}])], 503
    )
    expect_rollback(url, "bad-state", [probe_event(6, "x_state", [], state=[1])], 503)
    bad_event = {"id": "x_evt_d", "tick": 6, "kind": "education.forgot"}
    expect_rollback(
        url, "bad-event", [probe_event(6, "x_evt", [], events=[bad_event])], 503
    )
    bad_up_to = {
        "type": "transfer",
        "from": "ana",
        "to": "dora",
        "amount": 1,
        "up_to": 1,
    }
    expect_rollback(url, "bad-upto", [probe_event(6, "x_upto", [bad_up_to])], 503)
    # The same partial transfer with up_to on both moves what is available.
    ok = [
        {"type": "transfer", "from": "dora", "to": "ana", "amount": 30, "up_to": True},
        {
            "type": "transfer",
            "from": "dora",
            "to": "ana",
            "amount": 30,
            "up_to": True,
            "event_id": "x_rest",
        },
    ]
    intervene(url, "cmp", "cf-ok", 5, [probe_event(6, "x_ok", ok)])
    advance(url, "cf-ok", 6)
    snap = checkpoint(url, "cf-ok", 6)["snapshot"]
    rest = next(i["payload"] for i in snap["events"] if i["event_id"] == "x_rest")
    check(
        balances(snap)["dora"] == 0 and rest["amount"] == 20 and total(snap) == 1350,
        f"up_to moves only what is available: {rest} {balances(snap)}",
    )
    return {"conflict_ok": snap}


def verify_grief(url: str) -> dict[str, Any]:
    """``grief`` (-0.70 valence, +0.10 arousal) as an effect and over HTTP."""
    grief = {
        "type": "emotion",
        "agent": "dora",
        "appraisal": "grief",
        "intensity": 1000,
        "source_memory_id": "obs_1_dora",
    }
    intervene(url, "cmp", "grief-effect", 5, [probe_event(6, "x_grief", [grief])])
    advance(url, "grief-effect", 6)
    effect = query(url, "grief-effect", "emotions", agent_id="dora", tick=6)
    check(
        near(effect["state"]["valence"], -0.7)
        and near(effect["state"]["arousal"], 0.1)
        and effect["state"]["label"] == "sadness",
        f"grief effect: {effect}",
    )
    create(url, "grief-http", SCENARIO, "compose")
    advance(url, "grief-http", 1)
    payload = {
        "version": 1,
        "run_id": "grief-http",
        "agent_id": "caio",
        "tick": 2,
        "appraisal": "grief",
        "intensity": 0.5,
        "source_memory_id": "obs_1_caio",
        "ticks_per_day": 1,
    }
    http = post(url, "/runs/grief-http/emotions/appraise", payload)
    check(
        near(http["valence"], -0.35)
        and near(http["arousal"], 0.05)
        and http["label"] == "distress",
        f"grief over HTTP: {http}",
    )
    return {"grief_effect": effect, "grief_http": http}


def verify(url: str) -> dict[str, Any]:
    parity: dict[str, Any] = {}
    parity.update(verify_grief(url))
    parity.update(verify_compose(url))
    parity.update(verify_estate(url))
    parity.update(verify_conflicts(url))
    return parity


def persisted(url: str) -> dict[str, Any]:
    return {
        "cmp:state": state(url, "cmp"),
        "cmp:8": checkpoint(url, "cmp", 8),
        "cmp-fork:8": checkpoint(url, "cmp-fork", 8),
        "est:8": checkpoint(url, "est", 8),
        "cf-funds:state": state(url, "cf-funds"),
    }
