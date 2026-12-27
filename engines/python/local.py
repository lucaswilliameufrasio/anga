"""Run the Python and Rust engines against disposable PostgreSQL 19 stores."""

import argparse
import asyncio
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

import psycopg
import websockets
from psycopg.types.json import Jsonb
from websockets.exceptions import ConnectionClosed

import combined_checks
import context_checks
import embedding_checks
import model_budget_checks
import paired_checks
import population_checks
import stream_checks
import subsystem_checks
import world_path_checks
from anga_python.schema import apply_schema
from dist_checks import verify_init_db, verify_portable

ROOT = Path(__file__).resolve().parents[2]
ENGINES = {
    "python": [str(Path(sys.executable).parent / "anga-python")],
    "rust": [str(ROOT / "engines/rust/target/debug/anga-rust")],
}
EMBEDDING_MODEL = "local-hash-v1"
JSON_HEADERS = {"Content-Type": "application/json"}


class FakeModelServer:
    """Offline OpenAI-compatible endpoint used only by the local test suite."""

    def __init__(self):
        self.requests = []
        self.lock = threading.Lock()
        self.retry_fail_remaining = 1
        self.retry_failures_served = 0
        self.embeddings = embedding_checks.FakeEmbeddings()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def send_json(self, status, payload):
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                if self.path.endswith("/embeddings"):
                    outer.embeddings.serve(self, raw)
                    return
                if self.path != "/v1/chat/completions":
                    self.send_json(404, {"error": {"message": "not found"}})
                    return
                try:
                    body = json.loads(raw.decode("utf-8"))
                except ValueError:
                    self.send_json(400, {"error": {"message": "invalid json"}})
                    return
                model = str(body.get("model", ""))
                messages = body.get("messages", [])
                with outer.lock:
                    outer.requests.append({"model": model, "messages": messages})
                if model == "slow-model":
                    time.sleep(1)
                if model == "retry-model":
                    with outer.lock:
                        fail = outer.retry_fail_remaining > 0
                        if fail:
                            outer.retry_fail_remaining -= 1
                            outer.retry_failures_served += 1
                    if fail:
                        self.send_json(
                            503,
                            {
                                "error": {
                                    "message": "transient",
                                    "type": "server_error",
                                }
                            },
                        )
                        return
                if model == "broken-model":
                    self.send_json(200, outer.openai_response("not-json", model))
                    return
                user_text = ""
                for message in reversed(messages):
                    if message.get("role") == "user":
                        content = message.get("content", "")
                        if isinstance(content, list):
                            user_text = "".join(
                                str(part.get("text", ""))
                                for part in content
                                if isinstance(part, dict)
                            )
                        else:
                            user_text = str(content)
                        break
                context = {}
                marker = "\nContext: "
                if marker in user_text:
                    try:
                        context = json.loads(user_text.split(marker, 1)[1])
                    except ValueError:
                        context = {}
                output = outer.fake_output(context)
                content = json.dumps(output, ensure_ascii=False, separators=(",", ":"))
                self.send_json(200, outer.openai_response(content, model))

        outer = self
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def openai_response(self, content, model):
        return {
            "id": "chatcmpl-fake",
            "object": "chat.completion",
            "created": 0,
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 10,
                "completion_tokens": 5,
                "total_tokens": 15,
            },
        }

    def fake_output(self, context):
        belief = context.get("loan_belief")
        subject = str(context.get("subject_id", ""))
        if not isinstance(belief, dict):
            return {
                "action": "wait",
                "text": "",
                "loan_belief": "unknown",
                "evidence_memory_ids": [],
            }
        value = belief.get("value")
        evidence = [str(belief.get("evidence_memory_id", ""))]
        if value == "paid":
            return {
                "action": "say",
                "text": f"{subject} has repaid me. I would lend again.",
                "loan_belief": "paid",
                "evidence_memory_ids": evidence,
            }
        if value == "overdue":
            return {
                "action": "say",
                "text": f"I have not received repayment from {subject}. I would wait.",
                "loan_belief": "overdue",
                "evidence_memory_ids": evidence,
            }
        if value == "open":
            return {
                "action": "say",
                "text": f"The matter with {subject} is still open.",
                "loan_belief": "open",
                "evidence_memory_ids": evidence,
            }
        return {
            "action": "wait",
            "text": "",
            "loan_belief": "unknown",
            "evidence_memory_ids": [],
        }

    def count(self, model):
        with self.lock:
            return sum(1 for item in self.requests if item["model"] == model)

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def fixtures():
    scenario = json.loads((ROOT / "packages/scenarios/forgotten-debt.json").read_text())
    for branch, name in [("rumor", "example"), ("receipt", "receipt")]:
        exchange = json.loads((ROOT / f"packages/contracts/{name}.json").read_text())
        data, reply = exchange["request"], exchange["response"]
        for key in ("version", "run_id", "tick", "agent_id"):
            if data[key] != reply[key]:
                raise ValueError(f"foreign {key} in {name}")
        events = scenario["events"] + scenario["branches"][branch]
        visible = {
            event["id"]: event
            for event in events
            if data["agent_id"] in event["visible_to"] and event["tick"] <= data["tick"]
        }
        supplied = set()
        for observation in data["observations"]:
            event = visible[observation["id"]]
            if any(event[key] != value for key, value in observation.items()):
                raise ValueError("observation differs from scenario")
            supplied.add(observation["id"])
        for memory in data["memories"]:
            if not memory["evidence"] or not set(memory["evidence"]) <= visible.keys():
                raise ValueError("invisible memory source")
            supplied.update(memory["evidence"])
        if not set(reply["evidence"]) <= supplied:
            raise ValueError("unavailable citation")
        yield branch, data, reply


def perception(run, agent, event, tick, source, speaker=None, text=None):
    return {
        "version": 1,
        "run_id": run,
        "agent_id": agent,
        "event_id": event,
        "tick": tick,
        "source": source,
        "speaker": speaker,
        "text": text,
    }


def memory(
    run,
    memory_id,
    agent,
    kind,
    text,
    source,
    evidence,
    importance,
    affect,
    created_tick,
    pinned=False,
):
    return {
        "version": 1,
        "run_id": run,
        "memory_id": memory_id,
        "agent_id": agent,
        "kind": kind,
        "text": text,
        "source": source,
        "evidence": evidence,
        "importance": importance,
        "affect": affect,
        "created_tick": created_tick,
        "pinned": pinned,
    }


def memory_fixture():
    perceptions = []
    memories = []
    for run, branch in (
        ("m-rumor", "rumor"),
        ("m-receipt", "receipt"),
        ("c-rumor", "rumor"),
        ("c-receipt", "receipt"),
        ("p-rumor", "rumor"),
        ("p-receipt", "receipt"),
    ):
        perceptions.extend(
            [
                perception(
                    run, "carlos", "loan", 1, "direct", text="Carlos lent Joao money."
                ),
                perception(run, "carlos", "hat", 2, "direct", text="A blue hat."),
                perception(
                    run, "carlos", "late", 5, "direct", text="The loan is overdue."
                ),
                perception(
                    run,
                    "carlos",
                    "claim",
                    6,
                    "reported",
                    speaker="maria",
                    text="I heard Joao paid Carlos back.",
                ),
                perception(
                    run,
                    "carlos",
                    "question",
                    10,
                    "reported",
                    speaker="maria",
                    text="Should I lend Joao money? Did he repay you?",
                ),
                perception(
                    run, "joao", "loan", 1, "direct", text="Joao received a loan."
                ),
                perception(
                    run, "joao", "late", 5, "direct", text="The loan is overdue."
                ),
                perception(
                    run,
                    "maria",
                    "claim",
                    6,
                    "direct",
                    speaker="maria",
                    text="I heard Joao already paid Carlos back.",
                ),
                perception(
                    run,
                    "maria",
                    "question",
                    10,
                    "direct",
                    speaker="maria",
                    text="Should I lend Joao money? Did he repay him?",
                ),
            ]
        )
        if branch == "receipt":
            perceptions.extend(
                [
                    perception(
                        run, "carlos", "payment", 9, "direct", text="Payment received."
                    ),
                    perception(
                        run, "joao", "payment", 9, "direct", text="Payment sent."
                    ),
                ]
            )
        memories.extend(
            [
                memory(
                    run,
                    "loan_carlos",
                    "carlos",
                    "episodic",
                    "I lent Joao 2000 units, due on day 5.",
                    "direct",
                    ["loan"],
                    0.9,
                    0.1,
                    1,
                    pinned=True,
                ),
                memory(
                    run,
                    "hat_carlos",
                    "carlos",
                    "episodic",
                    "A passerby wore a blue hat.",
                    "direct",
                    ["hat"],
                    0.05,
                    0.0,
                    2,
                ),
                memory(
                    run,
                    "late_carlos",
                    "carlos",
                    "episodic",
                    "The deadline passed without payment from Joao.",
                    "direct",
                    ["late"],
                    0.8,
                    0.6,
                    5,
                ),
                memory(
                    run,
                    "claim_carlos",
                    "carlos",
                    "social",
                    "Maria heard Joao repaid me.",
                    "reported",
                    ["claim"],
                    0.5,
                    0.1,
                    6,
                ),
                memory(
                    run,
                    "claim_maria",
                    "maria",
                    "social",
                    "I heard Joao already paid Carlos back.",
                    "reported",
                    ["claim"],
                    0.5,
                    0.1,
                    6,
                ),
                memory(
                    run,
                    "question_maria",
                    "maria",
                    "episodic",
                    "I asked Carlos whether Joao repaid him.",
                    "direct",
                    ["question"],
                    0.3,
                    0.0,
                    10,
                ),
            ]
        )
        if branch == "receipt":
            memories.append(
                memory(
                    run,
                    "payment_carlos",
                    "carlos",
                    "episodic",
                    "I received 2000 units from Joao on day 9.",
                    "direct",
                    ["payment"],
                    0.9,
                    0.8,
                    9,
                )
            )
    maint_run = "m-maint"
    for index in range(1, 5):
        perceptions.append(
            perception(
                maint_run, "carlos", f"e{index}", 1, "direct", text=f"event {index}"
            )
        )
    memories.extend(
        [
            memory(
                maint_run,
                "old_incidental",
                "carlos",
                "episodic",
                "A passing cart rolled by.",
                "direct",
                ["e1"],
                0.05,
                0.0,
                1,
            ),
            memory(
                maint_run,
                "old_pinned",
                "carlos",
                "working",
                "I promised to repay a favor.",
                "direct",
                ["e2"],
                0.05,
                0.0,
                1,
                pinned=True,
            ),
            memory(
                maint_run,
                "old_important",
                "carlos",
                "semantic",
                "A useful detail about the market.",
                "direct",
                ["e3"],
                0.1,
                0.0,
                1,
            ),
            memory(
                maint_run,
                "recent_incidental",
                "carlos",
                "episodic",
                "A bird sang nearby.",
                "direct",
                ["e4"],
                0.05,
                0.0,
                4,
            ),
        ]
    )
    concurrency_perception = perception(
        "m-concurrency", "carlos", "c1", 1, "direct", text="Concurrency source."
    )
    concurrency_memory = memory(
        "m-concurrency",
        "idem_carlos",
        "carlos",
        "episodic",
        "A single concurrent memory event.",
        "direct",
        ["c1"],
        0.2,
        0.0,
        1,
    )
    return {
        "perceptions": perceptions + [concurrency_perception],
        "memories": memories,
        "concurrency_memory": concurrency_memory,
    }


def expected_memory(payload):
    result = dict(payload)
    result["evidence"] = sorted(payload["evidence"])
    result["version"] = 1
    result["retired_tick"] = None
    result["last_used_tick"] = None
    result["embedding_model"] = EMBEDDING_MODEL
    return result


def initialize(db, recordings):
    apply_schema(db, ROOT)
    with psycopg.connect(db) as conn:
        for _, data, reply in recordings:
            conn.execute(
                "INSERT INTO recordings VALUES (%s,%s,%s,%s,%s)",
                (
                    data["run_id"],
                    data["tick"],
                    data["agent_id"],
                    Jsonb(data),
                    Jsonb(reply),
                ),
            )


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def http(url, body=None, expected=200, headers=None):
    request = Request(url, data=body, headers=headers or JSON_HEADERS)
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=5) as response:
            actual = response.status
            result = json.load(response)
    except HTTPError as exc:
        actual = exc.code
        result = None
    if actual != expected:
        raise AssertionError(f"{url}: expected {expected}, got {actual}")
    return result


def post_json(url, path, payload, expected=200, headers=None):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return http(url + path, body, expected, headers or JSON_HEADERS)


def expect_status(url, path, payload, status, headers=None):
    post_json(url, path, payload, status, headers)


def wait_ready(process, url):
    deadline = time.monotonic() + 30
    while process.poll() is None and time.monotonic() < deadline:
        try:
            status = http(url + "/ready")
        except URLError:
            time.sleep(0.1)
            continue
        if status != {"postgres": 19, "pgvector": "1.0.0", "nearest": "near"}:
            raise AssertionError(status)
        return
    raise RuntimeError(f"engine failed to start at {url}")


def verify(instances, recordings):
    oracle = json.loads((ROOT / "evaluations/forgotten-debt.json").read_text())
    for engine, (url, db) in instances.items():
        with psycopg.connect(db) as conn:
            if conn.execute("SELECT count(*) FROM decisions").fetchone() != (0,):
                raise AssertionError("stores not isolated")
            for branch, data, reply in recordings:
                endpoint = f"{url}/runs/{data['run_id']}/decisions"
                body = json.dumps(data).encode()
                http(endpoint, json.dumps(dict(data, run_id="foreign")).encode(), 409)
                http(endpoint, json.dumps(dict(data, version=2)).encode(), 422)
                http(endpoint, b'{"version":1,' + body[1:], 422)
                http(endpoint, json.dumps(dict(data, observations=[])).encode(), 409)
                http(endpoint, json.dumps(dict(data, agent_id="maria")).encode(), 404)
                http(
                    endpoint,
                    body,
                    403,
                    {
                        "Content-Type": "application/json",
                        "Origin": "https://example.org",
                    },
                )
                with ThreadPoolExecutor(max_workers=4) as pool:
                    tasks = [pool.submit(http, endpoint, body) for _ in range(4)]
                    results = [task.result() for task in tasks]
                if results != [reply] * 4:
                    raise AssertionError(f"{engine}: inconsistent replay")
                expected = oracle["branches"][branch]
                if (
                    reply["loan_belief"] != expected["loan_belief"]
                    or reply["evidence"] != expected["required_evidence"]
                ):
                    raise AssertionError("recording does not match expected outcome")
                rows = conn.execute(
                    "SELECT input,output FROM decisions WHERE run_id=%s",
                    (data["run_id"],),
                ).fetchall()
                if rows != [(data, reply)]:
                    raise AssertionError("incorrect persisted decision")
            if conn.execute("SELECT count(*) FROM decisions").fetchone() != (2,):
                raise AssertionError("unexpected writes")
        print(
            f"{engine}: both branches, invalid requests, concurrent replay and persistence OK"
        )


def seed_memory(instances, fixture):
    for engine, (url, _) in instances.items():
        for item in fixture["perceptions"]:
            response = post_json(url, f"/runs/{item['run_id']}/perceptions", item)
            if response != item:
                raise AssertionError(
                    f"{engine}: perception mismatch {response!r} != {item!r}"
                )
        for item in fixture["memories"]:
            response = post_json(url, f"/runs/{item['run_id']}/memories", item)
            expected = expected_memory(item)
            if response != expected:
                raise AssertionError(
                    f"{engine}: memory mismatch {response!r} != {expected!r}"
                )
        print(f"{engine}: phase 2 memory fixture seeded")


def retrieve_checks(url, fixture):
    concurrency = fixture["concurrency_memory"]
    expected = expected_memory(concurrency)
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks = [
            pool.submit(post_json, url, "/runs/m-concurrency/memories", concurrency)
            for _ in range(4)
        ]
        results = [task.result() for task in tasks]
    if results != [expected] * 4:
        raise AssertionError("concurrent memory creation diverged")
    expect_status(
        url,
        "/runs/m-concurrency/memories",
        {**concurrency, "pinned": True},
        409,
    )

    loan = next(
        item
        for item in fixture["memories"]
        if item["run_id"] == "m-rumor" and item["memory_id"] == "loan_carlos"
    )
    if post_json(url, "/runs/m-rumor/memories", loan) != expected_memory(loan):
        raise AssertionError("idempotent memory create failed")
    expect_status(url, "/runs/m-rumor/memories", {**loan, "pinned": False}, 409)
    expect_status(
        url,
        "/runs/m-rumor/memories",
        {**loan, "run_id": "m-receipt"},
        409,
    )
    for changes in (
        {"kind": "unknown"},
        {"importance": 1.2},
        {"memory_id": "duplicate_evidence", "evidence": ["loan", "loan"]},
        {"unexpected": 1},
        {"text": ""},
    ):
        expect_status(url, "/runs/m-rumor/memories", {**loan, **changes}, 422)
    maria_bad = memory(
        "m-rumor",
        "maria_bad",
        "maria",
        "episodic",
        "I saw the loan document.",
        "direct",
        ["loan"],
        0.5,
        0.0,
        1,
    )
    expect_status(url, "/runs/m-rumor/memories", maria_bad, 409)
    expect_status(
        url,
        "/runs/m-rumor/memories/retrieve",
        {
            "version": 1,
            "run_id": "m-rumor",
            "agent_id": "carlos",
            "tick": 10,
            "query": "!!!",
        },
        422,
    )
    expect_status(
        url,
        "/runs/m-rumor/memories/retrieve",
        {
            "version": 1,
            "run_id": "m-receipt",
            "agent_id": "carlos",
            "tick": 10,
            "query": "blue hat",
        },
        409,
    )
    expect_status(
        url,
        "/runs/m-rumor/perceptions",
        {
            "version": 1,
            "run_id": "m-rumor",
            "agent_id": "carlos",
            "event_id": "loan",
            "tick": 2,
            "source": "direct",
            "speaker": None,
            "text": None,
        },
        409,
    )
    expect_status(
        url,
        "/runs/m-rumor/memories",
        loan,
        403,
        {"Content-Type": "text/plain"},
    )
    expect_status(
        url,
        "/runs/m-rumor/memories",
        loan,
        403,
        {"Content-Type": "application/json", "Origin": "https://example.org"},
    )
    expect_status(url, "/runs/m-rumor/memories", {**loan, "version": 2}, 422)


def retrieve(url, request):
    return post_json(url, f"/runs/{request['run_id']}/memories/retrieve", request)


def maintain(url, request):
    return post_json(url, f"/runs/{request['run_id']}/memories/maintenance", request)


def retrieval_request(run, agent, tick, query, top_k=10):
    return {
        "version": 1,
        "run_id": run,
        "agent_id": agent,
        "tick": tick,
        "query": query,
        "top_k": top_k,
        "ticks_per_day": 1,
    }


def maintenance_request(run, tick, ticks_per_day=1):
    return {
        "version": 1,
        "run_id": run,
        "tick": tick,
        "ticks_per_day": ticks_per_day,
    }


def ids(response):
    return [item["memory_id"] for item in response["memories"]]


def evidence_in(response):
    result = set()
    for item in response["pinned"] + response["memories"]:
        result.update(item["evidence"])
    return result


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def check_memory_properties(url, fixture):
    retrieve_checks(url, fixture)
    before_hat = retrieve(url, retrieval_request("m-rumor", "carlos", 7, "blue hat"))
    if "hat_carlos" not in ids(before_hat):
        raise AssertionError("hat memory should be retrievable before maintenance")

    for run in ("m-rumor", "m-receipt"):
        if maintain(url, maintenance_request(run, 7))["retired"] != []:
            raise AssertionError(f"{run} retired too early at tick 7")
        if maintain(url, maintenance_request(run, 8))["retired"] != ["hat_carlos"]:
            raise AssertionError(f"{run} did not retire hat at tick 8")
        if maintain(url, maintenance_request(run, 8))["retired"] != []:
            raise AssertionError(f"{run} maintenance was not idempotent")

    if maintain(url, maintenance_request("m-maint", 6))["retired"] != []:
        raise AssertionError("m-maint retired at age five")
    if maintain(url, maintenance_request("m-maint", 7))["retired"] != [
        "old_incidental"
    ]:
        raise AssertionError("m-maint boundary or pinned retirement wrong")
    if maintain(url, maintenance_request("m-maint", 8))["retired"] != []:
        raise AssertionError("m-maint retired too many memories at tick 8")

    rumor = retrieve(
        url, retrieval_request("m-rumor", "carlos", 10, "deadline payment Joao")
    )
    if [item["memory_id"] for item in rumor["pinned"]] != ["loan_carlos"]:
        raise AssertionError("rumor pinned memory wrong")
    if ids(rumor)[0] != "late_carlos":
        raise AssertionError("rumor top retrieved memory wrong")
    if "loan_carlos" in ids(rumor) or "payment_carlos" in ids(rumor):
        raise AssertionError("rumor leaked pinned or receipt memory")
    if "hat_carlos" in ids(rumor):
        raise AssertionError("rumor retained retired hat")
    if (
        next(item for item in rumor["memories"] if item["memory_id"] == "claim_carlos")[
            "source"
        ]
        != "reported"
    ):
        raise AssertionError("reported provenance lost")

    receipt = retrieve(
        url, retrieval_request("m-receipt", "carlos", 10, "received payment Joao")
    )
    if ids(receipt)[0] != "payment_carlos" or "hat_carlos" in ids(receipt):
        raise AssertionError("receipt retrieval wrong")
    if [item["memory_id"] for item in receipt["pinned"]] != ["loan_carlos"]:
        raise AssertionError("receipt pinned memory wrong")

    maria = retrieve(url, retrieval_request("m-rumor", "maria", 10, "Joao paid loan"))
    if set(ids(maria)) != {"claim_maria", "question_maria"} or maria["pinned"] != []:
        raise AssertionError("Maria retrieved another owner's memory")
    if evidence_in(maria) & {"loan", "late", "payment"}:
        raise AssertionError("Maria leaked loan evidence")

    historical = retrieve(url, retrieval_request("m-rumor", "carlos", 7, "blue hat"))
    at_eight = retrieve(url, retrieval_request("m-rumor", "carlos", 8, "blue hat"))
    if "hat_carlos" not in ids(historical) or "hat_carlos" in ids(at_eight):
        raise AssertionError("retired memory history was rewritten")

    before_recent = retrieve(
        url, retrieval_request("m-maint", "carlos", 8, "passing cart bird")
    )
    if [item["memory_id"] for item in before_recent["pinned"]] != ["old_pinned"]:
        raise AssertionError("pinned low-importance memory was retired or ranked")
    if not {"old_important", "recent_incidental"} <= set(ids(before_recent)):
        raise AssertionError("unexpected active memories before day 10")
    if {"old_incidental", "old_pinned"} & set(ids(before_recent)):
        raise AssertionError("retired or pinned memory in ranked results")

    if maintain(url, maintenance_request("m-maint", 10))["retired"] != [
        "recent_incidental"
    ]:
        raise AssertionError("m-maint tick 10 retirement wrong")
    after_recent = retrieve(
        url, retrieval_request("m-maint", "carlos", 10, "passing cart bird")
    )
    if [item["memory_id"] for item in after_recent["pinned"]] != ["old_pinned"]:
        raise AssertionError("pinned memory disappeared after tick 10")
    if set(ids(after_recent)) != {"old_important"}:
        raise AssertionError("m-maint ranked memory set at tick 10 wrong")


def persisted_snapshot(url):
    snapshot = {}
    queries = [
        (
            "carlos_rumor",
            retrieval_request("m-rumor", "carlos", 10, "deadline payment Joao"),
        ),
        (
            "carlos_receipt",
            retrieval_request("m-receipt", "carlos", 10, "received payment Joao"),
        ),
        ("maria_rumor", retrieval_request("m-rumor", "maria", 10, "Joao paid loan")),
        ("hat_tick7", retrieval_request("m-rumor", "carlos", 7, "blue hat")),
        ("hat_tick8", retrieval_request("m-rumor", "carlos", 8, "blue hat")),
        ("maint_tick8", retrieval_request("m-maint", "carlos", 8, "passing cart bird")),
        (
            "maint_tick10",
            retrieval_request("m-maint", "carlos", 10, "passing cart bird"),
        ),
    ]
    for name, request in queries:
        snapshot[name] = retrieve(url, request)
    snapshot["repeat_maintenance"] = [
        maintain(url, maintenance_request("m-rumor", 8)),
        maintain(url, maintenance_request("m-maint", 10)),
    ]
    return snapshot


