"""Education: skills per resident and topic, lessons, practice and forgetting.

Integer-only. Skill levels are ``0..1000``. A lesson moves each active
learner towards the teacher's level (never above it); practice raises the
share of the gap transferred; idle skills decay every ``forget_every`` ticks.
Mirrors ``engines/rust/src/subsystems/education.rs``.
"""

from __future__ import annotations

from typing import Any

from . import (
    Context,
    Outcome,
    ScenarioInfo,
    Subsystem,
    SubsystemError,
    bounded,
    only_keys,
    require_object,
    valid_id,
)

DEFAULTS = {
    "rate": (25, 1, 100),
    "practice_bonus": (5, 0, 50),
    "practice_cap": (4, 0, 20),
    "max_gain": (150, 1, 1000),
    "attention": (1000, 0, 1000),
    "forget_every": (24, 1, 10_000),
    "forget_amount": (20, 0, 1000),
}
MAX_TOPICS = 16
MAX_LEARNERS = 16
MAX_FEE = 1_000_000


def find(state: dict[str, Any], agent: str, topic: str) -> dict[str, Any] | None:
    for record in state["skills"]:
        if record["agent"] == agent and record["topic"] == topic:
            return record
    return None


def ensure(state: dict[str, Any], agent: str, topic: str) -> dict[str, Any]:
    record = find(state, agent, topic)
    if record is None:
        record = {
            "agent": agent,
            "topic": topic,
            "level": 0,
            "practice": 0,
            "last_tick": 0,
        }
        state["skills"].append(record)
        state["skills"].sort(key=lambda item: (item["agent"], item["topic"]))
    return record


def copy_state(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "lessons": int(state["lessons"]),
        "skills": [dict(record) for record in state["skills"]],
    }


def memory(
    memory_id: str,
    agent: str,
    kind: str,
    text: str,
    event_id: str,
    importance: int,
    affect: int,
) -> dict[str, Any]:
    return {
        "type": "memory",
        "agent": agent,
        "memory_id": memory_id,
        "kind": kind,
        "text": text,
        "source": "direct",
        "evidence": [event_id],
        "importance": importance,
        "affect": affect,
        "pinned": False,
    }


