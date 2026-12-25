"""Need episodes that become the resident's own memories (``need_memories``).

Mirrors ``engines/rust/src/world_needs.rs``. Pure: it compares the world
state before and after one ``world.step`` and returns the updated state, the
extra ``relief`` events and generic effects (perception, memory, emotion)
that the runtime applies through the subsystem effect path.

An episode is the interval a need stays below its threshold
(``hungry_below`` for satiety, ``tired_below`` for energy). It yields at most
two memories: when it starts (the existing ``need`` event) and when the value
climbs back to the threshold (a new ``relief`` event, with where and how long
the resident waited). Every value is an integer.
"""

from __future__ import annotations

import copy
from typing import Any

NEEDS = (
    ("satiety", "hungry_below", "hungry_since", "hungry", "ate"),
    ("energy", "tired_below", "tired_since", "exhausted", "rested"),
)
HARDSHIP_INTENSITY = 500
# A relief earns an emotion only after a meaningful wait, and it reaches full
# intensity after half a day.
RELIEF_EMOTION_MINUTES = 180
FULL_WAIT_MINUTES = 720


def duration(minutes: int) -> str:
    if minutes % 60:
        return f"{minutes} minutes"
    hours = minutes // 60
    return "1 hour" if hours == 1 else f"{hours} hours"


def where(resident: dict[str, Any], titles: dict[str, str]) -> str:
    if resident["place_id"] is not None:
        return f"at {titles[resident['place_id']]}"
    if resident["destination_id"] is not None:
        return f"on the way to {titles[resident['destination_id']]}"
    return "on the road"


def remember(
    agent: str,
    event_id: str,
    text: str,
    importance: int,
    affect: int,
    appraisal: str | None,
    intensity: int,
) -> list[dict[str, Any]]:
    memory_id = f"{event_id}_{agent}"
    effects: list[dict[str, Any]] = [
        {
            "type": "perception",
            "agent": agent,
            "event_id": event_id,
            "source": "direct",
            "text": text,
        },
        {
            "type": "memory",
            "agent": agent,
            "memory_id": memory_id,
            "kind": "episodic",
            "text": text,
            "source": "direct",
            "evidence": [event_id],
            "importance": importance,
            "affect": affect,
            "pinned": False,
        },
    ]
    if appraisal is not None:
        effects.append(
            {
                "type": "emotion",
                "agent": agent,
                "appraisal": appraisal,
                "intensity": intensity,
                "source_memory_id": memory_id,
            }
        )
    return effects


def episodes(
    before: dict[str, Any],
    after: dict[str, Any],
    derived: list[dict[str, Any]],
    config: dict[str, Any],
    tick: int,
    inactive: set[str] | frozenset[str] = frozenset(),
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    state = copy.deepcopy(after)
    titles = {place["place_id"]: place["title"] for place in state["places"]}
    previous = {resident["agent_id"]: resident for resident in before["residents"]}
    crossed = {event["id"] for event in derived if event["kind"] == "need"}
    events: list[dict[str, Any]] = []
    effects: list[dict[str, Any]] = []
    for resident in state["residents"]:
        agent = resident["agent_id"]
        if agent in inactive:
            continue
        prior = previous[agent]
        for need, threshold_key, since_key, feeling, verb in NEEDS:
            threshold = config["needs"][threshold_key]
            # A missing key (flag added after the run started) counts as null.
            since = prior.get(since_key)
            value = resident[need]
            need_id = f"need_{agent}_{need}_{tick}"
            if since is not None and value >= threshold:
                # Values only rise while at a place, so ``prior`` was there.
                waited = (tick - since) * state["minutes_per_tick"]
                place = prior["place_id"]
                event_id = f"relief_{agent}_{need}_{tick}"
                events.append(
                    {
                        "id": event_id,
                        "kind": "relief",
                        "tick": tick,
                        "agent": agent,
                        "need": need,
                        "place": place,
                        "waited_minutes": waited,
                        "value": value,
                        "visible_to": [agent],
                    }
                )
                wait_share = min(waited, FULL_WAIT_MINUTES)
                effects.extend(
                    remember(
                        agent,
                        event_id,
                        f"I finally {verb} {where(prior, titles)} after "
                        f"{duration(waited)} {feeling}.",
                        500 + wait_share * 500 // FULL_WAIT_MINUTES,
                        300 + wait_share * 700 // FULL_WAIT_MINUTES,
                        "relief" if waited >= RELIEF_EMOTION_MINUTES else None,
                        wait_share * 1000 // FULL_WAIT_MINUTES,
                    )
                )
                resident[since_key] = None
            elif need_id in crossed:
                effects.extend(
                    remember(
                        agent,
                        need_id,
                        f"I got {feeling} {where(prior, titles)}.",
                        600,
                        400,
                        "hardship",
                        HARDSHIP_INTENSITY,
                    )
                )
                resident[since_key] = tick
            elif since is None and value < threshold:
                # Already below at the start: the wait counts, nothing to recall.
                resident[since_key] = tick
            else:
                resident[since_key] = since
    return state, events, effects