def verify_memory(instances, fixture):
    snapshots = {}
    for engine, (url, _) in instances.items():
        check_memory_properties(url, fixture)
        snapshots[engine] = persisted_snapshot(url)
        print(f"{engine}: memory retrieval, isolation, forgetting and provenance OK")
    if canonical(snapshots["python"]) != canonical(snapshots["rust"]):
        for key in snapshots["python"]:
            if canonical(snapshots["python"][key]) != canonical(snapshots["rust"][key]):
                raise AssertionError(
                    f"engine parity mismatch in {key}: "
                    f"python={canonical(snapshots['python'][key])} "
                    f"rust={canonical(snapshots['rust'][key])}"
                )
        raise AssertionError("engine parity mismatch in response key ordering")
    return snapshots


def verify_after_restart(instances, snapshots):
    for engine, (url, _) in instances.items():
        current = persisted_snapshot(url)
        if canonical(current) != canonical(snapshots[engine]):
            raise AssertionError(f"{engine}: memory state did not survive restart")
        print(f"{engine}: persisted memory state survived restart")


def belief_revise_payload(
    run,
    agent,
    subject,
    predicate,
    value,
    memory_id,
    tick,
    confidence=0.9,
    settles=None,
):
    return {
        "version": 1,
        "run_id": run,
        "agent_id": agent,
        "subject_id": subject,
        "predicate": predicate,
        "value": value,
        "confidence": confidence,
        "evidence_memory_id": memory_id,
        "tick": tick,
        "settles_memory_id": settles,
    }


def belief_query_payload(run, agent, subject, predicate, tick):
    return {
        "version": 1,
        "run_id": run,
        "agent_id": agent,
        "subject_id": subject,
        "predicate": predicate,
        "tick": tick,
    }


def relationship_update_payload(
    run,
    agent,
    target,
    tick,
    delta,
    memory_id,
    affection_delta=0.0,
    attraction_delta=0.0,
):
    return {
        "version": 1,
        "run_id": run,
        "agent_id": agent,
        "target_id": target,
        "tick": tick,
        "delta": delta,
        "affection_delta": affection_delta,
        "attraction_delta": attraction_delta,
        "evidence_memory_id": memory_id,
    }


def relationship_query_payload(run, agent, target, tick):
    return {
        "version": 1,
        "run_id": run,
        "agent_id": agent,
        "target_id": target,
        "tick": tick,
    }


def reflect_payload(
    run,
    memory_id,
    agent,
    text,
    supporting_memory_ids,
    importance=0.6,
    affect=0.2,
    created_tick=6,
):
    return {
        "version": 1,
        "run_id": run,
        "memory_id": memory_id,
        "agent_id": agent,
        "text": text,
        "supporting_memory_ids": supporting_memory_ids,
        "importance": importance,
        "affect": affect,
        "created_tick": created_tick,
    }


def post_belief_revise(url, payload, expected=200):
    return post_json(
        url, f"/runs/{payload['run_id']}/beliefs/revise", payload, expected
    )


def query_belief(url, payload):
    return post_json(url, f"/runs/{payload['run_id']}/beliefs/query", payload)


def post_relationship_update(url, payload, expected=200):
    return post_json(
        url, f"/runs/{payload['run_id']}/relationships/update", payload, expected
    )


def query_relationship(url, payload):
    return post_json(url, f"/runs/{payload['run_id']}/relationships/query", payload)


def post_reflect(url, payload, expected=200):
    return post_json(
        url, f"/runs/{payload['run_id']}/memories/reflect", payload, expected
    )


def cognition_rumor_reflection():
    return reflect_payload(
        "c-rumor",
        "reflection_carlos",
        "carlos",
        "Joao may have repaid me, but I have no receipt.",
        ["late_carlos", "claim_carlos"],
        created_tick=6,
    )


def cognition_receipt_reflection():
    return reflect_payload(
        "c-receipt",
        "reflection_carlos",
        "carlos",
        "Joao paid late on day 9.",
        ["late_carlos", "payment_carlos"],
        importance=0.7,
        affect=0.5,
        created_tick=9,
    )


def persisted_cognition_snapshot(url):
    snapshot = {
        "rumor_belief_t1": query_belief(
            url, belief_query_payload("c-rumor", "carlos", "joao", "loan_status", 1)
        ),
        "rumor_belief_t6": query_belief(
            url, belief_query_payload("c-rumor", "carlos", "joao", "loan_status", 6)
        ),
        "receipt_belief_t1": query_belief(
            url, belief_query_payload("c-receipt", "carlos", "joao", "loan_status", 1)
        ),
        "receipt_belief_t6": query_belief(
            url, belief_query_payload("c-receipt", "carlos", "joao", "loan_status", 6)
        ),
        "receipt_belief_t9": query_belief(
            url, belief_query_payload("c-receipt", "carlos", "joao", "loan_status", 9)
        ),
        "rumor_relationship_t1": query_relationship(
            url, relationship_query_payload("c-rumor", "carlos", "joao", 1)
        ),
        "rumor_relationship_t5": query_relationship(
            url, relationship_query_payload("c-rumor", "carlos", "joao", 5)
        ),
        "rumor_relationship_t10": query_relationship(
            url, relationship_query_payload("c-rumor", "carlos", "joao", 10)
        ),
        "receipt_relationship_t5": query_relationship(
            url, relationship_query_payload("c-receipt", "carlos", "joao", 5)
        ),
        "receipt_relationship_t9": query_relationship(
            url, relationship_query_payload("c-receipt", "carlos", "joao", 9)
        ),
        "receipt_retrieve_t5": retrieve(
            url,
            retrieval_request("c-receipt", "carlos", 5, "loan deadline payment Joao"),
        ),
        "receipt_retrieve_t10": retrieve(
            url,
            retrieval_request("c-receipt", "carlos", 10, "loan payment receipt Joao"),
        ),
        "rumor_retrieve_t6": retrieve(
            url,
            retrieval_request("c-rumor", "carlos", 6, "deadline payment Joao"),
        ),
        "rumor_reflection_retry": post_reflect(url, cognition_rumor_reflection()),
        "receipt_reflection_retry": post_reflect(url, cognition_receipt_reflection()),
    }
    return snapshot


def verify_cognition(url, fixture):
    parity = {}
    # Rumor branch: direct observations establish and revise a belief; hearsay cannot.
    open_revision = post_belief_revise(
        url,
        belief_revise_payload(
            "c-rumor",
            "carlos",
            "joao",
            "loan_status",
            "open",
            "loan_carlos",
            1,
            confidence=0.9,
        ),
    )
    if (
        open_revision["changed"] is not True
        or open_revision["reason"] != "created"
        or open_revision["belief"]["value"] != "open"
        or open_revision["settled_memory_id"] is not None
    ):
        raise AssertionError("belief creation failed")
    parity["rumor_open"] = open_revision

    overdue_revision = post_belief_revise(
        url,
        belief_revise_payload(
            "c-rumor",
            "carlos",
            "joao",
            "loan_status",
            "overdue",
            "late_carlos",
            5,
            confidence=0.95,
        ),
    )
    if (
        overdue_revision["changed"] is not True
        or overdue_revision["reason"] != "revised"
        or overdue_revision["belief"]["value"] != "overdue"
        or overdue_revision["belief"]["valid_from_tick"] != 5
        or overdue_revision["belief"]["valid_until_tick"] is not None
    ):
        raise AssertionError("belief revision failed")
    parity["rumor_overdue"] = overdue_revision

    hist1 = query_belief(
        url, belief_query_payload("c-rumor", "carlos", "joao", "loan_status", 1)
    )
    hist4 = query_belief(
        url, belief_query_payload("c-rumor", "carlos", "joao", "loan_status", 4)
    )
    hist5 = query_belief(
        url, belief_query_payload("c-rumor", "carlos", "joao", "loan_status", 5)
    )
    if (
        hist1["belief"]["value"] != "open"
        or hist1["belief"]["valid_until_tick"] != 5
        or hist4["belief"]["value"] != "open"
        or hist5["belief"]["value"] != "overdue"
        or hist5["belief"]["valid_until_tick"] is not None
    ):
        raise AssertionError("belief interval history wrong")
    parity["rumor_history"] = [hist1, hist4, hist5]

    rumor_attempt = post_belief_revise(
        url,
        belief_revise_payload(
            "c-rumor",
            "carlos",
            "joao",
            "loan_status",
            "paid",
            "claim_carlos",
            6,
            confidence=0.4,
            settles="loan_carlos",
        ),
    )
    if (
        rumor_attempt["changed"] is not False
        or rumor_attempt["reason"] != "reported_evidence_only"
        or rumor_attempt["belief"]["value"] != "overdue"
        or rumor_attempt["settled_memory_id"] is not None
    ):
        raise AssertionError("reported evidence revised a direct belief")
    parity["rumor_hearsay"] = rumor_attempt
    hist6 = query_belief(
        url, belief_query_payload("c-rumor", "carlos", "joao", "loan_status", 6)
    )
    if (
        hist6["belief"]["value"] != "overdue"
        or hist6["belief"]["evidence_memory_id"] != "late_carlos"
    ):
        raise AssertionError("hearsay changed the active belief")
    parity["rumor_belief_t6"] = hist6

    retry_overdue = post_belief_revise(
        url,
        belief_revise_payload(
            "c-rumor",
            "carlos",
            "joao",
            "loan_status",
            "overdue",
            "late_carlos",
            5,
            confidence=0.95,
        ),
    )
    if canonical(retry_overdue) != canonical(overdue_revision):
        raise AssertionError("belief revision retry was not idempotent")
    expect_status(
        url,
        "/runs/c-rumor/beliefs/revise",
        belief_revise_payload(
            "c-rumor",
            "carlos",
            "joao",
            "loan_status",
            "paid",
            "late_carlos",
            5,
            confidence=0.95,
        ),
        409,
    )
    expect_status(
        url,
        "/runs/c-rumor/beliefs/revise",
        belief_revise_payload(
            "c-rumor",
            "carlos",
            "joao",
            "loan_status",
            "paid",
            "claim_carlos",
            4,
            confidence=0.5,
        ),
        409,
    )
    expect_status(
        url,
        "/runs/c-rumor/beliefs/revise",
        belief_revise_payload(
            "c-rumor",
            "carlos",
            "joao",
            "loan_status",
            "open",
            "loan_carlos",
            1,
            confidence=1.2,
        ),
        422,
    )
    expect_status(
        url,
        "/runs/c-rumor/beliefs/revise",
        belief_revise_payload(
            "c-rumor",
            "maria",
            "joao",
            "loan_status",
            "open",
            "loan_carlos",
            1,
        ),
        409,
    )
    maria_belief = query_belief(
        url, belief_query_payload("c-rumor", "maria", "joao", "loan_status", 1)
    )
    if maria_belief["belief"] is not None:
        raise AssertionError("Maria has a belief without owning evidence")
    parity["rumor_maria_belief"] = maria_belief

    # Trust history: loan builds trust, default lowers it.
    rel_open = post_relationship_update(
        url,
        relationship_update_payload("c-rumor", "carlos", "joao", 1, 0.5, "loan_carlos"),
    )
    if (
        rel_open["trust"] != 0.5
        or rel_open["valid_from_tick"] != 1
        or rel_open["valid_until_tick"] is not None
    ):
        raise AssertionError("relationship creation failed")
    rel_default = post_relationship_update(
        url,
        relationship_update_payload(
            "c-rumor", "carlos", "joao", 5, -0.3, "late_carlos"
        ),
    )
    if rel_default["trust"] != 0.2 or rel_default["valid_from_tick"] != 5:
        raise AssertionError("trust decrease wrong")
    parity["rumor_relationship_updates"] = [rel_open, rel_default]
    rel_retry = post_relationship_update(
        url,
        relationship_update_payload(
            "c-rumor", "carlos", "joao", 5, -0.3, "late_carlos"
        ),
    )
    if canonical(rel_retry) != canonical(rel_default):
        raise AssertionError("relationship retry was not idempotent")
    expect_status(
        url,
        "/runs/c-rumor/relationships/update",
        relationship_update_payload("c-rumor", "carlos", "joao", 5, 0.1, "late_carlos"),
        409,
    )
    expect_status(
        url,
        "/runs/c-rumor/relationships/update",
        relationship_update_payload(
            "c-rumor", "carlos", "carlos", 6, 0.1, "late_carlos"
        ),
        422,
    )
    expect_status(
        url,
        "/runs/c-rumor/relationships/update",
        relationship_update_payload("c-rumor", "carlos", "joao", 6, 1.5, "late_carlos"),
        422,
    )
    expect_status(
        url,
        "/runs/c-rumor/relationships/update",
        relationship_update_payload("c-rumor", "maria", "joao", 1, 0.1, "loan_carlos"),
        409,
    )
    rel_hist1 = query_relationship(
        url, relationship_query_payload("c-rumor", "carlos", "joao", 1)
    )
    rel_hist5 = query_relationship(
        url, relationship_query_payload("c-rumor", "carlos", "joao", 5)
    )
    rel_hist10 = query_relationship(
        url, relationship_query_payload("c-rumor", "carlos", "joao", 10)
    )
    if (
        rel_hist1["relationship"]["trust"] != 0.5
        or rel_hist1["relationship"]["valid_until_tick"] != 5
        or rel_hist5["relationship"]["trust"] != 0.2
        or rel_hist5["relationship"]["valid_until_tick"] is not None
        or rel_hist10["relationship"]["trust"] != 0.2
    ):
        raise AssertionError("relationship interval history wrong")
    parity["rumor_relationships"] = [rel_hist1, rel_hist5, rel_hist10]

    # Reflection preserves uncertainty and links supporting memories.
    rumor_reflection_payload = cognition_rumor_reflection()
    rumor_reflection = post_reflect(url, rumor_reflection_payload)
    rumor_memory = rumor_reflection["memory"]
    if (
        rumor_reflection["supporting_memory_ids"] != ["claim_carlos", "late_carlos"]
        or rumor_memory["kind"] != "reflective"
        or rumor_memory["source"] != "reported"
        or rumor_memory["evidence"] != ["claim", "late"]
        or rumor_memory["pinned"] is not False
    ):
        raise AssertionError("rumor reflection provenance wrong")
    if canonical(post_reflect(url, rumor_reflection_payload)) != canonical(
        rumor_reflection
    ):
        raise AssertionError("reflection retry was not idempotent")
    parity["rumor_reflection"] = rumor_reflection
    expect_status(
        url,
        "/runs/c-rumor/memories/reflect",
        {**rumor_reflection_payload, "supporting_memory_ids": ["late_carlos"]},
        409,
    )
    expect_status(
        url,
        "/runs/c-rumor/memories/reflect",
        {**rumor_reflection_payload, "supporting_memory_ids": ["missing_memory"]},
        409,
    )
    expect_status(
        url,
        "/runs/c-rumor/memories/reflect",
        {
            **rumor_reflection_payload,
            "memory_id": "late_carlos",
            "supporting_memory_ids": ["late_carlos"],
        },
        422,
    )
    expect_status(
        url,
        "/runs/c-rumor/memories/reflect",
        {
            **rumor_reflection_payload,
            "supporting_memory_ids": ["late_carlos", "late_carlos"],
        },
        422,
    )
    expect_status(
        url,
        "/runs/c-rumor/memories/reflect",
        {**rumor_reflection_payload, "importance": 1.2},
        422,
    )
    expect_status(
        url,
        "/runs/c-rumor/memories/reflect",
        {**rumor_reflection_payload, "memory_id": "bad_text", "text": "!!!"},
        422,
    )

    # Receipt branch: direct payment evidence revises belief and settles the loan.
    receipt_open = post_belief_revise(
        url,
        belief_revise_payload(
            "c-receipt",
            "carlos",
            "joao",
            "loan_status",
            "open",
            "loan_carlos",
            1,
            confidence=0.9,
        ),
    )
    receipt_overdue = post_belief_revise(
        url,
        belief_revise_payload(
            "c-receipt",
            "carlos",
            "joao",
            "loan_status",
            "overdue",
            "late_carlos",
            5,
            confidence=0.95,
        ),
    )
    receipt_paid = post_belief_revise(
        url,
        belief_revise_payload(
            "c-receipt",
            "carlos",
            "joao",
            "loan_status",
            "paid",
            "payment_carlos",
            9,
            confidence=0.99,
            settles="loan_carlos",
        ),
    )
    if (
        receipt_open["reason"] != "created"
        or receipt_overdue["reason"] != "revised"
        or receipt_paid["changed"] is not True
        or receipt_paid["reason"] != "revised"
        or receipt_paid["belief"]["value"] != "paid"
        or receipt_paid["belief"]["evidence_source"] != "direct"
        or receipt_paid["settled_memory_id"] != "loan_carlos"
    ):
        raise AssertionError("receipt belief revision failed")
    parity["receipt_beliefs"] = [receipt_open, receipt_overdue, receipt_paid]
    receipt_retry = post_belief_revise(
        url,
        belief_revise_payload(
            "c-receipt",
            "carlos",
            "joao",
            "loan_status",
            "paid",
            "payment_carlos",
            9,
            confidence=0.99,
            settles="loan_carlos",
        ),
    )
    if canonical(receipt_retry) != canonical(receipt_paid):
        raise AssertionError("receipt revision retry was not idempotent")
    expect_status(
        url,
        "/runs/c-receipt/beliefs/revise",
        belief_revise_payload(
            "c-receipt",
            "carlos",
            "joao",
            "loan_status",
            "paid",
            "payment_carlos",
            9,
            confidence=0.5,
            settles="loan_carlos",
        ),
        409,
    )
    receipt_hist6 = query_belief(
        url, belief_query_payload("c-receipt", "carlos", "joao", "loan_status", 6)
    )
    receipt_hist9 = query_belief(
        url, belief_query_payload("c-receipt", "carlos", "joao", "loan_status", 9)
    )
    if (
        receipt_hist6["belief"]["value"] != "overdue"
        or receipt_hist9["belief"]["value"] != "paid"
        or receipt_hist9["belief"]["evidence_memory_id"] != "payment_carlos"
    ):
        raise AssertionError("receipt belief history wrong")
    parity["receipt_belief_history"] = [receipt_hist6, receipt_hist9]

    receipt_rel_open = post_relationship_update(
        url,
        relationship_update_payload(
            "c-receipt", "carlos", "joao", 1, 0.5, "loan_carlos"
        ),
    )
    receipt_rel_overdue = post_relationship_update(
        url,
        relationship_update_payload(
            "c-receipt", "carlos", "joao", 5, -0.3, "late_carlos"
        ),
    )
    receipt_rel_paid = post_relationship_update(
        url,
        relationship_update_payload(
            "c-receipt", "carlos", "joao", 9, 0.1, "payment_carlos"
        ),
    )
    if (
        receipt_rel_open["trust"] != 0.5
        or receipt_rel_overdue["trust"] != 0.2
        or receipt_rel_paid["trust"] != 0.3
    ):
        raise AssertionError("receipt trust trajectory wrong")
    parity["receipt_relationships"] = [
        receipt_rel_open,
        receipt_rel_overdue,
        receipt_rel_paid,
    ]
    receipt_hist5 = query_relationship(
        url, relationship_query_payload("c-receipt", "carlos", "joao", 5)
    )
    receipt_hist9 = query_relationship(
        url, relationship_query_payload("c-receipt", "carlos", "joao", 9)
    )
    if (
        receipt_hist5["relationship"]["trust"] != 0.2
        or receipt_hist5["relationship"]["valid_until_tick"] != 9
        or receipt_hist9["relationship"]["trust"] != 0.3
    ):
        raise AssertionError("receipt relationship history wrong")
    parity["receipt_relationship_history"] = [receipt_hist5, receipt_hist9]

    # Settlement moves the pinned loan into ranked retrieval from tick 9 onward,
    # while historical retrieval at tick 5 still treats it as pinned.
    receipt_t5 = retrieve(
        url,
        retrieval_request("c-receipt", "carlos", 5, "loan deadline payment Joao"),
    )
    receipt_t10 = retrieve(
        url,
        retrieval_request("c-receipt", "carlos", 10, "loan payment receipt Joao"),
    )
    if (
        [item["memory_id"] for item in receipt_t5["pinned"]] != ["loan_carlos"]
        or "loan_carlos" not in ids(receipt_t10)
        or receipt_t10["pinned"] != []
    ):
        raise AssertionError("historical unpin semantics wrong")
    parity["receipt_retrieval"] = [receipt_t5, receipt_t10]

    receipt_reflection = post_reflect(url, cognition_receipt_reflection())
    receipt_memory = receipt_reflection["memory"]
    if (
        receipt_memory["source"] != "direct"
        or receipt_memory["evidence"] != ["late", "payment"]
        or receipt_memory["kind"] != "reflective"
        or receipt_reflection["supporting_memory_ids"]
        != ["late_carlos", "payment_carlos"]
    ):
        raise AssertionError("receipt reflection provenance wrong")
    parity["receipt_reflection"] = receipt_reflection
    expect_status(
        url,
        "/runs/c-receipt/memories/reflect",
        reflect_payload(
            "c-receipt",
            "reflection_maria",
            "maria",
            "Joao paid Carlos.",
            ["payment_carlos"],
            created_tick=9,
        ),
        409,
    )

    persisted = persisted_cognition_snapshot(url)
    return parity, persisted


def verify_cognition_all(instances, fixture):
    parities = {}
    persisted = {}
    for engine, (url, _) in instances.items():
        parities[engine], persisted[engine] = verify_cognition(url, fixture)
        print(f"{engine}: belief revision, trust history and reflection OK")
    if canonical(parities["python"]) != canonical(parities["rust"]):
        for key in parities["python"]:
            if canonical(parities["python"][key]) != canonical(parities["rust"][key]):
                raise AssertionError(
                    f"cognition parity mismatch in {key}: "
                    f"python={canonical(parities['python'][key])} "
                    f"rust={canonical(parities['rust'][key])}"
                )
        raise AssertionError("cognition parity mismatch in response ordering")
    if canonical(persisted["python"]) != canonical(persisted["rust"]):
        for key in persisted["python"]:
            if canonical(persisted["python"][key]) != canonical(persisted["rust"][key]):
                raise AssertionError(
                    f"cognition snapshot parity mismatch in {key}: "
                    f"python={canonical(persisted['python'][key])} "
                    f"rust={canonical(persisted['rust'][key])}"
                )
        raise AssertionError("cognition snapshot parity mismatch")
    return persisted


def verify_cognition_after_restart(instances, persisted):
    for engine, (url, _) in instances.items():
        current = persisted_cognition_snapshot(url)
        if canonical(current) != canonical(persisted[engine]):
            raise AssertionError(f"{engine}: cognition state did not survive restart")
        print(f"{engine}: persisted cognition state survived restart")


def profile_update_payload(
    run,
    agent,
    tick,
    openness,
    conscientiousness,
    extraversion,
    agreeableness,
    neuroticism,
):
    return {
        "version": 1,
        "run_id": run,
        "agent_id": agent,
        "tick": tick,
        "openness": openness,
        "conscientiousness": conscientiousness,
        "extraversion": extraversion,
        "agreeableness": agreeableness,
        "neuroticism": neuroticism,
    }


def profile_query_payload(run, agent, tick):
    return {"version": 1, "run_id": run, "agent_id": agent, "tick": tick}


def emotion_appraise_payload(
    run,
    agent,
    tick,
    appraisal,
    intensity,
    source_memory_id,
    ticks_per_day=1,
):
    return {
        "version": 1,
        "run_id": run,
        "agent_id": agent,
        "tick": tick,
        "appraisal": appraisal,
        "intensity": intensity,
        "source_memory_id": source_memory_id,
        "ticks_per_day": ticks_per_day,
    }


def emotion_query_payload(run, agent, tick):
    return {"version": 1, "run_id": run, "agent_id": agent, "tick": tick}


def post_profile(url, payload, expected=200):
    return post_json(
        url, f"/runs/{payload['run_id']}/agents/profile", payload, expected
    )


def query_profile(url, payload):
    return post_json(url, f"/runs/{payload['run_id']}/agents/profile/query", payload)


def post_emotion(url, payload, expected=200):
    return post_json(
        url, f"/runs/{payload['run_id']}/emotions/appraise", payload, expected
    )


def query_emotion(url, payload):
    return post_json(url, f"/runs/{payload['run_id']}/emotions/query", payload)