class Education(Subsystem):
    name = "education"
    event_kinds = ("lesson", "practice")

    def validate_config(self, config: Any, info: ScenarioInfo) -> dict[str, Any]:
        raw = require_object(config)
        only_keys(raw, {"topics", "skills", *DEFAULTS})
        topics_raw = raw.get("topics")
        if (
            not isinstance(topics_raw, list)
            or not topics_raw
            or len(topics_raw) > MAX_TOPICS
        ):
            raise SubsystemError("topics must be a non-empty list")
        topics: list[str] = []
        for topic in topics_raw:
            if not valid_id(topic) or topic in topics:
                raise SubsystemError("invalid topic")
            topics.append(topic)
        skills_raw = raw.get("skills", [])
        if not isinstance(skills_raw, list) or len(skills_raw) > 1024:
            raise SubsystemError("skills must be a list")
        skills: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for item in skills_raw:
            item = require_object(item)
            only_keys(item, {"agent", "topic", "level"})
            agent = item.get("agent")
            topic = item.get("topic")
            if not info.known(agent) or topic not in topics:
                raise SubsystemError("unknown skill agent or topic")
            assert isinstance(agent, str) and isinstance(topic, str)
            if (agent, topic) in seen:
                raise SubsystemError("duplicate skill")
            seen.add((agent, topic))
            skills.append(
                {
                    "agent": agent,
                    "topic": topic,
                    "level": bounded(item.get("level"), 0, 1000),
                }
            )
        normalized: dict[str, Any] = {
            "topics": sorted(topics),
            "skills": sorted(skills, key=lambda item: (item["agent"], item["topic"])),
        }
        for key, (default, minimum, maximum) in DEFAULTS.items():
            normalized[key] = bounded(raw.get(key, default), minimum, maximum)
        return normalized

    def initial_state(self, config: dict[str, Any], info: ScenarioInfo) -> dict:
        return {
            "lessons": 0,
            "skills": [
                {
                    "agent": item["agent"],
                    "topic": item["topic"],
                    "level": item["level"],
                    "practice": 0,
                    "last_tick": 0,
                }
                for item in config["skills"]
            ],
        }

    def validate_event(
        self,
        kind: str,
        event: dict[str, Any],
        config: dict[str, Any],
        info: ScenarioInfo,
    ) -> None:
        topic = event.get("topic")
        if topic not in config["topics"]:
            raise SubsystemError("unknown topic")
        visible = event.get("visible_to")
        if kind == "lesson":
            teacher = event.get("teacher")
            learners = event.get("learners")
            if not info.known(teacher):
                raise SubsystemError("unknown teacher")
            if (
                not isinstance(learners, list)
                or not learners
                or len(learners) > MAX_LEARNERS
                or len(set(map(str, learners))) != len(learners)
                or any(not info.known(item) or item == teacher for item in learners)
            ):
                raise SubsystemError("invalid learners")
            if "fee" in event:
                bounded(event["fee"], 0, MAX_FEE)
            involved = [teacher, *learners]
        elif kind == "practice":
            agent = event.get("agent")
            if not info.known(agent):
                raise SubsystemError("unknown agent")
            involved = [agent]
        else:
            raise SubsystemError("unknown event kind")
        # Lesson memories cite the event as evidence, so every participant
        # must perceive it.
        if isinstance(visible, list) and any(item not in visible for item in involved):
            raise SubsystemError("participants must see the event")

    def apply_event(
        self,
        state: dict[str, Any],
        config: dict[str, Any],
        kind: str,
        event: dict[str, Any],
        ctx: Context,
    ) -> Outcome:
        if kind == "lesson":
            return self.lesson(state, config, event, ctx)
        if kind == "practice":
            return self.practice(state, event, ctx)
        raise SubsystemError("unknown event kind")

    def lesson(
        self,
        state: dict[str, Any],
        config: dict[str, Any],
        event: dict[str, Any],
        ctx: Context,
    ) -> Outcome:
        next_state = copy_state(state)
        event_id = str(event["id"])
        teacher = str(event["teacher"])
        topic = str(event["topic"])
        fee = int(event.get("fee", 0))
        learners = sorted(str(item) for item in event["learners"])
        teacher_active = ctx.is_active(teacher)
        attending = [
            item for item in learners if teacher_active and ctx.is_active(item)
        ]
        skipped = [item for item in learners if item not in attending]
        teacher_record = find(next_state, teacher, topic)
        teacher_level = int(teacher_record["level"]) if teacher_record else 0
        gains: list[dict[str, Any]] = []
        effects: list[dict[str, Any]] = []
        if attending:
            next_state["lessons"] += 1
            if teacher_record is not None:
                teacher_record["last_tick"] = ctx.tick
            effects.append(
                memory(
                    f"{event_id}_{teacher}",
                    teacher,
                    "episodic",
                    f"I taught {topic} to {', '.join(attending)}.",
                    event_id,
                    500,
                    200,
                )
            )
        for learner in attending:
            record = ensure(next_state, learner, topic)
            before = int(record["level"])
            practice = int(record["practice"])
            gap = teacher_level - before
            gain = 0
            distracted = False
            if gap > 0:
                share = (
                    config["rate"]
                    + min(practice, config["practice_cap"]) * (config["practice_bonus"])
                )
                gain = min(max(gap * share // 100, 1), config["max_gain"], gap)
                distracted = not ctx.chance(
                    f"education:{event_id}:{learner}", config["attention"]
                )
                if distracted:
                    gain //= 2
            record["level"] = before + gain
            record["practice"] = practice + 1
            record["last_tick"] = ctx.tick
            gains.append(
                {
                    "agent": learner,
                    "before": before,
                    "after": before + gain,
                    "distracted": distracted,
                }
            )
            if fee > 0:
                effects.append(
                    {"type": "transfer", "from": learner, "to": teacher, "amount": fee}
                )
            focus = "but lost focus" if distracted else "and kept up"
            learner_memory = f"{event_id}_{learner}"
            effects.append(
                memory(
                    learner_memory,
                    learner,
                    "procedural",
                    f"I studied {topic} with {teacher} {focus}; "
                    f"my skill is {before + gain}/1000.",
                    event_id,
                    600,
                    300,
                )
            )
            effects.append(
                {
                    "type": "relationship",
                    "agent": learner,
                    "target": teacher,
                    "trust": 50,
                    "affection": 30,
                    "attraction": 0,
                    "evidence_memory_id": learner_memory,
                }
            )
        derived = {
            "id": f"{event_id}_progress",
            "kind": "education.progress",
            "tick": ctx.tick,
            "lesson_id": event_id,
            "teacher": teacher,
            "topic": topic,
            "teacher_level": teacher_level,
            "gains": gains,
            "skipped": skipped,
            "visible_to": sorted({teacher, *learners}),
        }
        return Outcome(next_state, [derived], effects)

    def practice(
        self, state: dict[str, Any], event: dict[str, Any], ctx: Context
    ) -> Outcome:
        agent = str(event["agent"])
        if not ctx.is_active(agent):
            return Outcome(copy_state(state))
        next_state = copy_state(state)
        topic = str(event["topic"])
        record = ensure(next_state, agent, topic)
        record["practice"] = int(record["practice"]) + 1
        record["last_tick"] = ctx.tick
        event_id = str(event["id"])
        effect = memory(
            f"{event_id}_{agent}",
            agent,
            "procedural",
            f"I practised {topic} on my own; my skill is {record['level']}/1000.",
            event_id,
            300,
            100,
        )
        return Outcome(next_state, [], [effect])

    def step(
        self, state: dict[str, Any], config: dict[str, Any], ctx: Context
    ) -> Outcome:
        next_state = copy_state(state)
        losses: list[dict[str, Any]] = []
        if config["forget_amount"] > 0:
            for record in next_state["skills"]:
                idle = ctx.tick - int(record["last_tick"])
                if (
                    record["level"] <= 0
                    or idle <= 0
                    or idle % config["forget_every"] != 0
                    or not ctx.is_active(record["agent"])
                ):
                    continue
                before = int(record["level"])
                record["level"] = max(0, before - config["forget_amount"])
                losses.append(
                    {
                        "agent": record["agent"],
                        "topic": record["topic"],
                        "before": before,
                        "after": record["level"],
                    }
                )
        if not losses:
            return Outcome(next_state)
        derived = {
            "id": f"education_forgot_{ctx.tick}",
            "kind": "education.forgot",
            "tick": ctx.tick,
            "losses": losses,
            "visible_to": sorted({item["agent"] for item in losses}),
        }
        return Outcome(next_state, [derived], [])


SUBSYSTEM = Education()
