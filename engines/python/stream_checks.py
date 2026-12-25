"""LISTEN/NOTIFY live stream checks (docs/stream-notify.md), in both engines.

Each engine gets its own fresh database so listener and connection counts
belong to that engine process alone. The checks cover: init-db installing the
trigger on a database without it, one notification per run per transaction
(advance, fork, portable import), a commit between the history drain and the
first wait, terminating the listener backend while a client is connected,
many clients on one listener, vanished and non-reading clients, engine
shutdown and restart. Frames are compared between engines.
"""

import asyncio
import json
import socket
import time
from urllib.request import ProxyHandler, build_opener

import psycopg
import websockets
from websockets.exceptions import ConnectionClosed

from dist_checks import cli, create_database
from subsystem_checks.client import advance, canonical, check, create, fork, post

LISTENER = "anga-stream-listener"
PAUSE_MS = 1500
SAFETY_POLL = 5.0
RUN = "sn-run"
FORK = "sn-fork"


def stats(url):
    opener = build_opener(ProxyHandler({}))
    with opener.open(url + "/stream/subscribers", timeout=5) as response:
        return json.load(response)


def wait_until(predicate, message, timeout=8.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError(message)


def scalar(db, query, params=()):
    with psycopg.connect(db, autocommit=True) as conn:
        row = conn.execute(query, params).fetchone()
    return row[0] if row else None


def listener_pids(db):
    with psycopg.connect(db, autocommit=True) as conn:
        rows = conn.execute(
            "SELECT pid FROM pg_stat_activity "
            "WHERE datname = current_database() AND application_name = %s",
            (LISTENER,),
        ).fetchall()
    return sorted(row[0] for row in rows)


def engine_backends(db):
    """Backends of the engine under test (everything but this connection)."""
    return scalar(
        db,
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE datname = current_database() AND pid <> pg_backend_pid() "
        "AND backend_type = 'client backend'",
    )


def has_trigger(db):
    return scalar(
        db,
        "SELECT count(*) FROM pg_trigger t JOIN pg_proc p ON p.oid = t.tgfoid "
        "WHERE t.tgname = 'run_stream_notify' AND p.proname = 'anga_notify_stream' "
        "AND t.tgrelid = 'run_stream'::regclass",
    )


def notifications(db, action):
    """Run `action` while listening on a separate connection; return payloads."""
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute("LISTEN anga_stream")
        action()
        return [item.payload for item in conn.notifies(timeout=1.0)]


def verify_init_db(engine, command, db):
    cli(command, db, "init-db")
    check(has_trigger(db) == 1, f"{engine}: init-db did not install the trigger")
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute("DROP TRIGGER run_stream_notify ON run_stream")
        conn.execute("DROP FUNCTION anga_notify_stream()")
    check(has_trigger(db) == 0, f"{engine}: trigger not dropped")
    cli(command, db, "init-db")
    cli(command, db, "init-db")
    check(has_trigger(db) == 1, f"{engine}: init-db did not restore the trigger")


def verify_notify_shape(engine, url, db, command, python_command):
    create(url, RUN, "forgotten-debt", "receipt")
    payloads = notifications(db, lambda: advance(url, RUN, 2))
    check(payloads == [RUN], f"{engine}: advance notifications {payloads!r}")
    payloads = notifications(db, lambda: fork(url, RUN, FORK, 1))
    check(payloads == [FORK], f"{engine}: fork notifications {payloads!r}")
    exported = cli(python_command, db, "export", "--run", FORK, "--output", "-").stdout
    target = create_database(db, f"anga_stream_import_{engine}")
    cli(command, target, "init-db")
    payloads = notifications(
        target,
        lambda: cli(python_command, target, "import", "-", input_bytes=exported),
    )
    check(
        sorted(payloads) == [FORK, RUN],
        f"{engine}: import notifications {payloads!r}",
    )


def ws_url(url, after_seq):
    return (
        url.replace("http://", "ws://", 1)
        + f"/runs/{RUN}/stream/ws?after_seq={after_seq}"
    )


async def receive(client, timeout=5.0):
    return json.loads(await asyncio.wait_for(client.recv(), timeout))


async def timed_advance(url, tick):
    await asyncio.to_thread(advance, url, RUN, tick)
    return time.monotonic()


def silent_client(url):
    """A raw WebSocket client with a tiny receive buffer that never reads."""
    host, port = url.removeprefix("http://").split(":")
    raw = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    raw.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024)
    raw.connect((host, int(port)))
    raw.sendall(
        (
            f"GET /runs/{RUN}/stream/ws?after_seq=0 HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode()
    )
    return raw


async def live_checks(engine, url, db):
    """Runs on the engine started with the drain pause; returns parity frames."""
    frames = []
    async with websockets.connect(ws_url(url, 0), open_timeout=5) as client:
        await receive(client)
        history = await receive(client)
        check(history["has_more"] is False, f"{engine}: unexpected history size")
        drained = time.monotonic()
        # Commit inside the pause between the history drain and the first wait.
        committed = await timed_advance(url, 3)
        check(
            committed - drained < PAUSE_MS / 1000,
            f"{engine}: advance took longer than the drain pause; inconclusive",
        )
        frame = await receive(client, PAUSE_MS / 1000 + SAFETY_POLL + 2)
        arrived = time.monotonic()
        check(
            arrived - drained < PAUSE_MS / 1000 + 1.0,
            f"{engine}: commit during drain waited {arrived - drained:.2f}s",
        )
        frames.append(frame)

        # Terminate the listener backend, then commit before it reconnects.
        before = listener_pids(db)
        check(len(before) == 1, f"{engine}: expected one listener, got {before}")
        scalar(db, "SELECT pg_terminate_backend(%s)", (before[0],))
        committed = await timed_advance(url, 4)
        frames.append(await receive(client, SAFETY_POLL - 1))
        check(
            time.monotonic() - committed < SAFETY_POLL - 1,
            f"{engine}: wake after listener loss relied on the safety poll",
        )
        await asyncio.to_thread(
            wait_until,
            lambda: stats(url)["listening"] and len(listener_pids(db)) == 1,
            f"{engine}: listener did not reconnect",
        )
        check(listener_pids(db) != before, f"{engine}: listener pid unchanged")
        committed = await timed_advance(url, 5)
        frames.append(await receive(client, 2.0))
        check(
            time.monotonic() - committed < 2.0,
            f"{engine}: wake after listener reconnect too slow",
        )

        # Many clients share one listener and the request pool stays bounded.
        cursor = frames[-1]["next_seq"]
        others = [
            await websockets.connect(ws_url(url, cursor), open_timeout=5)
            for _ in range(20)
        ]
        for other in others:
            await receive(other)
        silent = await asyncio.to_thread(silent_client, url)
        await asyncio.to_thread(
            wait_until,
            lambda: stats(url)["subscribers"] == 22,
            f"{engine}: subscriber count wrong: {stats(url)}",
        )
        check(len(listener_pids(db)) == 1, f"{engine}: more than one listener")
        check(engine_backends(db) <= 5, f"{engine}: pool exceeded with 22 clients")
        await timed_advance(url, 6)
        frames.append(await receive(client, 2.0))
        for other in others:
            check(
                await receive(other, PAUSE_MS / 1000 + 2.0) == frames[-1],
                f"{engine}: fan-out frame differs",
            )

        # Vanished (aborted) and closed clients release their subscriptions.
        for other in others[:10]:
            other.transport.abort()
        for other in others[10:]:
            await other.close()
        silent.close()
        await asyncio.to_thread(
            wait_until,
            lambda: stats(url)["subscribers"] == 1,
            f"{engine}: subscriptions leaked: {stats(url)}",
        )
        await timed_advance(url, 7)
        frames.append(await receive(client, 2.0))
    return frames


async def restart_checks(engine, url, cursor):
    async with websockets.connect(ws_url(url, cursor), open_timeout=5) as client:
        await receive(client)
        await timed_advance(url, 8)
        return await receive(client, 2.0)


async def shutdown_checks(engine, process, stop, url, cursor):
    """Stop the engine while a client is connected: the client sees a close."""
    async with websockets.connect(ws_url(url, cursor), open_timeout=5) as client:
        await receive(client)
        began = time.monotonic()
        await asyncio.to_thread(stop, process)
        check(time.monotonic() - began < 5, f"{engine}: shutdown hung")
        try:
            await asyncio.wait_for(client.recv(), 5)
        except ConnectionClosed:
            return
        raise AssertionError(f"{engine}: client not closed on shutdown")


def verify_engine(engine, command, admin_db, python_command, start, stop, stack, port):
    db = create_database(admin_db, f"anga_stream_{engine}")
    verify_init_db(engine, command, db)
    env = {"ANGA_STREAM_TEST_DRAIN_PAUSE_MS": str(PAUSE_MS)}
    process, url = start(engine, command, db, port(), stack, env)
    wait_until(lambda: stats(url)["listening"], f"{engine}: listener not ready")
    check(len(listener_pids(db)) == 1, f"{engine}: listener count wrong")
    verify_notify_shape(engine, url, db, command, python_command)
    frames = asyncio.run(live_checks(engine, url, db))
    cursor = frames[-1]["next_seq"]

    # Shutdown releases every backend, including the listener.
    asyncio.run(shutdown_checks(engine, process, stop, url, cursor))
    wait_until(lambda: engine_backends(db) == 0, f"{engine}: backends left")
    process, restarted = start(engine, command, db, port(), stack)
    wait_until(lambda: stats(restarted)["listening"], f"{engine}: no restart listener")
    frames.append(asyncio.run(restart_checks(engine, restarted, cursor)))
    state = post(restarted, f"/runs/{RUN}/state", {"version": 1, "run_id": RUN})
    check(state["current_tick"] == 8, f"{engine}: run did not reach tick 8")
    stop(process)
    return frames


def verify(commands, start, stop, stack, free_port):
    python_command = commands["python"][0]
    parity = {}
    for engine, (command, admin_db, _port) in commands.items():
        parity[engine] = verify_engine(
            engine, command, admin_db, python_command, start, stop, stack, free_port
        )
        print(f"{engine}: LISTEN/NOTIFY stream wake-ups, reconnect and cleanup OK")
    check(
        canonical(parity["python"]) == canonical(parity["rust"]),
        "LISTEN/NOTIFY stream frame parity mismatch",
    )