CARLOS_TRAITS = {
    "openness": 0.6,
    "conscientiousness": 0.8,
    "extraversion": 0.3,
    "agreeableness": 0.7,
    "neuroticism": 0.4,
}


def persisted_phase4_snapshot(url):
    return {
        "rumor_profile_t9": query_profile(
            url, profile_query_payload("p-rumor", "carlos", 9)
        ),
        "rumor_profile_t10": query_profile(
            url, profile_query_payload("p-rumor", "carlos", 10)
        ),
        "rumor_profile_maria": query_profile(
            url, profile_query_payload("p-rumor", "maria", 1)
        ),
        "receipt_profile_t9": query_profile(
            url, profile_query_payload("p-receipt", "carlos", 9)
        ),
        "rumor_emotion_t5": query_emotion(
            url, emotion_query_payload("p-rumor", "carlos", 5)
        ),
        "rumor_emotion_t6": query_emotion(
            url, emotion_query_payload("p-rumor", "carlos", 6)
        ),
        "rumor_emotion_t10": query_emotion(
            url, emotion_query_payload("p-rumor", "carlos", 10)
        ),
        "receipt_emotion_t8": query_emotion(
            url, emotion_query_payload("p-receipt", "carlos", 8)
        ),
        "receipt_emotion_t9": query_emotion(
            url, emotion_query_payload("p-receipt", "carlos", 9)
        ),
        "receipt_emotion_t10": query_emotion(
            url, emotion_query_payload("p-receipt", "carlos", 10)
        ),
        "rumor_relationship_t1": query_relationship(
            url, relationship_query_payload("p-rumor", "carlos", "joao", 1)
        ),
        "rumor_relationship_t5": query_relationship(
            url, relationship_query_payload("p-rumor", "carlos", "joao", 5)
        ),
        "rumor_relationship_t10": query_relationship(
            url, relationship_query_payload("p-rumor", "carlos", "joao", 10)
        ),
        "profile_retry": post_profile(
            url,
            profile_update_payload(
                "p-rumor", "carlos", 10, **{**CARLOS_TRAITS, "neuroticism": 0.8}
            ),
        ),
        "rumor_relationship_retry": post_relationship_update(
            url,
            relationship_update_payload(
                "p-rumor",
                "carlos",
                "joao",
                5,
                -0.3,
                "late_carlos",
                affection_delta=-0.6,
                attraction_delta=-0.3,
            ),
        ),
        "receipt_emotion_retry": post_emotion(
            url,
            emotion_appraise_payload(
                "p-receipt", "carlos", 9, "repayment", 0.9, "payment_carlos"
            ),
        ),
    }


def verify_phase4(url, fixture):
    parity = {}
    rumor_profile = post_profile(
        url, profile_update_payload("p-rumor", "carlos", 1, **CARLOS_TRAITS)
    )
    expected_profile = {
        "version": 1,
        "run_id": "p-rumor",
        "agent_id": "carlos",
        "valid_from_tick": 1,
        "valid_until_tick": None,
        **CARLOS_TRAITS,
    }
    if rumor_profile != expected_profile:
        raise AssertionError(f"profile creation wrong: {rumor_profile!r}")
    if (
        post_profile(
            url, profile_update_payload("p-rumor", "carlos", 1, **CARLOS_TRAITS)
        )
        != rumor_profile
    ):
        raise AssertionError("profile retry was not idempotent")
    expect_status(
        url,
        "/runs/p-rumor/agents/profile",
        profile_update_payload(
            "p-rumor", "carlos", 1, **{**CARLOS_TRAITS, "neuroticism": 0.5}
        ),
        409,
    )
    expect_status(
        url,
        "/runs/p-rumor/agents/profile",
        profile_update_payload(
            "p-rumor", "carlos", 1, **{**CARLOS_TRAITS, "openness": 1.2}
        ),
        422,
    )
    receipt_profile = post_profile(
        url, profile_update_payload("p-receipt", "carlos", 1, **CARLOS_TRAITS)
    )
    parity["profiles_initial"] = [rumor_profile, receipt_profile]

    if (
        query_emotion(url, emotion_query_payload("p-rumor", "carlos", 2))["state"]
        is not None
    ):
        raise AssertionError("emotion existed before first appraisal")
    default_payload = emotion_appraise_payload(
        "p-rumor", "carlos", 5, "default", 0.8, "late_carlos"
    )
    default_event = post_emotion(url, default_payload)
    if (
        default_event["valence"] != -0.38
        or default_event["arousal"] != 0.266
        or default_event["label"] != "distress"
        or default_event["ticks_per_day"] != 1
        or default_event["source_memory_id"] != "late_carlos"
    ):
        raise AssertionError(f"default appraisal wrong: {default_event!r}")
    if post_emotion(url, default_payload) != default_event:
        raise AssertionError("emotion appraisal retry was not idempotent")
    expect_status(
        url,
        "/runs/p-rumor/emotions/appraise",
        {**default_payload, "intensity": 0.5},
        409,
    )
    expect_status(
        url,
        "/runs/p-rumor/emotions/appraise",
        emotion_appraise_payload("p-rumor", "carlos", 4, "gift", 0.5, "loan_carlos"),
        409,
    )
    expect_status(
        url,
        "/runs/p-rumor/emotions/appraise",
        emotion_appraise_payload("p-rumor", "maria", 5, "default", 0.8, "late_carlos"),
        409,
    )
    expect_status(
        url,
        "/runs/p-rumor/emotions/appraise",
        {
            **emotion_appraise_payload(
                "p-rumor", "carlos", 6, "gift", 0.5, "loan_carlos"
            ),
            "appraisal": "unknown",
        },
        422,
    )
    expect_status(
        url,
        "/runs/p-rumor/emotions/appraise",
        emotion_appraise_payload("p-rumor", "carlos", 6, "gift", 1.2, "loan_carlos"),
        422,
    )
    gift_event = post_emotion(
        url,
        emotion_appraise_payload("p-rumor", "carlos", 6, "gift", 0.5, "loan_carlos"),
    )
    if (
        gift_event["valence"] != -0.121606
        or gift_event["arousal"] != 0.282374
        or gift_event["label"] != "calm"
    ):
        raise AssertionError(f"gift appraisal/decay wrong: {gift_event!r}")
    parity["rumor_emotions"] = [default_event, gift_event]
    rumor_emotion_t5 = query_emotion(url, emotion_query_payload("p-rumor", "carlos", 5))
    rumor_emotion_t6 = query_emotion(url, emotion_query_payload("p-rumor", "carlos", 6))
    if (
        rumor_emotion_t5["state"]["valence"] != -0.38
        or rumor_emotion_t5["state"]["arousal"] != 0.266
        or rumor_emotion_t5["state"]["last_appraisal_tick"] != 5
        or rumor_emotion_t5["state"]["last_appraisal"] != "default"
        or rumor_emotion_t6["state"]["valence"] != -0.121606
        or rumor_emotion_t6["state"]["last_appraisal_tick"] != 6
        or rumor_emotion_t6["state"]["label"] != "calm"
    ):
        raise AssertionError("rumor emotion history wrong")
    parity["rumor_emotion_queries"] = [rumor_emotion_t5, rumor_emotion_t6]

    receipt_default = post_emotion(
        url,
        emotion_appraise_payload(
            "p-receipt", "carlos", 5, "default", 0.8, "late_carlos"
        ),
    )
    receipt_repay_payload = emotion_appraise_payload(
        "p-receipt", "carlos", 9, "repayment", 0.9, "payment_carlos"
    )
    receipt_repay = post_emotion(url, receipt_repay_payload)
    if (
        receipt_default["valence"] != -0.38
        or receipt_repay["valence"] != 0.254197
        or receipt_repay["arousal"] != 0.276562
        or receipt_repay["label"] != "calm"
    ):
        raise AssertionError(f"receipt emotion appraisal wrong: {receipt_repay!r}")
    if post_emotion(url, receipt_repay_payload) != receipt_repay:
        raise AssertionError("receipt emotion retry was not idempotent")
    expect_status(
        url,
        "/runs/p-receipt/emotions/appraise",
        {**receipt_repay_payload, "intensity": 0.5},
        409,
    )
    expect_status(
        url,
        "/runs/p-receipt/emotions/appraise",
        emotion_appraise_payload("p-receipt", "carlos", 8, "gift", 0.5, "loan_carlos"),
        409,
    )
    parity["receipt_emotions"] = [receipt_default, receipt_repay]
    receipt_emotion_t10 = query_emotion(
        url, emotion_query_payload("p-receipt", "carlos", 10)
    )
    receipt_emotion_t8 = query_emotion(
        url, emotion_query_payload("p-receipt", "carlos", 8)
    )
    if (
        receipt_emotion_t10["state"]["valence"] != 0.201756
        or receipt_emotion_t10["state"]["arousal"] != 0.219507
        or receipt_emotion_t10["state"]["last_appraisal_tick"] != 9
        or receipt_emotion_t10["state"]["last_appraisal"] != "repayment"
        or receipt_emotion_t8["state"]["valence"] != -0.19
        or receipt_emotion_t8["state"]["arousal"] != 0.133
        or receipt_emotion_t8["state"]["last_appraisal_tick"] != 5
        or receipt_emotion_t8["state"]["label"] != "calm"
    ):
        raise AssertionError("receipt emotion decay/history wrong")
    parity["receipt_emotion_queries"] = [receipt_emotion_t8, receipt_emotion_t10]

    updated_payload = profile_update_payload(
        "p-rumor", "carlos", 10, **{**CARLOS_TRAITS, "neuroticism": 0.8}
    )
    updated_profile = post_profile(url, updated_payload)
    if (
        updated_profile["valid_from_tick"] != 10
        or updated_profile["valid_until_tick"] is not None
        or updated_profile["neuroticism"] != 0.8
    ):
        raise AssertionError("profile update wrong")
    if post_profile(url, updated_payload) != updated_profile:
        raise AssertionError("profile update retry was not idempotent")
    expect_status(
        url,
        "/runs/p-rumor/agents/profile",
        {**updated_payload, "neuroticism": 0.1},
        409,
    )
    expect_status(
        url,
        "/runs/p-rumor/agents/profile",
        profile_update_payload(
            "p-rumor", "carlos", 9, **{**CARLOS_TRAITS, "openness": 0.1}
        ),
        409,
    )
    profile_t9 = query_profile(url, profile_query_payload("p-rumor", "carlos", 9))
    profile_t10 = query_profile(url, profile_query_payload("p-rumor", "carlos", 10))
    profile_maria = query_profile(url, profile_query_payload("p-rumor", "maria", 1))
    if (
        profile_t9["profile"]["neuroticism"] != 0.4
        or profile_t9["profile"]["valid_until_tick"] != 10
        or profile_t10["profile"]["neuroticism"] != 0.8
        or profile_maria["profile"] is not None
    ):
        raise AssertionError("profile history wrong")
    parity["profiles_updated"] = [
        updated_profile,
        profile_t9,
        profile_t10,
        profile_maria,
    ]

    rel_open = post_relationship_update(
        url,
        relationship_update_payload(
            "p-rumor",
            "carlos",
            "joao",
            1,
            0.5,
            "loan_carlos",
            affection_delta=0.4,
            attraction_delta=0.2,
        ),
    )
    if (
        rel_open["trust"] != 0.5
        or rel_open["affection"] != 0.4
        or rel_open["attraction"] != 0.2
        or rel_open["affection_delta"] != 0.4
        or rel_open["attraction_delta"] != 0.2
    ):
        raise AssertionError(f"relationship dimensions creation wrong: {rel_open!r}")
    rel_default_payload = relationship_update_payload(
        "p-rumor",
        "carlos",
        "joao",
        5,
        -0.3,
        "late_carlos",
        affection_delta=-0.6,
        attraction_delta=-0.3,
    )
    rel_default = post_relationship_update(url, rel_default_payload)
    if (
        rel_default["trust"] != 0.2
        or rel_default["affection"] != -0.2
        or rel_default["attraction"] != 0.0
        or rel_default["valid_from_tick"] != 5
        or rel_default["valid_until_tick"] is not None
    ):
        raise AssertionError(f"relationship dimensions update wrong: {rel_default!r}")
    if post_relationship_update(url, rel_default_payload) != rel_default:
        raise AssertionError("relationship dimension retry was not idempotent")
    expect_status(
        url,
        "/runs/p-rumor/relationships/update",
        {**rel_default_payload, "attraction_delta": 0.2},
        409,
    )
    expect_status(
        url,
        "/runs/p-rumor/relationships/update",
        relationship_update_payload("p-rumor", "carlos", "joao", 4, 0.1, "late_carlos"),
        409,
    )
    expect_status(
        url,
        "/runs/p-rumor/relationships/update",
        relationship_update_payload(
            "p-rumor", "carlos", "joao", 6, 0.1, "late_carlos", affection_delta=1.1
        ),
        422,
    )
    expect_status(
        url,
        "/runs/p-rumor/relationships/update",
        relationship_update_payload("p-rumor", "maria", "joao", 1, 0.1, "late_carlos"),
        409,
    )
    rel_hist1 = query_relationship(
        url, relationship_query_payload("p-rumor", "carlos", "joao", 1)
    )
    rel_hist5 = query_relationship(
        url, relationship_query_payload("p-rumor", "carlos", "joao", 5)
    )
    rel_hist10 = query_relationship(
        url, relationship_query_payload("p-rumor", "carlos", "joao", 10)
    )
    if (
        rel_hist1["relationship"]["trust"] != 0.5
        or rel_hist1["relationship"]["affection"] != 0.4
        or rel_hist1["relationship"]["attraction"] != 0.2
        or rel_hist1["relationship"]["valid_until_tick"] != 5
        or rel_hist5["relationship"]["affection"] != -0.2
        or rel_hist5["relationship"]["attraction"] != 0.0
        or rel_hist10["relationship"]["trust"] != 0.2
    ):
        raise AssertionError("relationship dimension history wrong")
    parity["relationship_dimensions"] = [
        rel_open,
        rel_default,
        rel_hist1,
        rel_hist5,
        rel_hist10,
    ]

    persisted = persisted_phase4_snapshot(url)
    return parity, persisted


def verify_phase4_all(instances, fixture):
    parities = {}
    persisted = {}
    for engine, (url, _) in instances.items():
        parities[engine], persisted[engine] = verify_phase4(url, fixture)
        print(
            f"{engine}: profiles, emotion appraisal/decay and relationship dimensions OK"
        )
    if canonical(parities["python"]) != canonical(parities["rust"]):
        for key in parities["python"]:
            if canonical(parities["python"][key]) != canonical(parities["rust"][key]):
                raise AssertionError(
                    f"phase 4 parity mismatch in {key}: "
                    f"python={canonical(parities['python'][key])} "
                    f"rust={canonical(parities['rust'][key])}"
                )
        raise AssertionError("phase 4 parity mismatch in response ordering")
    if canonical(persisted["python"]) != canonical(persisted["rust"]):
        for key in persisted["python"]:
            if canonical(persisted["python"][key]) != canonical(persisted["rust"][key]):
                raise AssertionError(
                    f"phase 4 snapshot parity mismatch in {key}: "
                    f"python={canonical(persisted['python'][key])} "
                    f"rust={canonical(persisted['rust'][key])}"
                )
        raise AssertionError("phase 4 snapshot parity mismatch")
    return persisted


def verify_phase4_after_restart(instances, persisted):
    for engine, (url, _) in instances.items():
        current = persisted_phase4_snapshot(url)
        if canonical(current) != canonical(persisted[engine]):
            raise AssertionError(f"{engine}: phase 4 state did not survive restart")
        print(
            f"{engine}: persisted profile/emotion/relationship state survived restart"
        )


def run_create_payload(run_id, branch, scenario="forgotten-debt"):
    return {
        "version": 1,
        "run_id": run_id,
        "scenario": scenario,
        "branch": branch,
    }


def run_state_payload(run_id):
    return {"version": 1, "run_id": run_id}


def advance_payload(run_id, until_tick):
    return {"version": 1, "run_id": run_id, "until_tick": until_tick}


def checkpoint_query_payload(run_id, tick):
    return {"version": 1, "run_id": run_id, "tick": tick}


def fork_payload(run_id, fork_run_id, tick, branch=None):
    payload = {
        "version": 1,
        "run_id": run_id,
        "fork_run_id": fork_run_id,
        "tick": tick,
    }
    if branch is not None:
        payload["branch"] = branch
    return payload


def command_payload(
    run_id, command_id, agent_id, to, kind, text=None, amount=None, controller=None
):
    payload = {
        "version": 1,
        "run_id": run_id,
        "command_id": command_id,
        "agent_id": agent_id,
        "kind": kind,
        "to": to,
    }
    if text is not None:
        payload["text"] = text
    if amount is not None:
        payload["amount"] = amount
    if controller is not None:
        payload["controller"] = controller
    return payload


def post_command(url, payload, expected=200):
    return post_json(url, f"/runs/{payload['run_id']}/commands", payload, expected)


def stream_payload(run_id, after_seq=0, limit=100):
    return {
        "version": 1,
        "run_id": run_id,
        "after_seq": after_seq,
        "limit": limit,
    }


def post_run_create(url, payload, expected=200):
    return post_json(url, "/runs", payload, expected)


def post_run_state(url, run_id):
    return post_json(url, f"/runs/{run_id}/state", run_state_payload(run_id))


def post_advance(url, run_id, until_tick, expected=200):
    return post_json(
        url, f"/runs/{run_id}/advance", advance_payload(run_id, until_tick), expected
    )


def post_checkpoint_query(url, payload, expected=200):
    return post_json(
        url,
        f"/runs/{payload['run_id']}/checkpoints/query",
        payload,
        expected,
    )


def post_checkpoint_create(url, run_id):
    return post_json(url, f"/runs/{run_id}/checkpoints", run_state_payload(run_id))


def post_stream(url, payload):
    return post_json(url, f"/runs/{payload['run_id']}/stream", payload)


def post_fork(url, payload, expected=200):
    return post_json(url, f"/runs/{payload['run_id']}/fork", payload, expected)


def runtime_persisted_snapshot(url):
    return {
        "rumor_state": post_run_state(url, "rt-rumor"),
        "receipt_state": post_run_state(url, "rt-receipt"),
        "rumor_cp8": post_checkpoint_query(
            url, checkpoint_query_payload("rt-rumor", 8)
        ),
        "rumor_cp10": post_checkpoint_query(
            url, checkpoint_query_payload("rt-rumor", 10)
        ),
        "receipt_cp10": post_checkpoint_query(
            url, checkpoint_query_payload("rt-receipt", 10)
        ),
        "rumor_stream": post_stream(url, stream_payload("rt-rumor", 0, 100)),
        "receipt_stream": post_stream(url, stream_payload("rt-receipt", 0, 100)),
        "fork_state": post_run_state(url, "rt-fork-receipt"),
        "fork_cp10": post_checkpoint_query(
            url, checkpoint_query_payload("rt-fork-receipt", 10)
        ),
        "fork_stream": post_stream(url, stream_payload("rt-fork-receipt", 0, 100)),
        "race_state": post_run_state(url, "rt-race"),
        "cmd_state": post_run_state(url, "rt-cmd"),
        "cmd_cp2": post_checkpoint_query(url, checkpoint_query_payload("rt-cmd", 2)),
        "cmd_stream": post_stream(url, stream_payload("rt-cmd", 0, 100)),
    }


def snapshot_memory(snapshot, memory_id):
    return next(
        item
        for item in snapshot["snapshot"]["memories"]
        if item["memory_id"] == memory_id
    )


def without_run_id(entries):
    return [
        {key: value for key, value in entry.items() if key != "run_id"}
        for entry in entries
    ]


