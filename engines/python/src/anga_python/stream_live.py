"""Live stream wake-ups over PostgreSQL LISTEN/NOTIFY (docs/websocket.md).

One `StreamHub` per engine process owns a single dedicated listener
connection (outside the request pool) on channel `anga_stream`, which the
`run_stream_notify` trigger (database/stream_notify.sql) signals on commit.
WebSocket clients subscribe to a run and get a coalescing wake-up flag; they
never queue notifications, so a slow client cannot hold up the others.

Correctness rules shared with engines/rust/src/stream_live.rs:

- a client subscribes before its first read and clears its flag before every
  read, so a commit between the history drain and the first wait still wakes
  it;
- a wake-up is only a hint: rows are always re-read by cursor;
- when the listener connects or reconnects (exponential backoff), every
  subscriber is woken, because notifications sent while it was not listening
  are lost;
- a slow safety poll re-reads even without a wake-up.
"""

import asyncio
import json
import os
from collections.abc import Awaitable, Callable
from typing import Any

import psycopg
from fastapi import WebSocket

CHANNEL = "anga_stream"
APPLICATION_NAME = "anga-stream-listener"
SAFETY_POLL_SECONDS = 5.0
BACKOFF_START_SECONDS = 0.1
BACKOFF_MAX_SECONDS = 5.0


class StreamHub:
    def __init__(self, db_url: str) -> None:
        self._db_url = db_url
        self._subscribers: dict[str, set[asyncio.Event]] = {}
        self._task: asyncio.Task[None] | None = None
        self.listening = False
        # Test-only delay between the history drain and the first wait, used
        # by engines/python/stream_checks.py to commit inside that window.
        self.drain_pause = int(os.environ.get("ANGA_STREAM_TEST_DRAIN_PAUSE_MS", "0"))

    def subscribe(self, run_id: str) -> asyncio.Event:
        event = asyncio.Event()
        self._subscribers.setdefault(run_id, set()).add(event)
        return event

    def unsubscribe(self, run_id: str, event: asyncio.Event) -> None:
        events = self._subscribers.get(run_id)
        if events is None:
            return
        events.discard(event)
        if not events:
            del self._subscribers[run_id]

    def stats(self) -> dict[str, Any]:
        count = sum(len(events) for events in self._subscribers.values())
        return {"version": 1, "subscribers": count, "listening": self.listening}

    def wake(self, run_id: str) -> None:
        for event in self._subscribers.get(run_id, ()):
            event.set()

    def wake_all(self) -> None:
        for events in self._subscribers.values():
            for event in events:
                event.set()

    def start(self) -> None:
        self._task = asyncio.create_task(self._listen_forever())

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None
        self.wake_all()

    async def _listen_forever(self) -> None:
        delay = BACKOFF_START_SECONDS
        while True:
            try:
                async with await psycopg.AsyncConnection.connect(
                    self._db_url,
                    autocommit=True,
                    application_name=APPLICATION_NAME,
                    connect_timeout=5,
                ) as conn:
                    await conn.execute(f"LISTEN {CHANNEL}")
                    delay = BACKOFF_START_SECONDS
                    self.listening = True
                    self.wake_all()
                    async for notify in conn.notifies():
                        self.wake(notify.payload)
            except psycopg.Error, OSError:
                pass
            finally:
                self.listening = False
            self.wake_all()
            await asyncio.sleep(delay)
            delay = min(delay * 2, BACKOFF_MAX_SECONDS)


def frame_text(frame: dict[str, Any]) -> str:
    return json.dumps(frame, ensure_ascii=False, separators=(",", ":"))


async def follow(
    websocket: WebSocket,
    hub: StreamHub,
    run_id: str,
    cursor: int,
    read: Callable[[int], Awaitable[dict[str, Any]]],
) -> None:
    """Send `entries` frames from `cursor` on until the client goes away."""
    wake = hub.subscribe(run_id)
    receiving: asyncio.Task[Any] | None = None
    waiting: asyncio.Task[Any] | None = None
    drained = False
    try:
        while True:
            wake.clear()
            packet = await read(cursor)
            if packet["entries"]:
                cursor = int(packet["next_seq"])
                frame = {
                    "version": 1,
                    "run_id": run_id,
                    "type": "entries",
                    "after_seq": packet["after_seq"],
                    "next_seq": packet["next_seq"],
                    "has_more": packet["has_more"],
                    "entries": packet["entries"],
                }
                await websocket.send_text(frame_text(frame))
                if packet["has_more"]:
                    continue
            if not drained:
                drained = True
                if hub.drain_pause:
                    await asyncio.sleep(hub.drain_pause / 1000)
            if receiving is None:
                receiving = asyncio.create_task(websocket.receive())
            waiting = asyncio.create_task(wake.wait())
            done, _ = await asyncio.wait(
                {receiving, waiting},
                timeout=SAFETY_POLL_SECONDS,
                return_when=asyncio.FIRST_COMPLETED,
            )
            waiting.cancel()
            waiting = None
            if receiving in done:
                message = receiving.result()
                receiving = None
                if message["type"] == "websocket.disconnect":
                    return
                if message.get("text") == "ping":
                    await websocket.send_text("pong")
    finally:
        hub.unsubscribe(run_id, wake)
        for task in (receiving, waiting):
            if task is not None:
                task.cancel()
