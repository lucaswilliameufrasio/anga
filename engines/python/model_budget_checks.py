"""Model budgets, cost accounting and policy snapshot integration checks.

Imported by local.py. Uses only the in-process fake OpenAI-compatible server
(loopback, never a real provider). Every check runs against both engines and
compares canonical results across them; see docs/models.md.
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import ProxyHandler, Request, build_opener

import psycopg

ROOT = Path(__file__).resolve().parents[2]
HEADERS = {"Content-Type": "application/json"}
FAKE = {"provider": "openai-compatible", "model": "fake-model"}
PRICE = {
    "provider": "openai-compatible",
    "model": "fake-model",
    "input_micros_per_million": 150000,
    "output_micros_per_million": 600000,
}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def call(url, path, payload, expected=200):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = Request(url + path, data=body, headers=HEADERS)
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=60) as response:
            status, result = response.status, json.load(response)
    except HTTPError as exc:
        status, result = exc.code, None
    if expected is not None and status != expected:
        raise AssertionError(f"{url}{path}: expected {expected}, got {status}")
    return status, result


def post(url, path, payload, expected=200):
    return call(url, path, payload, expected)[1]


def create(url, run_id, advance_to=0):
    post(
        url,
        "/runs",
        {
            "version": 1,
            "run_id": run_id,
            "scenario": "forgotten-debt",
            "branch": "receipt",
        },
    )
    if advance_to:
        advance(url, run_id, advance_to)


def advance(url, run_id, until_tick, expected=200):
    return post(
        url,
        f"/runs/{run_id}/advance",
        {"version": 1, "run_id": run_id, "until_tick": until_tick},
        expected,
    )


def checkpoint(url, run_id, tick):
    return post(
        url,
        f"/runs/{run_id}/checkpoints/query",
        {"version": 1, "run_id": run_id, "tick": tick},
    )


def profile(url, run_id, agent_id, provider, model, mode="live", cassette_id=None):
    return post(
        url,
        f"/runs/{run_id}/agents/{agent_id}/model-profile",
        {
            "version": 1,
            "run_id": run_id,
            "agent_id": agent_id,
            "provider": provider,
            "model": model,
            "mode": mode,
            "cassette_id": cassette_id,
        },
    )


def budget(url, run_id, expected=200, **fields):
    return post(
        url,
        f"/runs/{run_id}/models/budget",
        {"version": 1, "run_id": run_id, **fields},
        expected,
    )


def accounting(url, run_id, prices=None):
    payload = {"version": 1, "run_id": run_id}
    if prices is not None:
        payload["prices"] = prices
    return post(url, f"/runs/{run_id}/models/accounting", payload)


def respond_payload(run_id, model="fake-model", mode="live", cassette_id=None):
    provider = "local-policy-v1" if model == "local-policy-v1" else FAKE["provider"]
    return {
        "version": 1,
        "run_id": run_id,
        "agent_id": "carlos",
        "tick": 10,
        "to": "maria",
        "subject_id": "joao",
        "prompt": "Did Joao repay you?",
        "provider": provider,
        "model": model,
        "mode": mode,
        "cassette_id": cassette_id,
    }


def respond(url, run_id, expected=200, **options):
    return call(
        url,
        f"/runs/{run_id}/agents/carlos/respond",
        respond_payload(run_id, **options),
        expected,
    )[1]


def event(snapshot, event_id):
    for item in snapshot["events"]:
        if item["event_id"] == event_id:
            return item["payload"]
    raise AssertionError(f"event {event_id} missing")


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def verify_fixture():
    sys.path.insert(0, str(ROOT / "engines/python/src"))
    from anga_python import model_budget as mb

    fixture = json.loads(
        (ROOT / "packages/fixtures/model-budget-validation.json").read_text()
    )
    for case in fixture["budget_view"]:
        require(
            mb.budget_view(*case["args"]) == case["expected"], f"budget_view {case}"
        )
    for case in fixture["cost_micros"]:
        cost = mb.cost_micros(
            case["input_tokens"], case["output_tokens"], case["price"]
        )
        require(cost == case["expected"], f"cost_micros {case}")
    for case in fixture["sum_costs"]:
        require(mb.sum_costs(case["costs"]) == case["expected"], f"sum_costs {case}")
    expected = fixture["accounting"]["expected"]
    require(
        mb.accounting_view(**fixture["accounting"]["input"]) == expected,
        "accounting_view fixture",
    )
    for case in fixture["apply_fork_policy"]:
        status, result = mb.apply_fork_policy(
            case["snapshot"], case["policy"], case["tick"]
        )
        require(status == case["status"], f"apply_fork_policy status {case}")
        if status == 0:
            require(mb.policy_view(result) == case["expected"], "apply_fork_policy")


def verify_limits_and_errors(url):
    create(url, "mb-errors")
    profile(url, "mb-errors", "carlos", "local-policy-v1", "local-policy-v1")
    view = budget(url, "mb-errors", agent_id=None, call_limit=3, token_limit=None)
    require(
        view
        == {
            "version": 1,
            "run_id": "mb-errors",
            "agent_id": None,
            "call_limit": 3,
            "token_limit": None,
        },
        f"budget view wrong: {view!r}",
    )
    budget(url, "mb-missing", 404, call_limit=1)
    budget(url, "mb-errors", 404, agent_id="nobody", call_limit=1)
    budget(url, "mb-errors", 409, agent_id="maria", call_limit=1)
    budget(url, "mb-errors", 422, call_limit=-1)
    budget(url, "mb-errors", 422, call_limit=9_007_199_254_740_992)
    budget(url, "mb-errors", 422, call_limit=True)
    budget(url, "mb-errors", 422, call_limit=1.5)
    budget(url, "mb-errors", 422, call_limit=1, extra=1)
    call(
        url,
        "/runs/mb-other/models/budget",
        {"version": 1, "run_id": "mb-errors", "call_limit": 1},
        409,
    )
    call(
        url,
        "/runs/mb-errors/models/accounting",
        {"version": 1, "run_id": "mb-errors", "prices": [PRICE, PRICE]},
        422,
    )
    call(
        url,
        "/runs/mb-errors/models/accounting",
        {"version": 1, "run_id": "mb-errors", "prices": [{**PRICE, "extra": 1}]},
        422,
    )
    call(
        url,
        "/runs/mb-missing/models/accounting",
        {"version": 1, "run_id": "mb-missing"},
        404,
    )
    budget(url, "mb-errors", agent_id="carlos", call_limit=0)
    budget(url, "mb-errors", agent_id="carlos")
    result = accounting(url, "mb-errors")
    require(result["budget"]["call_limit"] == 3, "run limit lost")
    require(result["agents"][0]["budget"]["call_limit"] is None, "agent limit kept")
    return result


def verify_respond_budget(url, fake_model):
    create(url, "mb-respond", 10)
    budget(url, "mb-respond", call_limit=2)
    before = fake_model.count("fake-model")
    for _ in range(3):
        respond(url, "mb-respond", model="local-policy-v1")
    respond(
        url, "mb-respond", model="local-policy-v1", mode="record", cassette_id="mb-l"
    )
    recorded = respond(url, "mb-respond", mode="record", cassette_id="mb-cas")
    respond(url, "mb-respond")
    refused = respond(url, "mb-respond", 429)
    require(refused is None, "429 has no body")
    respond(url, "mb-respond", 429, mode="record", cassette_id="mb-cas2")
    replayed = respond(url, "mb-respond", mode="replay", cassette_id="mb-cas")
    require(
        replayed["from_cassette"] is True
        and replayed["request_digest"] == recorded["request_digest"],
        "replay with an exhausted budget must still work",
    )
    require(fake_model.count("fake-model") - before == 2, "exhausted budget called")
    profile(url, "mb-respond", "carlos", **FAKE)
    call(
        url,
        "/runs/mb-respond/agents/carlos/reply",
        {
            "version": 1,
            "run_id": "mb-respond",
            "agent_id": "carlos",
            "tick": 10,
            "to": "maria",
            "subject_id": "joao",
            "prompt": "Did Joao repay you?",
        },
        429,
    )
    require(fake_model.count("fake-model") - before == 2, "reply called provider")
    exhausted = accounting(url, "mb-respond", [PRICE])
    require(
        exhausted["budget"]
        == {
            "call_limit": 2,
            "token_limit": None,
            "calls_used": 2,
            "tokens_used": 30,
            "calls_remaining": 0,
            "tokens_remaining": None,
            "exhausted": True,
        },
        f"respond budget wrong: {exhausted['budget']!r}",
    )
    require(
        exhausted["usage"]
        == [
            {
                "agent_id": "carlos",
                "provider": "openai-compatible",
                "model": "fake-model",
                "calls": 2,
                "input_tokens": 20,
                "output_tokens": 10,
                "cost_micros": 9,
            }
        ]
        and exhausted["total"]["cost_micros"] == 9,
        f"usage wrong: {exhausted['usage']!r}",
    )
    usage = post(
        url, "/runs/mb-respond/models/usage", {"version": 1, "run_id": "mb-respond"}
    )
    require(usage["provider_calls"] == 6 and usage["replayed_calls"] == 1, "usage")
    budget(url, "mb-respond")
    respond(url, "mb-respond")
    reopened = accounting(url, "mb-respond")
    require(reopened["budget"]["calls_used"] == 3, "cleared budget did not reopen")
    require(reopened["total"]["cost_micros"] is None, "unpriced cost must be null")
    return {"exhausted": exhausted, "reopened": reopened}


def verify_retries(url, fake_model):
    create(url, "mb-retry", 10)
    budget(url, "mb-retry", call_limit=1)
    fake_model.retry_fail_remaining = 1
    before = fake_model.count("retry-model")
    respond(url, "mb-retry", 502, model="retry-model")
    require(fake_model.count("retry-model") - before == 1, "retry after budget ran out")
    first = accounting(url, "mb-retry")["budget"]
    require(first["calls_used"] == 1 and first["tokens_used"] == 0, "failed attempt")
    budget(url, "mb-retry", call_limit=3)
    fake_model.retry_fail_remaining = 1
    respond(url, "mb-retry", model="retry-model")
    require(fake_model.count("retry-model") - before == 3, "retry attempts")
    second = accounting(url, "mb-retry")["budget"]
    require(second["calls_used"] == 3 and second["tokens_used"] == 15, "retry counted")
    return {"first": first, "second": second}


def verify_abandoned(url, fake_model):
    """A client that leaves mid-call has still spent the attempt."""
    create(url, "mb-gone", 10)
    budget(url, "mb-gone", call_limit=1)
    before = fake_model.count("slow-model")
    body = json.dumps(respond_payload("mb-gone", model="slow-model")).encode()
    path = "/runs/mb-gone/agents/carlos/respond"
    request = Request(url + path, data=body, headers=HEADERS)
    try:
        build_opener(ProxyHandler({})).open(request, timeout=0.5).close()
    except TimeoutError:
        pass
    else:
        raise AssertionError("slow provider answered before the client left")
    respond(url, "mb-gone", 429, model="slow-model")
    require(fake_model.count("slow-model") - before == 1, "abandoned call was free")
    # Python finishes the abandoned call and counts tokens; Rust drops it.
    return accounting(url, "mb-gone")["budget"]["calls_used"]


def concurrent(url, run_id, count):
    with ThreadPoolExecutor(max_workers=count) as pool:
        statuses = list(
            pool.map(
                lambda _: call(
                    url,
                    f"/runs/{run_id}/agents/carlos/respond",
                    respond_payload(run_id),
                    None,
                )[0],
                range(count),
            )
        )
    return sorted(statuses)


def verify_concurrency(url, fake_model):
    create(url, "mb-burst", 10)
    budget(url, "mb-burst", call_limit=3)
    before = fake_model.count("fake-model")
    statuses = concurrent(url, "mb-burst", 8)
    require(statuses == [200] * 3 + [429] * 5, f"call burst statuses {statuses}")
    require(fake_model.count("fake-model") - before == 3, "call burst overspent")
    create(url, "mb-tokens", 10)
    budget(url, "mb-tokens", token_limit=20)
    before = fake_model.count("fake-model")
    statuses = concurrent(url, "mb-tokens", 6)
    require(statuses == [200] * 2 + [429] * 4, f"token burst statuses {statuses}")
    require(fake_model.count("fake-model") - before == 2, "token burst overspent")
    create(url, "mb-agent", 10)
    profile(url, "mb-agent", "carlos", "local-policy-v1", "local-policy-v1")
    budget(url, "mb-agent", agent_id="carlos", call_limit=1)
    statuses = concurrent(url, "mb-agent", 4)
    require(statuses == [200] + [429] * 3, f"agent burst statuses {statuses}")
    return {
        name: accounting(url, name)["budget"]
        for name in ("mb-burst", "mb-tokens", "mb-agent")
    }


def verify_tick_exhausted(url, fake_model):
    create(url, "mb-tick")
    profile(url, "mb-tick", "carlos", **FAKE)
    budget(url, "mb-tick", agent_id="carlos", call_limit=0)
    before = fake_model.count("fake-model")
    state = advance(url, "mb-tick", 10)
    require(state["current_tick"] == 10, "exhausted tick did not complete")
    require(fake_model.count("fake-model") == before, "exhausted tick called provider")
    snap = checkpoint(url, "mb-tick", 10)
    dialogue = event(snap["snapshot"], "reply_question_carlos")
    require(
        dialogue["budget_exhausted"] is True
        and dialogue["action"] == "wait"
        and dialogue["text"] == ""
        and dialogue["usage"] == {"input_tokens": 0, "output_tokens": 0}
        and dialogue["provider"] == "openai-compatible",
        f"exhausted dialogue wrong: {dialogue!r}",
    )
    memories = {item["memory_id"] for item in snap["snapshot"]["memories"]}
    require("reply_question_carlos_carlos" not in memories, "wait wrote a memory")
    require(
        snap["snapshot"]["model_policy"]
        == {
            "revision": "respond-v1",
            "run_limits": None,
            "agent_limits": [
                {"agent_id": "carlos", "call_limit": 0, "token_limit": None}
            ],
        },
        "policy missing from checkpoint",
    )
    stream = post(
        url,
        "/runs/mb-tick/stream",
        {"version": 1, "run_id": "mb-tick", "after_seq": 0, "limit": 100},
    )
    kinds = [entry["kind"] for entry in stream["entries"] if entry["tick"] == 10]
    require(kinds == ["event", "dialogue", "maintenance", "checkpoint"], f"{kinds}")
    # A provider returning invalid JSON fails the tick (502) and is charged;
    # once the budget runs out the same tick completes deterministically.
    create(url, "mb-stuck", 9)
    profile(url, "mb-stuck", "carlos", "openai-compatible", "broken-model")
    budget(url, "mb-stuck", agent_id="carlos", call_limit=2)
    advance(url, "mb-stuck", 10, 502)
    advance(url, "mb-stuck", 10, 502)
    before = fake_model.count("broken-model")
    advance(url, "mb-stuck", 10)
    require(fake_model.count("broken-model") == before, "stuck tick called provider")
    unstuck = event(
        checkpoint(url, "mb-stuck", 10)["snapshot"], "reply_question_carlos"
    )
    require(unstuck["budget_exhausted"] is True, "stuck run did not resolve")
    return {
        "dialogue": dialogue,
        "digest": snap["state_digest"],
        "stuck": accounting(url, "mb-stuck")["budget"],
    }


def fork(url, run_id, fork_run_id, tick, policy=None, expected=200):
    payload = {"version": 1, "run_id": run_id, "fork_run_id": fork_run_id, "tick": tick}
    if policy is not None:
        payload["policy"] = policy
    return post(url, f"/runs/{run_id}/fork", payload, expected)


def verify_policy_snapshots(url, fake_model):
    create(url, "mb-legacy", 10)
    legacy = checkpoint(url, "mb-legacy", 10)["snapshot"]
    require("model_policy" not in legacy, "run without limits gained model_policy")
    create(url, "mb-policy")
    profile(url, "mb-policy", "carlos", **FAKE, mode="record", cassette_id="mb-pol")
    budget(url, "mb-policy", call_limit=10)
    advance(url, "mb-policy", 5)
    profile(url, "mb-policy", "carlos", "local-policy-v1", "local-policy-v1")
    budget(url, "mb-policy", agent_id="carlos", call_limit=0)
    advance(url, "mb-policy", 10)
    parent5 = checkpoint(url, "mb-policy", 5)
    parent10 = checkpoint(url, "mb-policy", 10)
    require(
        parent5["snapshot"]["model_profiles"][0]["mode"] == "record"
        and parent5["snapshot"]["model_policy"]["agent_limits"] == []
        and parent10["snapshot"]["model_profiles"][0]["provider"] == "local-policy-v1"
        and parent10["snapshot"]["model_policy"]["agent_limits"][0]["call_limit"] == 0,
        "checkpoints do not record the policy active at each tick",
    )
    require(
        event(parent10["snapshot"], "reply_question_carlos")["provider"]
        == "local-policy-v1",
        "parent tick 10 used the wrong policy",
    )
    # Plain fork at tick 5 restores the policy active at 5, without spend.
    fork(url, "mb-policy", "mb-fork-plain", 5)
    restored = accounting(url, "mb-fork-plain")
    require(
        restored["budget"]["call_limit"] == 10
        and restored["budget"]["calls_used"] == 0
        and restored["agents"][0]["profile"]["mode"] == "record"
        and restored["agents"][0]["budget"]["call_limit"] is None,
        f"fork did not restore the policy: {restored!r}",
    )
    require(
        checkpoint(url, "mb-fork-plain", 5)["state_digest"] == parent5["state_digest"],
        "plain fork changed the checkpoint",
    )
    before = fake_model.count("fake-model")
    advance(url, "mb-fork-plain", 10)
    require(fake_model.count("fake-model") - before == 1, "fork record call")
    plain10 = event(
        checkpoint(url, "mb-fork-plain", 10)["snapshot"], "reply_question_carlos"
    )
    require(
        plain10["provider"] == "openai-compatible",
        "fork used the parent's later policy",
    )
    require(accounting(url, "mb-fork-plain")["budget"]["calls_used"] == 1, "fork spend")
    require(accounting(url, "mb-policy")["budget"]["calls_used"] == 0, "parent spend")
    # Fork with an explicit policy switch; the parent stays untouched.
    switch = {
        "profiles": [
            {
                "agent_id": "carlos",
                "provider": "openai-compatible",
                "model": "fake-model",
                "mode": "replay",
                "cassette_id": "mb-pol",
            }
        ],
        "budgets": [{"agent_id": None}, {"agent_id": "carlos", "token_limit": 50}],
    }
    fork(url, "mb-policy", "mb-fork-switch", 5, switch)
    switched5 = checkpoint(url, "mb-fork-switch", 5)
    require(
        switched5["snapshot"]["model_profiles"][0]["mode"] == "replay"
        and switched5["snapshot"]["model_profiles"][0]["updated_tick"] == 5
        and switched5["snapshot"]["model_policy"]["run_limits"] is None
        and switched5["state_digest"] != parent5["state_digest"],
        "policy switch not captured in the fork checkpoint",
    )
    stream = post(
        url,
        "/runs/mb-fork-switch/stream",
        {"version": 1, "run_id": "mb-fork-switch", "after_seq": 0, "limit": 200},
    )
    last = [entry for entry in stream["entries"] if entry["kind"] == "checkpoint"][-1]
    require(
        last["payload"]["state_digest"] == switched5["state_digest"], "stream digest"
    )
    require(checkpoint(url, "mb-policy", 5) == parent5, "parent checkpoint changed")
    fork(url, "mb-policy", "mb-fork-switch", 5, switch)
    fork(url, "mb-policy", "mb-fork-switch", 5, {"profiles": [], "budgets": []}, 409)
    before = fake_model.count("fake-model")
    advance(url, "mb-fork-switch", 10)
    replay10 = event(
        checkpoint(url, "mb-fork-switch", 10)["snapshot"], "reply_question_carlos"
    )
    require(
        replay10["from_cassette"] is True
        and replay10["request_digest"] == plain10["request_digest"]
        and fake_model.count("fake-model") == before,
        "switched fork did not replay the recorded cassette",
    )
    bad_agent = {"profiles": [{**switch["profiles"][0], "agent_id": "nobody"}]}
    fork(url, "mb-policy", "mb-fork-bad", 5, bad_agent, 404)
    fork(
        url,
        "mb-policy",
        "mb-fork-bad",
        5,
        {"budgets": [{"agent_id": "maria", "call_limit": 1}]},
        409,
    )
    fork(
        url,
        "mb-policy",
        "mb-fork-bad",
        5,
        {"budgets": [{"call_limit": 1}, {"token_limit": 1}]},
        422,
    )
    bad_mode = {"profiles": [{**switch["profiles"][0], "cassette_id": None}]}
    fork(url, "mb-policy", "mb-fork-bad", 5, bad_mode, 422)
    fork(url, "mb-policy", "mb-fork-bad", 5, {"budgets": [{"call_limit": -1}]}, 422)
    return {
        "parent5": parent5,
        "parent10": parent10["state_digest"],
        "switched5": switched5,
        "plain10": plain10,
        "replay10": replay10,
    }


def database_url(db, name):
    parts = urlsplit(db)
    return urlunsplit(parts._replace(path="/" + name))


def verify_portable(db):
    from anga_python import portable

    exported = portable.export_document(db, ROOT, ["mb-fork-switch", "mb-respond"])
    runs = set(exported["run_ids"])
    require({"mb-policy", "mb-fork-switch", "mb-respond"} <= runs, "export runs")
    require(
        {row["run_id"] for row in exported["tables"]["run_model_budgets"]}
        == {"mb-policy"}
        and any(
            row["run_id"] == "mb-respond" for row in exported["tables"]["model_spend"]
        )
        and all("model_state_sha256" in item for item in exported["digests"].values()),
        "export misses model budget state",
    )
    with psycopg.connect(db, autocommit=True) as conn:
        for name in ("mb_import_new", "mb_import_old", "mb_import_bad"):
            conn.execute(f"DROP DATABASE IF EXISTS {name}")
            conn.execute(f"CREATE DATABASE {name}")
    try:
        target = database_url(db, "mb_import_new")
        portable.import_document(
            target, ROOT, portable.load_document(portable.canonical_bytes(exported))
        )
        with psycopg.connect(target) as conn:
            limits = conn.execute(
                "SELECT call_limit FROM run_model_budgets WHERE run_id='mb-policy'"
            ).fetchone()
        require(limits == (10,), "imported limits wrong")
        # An export from before model budgets: no new tables, no new digest.
        old = json.loads(json.dumps(exported))
        for table in ("run_model_budgets", "agent_model_budgets", "model_spend"):
            old["tables"].pop(table, None)
            old["columns"].pop(table, None)
        for item in old["digests"].values():
            item.pop("model_state_sha256")
        old["integrity"]["payload_sha256"] = portable.payload_digest(old)
        portable.import_document(
            database_url(db, "mb_import_old"),
            ROOT,
            portable.load_document(portable.canonical_bytes(old)),
        )
        # Edited spend with a recomputed payload hash is still refused.
        bad = json.loads(json.dumps(exported))
        bad["tables"]["model_spend"][0]["calls"] += 1
        bad["integrity"]["payload_sha256"] = portable.payload_digest(bad)
        try:
            portable.import_document(
                database_url(db, "mb_import_bad"),
                ROOT,
                portable.load_document(portable.canonical_bytes(bad)),
            )
        except portable.PortableError as exc:
            require(exc.code == "digest_mismatch", f"wrong refusal {exc.code}")
        else:
            raise AssertionError("edited model spend was imported")
    finally:
        with psycopg.connect(db, autocommit=True) as conn:
            for name in ("mb_import_new", "mb_import_old", "mb_import_bad"):
                conn.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


def verify_all(instances, fake_model):
    verify_fixture()
    parities = {}
    for engine, (url, db) in instances.items():
        parities[engine] = {
            "errors": verify_limits_and_errors(url),
            "respond": verify_respond_budget(url, fake_model),
            "retries": verify_retries(url, fake_model),
            "abandoned": verify_abandoned(url, fake_model),
            "concurrency": verify_concurrency(url, fake_model),
            "tick": verify_tick_exhausted(url, fake_model),
            "policy": verify_policy_snapshots(url, fake_model),
        }
        verify_portable(db)
        print(f"{engine}: model budgets, accounting, policy forks and export OK")
    if canonical(parities["python"]) != canonical(parities["rust"]):
        for key in parities["python"]:
            if canonical(parities["python"][key]) != canonical(parities["rust"][key]):
                raise AssertionError(
                    f"model budget parity mismatch in {key}: "
                    f"python={canonical(parities['python'][key])} "
                    f"rust={canonical(parities['rust'][key])}"
                )
    return {
        engine: accounting(url, "mb-respond") for engine, (url, _) in instances.items()
    }


def verify_after_restart(instances, persisted):
    for engine, (url, _) in instances.items():
        require(
            accounting(url, "mb-respond") == persisted[engine], "restart lost spend"
        )
        require(
            accounting(url, "mb-fork-switch")["agents"][0]["budget"]["token_limit"]
            == 50,
            "restart lost fork limits",
        )