def verify_runtime(url, fixture):
    parity = {}
    rumor_run = post_run_create(url, run_create_payload("rt-rumor", "rumor"))
    if (
        rumor_run["current_tick"] != 0
        or rumor_run["completed"] is not False
        or rumor_run["branch"] != "rumor"
        or rumor_run["last_tick"] != 10
        or rumor_run["parent_run_id"] is not None
        or rumor_run["fork_tick"] is not None
    ):
        raise AssertionError(f"run creation wrong: {rumor_run!r}")
    expected_balances = {"carlos": 10000, "joao": 0, "maria": 10000}
    if {
        item["agent_id"]: item["balance"] for item in rumor_run["agents"]
    } != expected_balances:
        raise AssertionError("initial balances wrong")
    if post_run_create(url, run_create_payload("rt-rumor", "rumor")) != rumor_run:
        raise AssertionError("run creation retry was not idempotent")
    expect_status(url, "/runs", run_create_payload("rt-rumor", "receipt"), 409)
    expect_status(url, "/runs", run_create_payload("rt-bad-branch", "other"), 422)
    expect_status(
        url, "/runs", run_create_payload("rt-bad-scenario", "rumor", "other"), 422
    )
    parity["rumor_create"] = rumor_run

    cp0 = post_checkpoint_query(url, checkpoint_query_payload("rt-rumor", 0))
    if (
        len(cp0["state_digest"]) != 64
        or cp0["snapshot"]["tick"] != 0
        or cp0["snapshot"]["memories"] != []
        or cp0["snapshot"]["events"] != []
    ):
        raise AssertionError("initial checkpoint wrong")
    parity["rumor_cp0"] = cp0

    state5 = post_advance(url, "rt-rumor", 5)
    if state5["current_tick"] != 5 or {
        item["agent_id"]: item["balance"] for item in state5["agents"]
    } != {"carlos": 8000, "joao": 2000, "maria": 10000}:
        raise AssertionError("rumor advance to tick 5 wrong")
    parity["rumor_state5"] = state5
    cp5 = post_checkpoint_query(url, checkpoint_query_payload("rt-rumor", 5))
    if cp5["snapshot"]["tick"] != 5 or len(cp5["snapshot"]["memories"]) < 3:
        raise AssertionError("rumor checkpoint tick 5 wrong")
    parity["rumor_cp5"] = cp5

    rumor_t5 = retrieve(
        url, retrieval_request("rt-rumor", "carlos", 5, "deadline payment Joao")
    )
    if (
        [item["memory_id"] for item in rumor_t5["pinned"]] != ["loan_carlos"]
        or "loan_carlos" in ids(rumor_t5)
        or not {"hat_carlos", "late_carlos"} <= set(ids(rumor_t5))
    ):
        raise AssertionError("runtime rumor retrieval tick 5 wrong")
    parity["rumor_retrieval_t5"] = rumor_t5
    belief_t5 = query_belief(
        url, belief_query_payload("rt-rumor", "carlos", "joao", "loan_status", 5)
    )
    if (
        belief_t5["belief"]["value"] != "overdue"
        or belief_t5["belief"]["evidence_memory_id"] != "late_carlos"
    ):
        raise AssertionError("runtime belief tick 5 wrong")
    emotion_t5 = query_emotion(url, emotion_query_payload("rt-rumor", "carlos", 5))
    if (
        emotion_t5["state"]["valence"] != -0.4
        or emotion_t5["state"]["arousal"] != 0.28
        or emotion_t5["state"]["label"] != "distress"
        or emotion_t5["state"]["last_appraisal_tick"] != 5
    ):
        raise AssertionError(f"runtime emotion tick 5 wrong: {emotion_t5!r}")
    relationship_t5 = query_relationship(
        url, relationship_query_payload("rt-rumor", "carlos", "joao", 5)
    )
    if (
        relationship_t5["relationship"]["trust"] != 0.2
        or relationship_t5["relationship"]["affection"] != -0.3
        or relationship_t5["relationship"]["attraction"] != 0.0
    ):
        raise AssertionError(f"runtime relationship tick 5 wrong: {relationship_t5!r}")
    parity["rumor_cognition_t5"] = [
        belief_t5,
        emotion_t5,
        relationship_t5,
    ]

    state10 = post_advance(url, "rt-rumor", 10)
    if (
        state10["current_tick"] != 10
        or state10["completed"] is not True
        or post_run_state(url, "rt-rumor") != state10
    ):
        raise AssertionError("rumor advance to tick 10 wrong")
    parity["rumor_state10"] = state10
    cp7 = post_checkpoint_query(url, checkpoint_query_payload("rt-rumor", 7))
    cp8 = post_checkpoint_query(url, checkpoint_query_payload("rt-rumor", 8))
    if (
        snapshot_memory(cp7, "hat_carlos")["retired_tick"] is not None
        or snapshot_memory(cp8, "hat_carlos")["retired_tick"] != 8
    ):
        raise AssertionError("runtime maintenance checkpoint history wrong")
    parity["rumor_cp7"] = cp7
    parity["rumor_cp8"] = cp8

    rumor_t7 = retrieve(url, retrieval_request("rt-rumor", "carlos", 7, "blue hat"))
    rumor_t8 = retrieve(url, retrieval_request("rt-rumor", "carlos", 8, "blue hat"))
    rumor_t10 = retrieve(
        url, retrieval_request("rt-rumor", "carlos", 10, "deadline payment Joao")
    )
    if (
        "hat_carlos" not in ids(rumor_t7)
        or "hat_carlos" in ids(rumor_t8)
        or "hat_carlos" in ids(rumor_t10)
    ):
        raise AssertionError("runtime forgetting/history wrong")
    if [item["memory_id"] for item in rumor_t10["pinned"]] != ["loan_carlos"] or not {
        "late_carlos",
        "claim_carlos",
        "question_carlos",
    } <= set(ids(rumor_t10)):
        raise AssertionError("runtime rumor retrieval tick 10 wrong")
    claim_memory = next(
        item for item in rumor_t10["memories"] if item["memory_id"] == "claim_carlos"
    )
    if claim_memory["source"] != "reported":
        raise AssertionError("runtime rumor provenance wrong")
    parity["rumor_retrieval_t10"] = rumor_t10
    belief_t10 = query_belief(
        url, belief_query_payload("rt-rumor", "carlos", "joao", "loan_status", 10)
    )
    if belief_t10["belief"]["value"] != "overdue":
        raise AssertionError("rumor belief changed by hearsay")
    emotion_t10 = query_emotion(url, emotion_query_payload("rt-rumor", "carlos", 10))
    if (
        emotion_t10["state"]["valence"] != -0.125992
        or emotion_t10["state"]["arousal"] != 0.088194
        or emotion_t10["state"]["label"] != "calm"
        or emotion_t10["state"]["last_appraisal_tick"] != 5
    ):
        raise AssertionError(f"runtime emotion decay wrong: {emotion_t10!r}")
    parity["rumor_t10_queries"] = [
        query_belief(
            url, belief_query_payload("rt-rumor", "carlos", "joao", "loan_status", 10)
        ),
        emotion_t10,
        query_relationship(
            url, relationship_query_payload("rt-rumor", "carlos", "joao", 10)
        ),
    ]

    stream = post_stream(url, stream_payload("rt-rumor", 0, 100))
    sequences = [entry["seq"] for entry in stream["entries"]]
    kinds = [entry["kind"] for entry in stream["entries"]]
    if (
        sequences != list(range(1, len(sequences) + 1))
        or len(stream["entries"]) != 26
        or stream["entries"][0]["kind"] != "checkpoint"
        or stream["entries"][-1]["kind"] != "checkpoint"
        or stream["has_more"] is not False
        or kinds.count("event") != 5
        or kinds.count("maintenance") != 10
        or kinds.count("checkpoint") != 11
    ):
        raise AssertionError(f"runtime stream ordering wrong: {kinds!r}")
    cp10 = post_checkpoint_query(url, checkpoint_query_payload("rt-rumor", 10))
    if stream["entries"][-1]["payload"]["state_digest"] != cp10["state_digest"]:
        raise AssertionError("stream checkpoint digest mismatch")
    parity["rumor_stream"] = stream
    parity["rumor_cp10"] = cp10
    page = post_stream(url, stream_payload("rt-rumor", 5, 10))
    if (
        [entry["seq"] for entry in page["entries"]] != list(range(6, 16))
        or page["has_more"] is not True
        or page["next_seq"] != 15
    ):
        raise AssertionError("stream pagination wrong")
    parity["rumor_stream_page"] = page
    end_stream = post_stream(url, stream_payload("rt-rumor", 26, 100))
    if (
        end_stream["entries"] != []
        or end_stream["next_seq"] != 26
        or end_stream["has_more"] is not False
    ):
        raise AssertionError("stream tail wrong")
    parity["rumor_stream_tail"] = end_stream

    if post_advance(url, "rt-rumor", 10) != state10:
        raise AssertionError("advance replay changed state")
    if post_stream(url, stream_payload("rt-rumor", 0, 100)) != stream:
        raise AssertionError("advance replay changed stream")
    expect_status(url, "/runs/rt-rumor/advance", advance_payload("rt-rumor", 11), 409)
    expect_status(url, "/runs/rt-rumor/advance", advance_payload("rt-rumor", 9), 409)
    expect_status(url, "/runs/rt-rumor/advance", advance_payload("rt-rumor", 0), 422)
    expect_status(url, "/runs/rt-rumor/advance", advance_payload("rt-receipt", 1), 409)
    expect_status(url, "/runs/missing/state", run_state_payload("missing"), 404)

    receipt_run = post_run_create(url, run_create_payload("rt-receipt", "receipt"))
    parity["receipt_create"] = receipt_run
    receipt_state10 = post_advance(url, "rt-receipt", 10)
    if receipt_state10["completed"] is not True or {
        item["agent_id"]: item["balance"] for item in receipt_state10["agents"]
    } != {"carlos": 10000, "joao": 0, "maria": 10000}:
        raise AssertionError("receipt run balances wrong")
    parity["receipt_state10"] = receipt_state10
    receipt_cp10 = post_checkpoint_query(
        url, checkpoint_query_payload("rt-receipt", 10)
    )
    receipt_cp5 = post_checkpoint_query(url, checkpoint_query_payload("rt-receipt", 5))
    parity["receipt_cp5"] = receipt_cp5
    parity["receipt_cp10"] = receipt_cp10
    receipt_t5 = retrieve(
        url, retrieval_request("rt-receipt", "carlos", 5, "loan deadline")
    )
    receipt_t10 = retrieve(
        url, retrieval_request("rt-receipt", "carlos", 10, "loan payment receipt Joao")
    )
    if (
        [item["memory_id"] for item in receipt_t5["pinned"]] != ["loan_carlos"]
        or "loan_carlos" not in ids(receipt_t10)
        or receipt_t10["pinned"] != []
        or "payment_carlos" not in ids(receipt_t10)
        or "hat_carlos" in ids(receipt_t10)
    ):
        raise AssertionError("runtime receipt retrieval/unpin wrong")
    receipt_memory = next(
        item
        for item in receipt_t10["memories"]
        if item["memory_id"] == "payment_carlos"
    )
    if receipt_memory["source"] != "direct":
        raise AssertionError("receipt payment provenance wrong")
    parity["receipt_retrieval"] = [receipt_t5, receipt_t10]
    receipt_belief9 = query_belief(
        url, belief_query_payload("rt-receipt", "carlos", "joao", "loan_status", 9)
    )
    receipt_belief10 = query_belief(
        url, belief_query_payload("rt-receipt", "carlos", "joao", "loan_status", 10)
    )
    if (
        receipt_belief9["belief"]["value"] != "paid"
        or receipt_belief10["belief"]["value"] != "paid"
        or receipt_belief10["belief"]["evidence_memory_id"] != "payment_carlos"
        or receipt_belief10["belief"]["settles_memory_id"] != "loan_carlos"
    ):
        raise AssertionError("runtime receipt belief wrong")
    parity["receipt_beliefs"] = [receipt_belief9, receipt_belief10]
    receipt_emotion9 = query_emotion(
        url, emotion_query_payload("rt-receipt", "carlos", 9)
    )
    receipt_emotion10 = query_emotion(
        url, emotion_query_payload("rt-receipt", "carlos", 10)
    )
    if (
        receipt_emotion9["state"]["valence"] != 0.29126
        or receipt_emotion9["state"]["arousal"] != 0.291118
        or receipt_emotion9["state"]["label"] != "calm"
        or receipt_emotion9["state"]["last_appraisal_tick"] != 9
    ):
        raise AssertionError(f"runtime receipt emotion wrong: {receipt_emotion9!r}")
    parity["receipt_emotions"] = [receipt_emotion9, receipt_emotion10]
    receipt_rel5 = query_relationship(
        url, relationship_query_payload("rt-receipt", "carlos", "joao", 5)
    )
    receipt_rel9 = query_relationship(
        url, relationship_query_payload("rt-receipt", "carlos", "joao", 9)
    )
    if (
        receipt_rel5["relationship"]["trust"] != 0.2
        or receipt_rel5["relationship"]["valid_until_tick"] != 9
        or receipt_rel9["relationship"]["trust"] != 0.3
        or receipt_rel9["relationship"]["affection"] != 0.2
        or receipt_rel9["relationship"]["attraction"] != 0.2
    ):
        raise AssertionError("runtime receipt relationship wrong")
    parity["receipt_relationships"] = [receipt_rel5, receipt_rel9]
    receipt_stream = post_stream(url, stream_payload("rt-receipt", 0, 100))
    if len(receipt_stream["entries"]) != 27 or [
        entry["seq"] for entry in receipt_stream["entries"]
    ] != list(range(1, 28)):
        raise AssertionError("runtime receipt stream wrong")
    parity["receipt_stream"] = receipt_stream

    race_run = post_run_create(url, run_create_payload("rt-race", "rumor"))
    parity["race_create"] = race_run
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks = [pool.submit(post_advance, url, "rt-race", 5) for _ in range(4)]
        race_results = [task.result() for task in tasks]
    if any(item["current_tick"] != 5 for item in race_results) or canonical(
        race_results[0]
    ) != canonical(race_results[-1]):
        raise AssertionError("concurrent advance results wrong")
    parity["race_results"] = race_results

    fork_receipt = post_fork(url, fork_payload("rt-receipt", "rt-fork-receipt", 5))
    if (
        fork_receipt["current_tick"] != 5
        or fork_receipt["parent_run_id"] != "rt-receipt"
        or fork_receipt["fork_tick"] != 5
        or fork_receipt["branch"] != "receipt"
    ):
        raise AssertionError("fork creation wrong")
    if post_fork(url, fork_payload("rt-receipt", "rt-fork-receipt", 5)) != fork_receipt:
        raise AssertionError("fork retry was not idempotent")
    parity["fork_receipt_create"] = fork_receipt
    expect_status(
        url,
        "/runs/rt-receipt/fork",
        fork_payload("rt-receipt", "rt-fork-receipt", 6),
        409,
    )
    expect_status(
        url,
        "/runs/rt-receipt/fork",
        fork_payload("rt-receipt", "rt-receipt", 5),
        409,
    )
    expect_status(
        url,
        "/runs/rt-receipt/fork",
        fork_payload("rt-receipt", "rt-missing-fork", 11),
        404,
    )
    expect_status(
        url,
        "/runs/missing/fork",
        fork_payload("missing", "rt-other-fork", 0),
        404,
    )
    fork_cp5 = post_checkpoint_query(
        url, checkpoint_query_payload("rt-fork-receipt", 5)
    )
    if fork_cp5["state_digest"] != receipt_cp5["state_digest"] or canonical(
        fork_cp5["snapshot"]
    ) != canonical(receipt_cp5["snapshot"]):
        raise AssertionError("fork checkpoint digest/content mismatch")
    parity["fork_cp5"] = fork_cp5
    parent_prefix = [entry for entry in receipt_stream["entries"] if entry["tick"] <= 5]
    fork_prefix = post_stream(url, stream_payload("rt-fork-receipt", 0, 100))
    if canonical(without_run_id(fork_prefix["entries"])) != canonical(
        without_run_id(parent_prefix)
    ):
        raise AssertionError("fork stream prefix mismatch")
    parity["fork_stream_prefix"] = fork_prefix

    fork_state10 = post_advance(url, "rt-fork-receipt", 10)
    if fork_state10["completed"] is not True or {
        item["agent_id"]: item["balance"] for item in fork_state10["agents"]
    } != {"carlos": 10000, "joao": 0, "maria": 10000}:
        raise AssertionError("fork advance wrong")
    parity["fork_state10"] = fork_state10
    fork_cp10 = post_checkpoint_query(
        url, checkpoint_query_payload("rt-fork-receipt", 10)
    )
    if fork_cp10["state_digest"] != receipt_cp10["state_digest"] or canonical(
        fork_cp10["snapshot"]
    ) != canonical(receipt_cp10["snapshot"]):
        raise AssertionError("fork final state differs from uninterrupted parent")
    parity["fork_cp10"] = fork_cp10
    fork_stream = post_stream(url, stream_payload("rt-fork-receipt", 0, 100))
    if canonical(without_run_id(fork_stream["entries"])) != canonical(
        without_run_id(receipt_stream["entries"])
    ):
        raise AssertionError("fork stream differs from uninterrupted parent stream")
    parity["fork_stream"] = fork_stream

    checkpoint_view = post_checkpoint_create(url, "rt-fork-receipt")
    if (
        checkpoint_view["tick"] != 10
        or checkpoint_view["state_digest"] != fork_cp10["state_digest"]
    ):
        raise AssertionError("explicit current checkpoint wrong")
    parity["fork_checkpoint_view"] = checkpoint_view

    # Branch-changing fork: rumor@5 -> receipt reaches the uninterrupted
    # receipt state at tick 10; receipt@5 -> rumor skips the tick-9 payment.
    expect_status(
        url,
        "/runs/rt-rumor/fork",
        fork_payload("rt-rumor", "rt-fork-bad-branch", 5, "missing"),
        422,
    )
    switch_receipt = post_fork(
        url, fork_payload("rt-rumor", "rt-fork-switch-receipt", 5, "receipt")
    )
    if (
        switch_receipt["branch"] != "receipt"
        or switch_receipt["scenario"] != "forgotten-debt"
        or switch_receipt["current_tick"] != 5
        or switch_receipt["parent_run_id"] != "rt-rumor"
        or switch_receipt["fork_tick"] != 5
    ):
        raise AssertionError(f"branch-changing fork creation wrong: {switch_receipt!r}")
    if (
        post_fork(url, fork_payload("rt-rumor", "rt-fork-switch-receipt", 5, "receipt"))
        != switch_receipt
    ):
        raise AssertionError("branch-changing fork retry was not idempotent")
    expect_status(
        url,
        "/runs/rt-rumor/fork",
        fork_payload("rt-rumor", "rt-fork-switch-receipt", 5),
        409,
    )
    expect_status(
        url,
        "/runs/rt-rumor/fork",
        fork_payload("rt-rumor", "rt-fork-switch-receipt", 5, "rumor"),
        409,
    )
    parity["fork_switch_create"] = switch_receipt
    switch_cp5 = post_checkpoint_query(
        url, checkpoint_query_payload("rt-fork-switch-receipt", 5)
    )
    if switch_cp5["state_digest"] != receipt_cp5["state_digest"] or canonical(
        switch_cp5["snapshot"]
    ) != canonical(receipt_cp5["snapshot"]):
        raise AssertionError("branch-changing fork tick-5 checkpoint mismatch")
    parity["fork_switch_cp5"] = switch_cp5
    switch_prefix = post_stream(url, stream_payload("rt-fork-switch-receipt", 0, 100))
    last_checkpoint = [
        entry
        for entry in switch_prefix["entries"]
        if entry["kind"] == "checkpoint" and entry["tick"] == 5
    ][-1]
    if last_checkpoint["payload"]["state_digest"] != switch_cp5["state_digest"]:
        raise AssertionError("branch-changing fork stream checkpoint digest mismatch")
    parity["fork_switch_prefix"] = switch_prefix
    switch_state10 = post_advance(url, "rt-fork-switch-receipt", 10)
    if switch_state10["completed"] is not True or {
        item["agent_id"]: item["balance"] for item in switch_state10["agents"]
    } != {"carlos": 10000, "joao": 0, "maria": 10000}:
        raise AssertionError("branch-changing fork balances wrong")
    parity["fork_switch_state10"] = switch_state10
    switch_cp10 = post_checkpoint_query(
        url, checkpoint_query_payload("rt-fork-switch-receipt", 10)
    )
    if switch_cp10["state_digest"] != receipt_cp10["state_digest"] or canonical(
        switch_cp10["snapshot"]
    ) != canonical(receipt_cp10["snapshot"]):
        raise AssertionError("branch-changing fork did not reach receipt state")
    parity["fork_switch_cp10"] = switch_cp10

    switch_rumor = post_fork(
        url, fork_payload("rt-receipt", "rt-fork-switch-rumor", 5, "rumor")
    )
    if switch_rumor["branch"] != "rumor" or switch_rumor["current_tick"] != 5:
        raise AssertionError("reverse branch-changing fork creation wrong")
    switch_rumor10 = post_advance(url, "rt-fork-switch-rumor", 10)
    switch_rumor_cp10 = post_checkpoint_query(
        url, checkpoint_query_payload("rt-fork-switch-rumor", 10)
    )
    if (
        switch_rumor10["completed"] is not True
        or {item["agent_id"]: item["balance"] for item in switch_rumor10["agents"]}
        != {"carlos": 8000, "joao": 2000, "maria": 10000}
        or switch_rumor_cp10["state_digest"] != cp10["state_digest"]
        or canonical(switch_rumor_cp10["snapshot"]) != canonical(cp10["snapshot"])
    ):
        raise AssertionError("reverse branch-changing fork did not reach rumor state")
    parity["fork_switch_rumor_cp10"] = switch_rumor_cp10

    # Non-spatial scenario: escrow-relay runs without any Jandaia geography.
    escrow_settled = post_run_create(
        url, run_create_payload("rt-escrow-settled", "settled", "escrow-relay")
    )
    if (
        escrow_settled["scenario"] != "escrow-relay"
        or escrow_settled["branch"] != "settled"
        or escrow_settled["last_tick"] != 8
        or {item["agent_id"]: item["balance"] for item in escrow_settled["agents"]}
        != {"ada": 5000, "bruno": 0, "cora": 5000}
    ):
        raise AssertionError(f"escrow scenario creation wrong: {escrow_settled!r}")
    parity["escrow_create"] = escrow_settled
    post_profile_set(
        url,
        profile_set_payload(
            "rt-escrow-settled", "ada", "local-policy-v1", "local-policy-v1"
        ),
    )
    escrow_settled10 = post_advance(url, "rt-escrow-settled", 8)
    if escrow_settled10["completed"] is not True or {
        item["agent_id"]: item["balance"] for item in escrow_settled10["agents"]
    } != {"ada": 5000, "bruno": 0, "cora": 5000}:
        raise AssertionError("escrow settled balances wrong")
    escrow_settled_cp8 = post_checkpoint_query(
        url, checkpoint_query_payload("rt-escrow-settled", 8)
    )
    settled_snapshot = escrow_settled_cp8["snapshot"]
    if (
        settled_snapshot["scenario"] != "escrow-relay"
        or settled_snapshot["branch"] != "settled"
        or settled_snapshot["tick"] != 8
        or not any(
            memory["memory_id"] == "courier_ada" and memory["retired_tick"] == 8
            for memory in settled_snapshot["memories"]
        )
        or not any(
            belief["agent_id"] == "ada"
            and belief["subject_id"] == "bruno"
            and belief["value"] == "paid"
            for belief in settled_snapshot["beliefs"]
        )
    ):
        raise AssertionError(f"escrow settled snapshot wrong: {settled_snapshot!r}")
    settled_dialogue = next(
        event
        for event in settled_snapshot["events"]
        if event["event_id"] == "reply_tranche_check_ada"
    )["payload"]
    if (
        settled_dialogue["text"] != "bruno has repaid me. I would lend again."
        or settled_dialogue["speaker"] != "ada"
    ):
        raise AssertionError(f"escrow settled dialogue wrong: {settled_dialogue!r}")
    parity["escrow_settled_cp8"] = escrow_settled_cp8

    escrow_delayed = post_run_create(
        url, run_create_payload("rt-escrow-delayed", "delayed", "escrow-relay")
    )
    if escrow_delayed["branch"] != "delayed":
        raise AssertionError("escrow delayed creation wrong")
    post_profile_set(
        url,
        profile_set_payload(
            "rt-escrow-delayed", "ada", "local-policy-v1", "local-policy-v1"
        ),
    )
    escrow_delayed8 = post_advance(url, "rt-escrow-delayed", 8)
    if escrow_delayed8["completed"] is not True or {
        item["agent_id"]: item["balance"] for item in escrow_delayed8["agents"]
    } != {"ada": 3800, "bruno": 1200, "cora": 5000}:
        raise AssertionError("escrow delayed balances wrong")
    escrow_delayed_cp8 = post_checkpoint_query(
        url, checkpoint_query_payload("rt-escrow-delayed", 8)
    )
    delayed_snapshot = escrow_delayed_cp8["snapshot"]
    if (
        not any(
            belief["agent_id"] == "ada"
            and belief["subject_id"] == "bruno"
            and belief["value"] == "overdue"
            for belief in delayed_snapshot["beliefs"]
        )
        or next(
            event
            for event in delayed_snapshot["events"]
            if event["event_id"] == "reply_tranche_check_ada"
        )["payload"]["text"]
        != "I have not received repayment from bruno. I would wait."
    ):
        raise AssertionError("escrow delayed belief/dialogue wrong")
    parity["escrow_delayed_cp8"] = escrow_delayed_cp8

    # Participant commands: idempotent message/transfer mutations at tick boundary.
    command_run = post_run_create(url, run_create_payload("rt-cmd", "rumor"))
    post_advance(url, "rt-cmd", 2)
    parity["command_create"] = command_run
    command_cp_before = post_checkpoint_query(
        url, checkpoint_query_payload("rt-cmd", 2)
    )
    say_command = command_payload(
        "rt-cmd", "cmd-say-1", "maria", "carlos", "say", text="Remember the blue hat."
    )
    say_response = post_command(url, say_command)
    if (
        say_response["accepted"] is not True
        or say_response["tick"] != 2
        or say_response["event_id"] != "cmd-say-1"
    ):
        raise AssertionError(f"say command response wrong: {say_response!r}")
    if post_command(url, say_command) != say_response:
        raise AssertionError("say command retry was not idempotent")
    parity["command_say"] = say_response
    expect_status(
        url,
        "/runs/rt-cmd/commands",
        {**say_command, "text": "A different message"},
        409,
    )
    expect_status(
        url,
        "/runs/rt-cmd/commands",
        command_payload("rt-cmd", "cmd-self", "maria", "maria", "say", text="hi"),
        422,
    )
    expect_status(
        url,
        "/runs/rt-cmd/commands",
        command_payload("rt-cmd", "cmd-empty", "maria", "carlos", "say", text="   "),
        422,
    )
    expect_status(
        url,
        "/runs/rt-cmd/commands",
        command_payload("rt-cmd", "cmd-ghost", "ghost", "carlos", "say", text="hi"),
        404,
    )
    expect_status(
        url,
        "/runs/rt-cmd/commands",
        command_payload(
            "rt-cmd", "cmd-bad-kind", "maria", "carlos", "transfer", text="hi"
        ),
        422,
    )
    expect_status(
        url,
        "/runs/rt-cmd/commands",
        {**say_command, "run_id": "other-run"},
        409,
    )
    command_cp2 = post_checkpoint_query(url, checkpoint_query_payload("rt-cmd", 2))
    if command_cp2["state_digest"] == command_cp_before["state_digest"]:
        raise AssertionError("say command did not update checkpoint digest")
    command_snapshot = command_cp2["snapshot"]
    say_speaker_memory = next(
        memory
        for memory in command_snapshot["memories"]
        if memory["memory_id"] == "cmd-say-1_maria"
    )
    say_recipient_memory = next(
        memory
        for memory in command_snapshot["memories"]
        if memory["memory_id"] == "cmd-say-1_carlos"
    )
    say_event = next(
        event
        for event in command_snapshot["events"]
        if event["event_id"] == "cmd-say-1"
    )
    if (
        say_speaker_memory["source"] != "direct"
        or say_recipient_memory["source"] != "reported"
        or say_speaker_memory["text"] != "Remember the blue hat."
        or say_event["kind"] != "dialogue"
        or say_event["payload"]["source"] != "participant"
    ):
        raise AssertionError("say command memories/event wrong")
    parity["command_cp2"] = command_cp2

    transfer_command = command_payload(
        "rt-cmd", "cmd-transfer-1", "carlos", "maria", "transfer", amount=500
    )
    transfer_response = post_command(url, transfer_command)
    if (
        transfer_response["accepted"] is not True
        or transfer_response["kind"] != "transfer"
        or transfer_response["tick"] != 2
    ):
        raise AssertionError(f"transfer command response wrong: {transfer_response!r}")
    if post_command(url, transfer_command) != transfer_response:
        raise AssertionError("transfer command retry was not idempotent")
    parity["command_transfer"] = transfer_response
    command_state = post_run_state(url, "rt-cmd")
    if {item["agent_id"]: item["balance"] for item in command_state["agents"]} != {
        "carlos": 7500,
        "joao": 2000,
        "maria": 10500,
    }:
        raise AssertionError("transfer command balances wrong")
    parity["command_state"] = command_state
    command_cp2_after = post_checkpoint_query(
        url, checkpoint_query_payload("rt-cmd", 2)
    )
    transfer_snapshot = command_cp2_after["snapshot"]
    if (
        transfer_snapshot["tick"] != 2
        or next(
            memory
            for memory in transfer_snapshot["memories"]
            if memory["memory_id"] == "cmd-transfer-1_carlos"
        )["text"]
        != "I transferred 500 units to maria."
        or next(
            memory
            for memory in transfer_snapshot["memories"]
            if memory["memory_id"] == "cmd-transfer-1_maria"
        )["text"]
        != "I received 500 units from carlos."
        or next(
            event
            for event in transfer_snapshot["events"]
            if event["event_id"] == "cmd-transfer-1"
        )["payload"]["amount"]
        != 500
    ):
        raise AssertionError("transfer command snapshot wrong")
    parity["command_cp2_after"] = command_cp2_after
    expect_status(
        url,
        "/runs/rt-cmd/commands",
        command_payload(
            "rt-cmd",
            "cmd-transfer-poor",
            "carlos",
            "joao",
            "transfer",
            amount=999999999,
        ),
        409,
    )
    if post_run_state(url, "rt-cmd") != command_state:
        raise AssertionError("rejected transfer mutated balances")
    expect_status(
        url,
        "/runs/rt-rumor/commands",
        command_payload(
            "rt-rumor", "cmd-complete", "carlos", "maria", "say", text="hi"
        ),
        409,
    )
    expect_status(
        url,
        "/runs/missing/commands",
        command_payload("missing", "cmd-missing", "carlos", "maria", "say", text="hi"),
        404,
    )
    command_stream = post_stream(url, stream_payload("rt-cmd", 0, 100))
    if not any(
        entry["kind"] == "dialogue"
        and entry["payload"].get("id") == "cmd-say-1"
        and entry["tick"] == 2
        for entry in command_stream["entries"]
    ) or not any(
        entry["kind"] == "event" and entry["payload"].get("id") == "cmd-transfer-1"
        for entry in command_stream["entries"]
    ):
        raise AssertionError("command stream entries missing")
    parity["command_stream"] = command_stream

    persisted = runtime_persisted_snapshot(url)
    return parity, persisted


