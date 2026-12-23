"""Phase 15 integration checks: retry-safe advance, mixed ownership, timings.

Imported by local.py. The checks run against both live engines and their
PostgreSQL stores, compare canonical results across engines and are repeated
after an engine restart.
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

import psycopg

ROOT = Path(__file__).resolve().parents[2]
HEADERS = {"Content-Type": "application/json"}
ASK_EVENT = {
    "tick": 3,
    "id": "ask_all",
    "kind": "message",
    "speaker": "maria",
    "text": "Should I lend João money? Did he repay you?",
    "visible_to": ["maria", "carlos", "joao"],
    "expects_reply": True,
    "subject_id": "joao",
}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def call(url, path, payload, expected=200):
    """POST JSON and return (status, body); assert ``expected`` when given."""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = Request(url + path, data=body, headers=HEADERS)
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=30) as response:
            status, result = response.status, json.load(response)
    except HTTPError as exc:
        status, result = exc.code, None
    if expected is not None and status != expected:
        raise AssertionError(f"{url}{path}: expected {expected}, got {status}")
    return status, result


def post(url, path, payload, expected=200):
    return call(url, path, payload, expected)[1]


def advance(run_id, until_tick, request_id=None, expected_tick=None):
    payload = {"version": 1, "run_id": run_id, "until_tick": until_tick}
    if request_id is not None:
        payload["request_id"] = request_id
    if expected_tick is not None:
        payload["expected_tick"] = expected_tick
    return payload


def state(url, run_id):
    return post(url, f"/runs/{run_id}/state", {"version": 1, "run_id": run_id})


def checkpoint(url, run_id, tick):
    return post(
        url,
        f"/runs/{run_id}/checkpoints/query",
        {"version": 1, "run_id": run_id, "tick": tick},
    )


def stream_entries(url, run_id):
    entries, after = [], 0
    while True:
        batch = post(
            url,
            f"/runs/{run_id}/stream",
            {"version": 1, "run_id": run_id, "after_seq": after, "limit": 1000},
        )
        entries.extend(batch["entries"])
        if not batch["has_more"]:
            return entries
        after = batch["next_seq"]


def read_view(url, run_id, kind):
    return post(url, f"/runs/{run_id}/{kind}", {"version": 1, "run_id": run_id})


def checkpoint_ticks(url, run_id):
    return [e["tick"] for e in stream_entries(url, run_id) if e["kind"] == "checkpoint"]


def send_and_disconnect(url, path, payload):
    """Send a full request and close the socket without reading the response."""
    parts = urlsplit(url)
    body = json.dumps(payload).encode("utf-8")
    head = (
        f"POST {path} HTTP/1.1\r\nHost: {parts.hostname}:{parts.port}\r\n"
        f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n"
        "Connection: close\r\n\r\n"
    ).encode("ascii")
    with socket.create_connection((parts.hostname, parts.port), timeout=5) as sock:
        sock.sendall(head + body)
        sock.shutdown(socket.SHUT_WR)


def verify_paired_validation():
    from anga_python import paired

    fixture = json.loads(
        (ROOT / "packages/fixtures/paired-validation.json").read_text()
    )
    for case in fixture["advance"]:
        stored = case["stored"]
        decision = paired.advance_decision(
            None if stored is None else (stored[0], stored[1]),
            case["until_tick"],
            case["expected_tick"],
            case["current_tick"],
            case["last_tick"],
        )
        if decision != case["decision"]:
            raise AssertionError(f"advance fixture {case['name']}: {decision}")
    for case in fixture["timings"]:
        if paired.timing_summary(case["durations"]) != case["summary"]:
            raise AssertionError(f"timing fixture mismatch: {case!r}")
    spec = fixture["awaiting"]
    awaiting = paired.awaiting_event(
        spec["message_id"],
        spec["tick"],
        spec["responder"],
        spec["asker"],
        spec["subject_id"],
    )
    if awaiting != spec["event"]:
        raise AssertionError(f"awaiting fixture mismatch: {awaiting!r}")
    for case in fixture["outcomes"]:
        if (
            paired.outcome_event(awaiting, case["tick"], case["answer_id"])
            != case["event"]
        ):
            raise AssertionError(f"outcome fixture mismatch: {case!r}")
    print("python: paired validation fixture OK")


def verify_safe_advance(engine, url, db):
    run = "sa-run"
    post(
        url,
        "/runs",
        {
            "version": 1,
            "run_id": run,
            "scenario": "forgotten-debt",
            "branch": "receipt",
        },
    )
    legacy = post(url, f"/runs/{run}/advance", advance(run, 1))
    if "advance" in legacy or legacy["current_tick"] != 1:
        raise AssertionError(f"{engine}: legacy advance changed shape {legacy!r}")
    first = post(url, f"/runs/{run}/advance", advance(run, 2, "r2", 1))
    if first["current_tick"] != 2 or first["advance"] != {
        "request_id": "r2",
        "expected_tick": 1,
        "from_tick": 1,
        "until_tick": 2,
    }:
        raise AssertionError(f"{engine}: guarded advance wrong {first!r}")
    if post(url, f"/runs/{run}/advance", advance(run, 2, "r2", 1)) != first:
        raise AssertionError(f"{engine}: identical retry did not replay")
    call(url, f"/runs/{run}/advance", advance(run, 3, "r2", 1), 409)
    call(url, f"/runs/{run}/advance", advance(run, 2, "r2"), 409)
    call(url, f"/runs/{run}/advance", advance(run, 3, "r3", 1), 409)
    call(url, f"/runs/{run}/advance", advance(run, 2, None, 2), 200)
    for bad in (
        dict(advance(run, 3), request_id=""),
        dict(advance(run, 3), request_id="has space"),
        dict(advance(run, 3), request_id=7),
        dict(advance(run, 3), expected_tick=-1),
        dict(advance(run, 3), expected_tick=True),
        dict(advance(run, 3), expected_tick=2.0),
    ):
        call(url, f"/runs/{run}/advance", bad, 422)
    if state(url, run)["current_tick"] != 2:
        raise AssertionError(f"{engine}: rejected requests advanced the run")

    # Concurrent duplicates of one request id serialize on the run row.
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(
            pool.map(
                lambda _: call(url, f"/runs/{run}/advance", advance(run, 3, "r3", 2)),
                range(8),
            )
        )
    if {canonical(body) for _, body in results} != {canonical(results[0][1])}:
        raise AssertionError(f"{engine}: concurrent duplicates disagree")
    if (
        results[0][1]["advance"]["from_tick"] != 2
        or state(url, run)["current_tick"] != 3
    ):
        raise AssertionError(f"{engine}: concurrent duplicates advanced twice")

    # Distinct requests guarded by the same tick: exactly one wins.
    with ThreadPoolExecutor(max_workers=6) as pool:
        statuses = sorted(
            pool.map(
                lambda index: call(
                    url, f"/runs/{run}/advance", advance(run, 4, f"c{index}", 3), None
                )[0],
                range(6),
            )
        )
    if (
        statuses != [200, 409, 409, 409, 409, 409]
        or state(url, run)["current_tick"] != 4
    ):
        raise AssertionError(f"{engine}: guarded race wrong {statuses!r}")

    # A client that disconnects before reading the response, then retries.
    send_and_disconnect(url, f"/runs/{run}/advance", advance(run, 5, "r5", 4))
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and state(url, run)["current_tick"] != 5:
        time.sleep(0.05)
    retried = post(url, f"/runs/{run}/advance", advance(run, 5, "r5", 4))
    if retried["current_tick"] != 5 or retried["advance"]["from_tick"] != 4:
        raise AssertionError(f"{engine}: disconnect retry advanced twice {retried!r}")
    if post(url, f"/runs/{run}/advance", advance(run, 5, "r5", 4)) != retried:
        raise AssertionError(f"{engine}: disconnect retry not stable")
    if checkpoint_ticks(url, run) != [0, 1, 2, 3, 4, 5]:
        raise AssertionError(
            f"{engine}: duplicate tick commits {checkpoint_ticks(url, run)}"
        )

    with psycopg.connect(db) as conn:
        rows = conn.execute(
            "SELECT request_id, from_tick, until_tick FROM run_advance_requests "
            "WHERE run_id=%s ORDER BY request_id",
            (run,),
        ).fetchall()
    winners = [row for row in rows if row[0].startswith("c")]
    if (
        [row for row in rows if not row[0].startswith("c")]
        != [
            ("r2", 1, 2),
            ("r3", 2, 3),
            ("r5", 4, 5),
        ]
        or len(winners) != 1
        or winners[0][1:] != (3, 4)
    ):
        raise AssertionError(f"{engine}: advance receipts wrong {rows!r}")

    timings = read_view(url, run, "timings")
    if (
        timings["engine"] != engine
        or timings["unit"] != "us"
        or [item["tick"] for item in timings["ticks"]] != [1, 2, 3, 4, 5]
        or any(
            type(item["duration_us"]) is not int or item["duration_us"] < 0
            for item in timings["ticks"]
        )
        or timings["summary"]["count"] != 5
        or timings["summary"]["max_us"]
        != max(item["duration_us"] for item in timings["ticks"])
    ):
        raise AssertionError(f"{engine}: timings wrong {timings!r}")
    call(url, "/runs/missing/timings", {"version": 1, "run_id": "missing"}, 404)
    call(url, f"/runs/{run}/timings", {"version": 1, "run_id": "other"}, 409)
    call(url, f"/runs/{run}/timings", {"version": 1, "run_id": run, "x": 1}, 422)

    # Guarded advances leave snapshots and digests identical to a plain run.
    plain = "sa-plain"
    post(
        url,
        "/runs",
        {
            "version": 1,
            "run_id": plain,
            "scenario": "forgotten-debt",
            "branch": "receipt",
        },
    )
    post(url, f"/runs/{plain}/advance", advance(plain, 5))
    digests = []
    for tick in range(6):
        guarded, reference = checkpoint(url, run, tick), checkpoint(url, plain, tick)
        if guarded["state_digest"] != reference["state_digest"]:
            raise AssertionError(f"{engine}: guarded advance changed digest at {tick}")
        digests.append(guarded["state_digest"])
    stripped = [
        {key: value for key, value in body.items() if key != "advance"}
        for body in (first, retried)
    ]
    return {
        "first": first,
        "retried": retried,
        "views": stripped,
        "digests": digests,
        "timing_shape": [item["tick"] for item in timings["ticks"]],
    }


def mixed_fork(url, fork_id, intervention_id):
    return post(
        url,
        "/runs/mo-base/interventions",
        {
            "version": 1,
            "run_id": "mo-base",
            "intervention_id": intervention_id,
            "fork_run_id": fork_id,
            "tick": 2,
            "actor": "lab",
            "origin": "phase 15 mixed ownership check",
            "event": ASK_EVENT,
        },
    )


def snapshot_events(snapshot, kinds):
    return [event["payload"] for event in snapshot["events"] if event["kind"] in kinds]


def verify_mixed_ownership(engine, url):
    post(
        url,
        "/runs",
        {
            "version": 1,
            "run_id": "mo-base",
            "scenario": "forgotten-debt",
            "branch": "receipt",
        },
    )
    post(url, "/runs/mo-base/advance", advance("mo-base", 2))
    results = {}
    for fork_id, answer in (("mo-ask", True), ("mo-silent", False)):
        mixed_fork(url, fork_id, f"iv-{fork_id}")
        post(
            url,
            f"/runs/{fork_id}/slots/claim",
            {
                "version": 1,
                "run_id": fork_id,
                "agent_id": "carlos",
                "controller": "human-1",
            },
        )
        post(
            url,
            f"/runs/{fork_id}/agents/joao/model-profile",
            {
                "version": 1,
                "run_id": fork_id,
                "agent_id": "joao",
                "provider": "local-policy-v1",
                "model": "local-policy-v1",
                "mode": "live",
                "cassette_id": None,
            },
        )
        # A model profile on a human-owned resident stays dormant.
        post(
            url,
            f"/runs/{fork_id}/agents/carlos/model-profile",
            {
                "version": 1,
                "run_id": fork_id,
                "agent_id": "carlos",
                "provider": "local-policy-v1",
                "model": "local-policy-v1",
                "mode": "live",
                "cassette_id": None,
            },
        )
        ownership = read_view(url, fork_id, "ownership")
        owners = {item["agent_id"]: item["owner"] for item in ownership["residents"]}
        if owners != {
            "carlos": "human",
            "joao": "model",
            "maria": "policy",
        } or ownership["counts"] != {"human": 1, "model": 1, "policy": 1}:
            raise AssertionError(f"{engine}: ownership wrong {ownership!r}")
        post(url, f"/runs/{fork_id}/advance", advance(fork_id, 3, f"{fork_id}-t3", 2))
        snap3 = checkpoint(url, fork_id, 3)["snapshot"]
        awaiting = snapshot_events(snap3, {"reply_awaiting"})
        dialogues = [item["id"] for item in snapshot_events(snap3, {"dialogue"})]
        if [item["id"] for item in awaiting] != [
            "await_ask_all_carlos"
        ] or dialogues != ["reply_ask_all_joao"]:
            raise AssertionError(
                f"{engine}: model spoke for a human {awaiting!r} {dialogues!r}"
            )
        usage = read_view(url, fork_id, "models/usage")
        if usage["calls"] != 1:
            raise AssertionError(f"{engine}: unexpected model calls {usage!r}")
        stream_kinds = {
            entry["payload"]["id"]: entry["kind"]
            for entry in stream_entries(url, fork_id)
            if isinstance(entry["payload"], dict) and "id" in entry["payload"]
        }
        if stream_kinds.get("await_ask_all_carlos") != "event":
            raise AssertionError(
                f"{engine}: awaiting stream entry wrong {stream_kinds!r}"
            )
        command = {
            "version": 1,
            "run_id": fork_id,
            "command_id": f"{fork_id}-answer",
            "agent_id": "carlos",
            "kind": "say",
            "to": "maria",
            "text": "He has not repaid me yet.",
        }
        call(url, f"/runs/{fork_id}/commands", command, 403)
        if answer:
            post(url, f"/runs/{fork_id}/commands", dict(command, controller="human-1"))
        post(url, f"/runs/{fork_id}/advance", advance(fork_id, 4, f"{fork_id}-t4", 3))
        snap4 = checkpoint(url, fork_id, 4)["snapshot"]
        outcomes = snapshot_events(snap4, {"reply_outcome"})
        expected = "answered" if answer else "unanswered"
        if (
            len(outcomes) != 1
            or outcomes[0]["outcome"] != expected
            or outcomes[0]["answer_id"] != (f"{fork_id}-answer" if answer else None)
            or outcomes[0]["tick"] != 4
        ):
            raise AssertionError(f"{engine}: reply outcome wrong {outcomes!r}")
        results[fork_id] = {
            "ownership": ownership,
            "snap3": snap3,
            "snap4": snap4,
            "digest4": checkpoint(url, fork_id, 4)["state_digest"],
        }
    # Releasing the slot hands the resident back to its model profile.
    post(
        url,
        "/runs/mo-silent/slots/release",
        {
            "version": 1,
            "run_id": "mo-silent",
            "agent_id": "carlos",
            "controller": "human-1",
        },
    )
    released = read_view(url, "mo-silent", "ownership")
    if {item["agent_id"]: item["owner"] for item in released["residents"]}[
        "carlos"
    ] != "model":
        raise AssertionError(
            f"{engine}: release did not hand back ownership {released!r}"
        )
    # A fork taken after the awaiting tick resolves to the same outcome.
    post(
        url,
        "/runs/mo-ask/fork",
        {"version": 1, "run_id": "mo-ask", "fork_run_id": "mo-ask-fork", "tick": 3},
    )
    post(url, "/runs/mo-ask-fork/advance", advance("mo-ask-fork", 4))
    if (
        checkpoint(url, "mo-ask-fork", 4)["state_digest"]
        != results["mo-ask"]["digest4"]
    ):
        raise AssertionError(f"{engine}: fork did not reproduce the reply outcome")
    results["released"] = released
    return results


def verify_slot_at_tick_zero(engine, url):
    """A resident can be claimed before the first tick; forks keep the slot."""
    run_id = "tz-run"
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
    initial = checkpoint(url, run_id, 0)["state_digest"]
    slot = {
        "version": 1,
        "run_id": run_id,
        "agent_id": "carlos",
        "controller": "human-1",
    }
    claimed = post(url, f"/runs/{run_id}/slots/claim", slot)
    if claimed["tick"] != 0 or claimed["status"] != "claimed":
        raise AssertionError(f"{engine}: tick 0 claim wrong: {claimed!r}")
    held = checkpoint(url, run_id, 0)
    if held["state_digest"] == initial or [
        item["agent_id"] for item in held["snapshot"]["slots"]
    ] != ["carlos"]:
        raise AssertionError(f"{engine}: tick 0 claim not in checkpoint: {held!r}")
    post(
        url,
        f"/runs/{run_id}/fork",
        {"version": 1, "run_id": run_id, "fork_run_id": "tz-fork", "tick": 0},
    )
    for target in (run_id, "tz-fork"):
        post(url, f"/runs/{target}/advance", advance(target, 10))
    ends = [checkpoint(url, target, 10) for target in (run_id, "tz-fork")]
    if ends[0]["state_digest"] != ends[1]["state_digest"]:
        raise AssertionError(f"{engine}: fork from a tick 0 claim diverged")
    if len(snapshot_events(ends[0]["snapshot"], {"reply_awaiting"})) != 1:
        raise AssertionError(f"{engine}: tick 0 human owner was not respected")
    post(
        url,
        "/runs",
        {
            "version": 1,
            "run_id": "tz-release",
            "scenario": "forgotten-debt",
            "branch": "receipt",
        },
    )
    other = {**slot, "run_id": "tz-release"}
    post(url, f"/runs/{other['run_id']}/slots/claim", other)
    released = post(url, f"/runs/{other['run_id']}/slots/release", other)
    if released["tick"] != 0 or released["status"] != "released":
        raise AssertionError(f"{engine}: tick 0 release wrong: {released!r}")
    return {
        "claimed": claimed,
        "held": held,
        "end": ends[0]["state_digest"],
        "released": released,
    }


def verify_paired_all(instances):
    verify_paired_validation()
    parities, persisted = {}, {}
    for engine, (url, db) in instances.items():
        safe = verify_safe_advance(engine, url, db)
        mixed = verify_mixed_ownership(engine, url)
        parities[engine] = {
            "views": safe["views"],
            "digests": safe["digests"],
            "timing_shape": safe["timing_shape"],
            "mixed": mixed,
            "tick_zero": verify_slot_at_tick_zero(engine, url),
        }
        persisted[engine] = {
            "first": safe["first"],
            "retried": safe["retried"],
            "ownership": read_view(url, "mo-ask", "ownership"),
        }
        print(
            f"{engine}: retry-safe advance, concurrency, disconnect and mixed ownership OK"
        )
    if canonical(parities["python"]) != canonical(parities["rust"]):
        for key in parities["python"]:
            if canonical(parities["python"][key]) != canonical(parities["rust"][key]):
                raise AssertionError(
                    f"paired parity mismatch in {key}: "
                    f"python={canonical(parities['python'][key])[:2000]} "
                    f"rust={canonical(parities['rust'][key])[:2000]}"
                )
    verify_benchmark_imbalance(instances)
    return persisted


def verify_benchmark_imbalance(instances):
    runner = ROOT / "scripts/benchmark_pairs.py"
    result = subprocess.run(
        [
            sys.executable,
            str(runner),
            "--python-url",
            instances["python"][0],
            "--rust-url",
            instances["rust"][0],
            "--pair",
            "escrow-relay:settled",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"benchmark runner failed: {result.stdout} {result.stderr}"
        )
    report = json.loads(result.stdout)
    imbalance = report["pairs"][0]["imbalance"]
    for engine in ("python", "rust"):
        summary = imbalance[engine]
        if (
            summary["count"] != 8
            or summary["median_us"] is None
            or summary["p95_us"] is None
        ):
            raise AssertionError(f"benchmark imbalance wrong: {imbalance!r}")
    if (
        "median_ratio" not in imbalance
        or report["imbalance"]["pairs_with_timings"] != 1
    ):
        raise AssertionError(f"benchmark imbalance summary missing: {report!r}")
    print("benchmark: per-engine tick timings and imbalance ratio reported")


def verify_paired_after_restart(instances, persisted):
    for engine, (url, _) in instances.items():
        before = persisted[engine]
        if (
            post(url, "/runs/sa-run/advance", advance("sa-run", 2, "r2", 1))
            != before["first"]
        ):
            raise AssertionError(f"{engine}: advance receipt lost on restart")
        if (
            post(url, "/runs/sa-run/advance", advance("sa-run", 5, "r5", 4))
            != before["retried"]
        ):
            raise AssertionError(f"{engine}: disconnect receipt lost on restart")
        call(url, "/runs/sa-run/advance", advance("sa-run", 3, "r2", 1), 409)
        call(url, "/runs/sa-run/advance", advance("sa-run", 6, "r6", 4), 409)
        if state(url, "sa-run")["current_tick"] != 5:
            raise AssertionError(f"{engine}: restart retry advanced the run")
        if canonical(read_view(url, "mo-ask", "ownership")) != canonical(
            before["ownership"]
        ):
            raise AssertionError(f"{engine}: ownership changed across restart")
        if read_view(url, "sa-run", "timings")["summary"]["count"] != 5:
            raise AssertionError(f"{engine}: timings lost on restart")
        print(f"{engine}: advance receipts, ownership and timings survived restart")