def slot_payload(run_id, agent_id, controller):
    return {
        "version": 1,
        "run_id": run_id,
        "agent_id": agent_id,
        "controller": controller,
    }


def post_slot(url, action, payload, expected=200):
    return post_json(
        url, f"/runs/{payload['run_id']}/slots/{action}", payload, expected
    )


def intervention_payload(
    run_id, intervention_id, fork_run_id, tick, actor, origin, event, branch=None
):
    payload = {
        "version": 1,
        "run_id": run_id,
        "intervention_id": intervention_id,
        "fork_run_id": fork_run_id,
        "tick": tick,
        "actor": actor,
        "origin": origin,
        "event": event,
    }
    if branch is not None:
        payload["branch"] = branch
    return payload


def post_intervention(url, payload, expected=200):
    return post_json(url, f"/runs/{payload['run_id']}/interventions", payload, expected)


def benchmark_payload(run_id):
    return {"version": 1, "run_id": run_id}


def post_benchmark(url, run_id, expected=200):
    return post_json(
        url, f"/runs/{run_id}/benchmark", benchmark_payload(run_id), expected
    )


def society_persisted_snapshot(url):
    return {
        "hw_steady_cp8": post_checkpoint_query(
            url, checkpoint_query_payload("hw-steady", 8)
        ),
        "hw_layoff_cp8": post_checkpoint_query(
            url, checkpoint_query_payload("hw-layoff", 8)
        ),
        "hw_slots_state": post_run_state(url, "hw-slots"),
        "hw_slots_cp2": post_checkpoint_query(
            url, checkpoint_query_payload("hw-slots", 2)
        ),
        "hw_slots_fork_cp2": post_checkpoint_query(
            url, checkpoint_query_payload("hw-slots-fork", 2)
        ),
        "hw_iv_state": post_run_state(url, "hw-iv"),
        "hw_iv_cp8": post_checkpoint_query(url, checkpoint_query_payload("hw-iv", 8)),
        "hw_iv_child_cp8": post_checkpoint_query(
            url, checkpoint_query_payload("hw-iv-child", 8)
        ),
        "hw_iv_stream": post_stream(url, stream_payload("hw-iv", 0, 100)),
        "hw_iv_multi_state": post_run_state(url, "hw-iv-multi"),
        "hw_iv_multi_cp8": post_checkpoint_query(
            url, checkpoint_query_payload("hw-iv-multi", 8)
        ),
    }


def verify_society(url):
    parity = {}
    steady = post_run_create(
        url, run_create_payload("hw-steady", "steady", "harbor-works")
    )
    if (
        steady["scenario"] != "harbor-works"
        or steady["current_tick"] != 0
        or steady["intervention"] is not None
    ):
        raise AssertionError(f"harbor-works create wrong: {steady!r}")
    if (
        post_run_create(url, run_create_payload("hw-steady", "steady", "harbor-works"))
        != steady
    ):
        raise AssertionError("harbor-works create retry not idempotent")
    expect_status(
        url, "/runs", run_create_payload("hw-bad", "other", "harbor-works"), 422
    )
    parity["steady_create"] = steady
    cp0 = post_checkpoint_query(url, checkpoint_query_payload("hw-steady", 0))
    snap0 = cp0["snapshot"]
    if (
        snap0["jobs"]
        != [
            {
                "job_id": "baker",
                "employer_id": "ines",
                "employee_id": "tomas",
                "wage": 200,
                "pay_every": 2,
                "started_tick": 1,
                "ended_tick": 8,
                "status": "active",
            }
        ]
        or snap0["properties"]
        != [
            {
                "property_id": "bakery",
                "title": "Padaria do Porto",
                "owner_id": "ines",
                "rent": 0,
                "rent_every": 1,
                "rent_started_tick": 1,
                "tenant_id": None,
            },
            {
                "property_id": "cart",
                "title": "Carrinho de rua",
                "owner_id": "ines",
                "rent": 0,
                "rent_every": 1,
                "rent_started_tick": 1,
                "tenant_id": None,
            },
            {
                "property_id": "stall",
                "title": "Banca da praça",
                "owner_id": "ines",
                "rent": 50,
                "rent_every": 2,
                "rent_started_tick": 1,
                "tenant_id": None,
            },
        ]
        or snap0["market"] != [{"good_id": "bread", "price": 30}]
        or snap0["slots"] != []
    ):
        raise AssertionError(f"harbor-works initial society snapshot wrong: {snap0!r}")
    parity["steady_cp0"] = cp0

    state4 = post_advance(url, "hw-steady", 4)
    if {item["agent_id"]: item["balance"] for item in state4["agents"]} != {
        "ines": 5700,
        "tomas": 400,
        "lia": 1000,
    }:
        raise AssertionError(f"harbor-works tick4 balances wrong: {state4!r}")
    cp4 = post_checkpoint_query(url, checkpoint_query_payload("hw-steady", 4))
    snap4 = cp4["snapshot"]
    jobs4 = {item["job_id"]: item for item in snap4["jobs"]}
    props4 = {item["property_id"]: item for item in snap4["properties"]}
    if (
        jobs4["baker"]["status"] != "active"
        or jobs4["clerk"]["status"] != "active"
        or jobs4["clerk"]["started_tick"] != 1
        or jobs4["clerk"]["wage"] != 150
        or props4["cart"]["owner_id"] != "tomas"
        or props4["cart"]["tenant_id"] is not None
        or props4["bakery"]["owner_id"] != "ines"
        or props4["stall"]["tenant_id"] != "tomas"
        or props4["stall"]["rent"] != 50
        or props4["stall"]["rent_every"] != 2
        or props4["stall"]["rent_started_tick"] != 2
        or snap4["market"] != [{"good_id": "bread", "price": 40}]
    ):
        raise AssertionError(
            f"harbor-works tick4 jobs/properties/market wrong: {snap4!r}"
        )
    memory_texts = {item["memory_id"]: item for item in snap4["memories"]}
    if (
        memory_texts["hire_clerk_lia"]["text"]
        != "I now work for ines at 150 units every 2 tick(s) (clerk)."
        or memory_texts["lease_stall_tomas"]["text"]
        != "I leased stall from ines at 50 units every 2 tick(s)."
        or memory_texts["rent_stall_2_tomas"]["text"]
        != "I paid 50 units rent to ines for stall."
        or memory_texts["cart_sale_tomas"]["text"]
        != "I bought cart from ines for 300 units."
        or memory_texts["wage_baker_1_tomas"]["text"]
        != "I received 200 units from ines as wages."
        or memory_texts["wage_clerk_3_ines"]["text"]
        != "I paid 150 units to lia as wages."
    ):
        raise AssertionError("harbor-works economic memories wrong")
    event_ids = [item["event_id"] for item in snap4["events"]]
    if not {
        "hire_clerk",
        "lease_stall",
        "cart_sale",
        "market_update",
        "wage_baker_1",
        "wage_clerk_1",
        "rent_stall_2",
        "wage_baker_3",
        "wage_clerk_3",
        "rent_stall_4",
    } <= set(event_ids):
        raise AssertionError(f"harbor-works tick event ids missing: {event_ids!r}")
    parity["steady_cp4"] = cp4

    state8 = post_advance(url, "hw-steady", 8)
    if {item["agent_id"]: item["balance"] for item in state8["agents"]} != {
        "ines": 5220,
        "tomas": 700,
        "lia": 1180,
    }:
        raise AssertionError(f"harbor-works steady final balances wrong: {state8!r}")
    cp8 = post_checkpoint_query(url, checkpoint_query_payload("hw-steady", 8))
    steady_snap = cp8["snapshot"]
    steady_mem = {item["memory_id"]: item for item in steady_snap["memories"]}
    if (
        {item["job_id"]: item["status"] for item in steady_snap["jobs"]}
        != {"baker": "active", "clerk": "active"}
        or steady_snap["market"] != [{"good_id": "bread", "price": 40}]
        or steady_mem["bread_sale_lia"]["text"]
        != "I bought 3 bread from ines at 40 each."
        or steady_mem["bread_sale_ines"]["text"] != "I sold 3 bread to lia at 40 each."
        or not any(item["event_id"] == "rent_stall_8" for item in steady_snap["events"])
        or sum(item["balance"] for item in state8["agents"]) != 7100
    ):
        raise AssertionError("harbor-works steady final state wrong")
    parity["steady_cp8"] = cp8
    benchmark = post_benchmark(url, "hw-steady")
    if (
        benchmark["eligible"] is not True
        or benchmark["excluded_reason"] is not None
        or benchmark["final_digest"] != cp8["state_digest"]
        or benchmark["total_balance"] != 7100
        or benchmark["completed"] is not True
        or benchmark["scenario"] != "harbor-works"
        or benchmark["event_count"] <= 0
        or benchmark["stream_entries"] <= 0
    ):
        raise AssertionError(f"baseline benchmark wrong: {benchmark!r}")
    parity["steady_benchmark"] = benchmark
    expect_status(url, "/runs/missing/benchmark", benchmark_payload("missing"), 404)

    layoff = post_run_create(
        url, run_create_payload("hw-layoff", "layoff", "harbor-works")
    )
    if layoff["branch"] != "layoff":
        raise AssertionError("harbor-works layoff create wrong")
    post_advance(url, "hw-layoff", 8)
    layoff_state = post_run_state(url, "hw-layoff")
    if {item["agent_id"]: item["balance"] for item in layoff_state["agents"]} != {
        "ines": 5370,
        "tomas": 700,
        "lia": 1030,
    }:
        raise AssertionError(f"harbor-works layoff balances wrong: {layoff_state!r}")
    layoff_cp8 = post_checkpoint_query(url, checkpoint_query_payload("hw-layoff", 8))
    layoff_jobs = {item["job_id"]: item for item in layoff_cp8["snapshot"]["jobs"]}
    if (
        layoff_jobs["clerk"]["status"] != "ended"
        or layoff_jobs["clerk"]["ended_tick"] != 6
        or layoff_jobs["baker"]["status"] != "active"
        or {item["property_id"]: item for item in layoff_cp8["snapshot"]["properties"]}[
            "stall"
        ]["tenant_id"]
        != "tomas"
        or not any(
            item["memory_id"] == "fire_clerk_lia"
            and item["text"] == "My job with ines ended (clerk)."
            for item in layoff_cp8["snapshot"]["memories"]
        )
        or any(
            item["event_id"] == "wage_clerk_7"
            for item in layoff_cp8["snapshot"]["events"]
        )
        or sum(item["balance"] for item in layoff_state["agents"]) != 7100
    ):
        raise AssertionError("harbor-works layoff state wrong")
    parity["layoff_cp8"] = layoff_cp8

    # Participant slots: claim/release, conflicts, command gating and fork restore.
    post_run_create(url, run_create_payload("hw-slots", "steady", "harbor-works"))
    post_advance(url, "hw-slots", 2)
    cp2_before = post_checkpoint_query(url, checkpoint_query_payload("hw-slots", 2))
    claim = post_slot(url, "claim", slot_payload("hw-slots", "tomas", "part-1"))
    if (
        claim["status"] != "claimed"
        or claim["tick"] != 2
        or not claim["event_id"].startswith("slot_claim_tomas_")
    ):
        raise AssertionError(f"slot claim wrong: {claim!r}")
    parity["slot_claim"] = claim
    retry_claim = post_slot(url, "claim", slot_payload("hw-slots", "tomas", "part-1"))
    if retry_claim["status"] != "claimed":
        raise AssertionError("slot claim retry not idempotent")
    post_slot(url, "claim", slot_payload("hw-slots", "tomas", "part-2"), 409)
    claim_other = post_slot(url, "claim", slot_payload("hw-slots", "ines", "part-2"))
    if claim_other["status"] != "claimed":
        raise AssertionError("second controller slot claim wrong")
    post_slot(url, "claim", slot_payload("hw-slots", "ines", "part-1"), 409)
    post_slot(url, "claim", slot_payload("hw-slots", "missing", "part-3"), 404)
    cp2_claimed = post_checkpoint_query(url, checkpoint_query_payload("hw-slots", 2))
    if cp2_claimed["state_digest"] == cp2_before["state_digest"] or cp2_claimed[
        "snapshot"
    ]["slots"] != [
        {"agent_id": "ines", "controller": "part-2", "claimed_tick": 2},
        {"agent_id": "tomas", "controller": "part-1", "claimed_tick": 2},
    ]:
        raise AssertionError("slot claim snapshot/digest wrong")
    parity["slot_cp2_claimed"] = cp2_claimed
    expect_status(
        url,
        "/runs/hw-slots/commands",
        command_payload("hw-slots", "slot-say-none", "tomas", "ines", "say", text="hi"),
        403,
    )
    expect_status(
        url,
        "/runs/hw-slots/commands",
        command_payload(
            "hw-slots",
            "slot-say-wrong",
            "tomas",
            "ines",
            "say",
            text="hi",
            controller="part-2",
        ),
        403,
    )
    gated_command = command_payload(
        "hw-slots",
        "slot-say-ok",
        "tomas",
        "ines",
        "say",
        text="Slot-controlled hello.",
        controller="part-1",
    )
    gated_response = post_command(url, gated_command)
    if gated_response["accepted"] is not True or gated_response["tick"] != 2:
        raise AssertionError(f"slot-controlled command wrong: {gated_response!r}")
    if post_command(url, gated_command) != gated_response:
        raise AssertionError("slot-controlled command retry not idempotent")
    parity["slot_command"] = gated_response
    cp2_gated = post_checkpoint_query(url, checkpoint_query_payload("hw-slots", 2))
    if cp2_gated["state_digest"] == cp2_claimed["state_digest"]:
        raise AssertionError("slot-controlled command did not update checkpoint")
    post_slot(url, "release", slot_payload("hw-slots", "tomas", "part-2"), 409)
    released = post_slot(url, "release", slot_payload("hw-slots", "tomas", "part-1"))
    if released["status"] != "released" or released["tick"] != 2:
        raise AssertionError(f"slot release wrong: {released!r}")
    post_slot(url, "release", slot_payload("hw-slots", "tomas", "part-1"), 409)
    parity["slot_release"] = released
    post_slot(url, "claim", slot_payload("hw-steady", "tomas", "part-9"), 409)
    claim_fork = post_slot(url, "claim", slot_payload("hw-slots", "tomas", "part-3"))
    if claim_fork["status"] != "claimed":
        raise AssertionError("slot re-claim wrong")
    fork_slots = post_fork(url, fork_payload("hw-slots", "hw-slots-fork", 2))
    if fork_slots["parent_run_id"] != "hw-slots":
        raise AssertionError("slot fork wrong")
    fork_cp2 = post_checkpoint_query(url, checkpoint_query_payload("hw-slots-fork", 2))
    if fork_cp2["snapshot"]["slots"] != [
        {"agent_id": "ines", "controller": "part-2", "claimed_tick": 2},
        {"agent_id": "tomas", "controller": "part-3", "claimed_tick": 2},
    ]:
        raise AssertionError("slot fork snapshot wrong")
    post_slot(url, "release", slot_payload("hw-slots-fork", "tomas", "part-3"))
    parent_cp2 = post_checkpoint_query(url, checkpoint_query_payload("hw-slots", 2))
    if parent_cp2["snapshot"]["slots"] != fork_cp2["snapshot"]["slots"]:
        raise AssertionError("releasing fork slot mutated parent slot")
    parity["slot_fork_cp2"] = fork_cp2

    # Administrator intervention creates a fork without touching the baseline.
    steady_cp5_before = post_checkpoint_query(
        url, checkpoint_query_payload("hw-steady", 5)
    )
    steady_cp8_before = post_checkpoint_query(
        url, checkpoint_query_payload("hw-steady", 8)
    )
    intervention = intervention_payload(
        "hw-steady",
        "iv-hire-1",
        "hw-iv",
        5,
        "admin@example.test",
        "lab-ui",
        {
            "id": "night_shift",
            "kind": "hire",
            "tick": 6,
            "job_id": "night_shift",
            "employer": "ines",
            "employee": "tomas",
            "wage": 100,
            "pay_every": 1,
            "visible_to": ["ines", "tomas"],
        },
    )
    iv = post_intervention(url, intervention)
    if (
        iv["parent_run_id"] != "hw-steady"
        or iv["fork_tick"] != 5
        or iv["current_tick"] != 5
        or iv["intervention"]["id"] != "iv-hire-1"
        or iv["intervention"]["actor"] != "admin@example.test"
        or iv["intervention"]["origin"] != "lab-ui"
        or len(iv["intervention"]["events"]) != 1
        or iv["intervention"]["event"]["tick"] != 6
        or iv["intervention"]["event"]["source"] != "intervention"
    ):
        raise AssertionError(f"intervention fork view wrong: {iv!r}")
    if post_intervention(url, intervention) != iv:
        raise AssertionError("intervention retry not idempotent")
    parity["intervention"] = iv
    expect_status(
        url,
        "/runs/hw-steady/interventions",
        intervention_payload(
            "hw-steady",
            "iv-hire-1",
            "hw-iv",
            5,
            "admin@example.test",
            "lab-ui",
            {
                "id": "night_shift",
                "kind": "hire",
                "tick": 6,
                "job_id": "night_shift",
                "employer": "ines",
                "employee": "tomas",
                "wage": 200,
                "pay_every": 1,
            },
        ),
        409,
    )
    expect_status(
        url,
        "/runs/hw-steady/interventions",
        intervention_payload(
            "hw-steady",
            "iv-bad-tick",
            "hw-iv-bad",
            5,
            "admin",
            "lab",
            {"id": "too_early", "kind": "observation", "tick": 5, "text": "x"},
        ),
        422,
    )
    expect_status(
        url,
        "/runs/hw-steady/interventions",
        intervention_payload(
            "hw-steady",
            "iv-dup",
            "hw-iv-dup",
            5,
            "admin",
            "lab",
            {"id": "cart_offer", "kind": "observation", "tick": 6, "text": "x"},
        ),
        422,
    )
    expect_status(
        url,
        "/runs/hw-steady/interventions",
        intervention_payload(
            "hw-steady",
            "iv-blank",
            "hw-iv-blank",
            5,
            "   ",
            "lab",
            {"id": "obs", "kind": "observation", "tick": 6, "text": "x"},
        ),
        422,
    )
    post_advance(url, "hw-iv", 8)
    iv_state = post_run_state(url, "hw-iv")
    if {item["agent_id"]: item["balance"] for item in iv_state["agents"]} != {
        "ines": 4920,
        "tomas": 1000,
        "lia": 1180,
    }:
        raise AssertionError(f"intervention balances wrong: {iv_state!r}")
    iv_cp8 = post_checkpoint_query(url, checkpoint_query_payload("hw-iv", 8))
    iv_window = {
        item["event_id"]: item
        for item in iv_cp8["snapshot"]["events"]
        if item["event_id"]
        in {
            "night_shift",
            "wage_night_shift_6",
            "wage_night_shift_7",
            "wage_night_shift_8",
        }
    }
    if (
        iv_window["night_shift"]["payload"]["actor"] != "admin@example.test"
        or iv_window["night_shift"]["payload"]["origin"] != "lab-ui"
        or iv_window["night_shift"]["payload"]["intervention_id"] != "iv-hire-1"
        or set(iv_window)
        != {
            "night_shift",
            "wage_night_shift_6",
            "wage_night_shift_7",
            "wage_night_shift_8",
        }
        or {item["job_id"]: item["wage"] for item in iv_cp8["snapshot"]["jobs"]}
        != {"baker": 200, "clerk": 150, "night_shift": 100}
    ):
        raise AssertionError(f"intervention tick state wrong: {iv_cp8!r}")
    parity["iv_cp8"] = iv_cp8
    iv_stream = post_stream(url, stream_payload("hw-iv", 0, 100))
    intervention_entries = [
        entry
        for entry in iv_stream["entries"]
        if entry["kind"] == "event" and entry["payload"].get("id") == "night_shift"
    ]
    if (
        len(intervention_entries) != 1
        or intervention_entries[0]["payload"]["actor"] != "admin@example.test"
        or intervention_entries[0]["payload"]["origin"] != "lab-ui"
    ):
        raise AssertionError("intervention stream entry wrong")
    parity["iv_stream"] = iv_stream
    expect_status(url, "/runs/hw-iv/benchmark", benchmark_payload("hw-iv"), 409)
    steady_cp5_after = post_checkpoint_query(
        url, checkpoint_query_payload("hw-steady", 5)
    )
    steady_cp8_after = post_checkpoint_query(
        url, checkpoint_query_payload("hw-steady", 8)
    )
    if (
        steady_cp5_after["state_digest"] != steady_cp5_before["state_digest"]
        or steady_cp8_after["state_digest"] != steady_cp8_before["state_digest"]
        or canonical(steady_cp8_after["snapshot"])
        != canonical(steady_cp8_before["snapshot"])
    ):
        raise AssertionError("intervention modified baseline run")

    child = post_fork(url, fork_payload("hw-iv", "hw-iv-child", 6))
    if child["intervention"]["id"] != "iv-hire-1":
        raise AssertionError("fork of intervention lost provenance")
    post_advance(url, "hw-iv-child", 8)
    child_cp8 = post_checkpoint_query(url, checkpoint_query_payload("hw-iv-child", 8))
    if child_cp8["state_digest"] != iv_cp8["state_digest"]:
        raise AssertionError("intervention fork child digest differs from parent")
    parity["iv_child_cp8"] = child_cp8

    # One intervention fork may inject several events; sorted by tick.
    multi_payload: dict[str, object] = {
        "version": 1,
        "run_id": "hw-steady",
        "intervention_id": "iv-multi-1",
        "fork_run_id": "hw-iv-multi",
        "tick": 5,
        "actor": "admin@example.test",
        "origin": "lab-ui",
        "events": [
            {
                "id": "iv_price",
                "kind": "price",
                "tick": 7,
                "good_id": "bread",
                "price": 55,
            },
            {
                "id": "iv_obs",
                "kind": "observation",
                "tick": 6,
                "text": "A storm closed the pier.",
                "visible_to": ["ines"],
            },
            {
                "id": "iv_trade",
                "kind": "trade",
                "tick": 8,
                "buyer": "tomas",
                "seller": "ines",
                "good_id": "bread",
                "quantity": 2,
                "visible_to": ["tomas", "ines"],
            },
        ],
    }
    multi = post_intervention(url, multi_payload)
    if (
        len(multi["intervention"]["events"]) != 3
        or [item["id"] for item in multi["intervention"]["events"]]
        != ["iv_obs", "iv_price", "iv_trade"]
        or post_intervention(url, multi_payload) != multi
    ):
        raise AssertionError(f"multi-event intervention wrong: {multi!r}")
    parity["intervention_multi"] = multi
    both = dict(multi_payload)
    both["fork_run_id"] = "hw-iv-both"
    both["event"] = {
        "id": "iv_extra",
        "kind": "observation",
        "tick": 6,
        "text": "x",
    }
    expect_status(url, "/runs/hw-steady/interventions", both, 422)
    no_events = dict(multi_payload)
    no_events["fork_run_id"] = "hw-iv-none"
    no_events.pop("events")
    expect_status(url, "/runs/hw-steady/interventions", no_events, 422)
    duplicate_ids = dict(multi_payload)
    duplicate_ids["fork_run_id"] = "hw-iv-dup-events"
    duplicate_ids["events"] = [
        {"id": "same_event", "kind": "observation", "tick": 6, "text": "a"},
        {"id": "same_event", "kind": "observation", "tick": 7, "text": "b"},
    ]
    expect_status(url, "/runs/hw-steady/interventions", duplicate_ids, 422)
    post_advance(url, "hw-iv-multi", 8)
    multi_state = post_run_state(url, "hw-iv-multi")
    if {item["agent_id"]: item["balance"] for item in multi_state["agents"]} != {
        "ines": 5330,
        "tomas": 590,
        "lia": 1180,
    }:
        raise AssertionError(
            f"multi-event intervention balances wrong: {multi_state!r}"
        )
    multi_cp8 = post_checkpoint_query(url, checkpoint_query_payload("hw-iv-multi", 8))
    multi_snap = multi_cp8["snapshot"]
    multi_mem = {item["memory_id"]: item for item in multi_snap["memories"]}
    multi_props = {item["property_id"]: item for item in multi_snap["properties"]}
    if (
        multi_snap["market"] != [{"good_id": "bread", "price": 55}]
        or multi_props["cart"]["owner_id"] != "tomas"
        or multi_mem["iv_obs_ines"]["text"] != "A storm closed the pier."
        or multi_mem["iv_trade_tomas"]["text"]
        != "I bought 2 bread from ines at 55 each."
        or multi_mem["iv_trade_ines"]["text"] != "I sold 2 bread to tomas at 55 each."
        or any(
            item["event_id"] == "iv_obs" and item["tick"] != 6
            for item in multi_snap["events"]
        )
        or sum(item["balance"] for item in multi_state["agents"]) != 7100
    ):
        raise AssertionError(f"multi-event intervention state wrong: {multi_cp8!r}")
    if (
        post_checkpoint_query(url, checkpoint_query_payload("hw-steady", 8))[
            "state_digest"
        ]
        != steady_cp8_before["state_digest"]
    ):
        raise AssertionError("multi-event intervention modified baseline run")
    parity["iv_multi_cp8"] = multi_cp8
    return parity


def verify_society_all(instances):
    parities = {}
    persisted = {}
    for engine, (url, _) in instances.items():
        parities[engine] = verify_society(url)
        persisted[engine] = society_persisted_snapshot(url)
        print(f"{engine}: society jobs, property, economy, slots, interventions OK")
    if canonical(parities["python"]) != canonical(parities["rust"]):
        for key in parities["python"]:
            if canonical(parities["python"][key]) != canonical(parities["rust"][key]):
                raise AssertionError(
                    f"society parity mismatch in {key}: "
                    f"python={canonical(parities['python'][key])} "
                    f"rust={canonical(parities['rust'][key])}"
                )
        raise AssertionError("society parity mismatch")
    if canonical(persisted["python"]) != canonical(persisted["rust"]):
        for key in persisted["python"]:
            if canonical(persisted["python"][key]) != canonical(persisted["rust"][key]):
                raise AssertionError(
                    f"society snapshot parity mismatch in {key}: "
                    f"python={canonical(persisted['python'][key])} "
                    f"rust={canonical(persisted['rust'][key])}"
                )
        raise AssertionError("society snapshot parity mismatch")
    return persisted


def verify_benchmark_runner(instances):
    py_url = instances["python"][0]
    rs_url = instances["rust"][0]
    runner = ROOT / "scripts/benchmark_pairs.py"
    fresh = subprocess.run(
        [
            sys.executable,
            str(runner),
            "--python-url",
            py_url,
            "--rust-url",
            rs_url,
            "--pair",
            "harbor-works:steady",
            "--pair",
            "forgotten-debt:receipt",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if fresh.returncode != 0:
        raise AssertionError(f"benchmark runner failed: {fresh.stdout} {fresh.stderr}")
    report = json.loads(fresh.stdout)
    if (
        report["summary"]
        != {
            "compared": 2,
            "excluded": 0,
            "divergent": 0,
            "excluded_reasons": [],
        }
        or any(
            pair["status"] != "compared" or not pair["parity"]
            for pair in report["pairs"]
        )
        or {pair["scenario"]: pair["ticks_compared"] for pair in report["pairs"]}
        != {"harbor-works": 9, "forgotten-debt": 11}
    ):
        raise AssertionError(f"benchmark runner report wrong: {report!r}")
    intervention = subprocess.run(
        [
            sys.executable,
            str(runner),
            "--python-url",
            py_url,
            "--rust-url",
            rs_url,
            "--python-run",
            "hw-iv-multi",
            "--rust-run",
            "hw-iv-multi",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if intervention.returncode != 0:
        raise AssertionError(
            f"benchmark exclusion failed: {intervention.stdout} {intervention.stderr}"
        )
    excluded = json.loads(intervention.stdout)
    if (
        excluded["summary"]["compared"] != 0
        or excluded["summary"]["excluded"] != 1
        or excluded["summary"]["excluded_reasons"] != ["intervention_excluded"]
        or excluded["pairs"][0]["status"] != "excluded"
        or excluded["pairs"][0]["parity"] is not None
    ):
        raise AssertionError(f"intervention exclusion report wrong: {excluded!r}")
    print("benchmark: fresh paired runs compared and intervention runs excluded")


def verify_society_after_restart(instances, persisted):
    for engine, (url, _) in instances.items():
        current = society_persisted_snapshot(url)
        if canonical(current) != canonical(persisted[engine]):
            raise AssertionError(f"{engine}: society state did not survive restart")
        print(f"{engine}: persisted society/slot/intervention state survived restart")


def set_path(target, path, value):
    cursor = target
    for key in path[:-1]:
        cursor = cursor[key]
    cursor[path[-1]] = value


def verify_world_validation():
    from anga_python import world as world_model

    fixture = json.loads((ROOT / "packages/fixtures/world-validation.json").read_text())
    base = json.loads(
        (ROOT / "packages/scenarios" / f"{fixture['base']}.json").read_text()
    )
    for case in fixture["cases"]:
        scenario = json.loads(json.dumps(base))
        if case.get("world_null"):
            scenario["world"] = None
        for item in case.get("set", []):
            set_path(scenario["world"], item["path"], item["value"])
        if "ticks_per_day" in case:
            scenario["ticks_per_day"] = case["ticks_per_day"]
        try:
            world_model.validate_world(scenario)
            valid = True
        except world_model.WorldError:
            valid = False
        if valid != case["valid"]:
            raise AssertionError(f"world validation fixture mismatch: {case['name']}")
    print(f"python: world validation fixture OK ({len(fixture['cases'])} cases)")


def world_resident(snapshot, agent_id):
    for resident in snapshot["world"]["residents"]:
        if resident["agent_id"] == agent_id:
            return resident
    raise AssertionError(f"missing world resident {agent_id}")


def world_summary(snapshot):
    return {
        resident["agent_id"]: (
            resident["place_id"],
            resident["x"],
            resident["y"],
            resident["satiety"],
            resident["energy"],
            resident["goal"],
        )
        for resident in snapshot["world"]["residents"]
    }


def world_persisted_snapshot(url):
    return {
        "qd_ordinary_cp30": post_checkpoint_query(
            url, checkpoint_query_payload("qd-ordinary", 30)
        ),
        "qd_festival_cp30": post_checkpoint_query(
            url, checkpoint_query_payload("qd-festival", 30)
        ),
        "qd_festival_fork_cp30": post_checkpoint_query(
            url, checkpoint_query_payload("qd-festival-fork", 30)
        ),
        "qd_iv_state": post_run_state(url, "qd-iv"),
        "qd_iv_cp7": post_checkpoint_query(url, checkpoint_query_payload("qd-iv", 7)),
    }


def verify_world(url):
    parity = {}
    ordinary = post_run_create(
        url, run_create_payload("qd-ordinary", "ordinary", "quay-days")
    )
    if ordinary["ticks_per_day"] != 24 or ordinary["last_tick"] != 30:
        raise AssertionError(f"quay-days run metadata mismatch: {ordinary}")
    start = post_checkpoint_query(url, checkpoint_query_payload("qd-ordinary", 0))
    world0 = start["snapshot"]["world"]
    if (
        world0["clock"] != {"day": 1, "hour": 6, "minute": 0, "phase": "morning"}
        or world0["minutes_per_tick"] != 60
        or [place["place_id"] for place in world0["places"]]
        != ["davi_home", "dock", "market", "noemi_home", "rosa_home", "square"]
        or world_summary(start["snapshot"])
        != {
            "davi": ("davi_home", 10, 1, 80, 70, "idle"),
            "noemi": ("noemi_home", 1, 6, 70, 60, "idle"),
            "rosa": ("rosa_home", 1, 1, 55, 85, "idle"),
        }
    ):
        raise AssertionError(f"quay-days initial world mismatch: {world0}")
    parity["qd_start"] = start
    post_advance(url, "qd-ordinary", 30)
    festival = post_run_create(
        url, run_create_payload("qd-festival", "festival", "quay-days")
    )
    if festival["branch"] != "festival":
        raise AssertionError("quay-days festival run mismatch")
    post_advance(url, "qd-festival", 30)
    ordinary30 = post_checkpoint_query(url, checkpoint_query_payload("qd-ordinary", 30))
    festival30 = post_checkpoint_query(url, checkpoint_query_payload("qd-festival", 30))
    if world_summary(ordinary30["snapshot"]) != {
        "davi": ("market", 6, 3, 96, 79, "schedule"),
        "noemi": (None, 4, 6, 36, 89, "home"),
        "rosa": ("market", 6, 3, 80, 82, "satiety"),
    }:
        raise AssertionError(
            f"quay-days ordinary ending mismatch: {world_summary(ordinary30['snapshot'])}"
        )
    if world_summary(festival30["snapshot"]) != {
        "davi": ("market", 6, 3, 96, 44, "schedule"),
        "noemi": (None, 4, 6, 36, 89, "home"),
        "rosa": ("market", 6, 3, 80, 51, "satiety"),
    }:
        raise AssertionError(
            f"quay-days festival ending mismatch: {world_summary(festival30['snapshot'])}"
        )
    if ordinary30["snapshot"]["world"]["clock"] != {
        "day": 2,
        "hour": 12,
        "minute": 0,
        "phase": "afternoon",
    }:
        raise AssertionError("quay-days final clock mismatch")
    ordinary_events = {
        event["event_id"]: event for event in ordinary30["snapshot"]["events"]
    }
    for event_id in (
        "depart_davi_1",
        "arrive_davi_3",
        "need_rosa_satiety_6",
        "arrive_rosa_8",
        "arrive_noemi_18",
        "need_davi_satiety_24",
    ):
        if event_id not in ordinary_events:
            raise AssertionError(f"quay-days ordinary missing {event_id}")
    depart = ordinary_events["depart_davi_1"]["payload"]
    if depart != {
        "id": "depart_davi_1",
        "kind": "depart",
        "tick": 1,
        "agent": "davi",
        "from": "davi_home",
        "to": "market",
        "reason": "schedule",
        "visible_to": ["davi"],
    }:
        raise AssertionError(f"depart payload mismatch: {depart}")
    need = ordinary_events["need_rosa_satiety_6"]["payload"]
    if need["need"] != "satiety" or need["value"] != 31 or need["agent"] != "rosa":
        raise AssertionError(f"need payload mismatch: {need}")
    if any(
        event["event_id"].startswith("festival_")
        for event in ordinary30["snapshot"]["events"]
    ):
        raise AssertionError("ordinary branch replayed festival moves")
    festival17 = post_checkpoint_query(url, checkpoint_query_payload("qd-festival", 17))
    if (
        festival17["snapshot"]["world"]["clock"]["hour"] != 23
        or {
            resident["place_id"]
            for resident in festival17["snapshot"]["world"]["residents"]
        }
        != {"square"}
        or {
            resident["goal"]
            for resident in festival17["snapshot"]["world"]["residents"]
        }
        != {"scripted"}
    ):
        raise AssertionError("festival residents did not gather in the square")
    festival12 = post_checkpoint_query(url, checkpoint_query_payload("qd-festival", 12))
    noemi12 = world_resident(festival12["snapshot"], "noemi")
    if (
        noemi12["goal"] != "satiety"
        or noemi12["scripted_to"] != "square"
        or noemi12["hold_until"] != 17
    ):
        raise AssertionError(
            f"needs should defer, not cancel, scripted move: {noemi12}"
        )
    festival_events = {event["event_id"] for event in festival30["snapshot"]["events"]}
    for event_id in ("festival_rosa", "arrive_rosa_14", "arrive_davi_16"):
        if event_id not in festival_events:
            raise AssertionError(f"quay-days festival missing {event_id}")
    if festival30["state_digest"] == ordinary30["state_digest"]:
        raise AssertionError("quay-days branches should diverge")
    parity["qd_ordinary_cp30"] = ordinary30
    parity["qd_festival_cp30"] = festival30
    parity["qd_festival_cp12"] = festival12

    # Historical fork restores the world and replays it to the same ending.
    post_fork(url, fork_payload("qd-festival", "qd-festival-fork", 14))
    fork14 = post_checkpoint_query(
        url, checkpoint_query_payload("qd-festival-fork", 14)
    )
    parent14 = post_checkpoint_query(url, checkpoint_query_payload("qd-festival", 14))
    if fork14["state_digest"] != parent14["state_digest"]:
        raise AssertionError("world fork checkpoint digest mismatch")
    post_advance(url, "qd-festival-fork", 30)
    fork30 = post_checkpoint_query(
        url, checkpoint_query_payload("qd-festival-fork", 30)
    )
    if fork30["state_digest"] != festival30["state_digest"]:
        raise AssertionError("world fork did not reproduce the festival ending")

    # Branch-changing fork: festival moves happen after tick 10, so the world
    # converges on the festival ending even though the tick-10 notice is absent.
    post_fork(url, fork_payload("qd-ordinary", "qd-switch", 10, "festival"))
    post_advance(url, "qd-switch", 30)
    switch30 = post_checkpoint_query(url, checkpoint_query_payload("qd-switch", 30))
    if world_summary(switch30["snapshot"]) != world_summary(festival30["snapshot"]):
        raise AssertionError("branch-changing fork world mismatch")
    parity["qd_switch_cp30"] = switch30

    # Interventions may inject move events; the parent never changes.
    before_parent = post_checkpoint_query(
        url, checkpoint_query_payload("qd-ordinary", 30)
    )
    move = {
        "tick": 3,
        "id": "send_noemi_dock",
        "kind": "move",
        "agent": "noemi",
        "place": "dock",
        "until_tick": 8,
        "visible_to": ["noemi"],
    }
    iv = post_intervention(
        url,
        intervention_payload(
            "qd-ordinary", "iv-dock", "qd-iv", 2, "admin", "world-test", move
        ),
    )
    if iv["intervention"]["events"][0]["id"] != "send_noemi_dock":
        raise AssertionError("world intervention provenance mismatch")
    post_advance(url, "qd-iv", 7)
    iv7 = post_checkpoint_query(url, checkpoint_query_payload("qd-iv", 7))
    noemi7 = world_resident(iv7["snapshot"], "noemi")
    if noemi7["place_id"] != "dock" or noemi7["goal"] != "scripted":
        raise AssertionError(f"intervention move did not reach dock: {noemi7}")
    after_parent = post_checkpoint_query(
        url, checkpoint_query_payload("qd-ordinary", 30)
    )
    if after_parent["state_digest"] != before_parent["state_digest"]:
        raise AssertionError("world intervention modified the parent run")
    parity["qd_iv_cp7"] = iv7
    for bad in (
        dict(move, place="castle"),
        dict(move, agent="ghost"),
        dict(move, until_tick=2),
        dict(move, until_tick=True),
    ):
        post_intervention(
            url,
            intervention_payload(
                "qd-ordinary", "iv-bad", "qd-iv-bad", 2, "admin", "world-test", bad
            ),
            422,
        )
    if post_benchmark(url, "qd-iv", 409) is not None:
        raise AssertionError("world intervention run should be benchmark-excluded")
    bench = post_benchmark(url, "qd-ordinary")
    if not bench["eligible"] or bench["final_digest"] != ordinary30["state_digest"]:
        raise AssertionError("world benchmark summary mismatch")

    # A scenario without a world never accepts move events nor exposes world.
    post_run_create(url, run_create_payload("qd-no-world", "steady", "harbor-works"))
    plain = post_checkpoint_query(url, checkpoint_query_payload("qd-no-world", 0))
    if "world" in plain["snapshot"]:
        raise AssertionError("non-world snapshot gained a world key")
    post_intervention(
        url,
        intervention_payload(
            "qd-no-world",
            "iv-no-world",
            "qd-no-world-iv",
            0,
            "admin",
            "world-test",
            dict(move, agent="tomas", place="bakery", tick=1, until_tick=None),
        ),
        422,
    )
    return parity


def verify_world_all(instances):
    verify_world_validation()
    parities = {}
    persisted = {}
    for engine, (url, _) in instances.items():
        parities[engine] = verify_world(url)
        persisted[engine] = world_persisted_snapshot(url)
        print(f"{engine}: world clock, needs, movement, forks and interventions OK")
    for key in parities["python"]:
        if canonical(parities["python"][key]) != canonical(parities["rust"][key]):
            raise AssertionError(
                f"world parity mismatch in {key}: "
                f"python={canonical(parities['python'][key])} "
                f"rust={canonical(parities['rust'][key])}"
            )
    if canonical(persisted["python"]) != canonical(persisted["rust"]):
        raise AssertionError("world snapshot parity mismatch")
    return persisted


def verify_world_after_restart(instances, persisted):
    for engine, (url, _) in instances.items():
        if canonical(world_persisted_snapshot(url)) != canonical(persisted[engine]):
            raise AssertionError(f"{engine}: world state did not survive restart")
        print(f"{engine}: persisted world state survived restart")


def verify_runtime_all(instances, fixture):
    parities = {}
    persisted = {}
    for engine, (url, _) in instances.items():
        parities[engine], persisted[engine] = verify_runtime(url, fixture)
        print(
            f"{engine}: tick runtime, automatic policy, checkpoints, stream and fork OK"
        )
    if canonical(parities["python"]) != canonical(parities["rust"]):
        for key in parities["python"]:
            if canonical(parities["python"][key]) != canonical(parities["rust"][key]):
                raise AssertionError(
                    f"runtime parity mismatch in {key}: "
                    f"python={canonical(parities['python'][key])} "
                    f"rust={canonical(parities['rust'][key])}"
                )
        raise AssertionError("runtime parity mismatch in response ordering")
    if canonical(persisted["python"]) != canonical(persisted["rust"]):
        for key in persisted["python"]:
            if canonical(persisted["python"][key]) != canonical(persisted["rust"][key]):
                raise AssertionError(
                    f"runtime snapshot parity mismatch in {key}: "
                    f"python={canonical(persisted['python'][key])} "
                    f"rust={canonical(persisted['rust'][key])}"
                )
        raise AssertionError("runtime snapshot parity mismatch")
    return persisted


def verify_runtime_after_restart(instances, persisted):
    for engine, (url, _) in instances.items():
        current = runtime_persisted_snapshot(url)
        if canonical(current) != canonical(persisted[engine]):
            raise AssertionError(f"{engine}: runtime state did not survive restart")
        print(f"{engine}: persisted run/checkpoint/stream/fork state survived restart")


def model_request_payload(
    run_id,
    agent_id,
    tick,
    to,
    subject_id,
    prompt,
    provider="local-policy-v1",
    model="local-policy-v1",
    mode="live",
    cassette_id=None,
):
    return {
        "version": 1,
        "run_id": run_id,
        "agent_id": agent_id,
        "tick": tick,
        "to": to,
        "subject_id": subject_id,
        "prompt": prompt,
        "provider": provider,
        "model": model,
        "mode": mode,
        "cassette_id": cassette_id,
    }


def post_model_respond(url, payload, expected=200):
    return post_json(
        url,
        f"/runs/{payload['run_id']}/agents/{payload['agent_id']}/respond",
        payload,
        expected,
    )


def persisted_model_snapshot(url):
    return {
        "replay_openai": post_model_respond(
            url,
            model_request_payload(
                "rt-receipt",
                "carlos",
                10,
                "maria",
                "joao",
                "Should I lend Joao money? Did he repay you?",
                provider="openai-compatible",
                model="fake-model",
                mode="replay",
                cassette_id="cas-openai",
            ),
        ),
        "replay_local": post_model_respond(
            url,
            model_request_payload(
                "rt-rumor",
                "carlos",
                10,
                "maria",
                "joao",
                "Should I lend Joao money? Did he repay you?",
                mode="replay",
                cassette_id="cas-local",
            ),
        ),
    }


def verify_model(url, fake_model):
    parity = {}
    prompt = "Should I lend Joao money? Did he repay you?"
    local_rumor_payload = model_request_payload(
        "rt-rumor", "carlos", 10, "maria", "joao", prompt
    )
    local_rumor = post_model_respond(url, local_rumor_payload)
    expected_overdue = {
        "action": "say",
        "text": "I have not received repayment from joao. I would wait.",
        "loan_belief": "overdue",
        "evidence_memory_ids": ["late_carlos"],
    }
    if (
        local_rumor["response"] != expected_overdue
        or local_rumor["provider"] != "local-policy-v1"
        or local_rumor["model"] != "local-policy-v1"
        or local_rumor["mode"] != "live"
        or local_rumor["cassette_id"] is not None
        or local_rumor["from_cassette"] is not False
        or local_rumor["usage"] != {"input_tokens": 0, "output_tokens": 0}
        or len(local_rumor["request_digest"]) != 64
    ):
        raise AssertionError(f"local policy rumor response wrong: {local_rumor!r}")
    parity["local_rumor"] = local_rumor

    local_receipt_payload = model_request_payload(
        "rt-receipt", "carlos", 10, "maria", "joao", prompt
    )
    local_receipt = post_model_respond(url, local_receipt_payload)
    expected_paid = {
        "action": "say",
        "text": "joao has repaid me. I would lend again.",
        "loan_belief": "paid",
        "evidence_memory_ids": ["payment_carlos"],
    }
    if local_receipt["response"] != expected_paid:
        raise AssertionError(f"local policy receipt response wrong: {local_receipt!r}")
    parity["local_receipt"] = local_receipt

    local_record_payload = {
        **local_rumor_payload,
        "mode": "record",
        "cassette_id": "cas-local",
    }
    local_record = post_model_respond(url, local_record_payload)
    if (
        local_record["mode"] != "record"
        or local_record["cassette_id"] != "cas-local"
        or local_record["from_cassette"] is not False
        or local_record["response"] != expected_overdue
    ):
        raise AssertionError("local cassette record wrong")
    local_replay = post_model_respond(url, {**local_record_payload, "mode": "replay"})
    if (
        local_replay["mode"] != "replay"
        or local_replay["from_cassette"] is not True
        or local_replay["response"] != local_record["response"]
        or local_replay["usage"] != local_record["usage"]
        or local_replay["request_digest"] != local_record["request_digest"]
    ):
        raise AssertionError("local cassette replay wrong")
    parity["local_cassette"] = [local_record, local_replay]

    openai_live_payload = model_request_payload(
        "rt-receipt",
        "carlos",
        10,
        "maria",
        "joao",
        prompt,
        provider="openai-compatible",
        model="fake-model",
    )
    openai_live = post_model_respond(url, openai_live_payload)
    if (
        openai_live["provider"] != "openai-compatible"
        or openai_live["model"] != "fake-model"
        or openai_live["mode"] != "live"
        or openai_live["from_cassette"] is not False
        or openai_live["response"] != expected_paid
        or openai_live["usage"] != {"input_tokens": 10, "output_tokens": 5}
    ):
        raise AssertionError(f"openai-compatible live response wrong: {openai_live!r}")
    parity["openai_live"] = openai_live

    ollama_live_payload = model_request_payload(
        "rt-rumor",
        "carlos",
        10,
        "maria",
        "joao",
        prompt,
        provider="ollama",
        model="fake-model",
    )
    ollama_live = post_model_respond(url, ollama_live_payload)
    if (
        ollama_live["provider"] != "ollama"
        or ollama_live["model"] != "fake-model"
        or ollama_live["mode"] != "live"
        or ollama_live["response"] != expected_overdue
        or ollama_live["usage"] != {"input_tokens": 10, "output_tokens": 5}
    ):
        raise AssertionError(f"ollama live response wrong: {ollama_live!r}")
    parity["ollama_live"] = ollama_live

    openai_record_payload = {
        **openai_live_payload,
        "mode": "record",
        "cassette_id": "cas-openai",
    }
    openai_record = post_model_respond(url, openai_record_payload)
    if (
        openai_record["mode"] != "record"
        or openai_record["cassette_id"] != "cas-openai"
        or openai_record["from_cassette"] is not False
        or openai_record["response"] != expected_paid
        or openai_record["usage"] != {"input_tokens": 10, "output_tokens": 5}
    ):
        raise AssertionError("openai cassette record wrong")
    calls_before_replay = fake_model.count("fake-model")
    openai_replay = post_model_respond(url, {**openai_record_payload, "mode": "replay"})
    if fake_model.count("fake-model") != calls_before_replay:
        raise AssertionError("cassette replay called the provider")
    if (
        openai_replay["mode"] != "replay"
        or openai_replay["from_cassette"] is not True
        or openai_replay["response"] != openai_record["response"]
        or openai_replay["usage"] != openai_record["usage"]
        or openai_replay["request_digest"] != openai_record["request_digest"]
    ):
        raise AssertionError("openai cassette replay wrong")
    parity["openai_cassette"] = [openai_record, openai_replay]
    expect_status(
        url,
        "/runs/rt-receipt/agents/carlos/respond",
        {
            **openai_record_payload,
            "mode": "replay",
            "cassette_id": "cas-missing",
        },
        404,
    )

    retry_payload = model_request_payload(
        "rt-receipt",
        "carlos",
        10,
        "maria",
        "joao",
        prompt,
        provider="openai-compatible",
        model="retry-model",
    )
    retry_response = post_model_respond(url, retry_payload)
    if retry_response["response"] != expected_paid or retry_response["usage"] != {
        "input_tokens": 10,
        "output_tokens": 5,
    }:
        raise AssertionError(f"provider retry response wrong: {retry_response!r}")
    parity["openai_retry"] = retry_response

    broken_payload = model_request_payload(
        "rt-receipt",
        "carlos",
        10,
        "maria",
        "joao",
        prompt,
        provider="openai-compatible",
        model="broken-model",
    )
    expect_status(url, "/runs/rt-receipt/agents/carlos/respond", broken_payload, 502)

    expect_status(
        url,
        "/runs/rt-receipt/agents/carlos/respond",
        {**local_receipt_payload, "model": "other-model"},
        422,
    )
    expect_status(
        url,
        "/runs/rt-receipt/agents/carlos/respond",
        {**openai_live_payload, "model": "local-policy-v1"},
        422,
    )
    expect_status(
        url,
        "/runs/rt-receipt/agents/carlos/respond",
        {**openai_live_payload, "cassette_id": "cas-x"},
        422,
    )
    expect_status(
        url,
        "/runs/rt-receipt/agents/carlos/respond",
        {**local_receipt_payload, "mode": "record"},
        422,
    )
    expect_status(
        url,
        "/runs/rt-receipt/agents/carlos/respond",
        {**local_receipt_payload, "mode": "replay"},
        422,
    )
    expect_status(
        url,
        "/runs/rt-receipt/agents/carlos/respond",
        {**local_receipt_payload, "provider": "unknown"},
        422,
    )
    expect_status(
        url,
        "/runs/rt-receipt/agents/carlos/respond",
        {**local_receipt_payload, "tick": 11},
        409,
    )
    expect_status(
        url,
        "/runs/rt-receipt/agents/carlos/respond",
        {**local_receipt_payload, "to": "nobody"},
        404,
    )
    expect_status(
        url,
        "/runs/rt-receipt/agents/carlos/respond",
        {**local_receipt_payload, "prompt": ""},
        422,
    )
    expect_status(
        url,
        "/runs/rt-receipt/agents/maria/respond",
        local_receipt_payload,
        409,
    )

    persisted = persisted_model_snapshot(url)
    return parity, persisted


def verify_model_all(instances, fake_model):
    parities = {}
    persisted = {}
    for engine, (url, _) in instances.items():
        parities[engine], persisted[engine] = verify_model(url, fake_model)
        print(
            f"{engine}: local policy, LangChain/Rig providers, retry and cassettes OK"
        )
    if fake_model.retry_failures_served != 1 or fake_model.count("retry-model") != 3:
        raise AssertionError(
            "provider retry behavior unexpected: "
            f"failures={fake_model.retry_failures_served} "
            f"calls={fake_model.count('retry-model')}"
        )
    if canonical(parities["python"]) != canonical(parities["rust"]):
        for key in parities["python"]:
            if canonical(parities["python"][key]) != canonical(parities["rust"][key]):
                raise AssertionError(
                    f"model parity mismatch in {key}: "
                    f"python={canonical(parities['python'][key])} "
                    f"rust={canonical(parities['rust'][key])}"
                )
        raise AssertionError("model parity mismatch in response ordering")
    if canonical(persisted["python"]) != canonical(persisted["rust"]):
        for key in persisted["python"]:
            if canonical(persisted["python"][key]) != canonical(persisted["rust"][key]):
                raise AssertionError(
                    f"model snapshot parity mismatch in {key}: "
                    f"python={canonical(persisted['python'][key])} "
                    f"rust={canonical(persisted['rust'][key])}"
                )
        raise AssertionError("model snapshot parity mismatch")
    return persisted


def verify_model_after_restart(instances, persisted):
    for engine, (url, _) in instances.items():
        current = persisted_model_snapshot(url)
        if canonical(current) != canonical(persisted[engine]):
            raise AssertionError(
                f"{engine}: model cassette state did not survive restart"
            )
        print(f"{engine}: persisted model cassettes survived restart")


def profile_set_payload(
    run_id, agent_id, provider, model, mode="live", cassette_id=None
):
    return {
        "version": 1,
        "run_id": run_id,
        "agent_id": agent_id,
        "provider": provider,
        "model": model,
        "mode": mode,
        "cassette_id": cassette_id,
    }


def model_profile_query_payload(run_id, agent_id):
    return {"version": 1, "run_id": run_id, "agent_id": agent_id}


def reply_payload(run_id, agent_id, tick, to, subject_id, prompt):
    return {
        "version": 1,
        "run_id": run_id,
        "agent_id": agent_id,
        "tick": tick,
        "to": to,
        "subject_id": subject_id,
        "prompt": prompt,
    }


def post_profile_set(url, payload, expected=200):
    return post_json(
        url,
        f"/runs/{payload['run_id']}/agents/{payload['agent_id']}/model-profile",
        payload,
        expected,
    )


def query_profile_settings(url, payload, expected=200):
    return post_json(
        url,
        f"/runs/{payload['run_id']}/agents/{payload['agent_id']}/model-profile/query",
        payload,
        expected,
    )


def post_reply(url, payload, expected=200):
    return post_json(
        url,
        f"/runs/{payload['run_id']}/agents/{payload['agent_id']}/reply",
        payload,
        expected,
    )


def query_model_usage(url, run_id, expected=200):
    return post_json(
        url,
        f"/runs/{run_id}/models/usage",
        {"version": 1, "run_id": run_id},
        expected,
    )


def persisted_profile_snapshot(url):
    return {
        "receipt_profile": query_profile_settings(
            url, model_profile_query_payload("mp-receipt", "carlos")
        ),
        "receipt_usage": query_model_usage(url, "mp-receipt"),
        "rumor_profile": query_profile_settings(
            url, model_profile_query_payload("mp-rumor", "carlos")
        ),
        "rumor_usage": query_model_usage(url, "mp-rumor"),
    }


def verify_model_profile(url, fake_model):
    parity = {}
    prompt = "Should I lend Joao money? Did he repay you?"
    for run_id, branch in (("mp-receipt", "receipt"), ("mp-rumor", "rumor")):
        created = post_run_create(url, run_create_payload(run_id, branch))
        if created["current_tick"] != 0:
            raise AssertionError("model profile run creation wrong")
        advanced = post_advance(url, run_id, 10)
        if advanced["completed"] is not True:
            raise AssertionError("model profile run advance wrong")
    parity["runs"] = [
        post_run_state(url, "mp-receipt"),
        post_run_state(url, "mp-rumor"),
    ]

    empty_profile = query_profile_settings(
        url, model_profile_query_payload("mp-receipt", "carlos")
    )
    if empty_profile["profile"] is not None:
        raise AssertionError("profile should be empty initially")
    parity["empty_profile"] = empty_profile
    default_reply = post_reply(
        url, reply_payload("mp-rumor", "carlos", 10, "maria", "joao", prompt)
    )
    if (
        default_reply["provider"] != "local-policy-v1"
        or default_reply["model"] != "local-policy-v1"
        or default_reply["mode"] != "live"
        or default_reply["cassette_id"] is not None
        or default_reply["from_cassette"] is not False
        or default_reply["response"]["loan_belief"] != "overdue"
    ):
        raise AssertionError(f"default reply fallback wrong: {default_reply!r}")
    parity["default_reply"] = default_reply
    rumor_usage = query_model_usage(url, "mp-rumor")
    if rumor_usage != {
        "version": 1,
        "run_id": "mp-rumor",
        "calls": 1,
        "replayed_calls": 0,
        "provider_calls": 1,
        "input_tokens": 0,
        "output_tokens": 0,
    }:
        raise AssertionError(f"rumor usage wrong: {rumor_usage!r}")
    parity["rumor_usage"] = rumor_usage

    live_profile = post_profile_set(
        url,
        profile_set_payload("mp-receipt", "carlos", "openai-compatible", "fake-model"),
    )
    expected_profile = {
        "version": 1,
        "run_id": "mp-receipt",
        "agent_id": "carlos",
        "provider": "openai-compatible",
        "model": "fake-model",
        "mode": "live",
        "cassette_id": None,
        "updated_tick": 10,
    }
    if live_profile != expected_profile:
        raise AssertionError(f"live profile set wrong: {live_profile!r}")
    if (
        post_profile_set(
            url,
            profile_set_payload(
                "mp-receipt", "carlos", "openai-compatible", "fake-model"
            ),
        )
        != live_profile
    ):
        raise AssertionError("profile set retry was not idempotent")
    parity["live_profile"] = live_profile
    if query_profile_settings(
        url, model_profile_query_payload("mp-receipt", "carlos")
    ) != {
        "version": 1,
        "run_id": "mp-receipt",
        "agent_id": "carlos",
        "profile": live_profile,
    }:
        raise AssertionError("profile query did not match stored profile")

    calls_before_live = fake_model.count("fake-model")
    live_reply = post_reply(
        url, reply_payload("mp-receipt", "carlos", 10, "maria", "joao", prompt)
    )
    if (
        live_reply["provider"] != "openai-compatible"
        or live_reply["model"] != "fake-model"
        or live_reply["mode"] != "live"
        or live_reply["from_cassette"] is not False
        or live_reply["response"]["loan_belief"] != "paid"
        or live_reply["usage"] != {"input_tokens": 10, "output_tokens": 5}
    ):
        raise AssertionError(f"profile live reply wrong: {live_reply!r}")
    if fake_model.count("fake-model") != calls_before_live + 1:
        raise AssertionError("profile live reply did not call provider")
    parity["live_reply"] = live_reply
    usage1 = query_model_usage(url, "mp-receipt")
    if usage1 != {
        "version": 1,
        "run_id": "mp-receipt",
        "calls": 1,
        "replayed_calls": 0,
        "provider_calls": 1,
        "input_tokens": 10,
        "output_tokens": 5,
    }:
        raise AssertionError(f"receipt usage after live call wrong: {usage1!r}")
    parity["usage_after_live"] = usage1

    record_profile = post_profile_set(
        url,
        profile_set_payload(
            "mp-receipt",
            "carlos",
            "openai-compatible",
            "fake-model",
            mode="record",
            cassette_id="cas-profile",
        ),
    )
    if (
        record_profile["mode"] != "record"
        or record_profile["cassette_id"] != "cas-profile"
    ):
        raise AssertionError("record profile set wrong")
    parity["record_profile"] = record_profile
    record_reply = post_reply(
        url, reply_payload("mp-receipt", "carlos", 10, "maria", "joao", prompt)
    )
    if (
        record_reply["mode"] != "record"
        or record_reply["cassette_id"] != "cas-profile"
        or record_reply["from_cassette"] is not False
        or record_reply["response"]["loan_belief"] != "paid"
    ):
        raise AssertionError(f"profile record reply wrong: {record_reply!r}")
    parity["record_reply"] = record_reply

    replay_profile = post_profile_set(
        url,
        profile_set_payload(
            "mp-receipt",
            "carlos",
            "openai-compatible",
            "fake-model",
            mode="replay",
            cassette_id="cas-profile",
        ),
    )
    if replay_profile["mode"] != "replay":
        raise AssertionError("replay profile set wrong")
    parity["replay_profile"] = replay_profile
    calls_before_replay = fake_model.count("fake-model")
    replay_reply = post_reply(
        url, reply_payload("mp-receipt", "carlos", 10, "maria", "joao", prompt)
    )
    if fake_model.count("fake-model") != calls_before_replay:
        raise AssertionError("profile replay called provider")
    if (
        replay_reply["mode"] != "replay"
        or replay_reply["cassette_id"] != "cas-profile"
        or replay_reply["from_cassette"] is not True
        or replay_reply["response"] != record_reply["response"]
        or replay_reply["usage"] != record_reply["usage"]
        or replay_reply["request_digest"] != record_reply["request_digest"]
    ):
        raise AssertionError(f"profile replay reply wrong: {replay_reply!r}")
    parity["replay_reply"] = replay_reply
    usage2 = query_model_usage(url, "mp-receipt")
    if usage2 != {
        "version": 1,
        "run_id": "mp-receipt",
        "calls": 3,
        "replayed_calls": 1,
        "provider_calls": 2,
        "input_tokens": 30,
        "output_tokens": 15,
    }:
        raise AssertionError(f"receipt usage after replay wrong: {usage2!r}")
    parity["usage_after_replay"] = usage2

    expect_status(
        url,
        "/runs/mp-receipt/agents/carlos/model-profile",
        profile_set_payload(
            "mp-receipt", "carlos", "openai-compatible", "local-policy-v1"
        ),
        422,
    )
    expect_status(
        url,
        "/runs/mp-receipt/agents/carlos/model-profile",
        profile_set_payload(
            "mp-receipt", "carlos", "openai-compatible", "fake-model", "live", "cas-x"
        ),
        422,
    )
    expect_status(
        url,
        "/runs/mp-receipt/agents/carlos/model-profile",
        profile_set_payload(
            "mp-receipt", "carlos", "openai-compatible", "fake-model", "record"
        ),
        422,
    )
    expect_status(
        url,
        "/runs/mp-receipt/agents/carlos/model-profile",
        {
            **profile_set_payload(
                "mp-receipt", "carlos", "local-policy-v1", "local-policy-v1"
            ),
            "agent_id": "maria",
        },
        409,
    )
    expect_status(
        url,
        "/runs/mp-receipt/agents/missing/model-profile",
        profile_set_payload(
            "mp-receipt", "missing", "local-policy-v1", "local-policy-v1"
        ),
        404,
    )
    expect_status(
        url,
        "/runs/missing/agents/carlos/model-profile",
        profile_set_payload("missing", "carlos", "local-policy-v1", "local-policy-v1"),
        404,
    )
    expect_status(
        url,
        "/runs/mp-receipt/agents/carlos/reply",
        {
            **reply_payload("mp-receipt", "carlos", 10, "maria", "joao", prompt),
            "tick": 11,
        },
        409,
    )
    expect_status(
        url,
        "/runs/mp-receipt/agents/missing/reply",
        reply_payload("mp-receipt", "missing", 10, "maria", "joao", prompt),
        404,
    )
    expect_status(
        url,
        "/runs/mp-receipt/agents/maria/reply",
        reply_payload("mp-receipt", "carlos", 10, "maria", "joao", prompt),
        409,
    )
    expect_status(
        url,
        "/runs/mp-receipt/agents/carlos/reply",
        {**reply_payload("mp-receipt", "carlos", 10, "nobody", "joao", prompt)},
        404,
    )
    expect_status(
        url,
        "/runs/mp-receipt/agents/carlos/reply",
        {
            **reply_payload("mp-receipt", "carlos", 10, "maria", "joao", prompt),
            "prompt": "",
        },
        422,
    )
    expect_status(
        url,
        "/runs/mp-receipt/agents/missing/model-profile/query",
        model_profile_query_payload("mp-receipt", "missing"),
        404,
    )
    expect_status(
        url,
        "/runs/missing/models/usage",
        {"version": 1, "run_id": "missing"},
        404,
    )
    expect_status(
        url,
        "/runs/mp-receipt/models/usage",
        {"version": 1, "run_id": "mp-rumor"},
        409,
    )

    persisted = persisted_profile_snapshot(url)
    return parity, persisted


def verify_model_profile_all(instances, fake_model):
    parities = {}
    persisted = {}
    for engine, (url, _) in instances.items():
        parities[engine], persisted[engine] = verify_model_profile(url, fake_model)
        print(
            f"{engine}: agent model profiles, profile-driven replies and usage audit OK"
        )
    if canonical(parities["python"]) != canonical(parities["rust"]):
        for key in parities["python"]:
            if canonical(parities["python"][key]) != canonical(parities["rust"][key]):
                raise AssertionError(
                    f"profile parity mismatch in {key}: "
                    f"python={canonical(parities['python'][key])} "
                    f"rust={canonical(parities['rust'][key])}"
                )
        raise AssertionError("profile parity mismatch in response ordering")
    if canonical(persisted["python"]) != canonical(persisted["rust"]):
        for key in persisted["python"]:
            if canonical(persisted["python"][key]) != canonical(persisted["rust"][key]):
                raise AssertionError(
                    f"profile snapshot parity mismatch in {key}: "
                    f"python={canonical(persisted['python'][key])} "
                    f"rust={canonical(persisted['rust'][key])}"
                )
        raise AssertionError("profile snapshot parity mismatch")
    return persisted


def verify_model_profile_after_restart(instances, persisted, fake_model):
    replay_results = {}
    for engine, (url, _) in instances.items():
        current = persisted_profile_snapshot(url)
        if canonical(current) != canonical(persisted[engine]):
            raise AssertionError(
                f"{engine}: model profile state did not survive restart"
            )
        calls_before = fake_model.count("fake-model")
        replay_result = post_reply(
            url,
            reply_payload(
                "mp-receipt",
                "carlos",
                10,
                "maria",
                "joao",
                "Should I lend Joao money? Did he repay you?",
            ),
        )
        if fake_model.count("fake-model") != calls_before:
            raise AssertionError(f"{engine}: post-restart replay called provider")
        if (
            replay_result["mode"] != "replay"
            or replay_result["from_cassette"] is not True
            or replay_result["response"]["loan_belief"] != "paid"
        ):
            raise AssertionError(f"{engine}: post-restart replay wrong")
        replay_results[engine] = replay_result
        usage = query_model_usage(url, "mp-receipt")
        expected_usage = {
            "version": 1,
            "run_id": "mp-receipt",
            "calls": 4,
            "replayed_calls": 2,
            "provider_calls": 2,
            "input_tokens": 40,
            "output_tokens": 20,
        }
        if usage != expected_usage:
            raise AssertionError(f"{engine}: post-restart usage wrong: {usage!r}")
        print(f"{engine}: persisted model profile/usage survived restart")
    if canonical(replay_results["python"]) != canonical(replay_results["rust"]):
        raise AssertionError("post-restart profile replay parity mismatch")


def auto_snapshot_memory(snapshot, memory_id):
    return next(
        item
        for item in snapshot["snapshot"]["memories"]
        if item["memory_id"] == memory_id
    )


def auto_snapshot_event(snapshot, event_id):
    return next(
        item for item in snapshot["snapshot"]["events"] if item["event_id"] == event_id
    )


def snapshot_has_evidence(snapshot, memory_id, agent_id, event_id):
    return any(
        item["memory_id"] == memory_id
        and item["agent_id"] == agent_id
        and item["event_id"] == event_id
        for item in snapshot["snapshot"]["memory_evidence"]
    )


def persisted_auto_snapshot(url):
    return {
        "receipt_profile": query_profile_settings(
            url, model_profile_query_payload("ar-receipt", "carlos")
        ),
        "receipt_cp10": post_checkpoint_query(
            url, checkpoint_query_payload("ar-receipt", 10)
        ),
        "receipt_stream": post_stream(url, stream_payload("ar-receipt", 0, 100)),
        "receipt_retrieval": retrieve(
            url, retrieval_request("ar-receipt", "carlos", 10, "repaid")
        ),
        "rumor_cp10": post_checkpoint_query(
            url, checkpoint_query_payload("ar-rumor", 10)
        ),
        "rumor_stream": post_stream(url, stream_payload("ar-rumor", 0, 100)),
        "record_usage": query_model_usage(url, "ar-record"),
        "record_cp10": post_checkpoint_query(
            url, checkpoint_query_payload("ar-record", 10)
        ),
        "replay_usage": query_model_usage(url, "ar-replay"),
        "replay_cp10": post_checkpoint_query(
            url, checkpoint_query_payload("ar-replay", 10)
        ),
        "replay_stream": post_stream(url, stream_payload("ar-replay", 0, 100)),
        "fork_state": post_run_state(url, "ar-fork-replay"),
        "fork_profile": query_profile_settings(
            url, model_profile_query_payload("ar-fork-replay", "carlos")
        ),
        "fork_cp10": post_checkpoint_query(
            url, checkpoint_query_payload("ar-fork-replay", 10)
        ),
        "fork_stream": post_stream(url, stream_payload("ar-fork-replay", 0, 100)),
    }


def verify_auto_reply(url, fake_model):
    parity = {}

    for run_id, branch in (
        ("ar-receipt", "receipt"),
        ("ar-rumor", "rumor"),
        ("ar-record", "receipt"),
        ("ar-replay", "receipt"),
    ):
        created = post_run_create(url, run_create_payload(run_id, branch))
        if created["current_tick"] != 0:
            raise AssertionError("auto reply run creation wrong")
    for run_id, mode, cassette_id in (
        ("ar-receipt", "live", None),
        ("ar-rumor", "live", None),
        ("ar-record", "record", "cas-auto"),
        ("ar-replay", "replay", "cas-auto"),
    ):
        if run_id in ("ar-receipt", "ar-rumor"):
            payload = profile_set_payload(
                run_id,
                "carlos",
                "local-policy-v1",
                "local-policy-v1",
                mode,
                cassette_id,
            )
        else:
            payload = profile_set_payload(
                run_id, "carlos", "openai-compatible", "fake-model", mode, cassette_id
            )
        post_profile_set(url, payload)

    receipt_advance = post_advance(url, "ar-receipt", 10)
    if receipt_advance["completed"] is not True:
        raise AssertionError("ar-receipt advance wrong")
    parity["receipt_state"] = receipt_advance
    receipt_cp10 = post_checkpoint_query(
        url, checkpoint_query_payload("ar-receipt", 10)
    )
    parity["receipt_cp10"] = receipt_cp10
    receipt_profiles = receipt_cp10["snapshot"]["model_profiles"]
    if receipt_profiles != [
        {
            "agent_id": "carlos",
            "provider": "local-policy-v1",
            "model": "local-policy-v1",
            "mode": "live",
            "cassette_id": None,
            "updated_tick": 0,
        }
    ]:
        raise AssertionError(f"checkpoint model profiles wrong: {receipt_profiles!r}")
    receipt_dialogue = auto_snapshot_event(receipt_cp10, "reply_question_carlos")[
        "payload"
    ]
    expected_dialogue = {
        "id": "reply_question_carlos",
        "kind": "dialogue",
        "tick": 10,
        "speaker": "carlos",
        "to": "maria",
        "subject_id": "joao",
        "text": "joao has repaid me. I would lend again.",
        "action": "say",
        "loan_belief": "paid",
        "evidence_memory_ids": ["payment_carlos"],
        "provider": "local-policy-v1",
        "model": "local-policy-v1",
        "mode": "live",
        "cassette_id": None,
        "from_cassette": False,
        "usage": {"input_tokens": 0, "output_tokens": 0},
    }
    for key, value in expected_dialogue.items():
        if receipt_dialogue[key] != value:
            raise AssertionError(
                f"receipt dialogue field {key} wrong: {receipt_dialogue!r}"
            )
    if len(receipt_dialogue["request_digest"]) != 64:
        raise AssertionError("receipt dialogue digest wrong")
    if (
        auto_snapshot_memory(receipt_cp10, "reply_question_carlos_carlos")["source"]
        != "direct"
        or not snapshot_has_evidence(
            receipt_cp10,
            "reply_question_carlos_carlos",
            "carlos",
            "reply_question_carlos",
        )
        or auto_snapshot_memory(receipt_cp10, "reply_question_carlos_maria")["source"]
        != "reported"
        or not snapshot_has_evidence(
            receipt_cp10,
            "reply_question_carlos_maria",
            "maria",
            "reply_question_carlos",
        )
    ):
        raise AssertionError("auto reply memories wrong")
    receipt_stream = post_stream(url, stream_payload("ar-receipt", 0, 100))
    if len(receipt_stream["entries"]) != 28:
        raise AssertionError("auto reply stream entries count wrong")
    tick10_entries = [
        entry for entry in receipt_stream["entries"] if entry["tick"] == 10
    ]
    if [entry["kind"] for entry in tick10_entries] != [
        "event",
        "dialogue",
        "maintenance",
        "checkpoint",
    ]:
        raise AssertionError(
            f"auto reply stream order wrong: {[e['kind'] for e in tick10_entries]!r}"
        )
    parity["receipt_stream"] = receipt_stream
    receipt_retrieval = retrieve(
        url, retrieval_request("ar-receipt", "carlos", 10, "repaid")
    )
    if "reply_question_carlos_carlos" not in ids(receipt_retrieval):
        raise AssertionError("auto reply memory not retrievable")
    parity["receipt_retrieval"] = receipt_retrieval
    maria_retrieval = retrieve(
        url, retrieval_request("ar-receipt", "maria", 10, "repaid")
    )
    if "reply_question_carlos_maria" not in ids(maria_retrieval):
        raise AssertionError("auto reply not visible to recipient")
    parity["maria_retrieval"] = maria_retrieval

    rumor_advance = post_advance(url, "ar-rumor", 10)
    if rumor_advance["completed"] is not True:
        raise AssertionError("ar-rumor advance wrong")
    parity["rumor_state"] = rumor_advance
    rumor_cp10 = post_checkpoint_query(url, checkpoint_query_payload("ar-rumor", 10))
    rumor_dialogue = auto_snapshot_event(rumor_cp10, "reply_question_carlos")["payload"]
    if (
        rumor_dialogue["loan_belief"] != "overdue"
        or rumor_dialogue["text"]
        != "I have not received repayment from joao. I would wait."
        or rumor_dialogue["evidence_memory_ids"] != ["late_carlos"]
    ):
        raise AssertionError(f"rumor auto reply wrong: {rumor_dialogue!r}")
    rumor_stream = post_stream(url, stream_payload("ar-rumor", 0, 100))
    if (
        len(rumor_stream["entries"]) != 27
        or sum(1 for e in rumor_stream["entries"] if e["kind"] == "dialogue") != 1
    ):
        raise AssertionError("rumor auto reply stream count wrong")
    parity["rumor_cp10"] = rumor_cp10
    parity["rumor_stream"] = rumor_stream

    calls_before_record = fake_model.count("fake-model")
    record_advance = post_advance(url, "ar-record", 10)
    if record_advance["completed"] is not True:
        raise AssertionError("ar-record advance wrong")
    if fake_model.count("fake-model") != calls_before_record + 1:
        raise AssertionError("record auto reply did not call provider")
    parity["record_state"] = record_advance
    record_cp10 = post_checkpoint_query(url, checkpoint_query_payload("ar-record", 10))
    parity["record_cp10"] = record_cp10
    record_dialogue = auto_snapshot_event(record_cp10, "reply_question_carlos")[
        "payload"
    ]
    if (
        record_dialogue["provider"] != "openai-compatible"
        or record_dialogue["model"] != "fake-model"
        or record_dialogue["mode"] != "record"
        or record_dialogue["cassette_id"] != "cas-auto"
        or record_dialogue["from_cassette"] is not False
        or record_dialogue["loan_belief"] != "paid"
        or record_dialogue["usage"] != {"input_tokens": 10, "output_tokens": 5}
    ):
        raise AssertionError(f"record auto reply wrong: {record_dialogue!r}")
    record_usage = query_model_usage(url, "ar-record")
    if record_usage != {
        "version": 1,
        "run_id": "ar-record",
        "calls": 1,
        "replayed_calls": 0,
        "provider_calls": 1,
        "input_tokens": 10,
        "output_tokens": 5,
    }:
        raise AssertionError(f"record auto usage wrong: {record_usage!r}")
    parity["record_usage"] = record_usage

    calls_before_replay = fake_model.count("fake-model")
    replay_advance = post_advance(url, "ar-replay", 10)
    if replay_advance["completed"] is not True:
        raise AssertionError("ar-replay advance wrong")
    if fake_model.count("fake-model") != calls_before_replay:
        raise AssertionError("replay auto reply called provider")
    parity["replay_state"] = replay_advance
    replay_cp10 = post_checkpoint_query(url, checkpoint_query_payload("ar-replay", 10))
    parity["replay_cp10"] = replay_cp10
    replay_dialogue = auto_snapshot_event(replay_cp10, "reply_question_carlos")[
        "payload"
    ]
    if (
        replay_dialogue["mode"] != "replay"
        or replay_dialogue["from_cassette"] is not True
        or replay_dialogue["text"] != record_dialogue["text"]
        or replay_dialogue["request_digest"] != record_dialogue["request_digest"]
        or replay_dialogue["usage"] != record_dialogue["usage"]
    ):
        raise AssertionError(f"replay auto reply wrong: {replay_dialogue!r}")
    replay_usage = query_model_usage(url, "ar-replay")
    if replay_usage != {
        "version": 1,
        "run_id": "ar-replay",
        "calls": 1,
        "replayed_calls": 1,
        "provider_calls": 0,
        "input_tokens": 10,
        "output_tokens": 5,
    }:
        raise AssertionError(f"replay auto usage wrong: {replay_usage!r}")
    parity["replay_usage"] = replay_usage
    replay_stream = post_stream(url, stream_payload("ar-replay", 0, 100))
    parity["replay_stream"] = replay_stream

    replay_cp5 = post_checkpoint_query(url, checkpoint_query_payload("ar-replay", 5))
    if replay_cp5["snapshot"]["model_profiles"] != [
        {
            "agent_id": "carlos",
            "provider": "openai-compatible",
            "model": "fake-model",
            "mode": "replay",
            "cassette_id": "cas-auto",
            "updated_tick": 0,
        }
    ]:
        raise AssertionError("tick5 checkpoint missing model profile")
    fork_create = post_fork(url, fork_payload("ar-replay", "ar-fork-replay", 5))
    if (
        fork_create["current_tick"] != 5
        or fork_create["parent_run_id"] != "ar-replay"
        or fork_create["fork_tick"] != 5
    ):
        raise AssertionError("auto fork creation wrong")
    parity["fork_create"] = fork_create
    fork_profile = query_profile_settings(
        url, model_profile_query_payload("ar-fork-replay", "carlos")
    )
    if fork_profile != {
        "version": 1,
        "run_id": "ar-fork-replay",
        "agent_id": "carlos",
        "profile": {
            "version": 1,
            "run_id": "ar-fork-replay",
            "agent_id": "carlos",
            "provider": "openai-compatible",
            "model": "fake-model",
            "mode": "replay",
            "cassette_id": "cas-auto",
            "updated_tick": 0,
        },
    }:
        raise AssertionError(f"fork profile not copied: {fork_profile!r}")
    calls_before_fork = fake_model.count("fake-model")
    fork_advance = post_advance(url, "ar-fork-replay", 10)
    if fork_advance["completed"] is not True:
        raise AssertionError("auto fork advance wrong")
    if fake_model.count("fake-model") != calls_before_fork:
        raise AssertionError("fork replay auto reply called provider")
    parity["fork_advance"] = fork_advance
    fork_cp10 = post_checkpoint_query(
        url, checkpoint_query_payload("ar-fork-replay", 10)
    )
    if fork_cp10["state_digest"] != replay_cp10["state_digest"] or canonical(
        fork_cp10["snapshot"]
    ) != canonical(replay_cp10["snapshot"]):
        raise AssertionError("fork auto reply final state differs from parent")
    parity["fork_cp10"] = fork_cp10
    fork_stream = post_stream(url, stream_payload("ar-fork-replay", 0, 100))
    if canonical(without_run_id(fork_stream["entries"])) != canonical(
        without_run_id(replay_stream["entries"])
    ):
        raise AssertionError("fork auto reply stream differs from parent")
    parity["fork_stream"] = fork_stream

    broken_run = post_run_create(url, run_create_payload("ar-broken", "receipt"))
    if broken_run["current_tick"] != 0:
        raise AssertionError("broken run creation wrong")
    post_profile_set(
        url,
        profile_set_payload("ar-broken", "carlos", "openai-compatible", "broken-model"),
    )
    post_advance(url, "ar-broken", 9)
    expect_status(
        url,
        "/runs/ar-broken/advance",
        advance_payload("ar-broken", 10),
        502,
    )
    broken_state = post_run_state(url, "ar-broken")
    if broken_state["current_tick"] != 9 or broken_state["completed"] is not False:
        raise AssertionError("failed auto reply did not roll back tick")
    parity["broken_state"] = broken_state
    post_profile_set(
        url,
        profile_set_payload(
            "ar-broken", "carlos", "local-policy-v1", "local-policy-v1"
        ),
    )
    broken_fixed = post_advance(url, "ar-broken", 10)
    if broken_fixed["completed"] is not True:
        raise AssertionError("broken run recovery wrong")
    broken_cp10 = post_checkpoint_query(url, checkpoint_query_payload("ar-broken", 10))
    if (
        auto_snapshot_event(broken_cp10, "reply_question_carlos")["payload"]["provider"]
        != "local-policy-v1"
    ):
        raise AssertionError("broken run recovery dialogue wrong")
    parity["broken_recovery"] = broken_cp10

    persisted = persisted_auto_snapshot(url)
    return parity, persisted


def verify_auto_reply_all(instances, fake_model):
    parities = {}
    persisted = {}
    for engine, (url, _) in instances.items():
        parities[engine], persisted[engine] = verify_auto_reply(url, fake_model)
        print(
            f"{engine}: automatic tick replies, profile checkpoints/fork and rollback OK"
        )
    if canonical(parities["python"]) != canonical(parities["rust"]):
        for key in parities["python"]:
            if canonical(parities["python"][key]) != canonical(parities["rust"][key]):
                raise AssertionError(
                    f"auto reply parity mismatch in {key}: "
                    f"python={canonical(parities['python'][key])} "
                    f"rust={canonical(parities['rust'][key])}"
                )
        raise AssertionError("auto reply parity mismatch in response ordering")
    if canonical(persisted["python"]) != canonical(persisted["rust"]):
        for key in persisted["python"]:
            if canonical(persisted["python"][key]) != canonical(persisted["rust"][key]):
                raise AssertionError(
                    f"auto snapshot parity mismatch in {key}: "
                    f"python={canonical(persisted['python'][key])} "
                    f"rust={canonical(persisted['rust'][key])}"
                )
        raise AssertionError("auto snapshot parity mismatch")
    return persisted


def verify_auto_reply_after_restart(instances, persisted, fake_model):
    replay_results = {}
    for engine, (url, _) in instances.items():
        current = persisted_auto_snapshot(url)
        if canonical(current) != canonical(persisted[engine]):
            raise AssertionError(f"{engine}: auto reply state did not survive restart")
        fork_create = post_fork(url, fork_payload("ar-replay", "ar-fork-after", 5))
        if fork_create["current_tick"] != 5:
            raise AssertionError("post-restart fork creation wrong")
        calls_before = fake_model.count("fake-model")
        fork_advance = post_advance(url, "ar-fork-after", 10)
        if fork_advance["completed"] is not True:
            raise AssertionError("post-restart fork advance wrong")
        if fake_model.count("fake-model") != calls_before:
            raise AssertionError(f"{engine}: post-restart auto replay called provider")
        fork_cp10 = post_checkpoint_query(
            url, checkpoint_query_payload("ar-fork-after", 10)
        )
        parent_cp10 = post_checkpoint_query(
            url, checkpoint_query_payload("ar-replay", 10)
        )
        if fork_cp10["state_digest"] != parent_cp10["state_digest"] or canonical(
            fork_cp10["snapshot"]
        ) != canonical(parent_cp10["snapshot"]):
            raise AssertionError(f"{engine}: post-restart auto replay state differs")
        fork_stream = post_stream(url, stream_payload("ar-fork-after", 0, 100))
        parent_stream = post_stream(url, stream_payload("ar-replay", 0, 100))
        if canonical(without_run_id(fork_stream["entries"])) != canonical(
            without_run_id(parent_stream["entries"])
        ):
            raise AssertionError(f"{engine}: post-restart auto replay stream differs")
        replay_results[engine] = {
            "fork_advance": fork_advance,
            "fork_cp10": fork_cp10,
            "fork_stream": fork_stream,
        }
        print(f"{engine}: persisted auto reply/checkpoint/fork state survived restart")
    if canonical(replay_results["python"]) != canonical(replay_results["rust"]):
        raise AssertionError("post-restart auto replay parity mismatch")


async def ws_collect(base_url, run_id, after_seq, actions):
    ws_url = (
        base_url.replace("http://", "ws://", 1)
        + f"/runs/{run_id}/stream/ws?after_seq={after_seq}"
    )
    async with websockets.connect(ws_url, open_timeout=5, close_timeout=1) as socket:
        ready = json.loads(await asyncio.wait_for(socket.recv(), 5))
        frames = []
        pongs = []
        for action in actions:
            if action[0] == "advance":
                await asyncio.to_thread(post_advance, base_url, run_id, action[1])
            elif action[0] == "recv":
                frames.append(json.loads(await asyncio.wait_for(socket.recv(), 5)))
            elif action[0] == "ping":
                await socket.send("ping")
                pong = await asyncio.wait_for(socket.recv(), 5)
                pongs.append(pong)
        return ready, frames, pongs


async def ws_close_code(base_url, run_id, after_seq):
    ws_url = (
        base_url.replace("http://", "ws://", 1)
        + f"/runs/{run_id}/stream/ws?after_seq={after_seq}"
    )
    try:
        async with websockets.connect(ws_url, open_timeout=5) as socket:
            try:
                await asyncio.wait_for(socket.recv(), 5)
            except ConnectionClosed as exc:
                if exc.rcvd is not None:
                    return exc.rcvd.code
                return exc.code
    except ConnectionClosed as exc:
        if exc.rcvd is not None:
            return exc.rcvd.code
        return exc.code
    raise AssertionError("websocket was not closed")


def verify_ws(url):
    parity = {}
    created = post_run_create(url, run_create_payload("ws-rumor", "rumor"))
    if created["current_tick"] != 0:
        raise AssertionError("websocket run creation wrong")
    post_advance(url, "ws-rumor", 5)
    initial_stream = post_stream(url, stream_payload("ws-rumor", 0, 100))
    if len(initial_stream["entries"]) != 14:
        raise AssertionError("websocket initial stream count wrong")
    ready, frames, pongs = asyncio.run(ws_collect(url, "ws-rumor", 0, [("recv",)]))
    if ready != {
        "version": 1,
        "run_id": "ws-rumor",
        "type": "ready",
        "after_seq": 0,
    }:
        raise AssertionError(f"websocket ready frame wrong: {ready!r}")
    if pongs:
        raise AssertionError("unexpected websocket pong")
    if len(frames) != 1:
        raise AssertionError("websocket initial entries frame missing")
    initial_frame = frames[0]
    if (
        initial_frame["type"] != "entries"
        or initial_frame["after_seq"] != 0
        or initial_frame["next_seq"] != 14
        or initial_frame["has_more"] is not False
        or canonical(initial_frame["entries"]) != canonical(initial_stream["entries"])
    ):
        raise AssertionError(f"websocket initial frame wrong: {initial_frame!r}")
    parity["initial_ready"] = ready
    parity["initial_frame"] = initial_frame

    last_seq = initial_frame["next_seq"]
    ready_live, live_frames, pongs = asyncio.run(
        ws_collect(
            url,
            "ws-rumor",
            last_seq,
            [
                ("ping",),
                ("advance", 6),
                ("recv",),
                ("advance", 7),
                ("recv",),
            ],
        )
    )
    if ready_live["after_seq"] != last_seq:
        raise AssertionError("websocket live ready cursor wrong")
    if pongs != ["pong"]:
        raise AssertionError(f"websocket ping/pong wrong: {pongs!r}")
    if len(live_frames) != 2:
        raise AssertionError("websocket live frames missing")
    tick6_frame, tick7_frame = live_frames
    if (
        tick6_frame["type"] != "entries"
        or tick6_frame["after_seq"] != last_seq
        or tick6_frame["next_seq"] != 17
        or [entry["kind"] for entry in tick6_frame["entries"]]
        != ["event", "maintenance", "checkpoint"]
        or [entry["seq"] for entry in tick6_frame["entries"]] != [15, 16, 17]
        or tick7_frame["after_seq"] != 17
        or tick7_frame["next_seq"] != 19
        or [entry["kind"] for entry in tick7_frame["entries"]]
        != ["maintenance", "checkpoint"]
        or [entry["seq"] for entry in tick7_frame["entries"]] != [18, 19]
    ):
        raise AssertionError(f"websocket live frames wrong: {live_frames!r}")
    parity["live_ready"] = ready_live
    parity["live_frames"] = live_frames

    invalid_code = asyncio.run(ws_close_code(url, "ws-rumor", -1))
    if invalid_code != 4400:
        raise AssertionError(
            f"websocket invalid cursor close code wrong: {invalid_code}"
        )
    missing_code = asyncio.run(ws_close_code(url, "ws-missing", 0))
    if missing_code != 4404:
        raise AssertionError(f"websocket missing run close code wrong: {missing_code}")
    parity["close_codes"] = [invalid_code, missing_code]
    return parity


def verify_ws_all(instances):
    parities = {}
    for engine, (url, _) in instances.items():
        parities[engine] = verify_ws(url)
        print(f"{engine}: websocket replay, live updates, ping and close codes OK")
    if canonical(parities["python"]) != canonical(parities["rust"]):
        for key in parities["python"]:
            if canonical(parities["python"][key]) != canonical(parities["rust"][key]):
                raise AssertionError(
                    f"websocket parity mismatch in {key}: "
                    f"python={canonical(parities['python'][key])} "
                    f"rust={canonical(parities['rust'][key])}"
                )
        raise AssertionError("websocket parity mismatch")
    return parities


def stop(process):
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def start(engine, command, db, port, stack, extra_env=None):
    url = f"http://127.0.0.1:{port}"
    process = subprocess.Popen(
        command,
        env={
            **os.environ,
            "ANGA_DB_URL": db,
            "ANGA_PORT": str(port),
            "ANGA_ROOT": str(ROOT),
            **(extra_env or {}),
        },
    )
    stack.callback(stop, process)
    wait_ready(process, url)
    return process, url


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--test", action="store_true")
    args = parser.parse_args()
    recordings = list(fixtures())
    memory_data = memory_fixture()
    password = secrets.token_hex(24)
    compose = [
        "docker",
        "compose",
        "-f",
        str(ROOT / "compose.yaml"),
        "-p",
        "anga-" + secrets.token_hex(6),
    ]
    env = {
        **os.environ,
        "ANGA_DB_PASSWORD": password,
        "COMPOSE_DISABLE_ENV_FILE": "1",
    }
    with ExitStack() as stack:
        fake_model = None
        model_env = {}
        if args.test:
            fake_model = FakeModelServer()
            stack.callback(fake_model.close)
            model_env = {
                "ANGA_OPENAI_BASE_URL": fake_model.url + "/v1",
                "ANGA_OPENAI_API_KEY": "test-key",
                "ANGA_OLLAMA_BASE_URL": fake_model.url,
                "ANGA_MODEL_TIMEOUT_SECONDS": "2",
                "ANGA_MODEL_MAX_RETRIES": "1",
                "ANGA_MODEL_MAX_OUTPUT_TOKENS": "256",
                "ANGA_TEST_SUBSYSTEMS": "1",
            }
        stack.callback(subprocess.run, compose + ["down", "-v"], check=True, env=env)
        subprocess.run(
            compose + ["up", "-d", "--wait", "--wait-timeout", "60"],
            check=True,
            env=env,
        )
        instances = {}
        processes = {}
        commands = {}
        for index, (engine, command) in enumerate(ENGINES.items()):
            address = subprocess.check_output(
                compose + ["port", engine + "-db", "5432"], text=True, env=env
            ).strip()
            db = f"postgresql://postgres:{password}@{address}/postgres"
            initialize(db, recordings)
            port = free_port() if args.test else 8101 + index
            process, url = start(engine, command, db, port, stack, model_env)
            instances[engine] = (url, db)
            processes[engine] = process
            commands[engine] = (command, db, port)
            print(engine, url, flush=True)
        if args.test:
            verify(instances, recordings)
            seed_memory(instances, memory_data)
            snapshots = verify_memory(instances, memory_data)
            cognition_snapshots = verify_cognition_all(instances, memory_data)
            phase4_snapshots = verify_phase4_all(instances, memory_data)
            runtime_snapshots = verify_runtime_all(instances, memory_data)
            society_snapshots = verify_society_all(instances)
            verify_benchmark_runner(instances)
            world_snapshots = verify_world_all(instances)
            world_path_snapshots = world_path_checks.verify_all(instances)
            subsystem_snapshots = subsystem_checks.verify_all(instances)
            model_snapshots = verify_model_all(instances, fake_model)
            profile_snapshots = verify_model_profile_all(instances, fake_model)
            auto_snapshots = verify_auto_reply_all(instances, fake_model)
            embedding_snapshots = embedding_checks.verify_all(instances, fake_model)
            budget_snapshots = model_budget_checks.verify_all(instances, fake_model)
            context_checks.verify_all(instances, fake_model)
            combined_checks.verify_all(instances)
            verify_ws_all(instances)
            paired_snapshots = paired_checks.verify_paired_all(instances)
            verify_init_db(commands)
            verify_portable(instances, commands, start, stack, http, free_port)
            population_checks.verify(commands, start, stack, free_port)
            stream_checks.verify(commands, start, stop, stack, free_port)
            world_path_checks.verify_cost(commands, start, stack, free_port)
            for engine, (command, db, port) in commands.items():
                stop(processes[engine])
                process, url = start(engine, command, db, port, stack, model_env)
                processes[engine] = process
                instances[engine] = (url, db)
            verify_after_restart(instances, snapshots)
            verify_cognition_after_restart(instances, cognition_snapshots)
            verify_phase4_after_restart(instances, phase4_snapshots)
            verify_runtime_after_restart(instances, runtime_snapshots)
            verify_society_after_restart(instances, society_snapshots)
            verify_world_after_restart(instances, world_snapshots)
            world_path_checks.verify_after_restart(instances, world_path_snapshots)
            subsystem_checks.verify_after_restart(instances, subsystem_snapshots)
            verify_model_after_restart(instances, model_snapshots)
            verify_model_profile_after_restart(instances, profile_snapshots, fake_model)
            verify_auto_reply_after_restart(instances, auto_snapshots, fake_model)
            embedding_checks.verify_after_restart(
                instances, fake_model, embedding_snapshots
            )
            model_budget_checks.verify_after_restart(instances, budget_snapshots)
            paired_checks.verify_paired_after_restart(instances, paired_snapshots)
        else:
            while all(process.poll() is None for process in processes.values()):
                time.sleep(1)
            raise RuntimeError("engine stopped unexpectedly")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
