import hashlib
import json
import math
import os
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal, TypeGuard, cast

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableLambda
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from openai import OpenAIError
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from . import (
    cognition_merge,
    context_budget,
    embedding_models,
    missed_payments,
    model_budget,
    paired,
    stream_live,
    subsystem_runtime,
    world_needs,
)
from . import world as world_model
from .embedding import EMBEDDING_MODEL, embed, vector_literal

MAX_I32 = 2_147_483_647
MAX_TEXT = 10_000


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


def check_id(value: str) -> str:
    if not (1 <= len(value) <= 128 and all(33 <= ord(char) <= 126 for char in value)):
        raise ValueError("IDs must be 1..128 printable ASCII characters")
    return value


def check_optional_text(value: str | None) -> str | None:
    if value is not None and not (1 <= len(value) <= MAX_TEXT):
        raise ValueError("text must be 1..10000 characters")
    return value


class Observation(Strict):
    id: str
    speaker: str
    text: str


class Memory(Strict):
    id: str
    source: str
    evidence: list[str]
    text: str


# The recorded replay endpoint accepts either the original strict replay
# decision or a validated decision. Keep the original parser strict.
class StrictDecision(Strict):
    version: int = Field(ge=1, le=1)
    tick: int = Field(gt=0, le=MAX_I32)
    agent_id: str = Field(pattern=r"^[^\x00]*$")
    run_id: str
    observations: list[Observation]
    memories: list[Memory]


class PerceptionCreate(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    agent_id: str
    event_id: str
    tick: int = Field(ge=1, le=MAX_I32)
    source: Literal["direct", "reported", "inferred"]
    speaker: str | None = None
    text: str | None = None

    @field_validator("run_id", "agent_id", "event_id")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return check_id(value)

    @field_validator("speaker")
    @classmethod
    def validate_speaker(cls, value: str | None) -> str | None:
        if value is not None:
            return check_id(value)
        return value

    @field_validator("text")
    @classmethod
    def validate_text(cls, value: str | None) -> str | None:
        return check_optional_text(value)


class MemoryCreate(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    memory_id: str
    agent_id: str
    kind: Literal[
        "episodic",
        "semantic",
        "social",
        "procedural",
        "emotional",
        "reflective",
        "prospective",
        "working",
    ]
    text: str = Field(min_length=1, max_length=MAX_TEXT)
    source: Literal["direct", "reported", "inferred"]
    evidence: list[str] = Field(min_length=1, max_length=100)
    importance: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    affect: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    created_tick: int = Field(ge=1, le=MAX_I32)
    pinned: bool

    @field_validator("run_id", "memory_id", "agent_id")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return check_id(value)

    @field_validator("evidence")
    @classmethod
    def validate_evidence(cls, value: list[str]) -> list[str]:
        for item in value:
            check_id(item)
        if len(set(value)) != len(value):
            raise ValueError("duplicate evidence id")
        return value


class RetrieveRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    agent_id: str
    tick: int = Field(ge=1, le=MAX_I32)
    query: str = Field(min_length=1, max_length=MAX_TEXT)
    top_k: int = Field(default=5, ge=1, le=100)
    ticks_per_day: int = Field(default=1, ge=1, le=1_000_000)
    embedding_model: str | None = Field(default=None, min_length=1, max_length=300)

    @field_validator("run_id", "agent_id")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return check_id(value)

    @field_validator("embedding_model")
    @classmethod
    def validate_model(cls, value: str | None) -> str | None:
        if value is not None and not all(33 <= ord(char) <= 126 for char in value):
            raise ValueError("embedding_model must be printable ASCII")
        return value


class MaintenanceRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    tick: int = Field(ge=1, le=MAX_I32)
    ticks_per_day: int = Field(default=1, ge=1, le=1_000_000)

    @field_validator("run_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        return check_id(value)


class BeliefReviseRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    agent_id: str
    subject_id: str
    predicate: str
    value: str
    confidence: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    evidence_memory_id: str
    tick: int = Field(ge=1, le=MAX_I32)
    settles_memory_id: str | None = None

    @field_validator(
        "run_id", "agent_id", "subject_id", "predicate", "value", "evidence_memory_id"
    )
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return check_id(value)

    @field_validator("settles_memory_id")
    @classmethod
    def validate_settles(cls, value: str | None) -> str | None:
        if value is not None:
            return check_id(value)
        return value


class BeliefQueryRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    agent_id: str
    subject_id: str
    predicate: str
    tick: int = Field(ge=1, le=MAX_I32)

    @field_validator("run_id", "agent_id", "subject_id", "predicate")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return check_id(value)


class RelationshipUpdateRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    agent_id: str
    target_id: str
    tick: int = Field(ge=1, le=MAX_I32)
    delta: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    evidence_memory_id: str
    affection_delta: float = Field(default=0.0, ge=-1.0, le=1.0, allow_inf_nan=False)
    attraction_delta: float = Field(default=0.0, ge=-1.0, le=1.0, allow_inf_nan=False)

    @field_validator("run_id", "agent_id", "target_id", "evidence_memory_id")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return check_id(value)


class RelationshipQueryRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    agent_id: str
    target_id: str
    tick: int = Field(ge=1, le=MAX_I32)

    @field_validator("run_id", "agent_id", "target_id")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return check_id(value)


class ReflectRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    memory_id: str
    agent_id: str
    text: str = Field(min_length=1, max_length=MAX_TEXT)
    supporting_memory_ids: list[str] = Field(min_length=1, max_length=100)
    importance: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    affect: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    created_tick: int = Field(ge=1, le=MAX_I32)

    @field_validator("run_id", "memory_id", "agent_id")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return check_id(value)

    @field_validator("supporting_memory_ids")
    @classmethod
    def validate_supporting(cls, value: list[str]) -> list[str]:
        for item in value:
            check_id(item)
        if len(set(value)) != len(value):
            raise ValueError("duplicate supporting memory id")
        return value


class ProfileUpdateRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    agent_id: str
    tick: int = Field(ge=1, le=MAX_I32)
    openness: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    conscientiousness: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    extraversion: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    agreeableness: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    neuroticism: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)

    @field_validator("run_id", "agent_id")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return check_id(value)


class ProfileQueryRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    agent_id: str
    tick: int = Field(ge=1, le=MAX_I32)

    @field_validator("run_id", "agent_id")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return check_id(value)


class EmotionAppraiseRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    agent_id: str
    tick: int = Field(ge=1, le=MAX_I32)
    appraisal: Literal[
        "repayment",
        "default",
        "betrayal",
        "gift",
        "insult",
        "apology",
        "grief",
        "hardship",
        "relief",
    ]
    intensity: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    source_memory_id: str
    ticks_per_day: int = Field(default=1, ge=1, le=1_000_000)

    @field_validator("run_id", "agent_id", "source_memory_id")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return check_id(value)


class EmotionQueryRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    agent_id: str
    tick: int = Field(ge=1, le=MAX_I32)

    @field_validator("run_id", "agent_id")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return check_id(value)


class RunCreateRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    scenario: str
    branch: str
    disabled_subsystems: list[str] | None = Field(default=None, max_length=64)
    embedding: embedding_models.EmbeddingConfig | None = None

    @field_validator("run_id", "scenario", "branch")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return check_id(value)


class RunStateRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str

    @field_validator("run_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        return check_id(value)


class AdvanceRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    until_tick: int = Field(ge=1, le=MAX_I32)
    request_id: str | None = None
    expected_tick: int | None = Field(default=None, ge=0, le=MAX_I32)

    @field_validator("run_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        return check_id(value)

    @field_validator("request_id")
    @classmethod
    def validate_request_id(cls, value: str | None) -> str | None:
        return None if value is None else check_id(value)


class CheckpointQueryRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    tick: int = Field(ge=0, le=MAX_I32)

    @field_validator("run_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        return check_id(value)


class BudgetLimits(Strict):
    call_limit: int | None = Field(default=None, ge=0, le=model_budget.MAX_LIMIT)
    token_limit: int | None = Field(default=None, ge=0, le=model_budget.MAX_LIMIT)


class ForkBudgetSpec(BudgetLimits):
    agent_id: str | None = None

    @field_validator("agent_id")
    @classmethod
    def validate_agent(cls, value: str | None) -> str | None:
        return check_id(value) if value is not None else None


class ForkProfileSpec(Strict):
    agent_id: str
    provider: Literal["local-policy-v1", "openai-compatible", "ollama"]
    model: str
    mode: Literal["live", "record", "replay"]
    cassette_id: str | None = None

    @field_validator("agent_id", "model")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return check_id(value)

    @field_validator("cassette_id")
    @classmethod
    def validate_cassette(cls, value: str | None) -> str | None:
        return check_id(value) if value is not None else None


class ForkPolicy(Strict):
    profiles: list[ForkProfileSpec] = Field(default=[], max_length=256)
    budgets: list[ForkBudgetSpec] = Field(default=[], max_length=257)


class ForkRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    fork_run_id: str
    tick: int = Field(ge=0, le=MAX_I32)
    branch: str | None = None
    policy: ForkPolicy | None = None

    @field_validator("run_id", "fork_run_id")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return check_id(value)

    @field_validator("branch")
    @classmethod
    def validate_branch(cls, value: str | None) -> str | None:
        return check_id(value) if value is not None else None


class CommandRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    command_id: str
    agent_id: str
    kind: Literal["say", "transfer"]
    to: str
    text: str | None = None
    amount: int | None = Field(default=None, ge=1, le=1_000_000_000)
    controller: str | None = None

    @field_validator("run_id", "command_id", "agent_id", "to")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return check_id(value)

    @field_validator("controller")
    @classmethod
    def validate_controller(cls, value: str | None) -> str | None:
        return check_id(value) if value is not None else None


class SlotRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    agent_id: str
    controller: str

    @field_validator("run_id", "agent_id", "controller")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return check_id(value)


class InterventionRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    intervention_id: str
    fork_run_id: str
    tick: int = Field(ge=0, le=MAX_I32)
    actor: str
    origin: str
    event: dict[str, Any] | None = None
    events: list[dict[str, Any]] | None = None
    branch: str | None = None

    @field_validator("run_id", "intervention_id", "fork_run_id")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return check_id(value)

    @field_validator("branch")
    @classmethod
    def validate_branch(cls, value: str | None) -> str | None:
        return check_id(value) if value is not None else None

    @field_validator("actor")
    @classmethod
    def validate_actor(cls, value: str) -> str:
        if not value.strip() or len(value) > 128:
            raise ValueError("actor must be 1..128 nonblank characters")
        return value

    @field_validator("origin")
    @classmethod
    def validate_origin(cls, value: str) -> str:
        if not value.strip() or len(value) > 256:
            raise ValueError("origin must be 1..256 nonblank characters")
        return value


class BenchmarkRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str

    @field_validator("run_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        return check_id(value)


class StreamRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    after_seq: int = Field(default=0, ge=0, le=MAX_I32)
    limit: int = Field(default=100, ge=1, le=1000)

    @field_validator("run_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        return check_id(value)


class ModelRespondRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    agent_id: str
    tick: int = Field(ge=0, le=MAX_I32)
    to: str
    subject_id: str
    prompt: str = Field(min_length=1, max_length=4000)
    provider: Literal["local-policy-v1", "openai-compatible", "ollama"] = (
        "local-policy-v1"
    )
    model: str = "local-policy-v1"
    mode: Literal["live", "record", "replay"] = "live"
    cassette_id: str | None = None

    @field_validator("run_id", "agent_id", "to", "subject_id", "model")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return check_id(value)

    @field_validator("cassette_id")
    @classmethod
    def validate_cassette(cls, value: str | None) -> str | None:
        if value is not None:
            return check_id(value)
        return value


class GeneratedModelResponse(Strict):
    action: Literal["say", "wait"]
    text: str = Field(max_length=1000)
    loan_belief: Literal["unknown", "open", "overdue", "paid"]
    evidence_memory_ids: list[str] = Field(max_length=100)

    @field_validator("evidence_memory_ids")
    @classmethod
    def validate_evidence(cls, value: list[str]) -> list[str]:
        for item in value:
            check_id(item)
        if len(set(value)) != len(value):
            raise ValueError("duplicate evidence memory id")
        return value


class ModelReplyRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    agent_id: str
    tick: int = Field(ge=0, le=MAX_I32)
    to: str
    subject_id: str
    prompt: str = Field(min_length=1, max_length=4000)

    @field_validator("run_id", "agent_id", "to", "subject_id")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return check_id(value)


class ModelProfileSetRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    agent_id: str
    provider: Literal["local-policy-v1", "openai-compatible", "ollama"]
    model: str
    mode: Literal["live", "record", "replay"]
    cassette_id: str | None = None

    @field_validator("run_id", "agent_id", "model")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return check_id(value)

    @field_validator("cassette_id")
    @classmethod
    def validate_cassette(cls, value: str | None) -> str | None:
        if value is not None:
            return check_id(value)
        return value


class ModelProfileQueryRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    agent_id: str

    @field_validator("run_id", "agent_id")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return check_id(value)


class ModelBudgetSetRequest(BudgetLimits):
    version: int = Field(ge=1, le=1)
    run_id: str
    agent_id: str | None = None

    @field_validator("run_id")
    @classmethod
    def validate_run(cls, value: str) -> str:
        return check_id(value)

    @field_validator("agent_id")
    @classmethod
    def validate_agent(cls, value: str | None) -> str | None:
        return check_id(value) if value is not None else None


class ModelContextSetRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    token_limit: int | None = Field(
        default=None, ge=context_budget.MIN_LIMIT, le=context_budget.MAX_LIMIT
    )

    @field_validator("run_id")
    @classmethod
    def validate_run(cls, value: str) -> str:
        return check_id(value)


class ModelPrice(Strict):
    provider: str
    model: str
    input_micros_per_million: int = Field(ge=0, le=model_budget.MAX_LIMIT)
    output_micros_per_million: int = Field(ge=0, le=model_budget.MAX_LIMIT)

    @field_validator("provider", "model")
    @classmethod
    def validate_ids(cls, value: str) -> str:
        return check_id(value)


class ModelAccountingRequest(Strict):
    version: int = Field(ge=1, le=1)
    run_id: str
    prices: list[ModelPrice] = Field(default=[], max_length=100)

    @field_validator("run_id")
    @classmethod
    def validate_run(cls, value: str) -> str:
        return check_id(value)


class ReplayState(BaseModel):
    input: StrictDecision
    output: dict[str, Any] | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with AsyncConnectionPool(
        os.environ["ANGA_DB_URL"], min_size=1, max_size=4
    ) as pool:
        app.state.pool = pool
        hub = stream_live.StreamHub(os.environ["ANGA_DB_URL"])
        hub.start()
        app.state.stream_hub = hub

        async def lookup(state: ReplayState):
            return await replay(state.input.model_dump(), pool)

        builder = StateGraph(ReplayState)
        builder.add_node("replay", RunnableLambda(lookup))
        builder.add_edge(START, "replay")
        builder.add_edge("replay", END)
        app.state.graph = builder.compile()
        try:
            yield
        finally:
            await hub.stop()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate field")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError("non-finite number")


async def read_json(request: Request) -> Any:
    if (
        "origin" in request.headers
        or request.headers.get("content-type") != "application/json"
    ):
        raise HTTPException(403)
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 65536:
            raise HTTPException(413)
    try:
        payload = json.loads(
            body.decode("utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=reject_constant,
        )
        json.dumps(payload, ensure_ascii=False).encode("utf-8")
    except ValueError, UnicodeError, RecursionError:
        raise HTTPException(422) from None
    return payload


def parse_model(model_type, payload: Any):
    try:
        return model_type.model_validate(payload)
    except ValidationError:
        raise HTTPException(422) from None


async def fetch_one(conn, sql: str, params=()):
    cursor = await conn.execute(sql, params)
    return await cursor.fetchone()


async def fetch_all(conn, sql: str, params=()):
    cursor = await conn.execute(sql, params)
    return await cursor.fetchall()


@app.get("/ready")
async def ready(request: Request):
    async with request.app.state.pool.connection() as conn:
        row = await fetch_one(conn, "SELECT * FROM readiness")
    if not row or row[:3] != (19, "1.0.0", "near") or abs(row[3] - 0.4) > 1e-6:
        raise HTTPException(503)
    return {"postgres": row[0], "pgvector": row[1], "nearest": row[2]}


async def replay(data: dict[str, Any], pool: AsyncConnectionPool):
    key = (data["run_id"], data["tick"], data["agent_id"])
    async with pool.connection() as conn:
        record = await fetch_one(
            conn,
            "SELECT input, output FROM recordings WHERE run_id=%s AND tick=%s AND agent_id=%s",
            key,
        )
        if not record:
            raise HTTPException(404)
        if record[0] != data:
            raise HTTPException(409)
        await conn.execute(
            "INSERT INTO decisions VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (*key, Jsonb(data), Jsonb(record[1])),
        )
        saved = await fetch_one(
            conn,
            "SELECT output FROM decisions WHERE run_id=%s AND tick=%s AND agent_id=%s",
            key,
        )
        if not saved:
            raise HTTPException(503)
        return {"output": saved[0]}


@app.post("/runs/{run_id}/decisions")
async def decide(run_id: str, request: Request):
    payload = await read_json(request)
    decision = parse_model(StrictDecision, payload)
    if decision.run_id != run_id:
        raise HTTPException(409)
    result = await request.app.state.graph.ainvoke({"input": decision})
    return result["output"]


# Memory Phase 2 -----------------------------------------------------------


def perception_from_row(run_id: str, row) -> dict[str, Any]:
    agent_id, event_id, tick, source, speaker, text = row
    return {
        "version": 1,
        "run_id": run_id,
        "agent_id": agent_id,
        "event_id": event_id,
        "tick": tick,
        "source": source,
        "speaker": speaker,
        "text": text,
    }


def memory_from_row(run_id: str, row, evidence: list[str]) -> dict[str, Any]:
    (
        memory_id,
        agent_id,
        kind,
        text,
        source,
        importance,
        affect,
        created_tick,
        pinned,
        retired_tick,
        last_used_tick,
        embedding_model,
    ) = row[:12]
    return {
        "version": 1,
        "run_id": run_id,
        "memory_id": memory_id,
        "agent_id": agent_id,
        "kind": kind,
        "text": text,
        "source": source,
        "evidence": evidence,
        "importance": float(importance),
        "affect": float(affect),
        "created_tick": created_tick,
        "pinned": bool(pinned),
        "retired_tick": retired_tick,
        "last_used_tick": last_used_tick,
        "embedding_model": embedding_model,
    }


def memory_creation_fields(view: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "run_id",
        "memory_id",
        "agent_id",
        "kind",
        "text",
        "source",
        "evidence",
        "importance",
        "affect",
        "created_tick",
        "pinned",
        "embedding_model",
    )
    return {key: view[key] for key in keys}


MEMORY_COLUMNS = (
    "memory_id, agent_id, kind, text, source, importance, affect, "
    "created_tick, pinned, retired_tick, last_used_tick, embedding_model"
)
QUALIFIED_MEMORY_COLUMNS = ", ".join(
    f"m.{column.strip()}" for column in MEMORY_COLUMNS.split(",")
)


async def load_memory_by_id(conn, run_id: str, memory_id: str):
    row = await fetch_one(
        conn,
        f"SELECT {MEMORY_COLUMNS} FROM memories WHERE run_id=%s AND memory_id=%s",
        (run_id, memory_id),
    )
    if row is None:
        return None
    evidence = [
        item[0]
        for item in await fetch_all(
            conn,
            "SELECT event_id FROM memory_evidence "
            "WHERE run_id=%s AND memory_id=%s ORDER BY event_id",
            (run_id, memory_id),
        )
    ]
    return memory_from_row(run_id, row, evidence)


async def evidence_map(conn, run_id: str, agent_id: str) -> dict[str, list[str]]:
    rows = await fetch_all(
        conn,
        "SELECT memory_id, event_id FROM memory_evidence "
        "WHERE run_id=%s AND agent_id=%s ORDER BY memory_id, event_id",
        (run_id, agent_id),
    )
    result: dict[str, list[str]] = {}
    for memory_id, event_id in rows:
        result.setdefault(memory_id, []).append(event_id)
    return result


@app.post("/runs/{run_id}/perceptions")
async def create_perception(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(PerceptionCreate, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    expected = data.model_dump()
    async with request.app.state.pool.connection() as conn, conn.transaction():
        await conn.execute(
            "INSERT INTO perceptions "
            "(run_id, agent_id, event_id, tick, source, speaker, text) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (
                data.run_id,
                data.agent_id,
                data.event_id,
                data.tick,
                data.source,
                data.speaker,
                data.text,
            ),
        )
        row = await fetch_one(
            conn,
            "SELECT agent_id, event_id, tick, source, speaker, text "
            "FROM perceptions WHERE run_id=%s AND agent_id=%s AND event_id=%s",
            (data.run_id, data.agent_id, data.event_id),
        )
        if row is None:
            raise HTTPException(503)
        existing = perception_from_row(data.run_id, row)
        if existing != expected:
            raise HTTPException(409)
        return existing


@app.post("/runs/{run_id}/memories")
async def create_memory(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(MemoryCreate, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn:
        config = await embedding_models.run_config(conn, data.run_id)
        embedding = (await embedding_models.embed_texts(conn, config, [data.text]))[0]
    model = embedding_models.model_key(config)
    lexical_literal = vector_literal(embedding) if model == EMBEDDING_MODEL else None
    sorted_evidence = sorted(data.evidence)
    expected = {
        "version": 1,
        "run_id": data.run_id,
        "memory_id": data.memory_id,
        "agent_id": data.agent_id,
        "kind": data.kind,
        "text": data.text,
        "source": data.source,
        "evidence": sorted_evidence,
        "importance": float(data.importance),
        "affect": float(data.affect),
        "created_tick": data.created_tick,
        "pinned": data.pinned,
        "retired_tick": None,
        "last_used_tick": None,
        "embedding_model": model,
    }
    async with request.app.state.pool.connection() as conn, conn.transaction():
        for event_id in sorted_evidence:
            found = await fetch_one(
                conn,
                "SELECT 1 FROM perceptions "
                "WHERE run_id=%s AND agent_id=%s AND event_id=%s",
                (data.run_id, data.agent_id, event_id),
            )
            if found is None:
                raise HTTPException(409)
        cursor = await conn.execute(
            "INSERT INTO memories "
            "(run_id, memory_id, agent_id, kind, text, source, importance, "
            "affect, created_tick, pinned, embedding_model, embedding) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::vector) "
            "ON CONFLICT (run_id, memory_id) DO NOTHING RETURNING memory_id",
            (
                data.run_id,
                data.memory_id,
                data.agent_id,
                data.kind,
                data.text,
                data.source,
                data.importance,
                data.affect,
                data.created_tick,
                data.pinned,
                model,
                lexical_literal,
            ),
        )
        inserted = await cursor.fetchone()
        if inserted is not None:
            if lexical_literal is None:
                await embedding_models.store_vector(
                    conn, data.run_id, data.memory_id, config, embedding
                )
            for event_id in sorted_evidence:
                await conn.execute(
                    "INSERT INTO memory_evidence "
                    "(run_id, memory_id, agent_id, event_id) "
                    "VALUES (%s,%s,%s,%s)",
                    (data.run_id, data.memory_id, data.agent_id, event_id),
                )
            existing = await load_memory_by_id(conn, data.run_id, data.memory_id)
            if existing is None:
                raise HTTPException(503)
            return existing
        existing = await load_memory_by_id(conn, data.run_id, data.memory_id)
        if existing is None:
            raise HTTPException(503)
        if memory_creation_fields(existing) != memory_creation_fields(expected):
            raise HTTPException(409)
        return existing


@app.post("/runs/{run_id}/memories/retrieve")
async def retrieve_memories(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(RetrieveRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn:
        config = await embedding_models.retrieval_config(
            conn, data.run_id, data.embedding_model
        )
        model = embedding_models.model_key(config)
        query_embedding = (
            await embedding_models.embed_texts(conn, config, [data.query])
        )[0]
        query_literal = vector_literal(query_embedding)
        # Never rank a subset: a model missing any active memory is a 409.
        if await embedding_models.missing_for_retrieval(
            conn, data.run_id, data.agent_id, data.tick, model
        ):
            raise HTTPException(409)
        evidence = await evidence_map(conn, data.run_id, data.agent_id)
        pinned_rows = await fetch_all(
            conn,
            f"SELECT {MEMORY_COLUMNS} FROM memories AS m "
            "WHERE m.run_id=%s AND m.agent_id=%s "
            "AND m.created_tick <= %s AND (m.retired_tick IS NULL OR m.retired_tick > %s) "
            "AND m.pinned AND NOT EXISTS (SELECT 1 FROM memory_unpins AS u "
            "WHERE u.run_id=m.run_id AND u.memory_id=m.memory_id AND u.agent_id=m.agent_id "
            "AND u.unpinned_tick <= %s) ORDER BY m.memory_id",
            (
                data.run_id,
                data.agent_id,
                data.tick,
                data.tick,
                data.tick,
            ),
        )
        pinned = [
            memory_from_row(data.run_id, row, evidence.get(row[0], []))
            for row in pinned_rows
        ]
        rows = await fetch_all(
            conn,
            f"SELECT {QUALIFIED_MEMORY_COLUMNS}, COALESCE(e.embedding, CASE WHEN "
            "m.embedding_model=%s THEN m.embedding END) <=> %s::vector AS distance "
            "FROM memories AS m LEFT JOIN memory_embeddings AS e "
            "ON e.run_id=m.run_id AND e.memory_id=m.memory_id AND e.embedding_model=%s "
            "WHERE m.run_id=%s AND m.agent_id=%s "
            "AND m.created_tick <= %s AND (m.retired_tick IS NULL OR m.retired_tick > %s) "
            "AND (NOT m.pinned OR EXISTS (SELECT 1 FROM memory_unpins AS u "
            "WHERE u.run_id=m.run_id AND u.memory_id=m.memory_id AND u.agent_id=m.agent_id "
            "AND u.unpinned_tick <= %s))",
            (
                model,
                query_literal,
                model,
                data.run_id,
                data.agent_id,
                data.tick,
                data.tick,
                data.tick,
            ),
        )
    ranked = []
    for row in rows:
        distance = float(row[12])
        similarity = max(0.0, min(1.0, 1.0 - distance / 2.0))
        age_days = (data.tick - int(row[7])) / float(data.ticks_per_day)
        recency = 2.0 ** (-age_days / 3.0)
        score_raw = (
            0.40 * similarity
            + 0.25 * float(row[5])
            + 0.20 * recency
            + 0.15 * float(row[6])
        )
        score = math.floor(score_raw * 1_000_000.0 + 0.5) / 1_000_000.0
        view = memory_from_row(data.run_id, row, evidence.get(row[0], []))
        view["similarity"] = round6(similarity)
        view["recency"] = round6(recency)
        view["score"] = score
        ranked.append(view)
    ranked.sort(key=lambda item: (-item["score"], item["memory_id"]))
    ranked = ranked[: data.top_k]
    return {
        "version": 1,
        "run_id": data.run_id,
        "agent_id": data.agent_id,
        "tick": data.tick,
        "top_k": data.top_k,
        "ticks_per_day": data.ticks_per_day,
        "embedding_model": model,
        "weights": {
            "similarity": 0.40,
            "importance": 0.25,
            "recency": 0.20,
            "affect": 0.15,
        },
        "pinned": pinned,
        "memories": ranked,
    }


@app.post("/runs/{run_id}/embeddings/query")
async def query_embeddings(run_id: str, request: Request):
    return await embedding_models.query(run_id, request)


@app.post("/runs/{run_id}/embeddings/backfill")
async def backfill_embeddings(run_id: str, request: Request):
    return await embedding_models.backfill(run_id, request)


def round6(value: float) -> float:
    return math.floor(value * 1_000_000.0 + 0.5) / 1_000_000.0


@app.post("/runs/{run_id}/memories/maintenance")
async def maintain_memories(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(MaintenanceRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn, conn.transaction():
        cursor = await conn.execute(
            "UPDATE memories AS m SET retired_tick=%s "
            "WHERE m.run_id=%s "
            "AND (NOT m.pinned OR EXISTS (SELECT 1 FROM memory_unpins AS u "
            "WHERE u.run_id=m.run_id AND u.memory_id=m.memory_id AND u.agent_id=m.agent_id "
            "AND u.unpinned_tick <= %s)) "
            "AND m.importance < 0.1 AND m.retired_tick IS NULL AND m.created_tick <= %s "
            "AND (%s - m.created_tick) > 5 * %s RETURNING m.memory_id",
            (
                data.tick,
                data.run_id,
                data.tick,
                data.tick,
                data.tick,
                data.ticks_per_day,
            ),
        )
        retired = sorted(row[0] for row in await cursor.fetchall())
    return {
        "version": 1,
        "run_id": data.run_id,
        "tick": data.tick,
        "ticks_per_day": data.ticks_per_day,
        "retired": retired,
    }


# Cognition Phase 3 --------------------------------------------------------


BELIEF_SELECT = (
    "SELECT b.subject_id, b.predicate, b.value, b.confidence, b.evidence_memory_id, "
    "b.valid_from_tick, b.valid_until_tick, b.settles_memory_id, m.source "
    "FROM beliefs AS b JOIN memories AS m ON m.run_id=b.run_id "
    "AND m.memory_id=b.evidence_memory_id "
)
RELATIONSHIP_SELECT = (
    "SELECT target_id, trust, affection, attraction, delta, affection_delta, "
    "attraction_delta, evidence_memory_id, valid_from_tick, valid_until_tick "
    "FROM relationships "
)


def belief_view(run_id: str, agent_id: str, row) -> dict[str, Any]:
    return {
        "version": 1,
        "run_id": run_id,
        "agent_id": agent_id,
        "subject_id": row[0],
        "predicate": row[1],
        "value": row[2],
        "confidence": float(row[3]),
        "evidence_memory_id": row[4],
        "valid_from_tick": row[5],
        "valid_until_tick": row[6],
        "settles_memory_id": row[7],
        "evidence_source": row[8],
    }


def relationship_view(run_id: str, agent_id: str, row) -> dict[str, Any]:
    return {
        "version": 1,
        "run_id": run_id,
        "agent_id": agent_id,
        "target_id": row[0],
        "trust": float(row[1]),
        "affection": float(row[2]),
        "attraction": float(row[3]),
        "delta": float(row[4]),
        "affection_delta": float(row[5]),
        "attraction_delta": float(row[6]),
        "evidence_memory_id": row[7],
        "valid_from_tick": row[8],
        "valid_until_tick": row[9],
    }


def belief_revision_response(
    data: BeliefReviseRequest,
    changed: bool,
    reason: str,
    belief: dict[str, Any] | None,
    settled_memory_id: str | None,
) -> dict[str, Any]:
    return {
        "version": 1,
        "run_id": data.run_id,
        "agent_id": data.agent_id,
        "subject_id": data.subject_id,
        "predicate": data.predicate,
        "tick": data.tick,
        "changed": changed,
        "reason": reason,
        "belief": belief,
        "settled_memory_id": settled_memory_id,
    }


async def fetch_belief_exact(conn, data, tick: int):
    return await fetch_one(
        conn,
        BELIEF_SELECT + "WHERE b.run_id=%s AND b.agent_id=%s AND b.subject_id=%s "
        "AND b.predicate=%s AND b.valid_from_tick=%s",
        (data.run_id, data.agent_id, data.subject_id, data.predicate, tick),
    )


async def fetch_belief_at(conn, data, tick: int):
    return await fetch_one(
        conn,
        BELIEF_SELECT + "WHERE b.run_id=%s AND b.agent_id=%s AND b.subject_id=%s "
        "AND b.predicate=%s AND b.valid_from_tick <= %s "
        "AND (b.valid_until_tick IS NULL OR b.valid_until_tick > %s) "
        "ORDER BY b.valid_from_tick DESC LIMIT 1",
        (
            data.run_id,
            data.agent_id,
            data.subject_id,
            data.predicate,
            tick,
            tick,
        ),
    )


async def fetch_relationship_exact(conn, run_id, agent_id, target_id, tick):
    return await fetch_one(
        conn,
        RELATIONSHIP_SELECT
        + "WHERE run_id=%s AND agent_id=%s AND target_id=%s AND valid_from_tick=%s",
        (run_id, agent_id, target_id, tick),
    )


async def fetch_relationship_at(conn, run_id, agent_id, target_id, tick):
    return await fetch_one(
        conn,
        RELATIONSHIP_SELECT + "WHERE run_id=%s AND agent_id=%s AND target_id=%s "
        "AND valid_from_tick <= %s "
        "AND (valid_until_tick IS NULL OR valid_until_tick > %s) "
        "ORDER BY valid_from_tick DESC LIMIT 1",
        (run_id, agent_id, target_id, tick, tick),
    )


@app.post("/runs/{run_id}/beliefs/revise")
async def revise_belief(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(BeliefReviseRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn, conn.transaction():
        evidence_memory = await fetch_one(
            conn,
            "SELECT agent_id, source FROM memories WHERE run_id=%s AND memory_id=%s",
            (data.run_id, data.evidence_memory_id),
        )
        if evidence_memory is None or evidence_memory[0] != data.agent_id:
            raise HTTPException(409)
        evidence_source = evidence_memory[1]
        if data.settles_memory_id is not None:
            settle_memory = await fetch_one(
                conn,
                "SELECT agent_id FROM memories WHERE run_id=%s AND memory_id=%s",
                (data.run_id, data.settles_memory_id),
            )
            if settle_memory is None or settle_memory[0] != data.agent_id:
                raise HTTPException(409)
        existing = await fetch_belief_exact(conn, data, data.tick)
        if existing is not None:
            if (
                existing[2] == data.value
                and float(existing[3]) == data.confidence
                and existing[4] == data.evidence_memory_id
                and existing[7] == data.settles_memory_id
            ):
                if data.settles_memory_id is not None:
                    unpin = await fetch_one(
                        conn,
                        "SELECT agent_id, unpinned_tick FROM memory_unpins "
                        "WHERE run_id=%s AND memory_id=%s",
                        (data.run_id, data.settles_memory_id),
                    )
                    if (
                        unpin is None
                        or unpin[0] != data.agent_id
                        or unpin[1] != data.tick
                    ):
                        raise HTTPException(409)
                previous = await fetch_one(
                    conn,
                    "SELECT 1 FROM beliefs WHERE run_id=%s AND agent_id=%s "
                    "AND subject_id=%s AND predicate=%s AND valid_until_tick=%s "
                    "AND valid_from_tick < %s LIMIT 1",
                    (
                        data.run_id,
                        data.agent_id,
                        data.subject_id,
                        data.predicate,
                        data.tick,
                        data.tick,
                    ),
                )
                reason = "revised" if previous is not None else "created"
                return belief_revision_response(
                    data,
                    True,
                    reason,
                    belief_view(data.run_id, data.agent_id, existing),
                    data.settles_memory_id,
                )
            raise HTTPException(409)
        latest = await fetch_one(
            conn,
            "SELECT MAX(valid_from_tick) FROM beliefs WHERE run_id=%s AND agent_id=%s "
            "AND subject_id=%s AND predicate=%s",
            (data.run_id, data.agent_id, data.subject_id, data.predicate),
        )
        if latest is not None and latest[0] is not None and data.tick < latest[0]:
            raise HTTPException(409)
        active = await fetch_belief_at(conn, data, data.tick)
        if active is not None:
            if active[2] == data.value:
                return belief_revision_response(
                    data,
                    False,
                    "already_held",
                    belief_view(data.run_id, data.agent_id, active),
                    None,
                )
            if evidence_source == "reported":
                return belief_revision_response(
                    data,
                    False,
                    "reported_evidence_only",
                    belief_view(data.run_id, data.agent_id, active),
                    None,
                )
        unpin_existing = None
        if data.settles_memory_id is not None:
            unpin_existing = await fetch_one(
                conn,
                "SELECT agent_id, unpinned_tick FROM memory_unpins "
                "WHERE run_id=%s AND memory_id=%s",
                (data.run_id, data.settles_memory_id),
            )
            if unpin_existing is not None and (
                unpin_existing[0] != data.agent_id or unpin_existing[1] != data.tick
            ):
                raise HTTPException(409)
        if active is not None:
            await conn.execute(
                "UPDATE beliefs SET valid_until_tick=%s WHERE run_id=%s "
                "AND agent_id=%s AND subject_id=%s AND predicate=%s "
                "AND valid_from_tick=%s",
                (
                    data.tick,
                    data.run_id,
                    data.agent_id,
                    data.subject_id,
                    data.predicate,
                    active[5],
                ),
            )
        if data.settles_memory_id is not None and unpin_existing is None:
            await conn.execute(
                "INSERT INTO memory_unpins (run_id, memory_id, agent_id, unpinned_tick) "
                "VALUES (%s,%s,%s,%s)",
                (data.run_id, data.settles_memory_id, data.agent_id, data.tick),
            )
        await conn.execute(
            "INSERT INTO beliefs (run_id, agent_id, subject_id, predicate, value, "
            "confidence, evidence_memory_id, valid_from_tick, valid_until_tick, "
            "settles_memory_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,NULL,%s)",
            (
                data.run_id,
                data.agent_id,
                data.subject_id,
                data.predicate,
                data.value,
                data.confidence,
                data.evidence_memory_id,
                data.tick,
                data.settles_memory_id,
            ),
        )
        new_row = await fetch_belief_exact(conn, data, data.tick)
        if new_row is None:
            raise HTTPException(503)
        reason = "revised" if active is not None else "created"
        return belief_revision_response(
            data,
            True,
            reason,
            belief_view(data.run_id, data.agent_id, new_row),
            data.settles_memory_id,
        )


@app.post("/runs/{run_id}/beliefs/query")
async def query_belief(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(BeliefQueryRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn:
        row = await fetch_belief_at(conn, data, data.tick)
    return {
        "version": 1,
        "run_id": data.run_id,
        "agent_id": data.agent_id,
        "subject_id": data.subject_id,
        "predicate": data.predicate,
        "tick": data.tick,
        "belief": belief_view(data.run_id, data.agent_id, row) if row else None,
    }


@app.post("/runs/{run_id}/relationships/update")
async def update_relationship(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(RelationshipUpdateRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    if data.agent_id == data.target_id:
        raise HTTPException(422)
    async with request.app.state.pool.connection() as conn, conn.transaction():
        evidence_memory = await fetch_one(
            conn,
            "SELECT agent_id FROM memories WHERE run_id=%s AND memory_id=%s",
            (data.run_id, data.evidence_memory_id),
        )
        if evidence_memory is None or evidence_memory[0] != data.agent_id:
            raise HTTPException(409)
        existing = await fetch_relationship_exact(
            conn, data.run_id, data.agent_id, data.target_id, data.tick
        )
        if existing is not None:
            if (
                float(existing[4]) == data.delta
                and float(existing[5]) == data.affection_delta
                and float(existing[6]) == data.attraction_delta
                and existing[7] == data.evidence_memory_id
            ):
                return relationship_view(data.run_id, data.agent_id, existing)
            raise HTTPException(409)
        latest = await fetch_one(
            conn,
            "SELECT MAX(valid_from_tick) FROM relationships WHERE run_id=%s "
            "AND agent_id=%s AND target_id=%s",
            (data.run_id, data.agent_id, data.target_id),
        )
        if latest is not None and latest[0] is not None and data.tick < latest[0]:
            raise HTTPException(409)
        active = await fetch_relationship_at(
            conn, data.run_id, data.agent_id, data.target_id, data.tick
        )
        previous_trust = float(active[1]) if active is not None else 0.0
        previous_affection = float(active[2]) if active is not None else 0.0
        previous_attraction = float(active[3]) if active is not None else 0.0
        trust = round6(max(-1.0, min(1.0, previous_trust + data.delta)))
        affection = round6(
            max(-1.0, min(1.0, previous_affection + data.affection_delta))
        )
        attraction = round6(
            max(0.0, min(1.0, previous_attraction + data.attraction_delta))
        )
        if active is not None:
            await conn.execute(
                "UPDATE relationships SET valid_until_tick=%s WHERE run_id=%s "
                "AND agent_id=%s AND target_id=%s AND valid_from_tick=%s",
                (
                    data.tick,
                    data.run_id,
                    data.agent_id,
                    data.target_id,
                    active[8],
                ),
            )
        await conn.execute(
            "INSERT INTO relationships (run_id, agent_id, target_id, valid_from_tick, "
            "valid_until_tick, trust, affection, attraction, delta, affection_delta, "
            "attraction_delta, evidence_memory_id) "
            "VALUES (%s,%s,%s,%s,NULL,%s,%s,%s,%s,%s,%s,%s)",
            (
                data.run_id,
                data.agent_id,
                data.target_id,
                data.tick,
                trust,
                affection,
                attraction,
                data.delta,
                data.affection_delta,
                data.attraction_delta,
                data.evidence_memory_id,
            ),
        )
        new_row = await fetch_relationship_exact(
            conn, data.run_id, data.agent_id, data.target_id, data.tick
        )
        if new_row is None:
            raise HTTPException(503)
        return relationship_view(data.run_id, data.agent_id, new_row)


@app.post("/runs/{run_id}/relationships/query")
async def query_relationship(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(RelationshipQueryRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn:
        row = await fetch_relationship_at(
            conn, data.run_id, data.agent_id, data.target_id, data.tick
        )
    return {
        "version": 1,
        "run_id": data.run_id,
        "agent_id": data.agent_id,
        "target_id": data.target_id,
        "tick": data.tick,
        "relationship": relationship_view(data.run_id, data.agent_id, row)
        if row
        else None,
    }


def reflection_response(data, supporting_ids, memory_view):
    return {
        "version": 1,
        "run_id": data.run_id,
        "memory_id": data.memory_id,
        "agent_id": data.agent_id,
        "supporting_memory_ids": supporting_ids,
        "memory": memory_view,
    }


@app.post("/runs/{run_id}/memories/reflect")
async def reflect_memory(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(ReflectRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    supporting_ids = sorted(data.supporting_memory_ids)
    if data.memory_id in supporting_ids:
        raise HTTPException(422)
    async with request.app.state.pool.connection() as conn:
        config = await embedding_models.run_config(conn, data.run_id)
        embedding = (await embedding_models.embed_texts(conn, config, [data.text]))[0]
    model = embedding_models.model_key(config)
    lexical_literal = vector_literal(embedding) if model == EMBEDDING_MODEL else None
    async with request.app.state.pool.connection() as conn, conn.transaction():
        sources = []
        evidence_set: set[str] = set()
        for supporting_id in supporting_ids:
            row = await fetch_one(
                conn,
                "SELECT agent_id, source FROM memories WHERE run_id=%s AND memory_id=%s",
                (data.run_id, supporting_id),
            )
            if row is None or row[0] != data.agent_id:
                raise HTTPException(409)
            sources.append(row[1])
            events = await fetch_all(
                conn,
                "SELECT event_id FROM memory_evidence WHERE run_id=%s "
                "AND memory_id=%s ORDER BY event_id",
                (data.run_id, supporting_id),
            )
            evidence_set.update(event[0] for event in events)
        if not evidence_set:
            raise HTTPException(409)
        evidence = sorted(evidence_set)
        if "reported" in sources:
            derived_source = "reported"
        elif "inferred" in sources:
            derived_source = "inferred"
        else:
            derived_source = "direct"
        expected = {
            "version": 1,
            "run_id": data.run_id,
            "memory_id": data.memory_id,
            "agent_id": data.agent_id,
            "kind": "reflective",
            "text": data.text,
            "source": derived_source,
            "evidence": evidence,
            "importance": float(data.importance),
            "affect": float(data.affect),
            "created_tick": data.created_tick,
            "pinned": False,
            "retired_tick": None,
            "last_used_tick": None,
            "embedding_model": model,
        }
        existing = await load_memory_by_id(conn, data.run_id, data.memory_id)
        if existing is not None:
            existing_supports = [
                row[0]
                for row in await fetch_all(
                    conn,
                    "SELECT supporting_memory_id FROM reflection_sources "
                    "WHERE run_id=%s AND memory_id=%s ORDER BY supporting_memory_id",
                    (data.run_id, data.memory_id),
                )
            ]
            if existing_supports != supporting_ids or memory_creation_fields(
                existing
            ) != memory_creation_fields(expected):
                raise HTTPException(409)
            return reflection_response(data, supporting_ids, existing)
        cursor = await conn.execute(
            "INSERT INTO memories (run_id, memory_id, agent_id, kind, text, source, "
            "importance, affect, created_tick, pinned, embedding_model, embedding) "
            "VALUES (%s,%s,%s,'reflective',%s,%s,%s,%s,%s,FALSE,%s,%s::vector) "
            "ON CONFLICT (run_id, memory_id) DO NOTHING RETURNING memory_id",
            (
                data.run_id,
                data.memory_id,
                data.agent_id,
                data.text,
                derived_source,
                data.importance,
                data.affect,
                data.created_tick,
                model,
                lexical_literal,
            ),
        )
        inserted = await cursor.fetchone()
        if inserted is None:
            existing = await load_memory_by_id(conn, data.run_id, data.memory_id)
            if existing is None:
                raise HTTPException(503)
            existing_supports = [
                row[0]
                for row in await fetch_all(
                    conn,
                    "SELECT supporting_memory_id FROM reflection_sources "
                    "WHERE run_id=%s AND memory_id=%s ORDER BY supporting_memory_id",
                    (data.run_id, data.memory_id),
                )
            ]
            if existing_supports != supporting_ids or memory_creation_fields(
                existing
            ) != memory_creation_fields(expected):
                raise HTTPException(409)
            return reflection_response(data, supporting_ids, existing)
        for event_id in evidence:
            await conn.execute(
                "INSERT INTO memory_evidence (run_id, memory_id, agent_id, event_id) "
                "VALUES (%s,%s,%s,%s)",
                (data.run_id, data.memory_id, data.agent_id, event_id),
            )
        for supporting_id in supporting_ids:
            await conn.execute(
                "INSERT INTO reflection_sources (run_id, memory_id, agent_id, "
                "supporting_memory_id) VALUES (%s,%s,%s,%s)",
                (data.run_id, data.memory_id, data.agent_id, supporting_id),
            )
        if lexical_literal is None:
            await embedding_models.store_vector(
                conn, data.run_id, data.memory_id, config, embedding
            )
        new_memory = await load_memory_by_id(conn, data.run_id, data.memory_id)
        if new_memory is None:
            raise HTTPException(503)
        return reflection_response(data, supporting_ids, new_memory)


# Appraisal, personality and relationship dimensions — Phase 4 ------------


PROFILE_SELECT = (
    "SELECT valid_from_tick, valid_until_tick, openness, conscientiousness, "
    "extraversion, agreeableness, neuroticism FROM agent_profiles "
)
EMOTION_SELECT = (
    "SELECT tick, ticks_per_day, appraisal, intensity, source_memory_id, "
    "valence, arousal FROM emotion_states "
)
EMOTION_BASE = {
    "repayment": (0.5, 0.2),
    "default": (-0.5, 0.35),
    "betrayal": (-0.8, 0.6),
    "gift": (0.4, 0.15),
    "insult": (-0.45, 0.3),
    "apology": (0.2, -0.1),
    "grief": (-0.7, 0.1),
    # Need episodes (docs/world-paths.md).
    "hardship": (-0.35, 0.3),
    "relief": (0.3, -0.15),
}


def profile_view(run_id: str, agent_id: str, row) -> dict[str, Any]:
    return {
        "version": 1,
        "run_id": run_id,
        "agent_id": agent_id,
        "valid_from_tick": row[0],
        "valid_until_tick": row[1],
        "openness": float(row[2]),
        "conscientiousness": float(row[3]),
        "extraversion": float(row[4]),
        "agreeableness": float(row[5]),
        "neuroticism": float(row[6]),
    }


def emotion_label(valence: float, arousal: float) -> str:
    if valence >= 0.3 and arousal >= 0.35:
        return "joy"
    if valence >= 0.3:
        return "contentment"
    if valence <= -0.6 and arousal >= 0.5:
        return "anger"
    if valence <= -0.6:
        return "sadness"
    if valence <= -0.3 and arousal >= 0.5:
        return "fear"
    if valence <= -0.3:
        return "distress"
    if arousal >= 0.5:
        return "alert"
    return "calm"


async def fetch_profile_exact(conn, run_id, agent_id, tick):
    return await fetch_one(
        conn,
        PROFILE_SELECT + "WHERE run_id=%s AND agent_id=%s AND valid_from_tick=%s",
        (run_id, agent_id, tick),
    )


async def fetch_profile_at(conn, run_id, agent_id, tick):
    return await fetch_one(
        conn,
        PROFILE_SELECT + "WHERE run_id=%s AND agent_id=%s AND valid_from_tick <= %s "
        "AND (valid_until_tick IS NULL OR valid_until_tick > %s) "
        "ORDER BY valid_from_tick DESC LIMIT 1",
        (run_id, agent_id, tick, tick),
    )


async def fetch_traits(conn, run_id, agent_id, tick):
    row = await fetch_profile_at(conn, run_id, agent_id, tick)
    if row is None:
        return (0.5, 0.5, 0.5, 0.5, 0.5)
    return tuple(float(value) for value in row[2:7])


async def fetch_emotion_exact(conn, run_id, agent_id, tick):
    return await fetch_one(
        conn,
        EMOTION_SELECT + "WHERE run_id=%s AND agent_id=%s AND tick=%s",
        (run_id, agent_id, tick),
    )


async def fetch_emotion_previous(conn, run_id, agent_id, tick):
    return await fetch_one(
        conn,
        EMOTION_SELECT + "WHERE run_id=%s AND agent_id=%s AND tick < %s "
        "ORDER BY tick DESC LIMIT 1",
        (run_id, agent_id, tick),
    )


async def fetch_emotion_at_or_before(conn, run_id, agent_id, tick):
    return await fetch_one(
        conn,
        EMOTION_SELECT + "WHERE run_id=%s AND agent_id=%s AND tick <= %s "
        "ORDER BY tick DESC LIMIT 1",
        (run_id, agent_id, tick),
    )


def emotion_appraise_response(data: EmotionAppraiseRequest, row) -> dict[str, Any]:
    valence = float(row[5])
    arousal = float(row[6])
    return {
        "version": 1,
        "run_id": data.run_id,
        "agent_id": data.agent_id,
        "tick": data.tick,
        "ticks_per_day": row[1],
        "appraisal": row[2],
        "intensity": float(row[3]),
        "source_memory_id": row[4],
        "valence": valence,
        "arousal": arousal,
        "label": emotion_label(valence, arousal),
    }


@app.post("/runs/{run_id}/agents/profile")
async def update_profile(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(ProfileUpdateRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn, conn.transaction():
        existing = await fetch_profile_exact(
            conn, data.run_id, data.agent_id, data.tick
        )
        if existing is not None:
            if (
                float(existing[2]) == data.openness
                and float(existing[3]) == data.conscientiousness
                and float(existing[4]) == data.extraversion
                and float(existing[5]) == data.agreeableness
                and float(existing[6]) == data.neuroticism
            ):
                return profile_view(data.run_id, data.agent_id, existing)
            raise HTTPException(409)
        latest = await fetch_one(
            conn,
            "SELECT MAX(valid_from_tick) FROM agent_profiles "
            "WHERE run_id=%s AND agent_id=%s",
            (data.run_id, data.agent_id),
        )
        if latest is not None and latest[0] is not None and data.tick < latest[0]:
            raise HTTPException(409)
        active = await fetch_profile_at(conn, data.run_id, data.agent_id, data.tick)
        if active is not None:
            await conn.execute(
                "UPDATE agent_profiles SET valid_until_tick=%s WHERE run_id=%s "
                "AND agent_id=%s AND valid_from_tick=%s",
                (data.tick, data.run_id, data.agent_id, active[0]),
            )
        await conn.execute(
            "INSERT INTO agent_profiles (run_id, agent_id, valid_from_tick, "
            "valid_until_tick, openness, conscientiousness, extraversion, "
            "agreeableness, neuroticism) VALUES (%s,%s,%s,NULL,%s,%s,%s,%s,%s)",
            (
                data.run_id,
                data.agent_id,
                data.tick,
                data.openness,
                data.conscientiousness,
                data.extraversion,
                data.agreeableness,
                data.neuroticism,
            ),
        )
        new_row = await fetch_profile_exact(conn, data.run_id, data.agent_id, data.tick)
        if new_row is None:
            raise HTTPException(503)
        return profile_view(data.run_id, data.agent_id, new_row)


@app.post("/runs/{run_id}/agents/profile/query")
async def query_profile(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(ProfileQueryRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn:
        row = await fetch_profile_at(conn, data.run_id, data.agent_id, data.tick)
    return {
        "version": 1,
        "run_id": data.run_id,
        "agent_id": data.agent_id,
        "tick": data.tick,
        "profile": profile_view(data.run_id, data.agent_id, row) if row else None,
    }


@app.post("/runs/{run_id}/emotions/appraise")
async def appraise_emotion(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(EmotionAppraiseRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn, conn.transaction():
        evidence_memory = await fetch_one(
            conn,
            "SELECT agent_id FROM memories WHERE run_id=%s AND memory_id=%s",
            (data.run_id, data.source_memory_id),
        )
        if evidence_memory is None or evidence_memory[0] != data.agent_id:
            raise HTTPException(409)
        existing = await fetch_emotion_exact(
            conn, data.run_id, data.agent_id, data.tick
        )
        if existing is not None:
            if (
                existing[1] == data.ticks_per_day
                and existing[2] == data.appraisal
                and float(existing[3]) == data.intensity
                and existing[4] == data.source_memory_id
            ):
                return emotion_appraise_response(data, existing)
            raise HTTPException(409)
        latest = await fetch_one(
            conn,
            "SELECT MAX(tick) FROM emotion_states WHERE run_id=%s AND agent_id=%s",
            (data.run_id, data.agent_id),
        )
        if latest is not None and latest[0] is not None and data.tick < latest[0]:
            raise HTTPException(409)
        previous = await fetch_emotion_previous(
            conn, data.run_id, data.agent_id, data.tick
        )
        if previous is not None:
            elapsed_days = (data.tick - previous[0]) / float(data.ticks_per_day)
            decay = 2.0 ** (-elapsed_days / 3.0)
            previous_valence = float(previous[5]) * decay
            previous_arousal = float(previous[6]) * decay
        else:
            previous_valence = 0.0
            previous_arousal = 0.0
        traits = await fetch_traits(conn, data.run_id, data.agent_id, data.tick)
        extraversion = traits[2]
        neuroticism = traits[4]
        base_valence, base_arousal = EMOTION_BASE[data.appraisal]
        positive = base_valence >= 0.0
        valence_mod = 0.75 + 0.5 * (extraversion if positive else neuroticism)
        arousal_mod = 0.75 + 0.5 * neuroticism
        valence = round6(
            max(
                -1.0,
                min(
                    1.0,
                    previous_valence + base_valence * data.intensity * valence_mod,
                ),
            )
        )
        arousal = round6(
            max(
                0.0,
                min(
                    1.0,
                    previous_arousal + base_arousal * data.intensity * arousal_mod,
                ),
            )
        )
        await conn.execute(
            "INSERT INTO emotion_states (run_id, agent_id, tick, ticks_per_day, "
            "appraisal, intensity, source_memory_id, valence, arousal) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                data.run_id,
                data.agent_id,
                data.tick,
                data.ticks_per_day,
                data.appraisal,
                data.intensity,
                data.source_memory_id,
                valence,
                arousal,
            ),
        )
        new_row = await fetch_emotion_exact(conn, data.run_id, data.agent_id, data.tick)
        if new_row is None:
            raise HTTPException(503)
        return emotion_appraise_response(data, new_row)


@app.post("/runs/{run_id}/emotions/query")
async def query_emotion(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(EmotionQueryRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn:
        row = await fetch_emotion_at_or_before(
            conn, data.run_id, data.agent_id, data.tick
        )
    if row is None:
        return {
            "version": 1,
            "run_id": data.run_id,
            "agent_id": data.agent_id,
            "tick": data.tick,
            "state": None,
        }
    elapsed_days = (data.tick - row[0]) / float(row[1])
    decay = 2.0 ** (-elapsed_days / 3.0)
    valence = round6(float(row[5]) * decay)
    arousal = round6(float(row[6]) * decay)
    state = {
        "version": 1,
        "run_id": data.run_id,
        "agent_id": data.agent_id,
        "tick": data.tick,
        "valence": valence,
        "arousal": arousal,
        "label": emotion_label(valence, arousal),
        "last_appraisal_tick": row[0],
        "last_appraisal": row[2],
        "source_memory_id": row[4],
    }
    return {
        "version": 1,
        "run_id": data.run_id,
        "agent_id": data.agent_id,
        "tick": data.tick,
        "state": state,
    }


# Tick runtime, policy, checkpoints, stream and fork — Phases 5–6 ----------


RUN_COLUMNS = (
    "run_id, scenario, branch, seed, ticks_per_day, last_tick, current_tick, "
    "parent_run_id, fork_tick, intervention_id, intervention_actor, "
    "intervention_origin, intervention_event"
) + subsystem_runtime.RUN_EXTRA_COLUMNS


def scenario_root() -> Path:
    return Path(os.environ.get("ANGA_ROOT", "."))


def max_residents() -> int:
    """Population cap for new runs, unborn and absent residents included."""
    return env_int("ANGA_MAX_RESIDENTS", 256, 1, 100_000)


SCENARIO_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


def load_scenario(name: str) -> dict[str, Any]:
    if not isinstance(name, str) or not SCENARIO_ID.fullmatch(name):
        raise HTTPException(422)
    path = scenario_root() / "packages/scenarios" / f"{name}.json"
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise HTTPException(422) from None
    except OSError:
        raise HTTPException(503) from None
    try:
        scenario = json.loads(raw)
    except ValueError:
        raise HTTPException(503) from None
    if (
        not isinstance(scenario, dict)
        or scenario.get("version") != 1
        or scenario.get("id") != name
    ):
        raise HTTPException(422)
    agents = scenario.get("agents")
    branches = scenario.get("branches")
    events = scenario.get("events")
    if (
        not isinstance(agents, list)
        or not agents
        or not isinstance(branches, dict)
        or not branches
        or not isinstance(events, list)
        or not all(isinstance(items, list) for items in branches.values())
        or any(
            not isinstance(agent, dict) or not isinstance(agent.get("id"), str)
            for agent in agents
        )
    ):
        raise HTTPException(422)
    validate_scenario_society(scenario)
    world_config(scenario)
    subsystem_runtime.validate_scenario(scenario)
    return scenario


def world_config(scenario: dict[str, Any]) -> dict[str, Any] | None:
    try:
        return world_model.validate_world(scenario)
    except world_model.WorldError:
        raise HTTPException(422) from None


def scenario_events(scenario: dict[str, Any], branch: str) -> list[dict[str, Any]]:
    if branch not in scenario["branches"]:
        raise HTTPException(422)
    events = list(scenario["events"]) + list(scenario["branches"][branch])
    events.sort(key=lambda event: event["tick"])
    return events


EVENT_KINDS = {
    "lend",
    "overdue",
    "repay",
    "observation",
    "message",
    "hire",
    "fire",
    "wage",
    "sell_property",
    "lease",
    "rent",
    "price",
    "trade",
    "move",
    "block",
}


def is_json_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def validate_visible_to(event: dict[str, Any], agent_ids: set[str]) -> None:
    if "visible_to" not in event:
        return
    visible = event["visible_to"]
    if (
        not isinstance(visible, list)
        or not visible
        or any(not isinstance(item, str) or item not in agent_ids for item in visible)
        or len(set(visible)) != len(visible)
    ):
        raise HTTPException(422)


def validate_scenario_event(
    event: dict[str, Any],
    scenario: dict[str, Any],
    min_tick: int,
    max_tick: int,
) -> None:
    if not isinstance(event, dict):
        raise HTTPException(422)
    event_id = event.get("id")
    tick = event.get("tick")
    kind = event.get("kind")
    if not isinstance(event_id, str) or not isinstance(kind, str):
        raise HTTPException(422)
    try:
        check_id(event_id)
    except ValueError:
        raise HTTPException(422) from None
    if kind not in EVENT_KINDS and "." not in kind:
        raise HTTPException(422)
    if not is_json_int(tick) or tick < min_tick or tick > max_tick:
        raise HTTPException(422)
    agent_ids = {agent["id"] for agent in scenario["agents"]}
    validate_visible_to(event, agent_ids)
    if "." in kind:
        return subsystem_runtime.validate_event(event, scenario)

    def agent_id(key: str) -> str:
        value = event.get(key)
        if not isinstance(value, str) or value not in agent_ids:
            raise HTTPException(422)
        return value

    def integer(key: str, minimum: int, maximum: int) -> int:
        value = event.get(key)
        if not is_json_int(value) or value < minimum or value > maximum:
            raise HTTPException(422)
        return int(value)

    def text_value(key: str) -> str:
        value = event.get(key)
        if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT:
            raise HTTPException(422)
        return value

    def known_id(key: str) -> str:
        value = event.get(key)
        if not isinstance(value, str):
            raise HTTPException(422)
        try:
            return check_id(value)
        except ValueError:
            raise HTTPException(422) from None

    if kind == "lend":
        if agent_id("from") == agent_id("to"):
            raise HTTPException(422)
        integer("amount", 1, 1_000_000_000)
        due = integer("due_tick", 0, MAX_I32)
        if due < tick:
            raise HTTPException(422)
    elif kind == "overdue":
        known_id("loan_id")
    elif kind == "repay":
        known_id("loan_id")
        integer("amount", 1, 1_000_000_000)
    elif kind == "observation":
        text_value("text")
        for key in ("importance", "affect"):
            if key in event:
                value = event[key]
                if (
                    not isinstance(value, (int, float))
                    or isinstance(value, bool)
                    or not math.isfinite(value)
                    or value < 0
                    or value > 1
                ):
                    raise HTTPException(422)
    elif kind == "message":
        agent_id("speaker")
        text_value("text")
        if "subject_id" in event and event["subject_id"] is not None:
            agent_id("subject_id")
        if "expects_reply" in event and not isinstance(event["expects_reply"], bool):
            raise HTTPException(422)
    elif kind == "hire":
        employer = agent_id("employer")
        employee = agent_id("employee")
        if employer == employee:
            raise HTTPException(422)
        integer("wage", 1, 1_000_000_000)
        if "pay_every" in event:
            integer("pay_every", 1, 1000)
        if "job_id" in event:
            known_id("job_id")
    elif kind == "fire":
        known_id("job_id")
    elif kind == "sell_property":
        known_id("property_id")
        if agent_id("from") == agent_id("to"):
            raise HTTPException(422)
        integer("price", 0, 1_000_000_000)
    elif kind == "lease":
        known_id("property_id")
        if agent_id("from") == agent_id("to"):
            raise HTTPException(422)
    elif kind == "rent":
        known_id("property_id")
        if agent_id("from") == agent_id("to"):
            raise HTTPException(422)
        integer("amount", 1, 1_000_000_000)
    elif kind == "price":
        known_id("good_id")
        integer("price", 0, 1_000_000_000)
    elif kind == "trade":
        buyer = agent_id("buyer")
        seller = agent_id("seller")
        if buyer == seller:
            raise HTTPException(422)
        known_id("good_id")
        integer("quantity", 1, 1_000_000_000)
        if "unit_price" in event and event["unit_price"] is not None:
            integer("unit_price", 0, 1_000_000_000)
    elif kind == "wage":
        if agent_id("from") == agent_id("to"):
            raise HTTPException(422)
        integer("amount", 1, 1_000_000_000)
    elif kind == "move":
        try:
            world_model.validate_move_event(event, world_config(scenario))
        except world_model.WorldError:
            raise HTTPException(422) from None
    elif kind == "block":
        try:
            world_model.validate_block_event(event, world_config(scenario))
        except world_model.WorldError:
            raise HTTPException(422) from None


def validate_scenario_society(
    scenario: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    agents = {agent["id"] for agent in scenario["agents"]}
    jobs_raw = scenario.get("jobs", [])
    properties_raw = scenario.get("properties", [])
    market_raw = scenario.get("market", [])
    if (
        not isinstance(jobs_raw, list)
        or not isinstance(properties_raw, list)
        or not isinstance(market_raw, list)
    ):
        raise HTTPException(422)
    jobs: list[dict[str, Any]] = []
    seen_jobs: set[str] = set()
    for item in jobs_raw:
        if not isinstance(item, dict):
            raise HTTPException(422)
        job_id = item.get("id")
        if not isinstance(job_id, str):
            raise HTTPException(422)
        try:
            check_id(job_id)
        except ValueError:
            raise HTTPException(422) from None
        if job_id in seen_jobs:
            raise HTTPException(422)
        seen_jobs.add(job_id)
        employer = item.get("employer")
        employee = item.get("employee")
        if (
            not isinstance(employer, str)
            or not isinstance(employee, str)
            or employer not in agents
            or employee not in agents
            or employer == employee
        ):
            raise HTTPException(422)
        wage = item.get("wage")
        if not is_json_int(wage) or wage < 1 or wage > 1_000_000_000:
            raise HTTPException(422)
        pay_every = item.get("pay_every", 1)
        if not is_json_int(pay_every) or pay_every < 1 or pay_every > 1000:
            raise HTTPException(422)
        start_tick = item.get("start_tick", 1)
        if not is_json_int(start_tick) or start_tick < 0 or start_tick > MAX_I32:
            raise HTTPException(422)
        end_tick = item.get("end_tick")
        if end_tick is not None and (
            not is_json_int(end_tick) or end_tick < start_tick or end_tick > MAX_I32
        ):
            raise HTTPException(422)
        jobs.append(
            {
                "id": job_id,
                "employer": employer,
                "employee": employee,
                "wage": int(wage),
                "pay_every": int(pay_every),
                "start_tick": int(start_tick),
                "end_tick": int(end_tick) if end_tick is not None else None,
            }
        )
    properties: list[dict[str, Any]] = []
    seen_properties: set[str] = set()
    for item in properties_raw:
        if not isinstance(item, dict):
            raise HTTPException(422)
        property_id = item.get("id")
        title = item.get("title")
        owner = item.get("owner")
        if not isinstance(property_id, str) or not isinstance(title, str):
            raise HTTPException(422)
        try:
            check_id(property_id)
        except ValueError:
            raise HTTPException(422) from None
        if property_id in seen_properties:
            raise HTTPException(422)
        seen_properties.add(property_id)
        if not title.strip() or len(title) > 200:
            raise HTTPException(422)
        if not isinstance(owner, str) or owner not in agents:
            raise HTTPException(422)
        rent = item.get("rent", 0)
        if not is_json_int(rent) or rent < 0 or rent > 1_000_000_000:
            raise HTTPException(422)
        rent_every = item.get("rent_every", 1)
        if not is_json_int(rent_every) or rent_every < 1 or rent_every > 1000:
            raise HTTPException(422)
        rent_started_tick = item.get("rent_started_tick", 1)
        if (
            not is_json_int(rent_started_tick)
            or rent_started_tick < 0
            or rent_started_tick > MAX_I32
        ):
            raise HTTPException(422)
        tenant = item.get("tenant")
        if tenant is not None and (
            not isinstance(tenant, str) or tenant not in agents or tenant == owner
        ):
            raise HTTPException(422)
        properties.append(
            {
                "id": property_id,
                "title": title,
                "owner": owner,
                "rent": int(rent),
                "rent_every": int(rent_every),
                "rent_started_tick": int(rent_started_tick),
                "tenant": tenant,
            }
        )
    market: list[dict[str, Any]] = []
    seen_goods: set[str] = set()
    for item in market_raw:
        if not isinstance(item, dict):
            raise HTTPException(422)
        good_id = item.get("id")
        price = item.get("price")
        if not isinstance(good_id, str) or not is_json_int(price):
            raise HTTPException(422)
        try:
            check_id(good_id)
        except ValueError:
            raise HTTPException(422) from None
        if good_id in seen_goods or price < 0 or price > 1_000_000_000:
            raise HTTPException(422)
        seen_goods.add(good_id)
        market.append({"id": good_id, "price": int(price)})
    return jobs, properties, market


def run_intervention_view(run_row) -> dict[str, Any] | None:
    if run_row[9] is None:
        return None
    stored = run_row[12]
    events = stored if isinstance(stored, list) else [stored]
    result: dict[str, Any] = {
        "id": run_row[9],
        "actor": run_row[10],
        "origin": run_row[11],
        "events": events,
    }
    if events:
        result["event"] = events[0]
    return result


def run_view(run_row, agents) -> dict[str, Any]:
    return {
        "version": 1,
        "run_id": run_row[0],
        "scenario": run_row[1],
        "branch": run_row[2],
        "seed": run_row[3],
        "ticks_per_day": run_row[4],
        "last_tick": run_row[5],
        "current_tick": run_row[6],
        "completed": run_row[6] == run_row[5],
        "parent_run_id": run_row[7],
        "fork_tick": run_row[8],
        "intervention": run_intervention_view(run_row),
        "agents": [
            {"agent_id": row[0], "balance": row[1], "persona": row[2]} for row in agents
        ],
        **subsystem_runtime.run_view_extras(run_row),
    }


async def get_run_row(conn, run_id: str):
    return await fetch_one(
        conn, f"SELECT {RUN_COLUMNS} FROM runs WHERE run_id=%s", (run_id,)
    )


async def get_run_agents(conn, run_id: str):
    return await fetch_all(
        conn,
        "SELECT agent_id, balance, persona FROM run_agents "
        "WHERE run_id=%s ORDER BY agent_id",
        (run_id,),
    )


async def append_stream(conn, run_id: str, tick: int, kind: str, payload) -> int:
    row = await fetch_one(
        conn,
        "SELECT COALESCE(MAX(seq), 0) + 1 FROM run_stream WHERE run_id=%s",
        (run_id,),
    )
    seq = int(row[0]) if row else 1
    await conn.execute(
        "INSERT INTO run_stream (run_id, seq, tick, kind, payload) "
        "VALUES (%s,%s,%s,%s,%s)",
        (run_id, seq, tick, kind, Jsonb(payload)),
    )
    return seq


async def build_snapshot(conn, run_row, tick: int) -> dict[str, Any]:
    run_id = run_row[0]
    agents = [
        {"agent_id": row[0], "balance": row[1], "persona": row[2]}
        for row in await get_run_agents(conn, run_id)
    ]
    perceptions = [
        {
            "agent_id": row[0],
            "event_id": row[1],
            "tick": row[2],
            "source": row[3],
            "speaker": row[4],
            "text": row[5],
        }
        for row in await fetch_all(
            conn,
            "SELECT agent_id, event_id, tick, source, speaker, text "
            "FROM perceptions WHERE run_id=%s ORDER BY agent_id, event_id",
            (run_id,),
        )
    ]
    memories = [
        {
            "memory_id": row[0],
            "agent_id": row[1],
            "kind": row[2],
            "text": row[3],
            "source": row[4],
            "importance": float(row[5]),
            "affect": float(row[6]),
            "created_tick": row[7],
            "pinned": bool(row[8]),
            "retired_tick": row[9],
            "last_used_tick": row[10],
            "embedding_model": row[11],
        }
        for row in await fetch_all(
            conn,
            "SELECT memory_id, agent_id, kind, text, source, importance, affect, "
            "created_tick, pinned, retired_tick, last_used_tick, embedding_model "
            "FROM memories WHERE run_id=%s ORDER BY memory_id",
            (run_id,),
        )
    ]
    memory_evidence = [
        {"memory_id": row[0], "agent_id": row[1], "event_id": row[2]}
        for row in await fetch_all(
            conn,
            "SELECT memory_id, agent_id, event_id FROM memory_evidence "
            "WHERE run_id=%s ORDER BY memory_id, agent_id, event_id",
            (run_id,),
        )
    ]
    memory_unpins = [
        {"memory_id": row[0], "agent_id": row[1], "unpinned_tick": row[2]}
        for row in await fetch_all(
            conn,
            "SELECT memory_id, agent_id, unpinned_tick FROM memory_unpins "
            "WHERE run_id=%s ORDER BY memory_id",
            (run_id,),
        )
    ]
    beliefs = [
        {
            "agent_id": row[0],
            "subject_id": row[1],
            "predicate": row[2],
            "value": row[3],
            "confidence": float(row[4]),
            "evidence_memory_id": row[5],
            "valid_from_tick": row[6],
            "valid_until_tick": row[7],
            "settles_memory_id": row[8],
        }
        for row in await fetch_all(
            conn,
            "SELECT agent_id, subject_id, predicate, value, confidence, "
            "evidence_memory_id, valid_from_tick, valid_until_tick, "
            "settles_memory_id FROM beliefs WHERE run_id=%s "
            "ORDER BY agent_id, subject_id, predicate, valid_from_tick",
            (run_id,),
        )
    ]
    relationships = [
        {
            "agent_id": row[0],
            "target_id": row[1],
            "trust": float(row[2]),
            "affection": float(row[3]),
            "attraction": float(row[4]),
            "delta": float(row[5]),
            "affection_delta": float(row[6]),
            "attraction_delta": float(row[7]),
            "evidence_memory_id": row[8],
            "valid_from_tick": row[9],
            "valid_until_tick": row[10],
        }
        for row in await fetch_all(
            conn,
            "SELECT agent_id, target_id, trust, affection, attraction, delta, "
            "affection_delta, attraction_delta, evidence_memory_id, "
            "valid_from_tick, valid_until_tick FROM relationships "
            "WHERE run_id=%s ORDER BY agent_id, target_id, valid_from_tick",
            (run_id,),
        )
    ]
    profiles = [
        {
            "agent_id": row[0],
            "valid_from_tick": row[1],
            "valid_until_tick": row[2],
            "openness": float(row[3]),
            "conscientiousness": float(row[4]),
            "extraversion": float(row[5]),
            "agreeableness": float(row[6]),
            "neuroticism": float(row[7]),
        }
        for row in await fetch_all(
            conn,
            "SELECT agent_id, valid_from_tick, valid_until_tick, openness, "
            "conscientiousness, extraversion, agreeableness, neuroticism "
            "FROM agent_profiles WHERE run_id=%s "
            "ORDER BY agent_id, valid_from_tick",
            (run_id,),
        )
    ]
    emotions = [
        {
            "agent_id": row[0],
            "tick": row[1],
            "ticks_per_day": row[2],
            "appraisal": row[3],
            "intensity": float(row[4]),
            "source_memory_id": row[5],
            "valence": float(row[6]),
            "arousal": float(row[7]),
        }
        for row in await fetch_all(
            conn,
            "SELECT agent_id, tick, ticks_per_day, appraisal, intensity, "
            "source_memory_id, valence, arousal FROM emotion_states "
            "WHERE run_id=%s ORDER BY agent_id, tick",
            (run_id,),
        )
    ]
    reflection_sources = [
        {"memory_id": row[0], "agent_id": row[1], "supporting_memory_id": row[2]}
        for row in await fetch_all(
            conn,
            "SELECT memory_id, agent_id, supporting_memory_id "
            "FROM reflection_sources WHERE run_id=%s "
            "ORDER BY memory_id, supporting_memory_id",
            (run_id,),
        )
    ]
    model_profiles = [
        {
            "agent_id": row[0],
            "provider": row[1],
            "model": row[2],
            "mode": row[3],
            "cassette_id": row[4],
            "updated_tick": row[5],
        }
        for row in await fetch_all(
            conn,
            "SELECT agent_id, provider, model, mode, cassette_id, updated_tick "
            "FROM agent_model_profiles WHERE run_id=%s ORDER BY agent_id",
            (run_id,),
        )
    ]
    events = [
        {
            "seq": row[0],
            "tick": row[1],
            "event_id": row[2],
            "kind": row[3],
            "payload": row[4],
        }
        for row in await fetch_all(
            conn,
            "SELECT seq, tick, event_id, kind, payload FROM run_events "
            "WHERE run_id=%s ORDER BY seq",
            (run_id,),
        )
    ]
    jobs = [
        {
            "job_id": row[0],
            "employer_id": row[1],
            "employee_id": row[2],
            "wage": row[3],
            "pay_every": row[4],
            "started_tick": row[5],
            "ended_tick": row[6],
            "status": row[7],
        }
        for row in await fetch_all(
            conn,
            "SELECT job_id, employer_id, employee_id, wage, pay_every, "
            "started_tick, ended_tick, status FROM run_jobs "
            "WHERE run_id=%s ORDER BY job_id",
            (run_id,),
        )
    ]
    properties = [
        {
            "property_id": row[0],
            "title": row[1],
            "owner_id": row[2],
            "rent": row[3],
            "rent_every": row[4],
            "rent_started_tick": row[5],
            "tenant_id": row[6],
        }
        for row in await fetch_all(
            conn,
            "SELECT property_id, title, owner_id, rent, rent_every, "
            "rent_started_tick, tenant_id FROM run_properties "
            "WHERE run_id=%s ORDER BY property_id",
            (run_id,),
        )
    ]
    market = [
        {"good_id": row[0], "price": row[1]}
        for row in await fetch_all(
            conn,
            "SELECT good_id, price FROM run_market WHERE run_id=%s ORDER BY good_id",
            (run_id,),
        )
    ]
    slots = [
        {
            "agent_id": row[0],
            "controller": row[1],
            "claimed_tick": row[2],
        }
        for row in await fetch_all(
            conn,
            "SELECT agent_id, controller, claimed_tick FROM run_slots "
            "WHERE run_id=%s ORDER BY agent_id",
            (run_id,),
        )
    ]
    snapshot: dict[str, Any] = {
        "version": 1,
        "scenario": run_row[1],
        "branch": run_row[2],
        "seed": run_row[3],
        "ticks_per_day": run_row[4],
        "tick": tick,
        "agents": agents,
        "perceptions": perceptions,
        "memories": memories,
        "memory_evidence": memory_evidence,
        "memory_unpins": memory_unpins,
        "beliefs": beliefs,
        "relationships": relationships,
        "profiles": profiles,
        "emotions": emotions,
        "reflection_sources": reflection_sources,
        "model_profiles": model_profiles,
        "events": events,
        "jobs": jobs,
        "properties": properties,
        "market": market,
        "slots": slots,
    }
    world_state = await load_world_state(conn, run_id)
    if world_state is not None:
        snapshot["world"] = world_model.snapshot_view(world_state, tick)
    await subsystem_runtime.extend_snapshot(conn, run_id, snapshot)
    await model_budget.extend_snapshot(conn, run_id, snapshot)
    await context_budget.extend_snapshot(conn, run_id, snapshot)
    return snapshot


def canonical_bytes(value: Any) -> bytes:
    output = bytearray()

    def write(item: Any) -> None:
        if item is None:
            output.extend(b"N;")
        elif item is True:
            output.extend(b"T;")
        elif item is False:
            output.extend(b"F;")
        elif isinstance(item, int):
            output.extend(b"I" + str(item).encode("ascii") + b";")
        elif isinstance(item, float):
            normalized = 0.0 if item == 0.0 else item
            output.extend(b"D" + f"{normalized:.6f}".encode("ascii") + b";")
        elif isinstance(item, str):
            encoded = item.encode("utf-8")
            output.extend(
                b"S" + str(len(encoded)).encode("ascii") + b":" + encoded + b";"
            )
        elif isinstance(item, list):
            output.extend(b"L" + str(len(item)).encode("ascii") + b"[")
            for element in item:
                write(element)
            output.extend(b"];")
        elif isinstance(item, dict):
            keys = sorted(item.keys())
            output.extend(b"O" + str(len(keys)).encode("ascii") + b"{")
            for key in keys:
                write(key)
                write(item[key])
            output.extend(b"};")
        else:
            raise TypeError(f"unsupported snapshot value: {type(item)!r}")

    write(value)
    return bytes(output)


def state_digest(snapshot: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_bytes(snapshot)).hexdigest()


async def write_checkpoint(conn, run_row, tick: int) -> tuple[str, dict[str, Any]]:
    snapshot = await build_snapshot(conn, run_row, tick)
    digest = state_digest(snapshot)
    await conn.execute(
        "INSERT INTO checkpoints (run_id, tick, state_digest, snapshot) "
        "VALUES (%s,%s,%s,%s)",
        (run_row[0], tick, digest, Jsonb(snapshot)),
    )
    return digest, snapshot


async def runtime_create_memory(
    conn,
    run_id: str,
    memory_id: str,
    agent_id: str,
    kind: str,
    text: str,
    source: str,
    evidence: list[str],
    importance: float,
    affect: float,
    created_tick: int,
    pinned: bool,
):
    model, lexical_literal = await embedding_models.creation_vector(conn, run_id, text)
    sorted_evidence = sorted(evidence)
    await conn.execute(
        "INSERT INTO memories (run_id, memory_id, agent_id, kind, text, source, "
        "importance, affect, created_tick, pinned, embedding_model, embedding) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::vector)",
        (
            run_id,
            memory_id,
            agent_id,
            kind,
            text,
            source,
            importance,
            affect,
            created_tick,
            pinned,
            model,
            lexical_literal,
        ),
    )
    for event_id in sorted_evidence:
        await conn.execute(
            "INSERT INTO memory_evidence (run_id, memory_id, agent_id, event_id) "
            "VALUES (%s,%s,%s,%s)",
            (run_id, memory_id, agent_id, event_id),
        )


async def runtime_belief_revise(
    conn,
    run_id: str,
    agent_id: str,
    subject_id: str,
    predicate: str,
    value: str,
    confidence: float,
    evidence_memory_id: str,
    tick: int,
    settles_memory_id: str | None,
):
    if await cognition_merge.belief(
        conn,
        run_id,
        agent_id,
        subject_id,
        predicate,
        value,
        confidence,
        evidence_memory_id,
        tick,
        settles_memory_id,
    ):
        return
    active = await fetch_one(
        conn,
        BELIEF_SELECT + "WHERE b.run_id=%s AND b.agent_id=%s AND b.subject_id=%s "
        "AND b.predicate=%s AND b.valid_from_tick <= %s "
        "AND (b.valid_until_tick IS NULL OR b.valid_until_tick > %s) "
        "ORDER BY b.valid_from_tick DESC LIMIT 1",
        (run_id, agent_id, subject_id, predicate, tick, tick),
    )
    if active is not None:
        await conn.execute(
            "UPDATE beliefs SET valid_until_tick=%s WHERE run_id=%s "
            "AND agent_id=%s AND subject_id=%s AND predicate=%s "
            "AND valid_from_tick=%s",
            (tick, run_id, agent_id, subject_id, predicate, active[5]),
        )
    if settles_memory_id is not None:
        await conn.execute(
            "INSERT INTO memory_unpins (run_id, memory_id, agent_id, unpinned_tick) "
            "VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (run_id, settles_memory_id, agent_id, tick),
        )
    await conn.execute(
        "INSERT INTO beliefs (run_id, agent_id, subject_id, predicate, value, "
        "confidence, evidence_memory_id, valid_from_tick, valid_until_tick, "
        "settles_memory_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,NULL,%s)",
        (
            run_id,
            agent_id,
            subject_id,
            predicate,
            value,
            confidence,
            evidence_memory_id,
            tick,
            settles_memory_id,
        ),
    )


async def runtime_relationship_update(
    conn,
    run_id: str,
    agent_id: str,
    target_id: str,
    tick: int,
    delta: float,
    affection_delta: float,
    attraction_delta: float,
    evidence_memory_id: str,
):
    if await cognition_merge.relationship(
        conn,
        run_id,
        agent_id,
        target_id,
        tick,
        delta,
        affection_delta,
        attraction_delta,
        evidence_memory_id,
    ):
        return
    active = await fetch_relationship_at(conn, run_id, agent_id, target_id, tick)
    previous_trust = float(active[1]) if active is not None else 0.0
    previous_affection = float(active[2]) if active is not None else 0.0
    previous_attraction = float(active[3]) if active is not None else 0.0
    trust = round6(max(-1.0, min(1.0, previous_trust + delta)))
    affection = round6(max(-1.0, min(1.0, previous_affection + affection_delta)))
    attraction = round6(max(0.0, min(1.0, previous_attraction + attraction_delta)))
    if active is not None:
        await conn.execute(
            "UPDATE relationships SET valid_until_tick=%s WHERE run_id=%s "
            "AND agent_id=%s AND target_id=%s AND valid_from_tick=%s",
            (tick, run_id, agent_id, target_id, active[8]),
        )
    await conn.execute(
        "INSERT INTO relationships (run_id, agent_id, target_id, valid_from_tick, "
        "valid_until_tick, trust, affection, attraction, delta, affection_delta, "
        "attraction_delta, evidence_memory_id) "
        "VALUES (%s,%s,%s,%s,NULL,%s,%s,%s,%s,%s,%s,%s)",
        (
            run_id,
            agent_id,
            target_id,
            tick,
            trust,
            affection,
            attraction,
            delta,
            affection_delta,
            attraction_delta,
            evidence_memory_id,
        ),
    )


async def runtime_emotion_appraise(
    conn,
    run_id: str,
    agent_id: str,
    tick: int,
    appraisal: str,
    intensity: float,
    source_memory_id: str,
    ticks_per_day: int,
):
    if await cognition_merge.emotion(
        conn, run_id, agent_id, tick, appraisal, intensity, source_memory_id
    ):
        return
    previous = await fetch_emotion_previous(conn, run_id, agent_id, tick)
    if previous is not None:
        elapsed_days = (tick - previous[0]) / float(ticks_per_day)
        decay = 2.0 ** (-elapsed_days / 3.0)
        previous_valence = float(previous[5]) * decay
        previous_arousal = float(previous[6]) * decay
    else:
        previous_valence = 0.0
        previous_arousal = 0.0
    traits = await fetch_traits(conn, run_id, agent_id, tick)
    extraversion = traits[2]
    neuroticism = traits[4]
    base_valence, base_arousal = EMOTION_BASE[appraisal]
    valence_mod = 0.75 + 0.5 * (extraversion if base_valence >= 0.0 else neuroticism)
    arousal_mod = 0.75 + 0.5 * neuroticism
    valence = round6(
        max(
            -1.0,
            min(1.0, previous_valence + base_valence * intensity * valence_mod),
        )
    )
    arousal = round6(
        max(
            0.0,
            min(1.0, previous_arousal + base_arousal * intensity * arousal_mod),
        )
    )
    await conn.execute(
        "INSERT INTO emotion_states (run_id, agent_id, tick, ticks_per_day, "
        "appraisal, intensity, source_memory_id, valence, arousal) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (
            run_id,
            agent_id,
            tick,
            ticks_per_day,
            appraisal,
            intensity,
            source_memory_id,
            valence,
            arousal,
        ),
    )


async def runtime_maintenance(
    conn, run_id: str, tick: int, ticks_per_day: int
) -> list[str]:
    cursor = await conn.execute(
        "UPDATE memories AS m SET retired_tick=%s "
        "WHERE m.run_id=%s "
        "AND (NOT m.pinned OR EXISTS (SELECT 1 FROM memory_unpins AS u "
        "WHERE u.run_id=m.run_id AND u.memory_id=m.memory_id "
        "AND u.agent_id=m.agent_id AND u.unpinned_tick <= %s)) "
        "AND m.importance < 0.1 AND m.retired_tick IS NULL "
        "AND m.created_tick <= %s AND (%s - m.created_tick) > 5 * %s "
        "RETURNING m.memory_id",
        (tick, run_id, tick, tick, tick, ticks_per_day),
    )
    return sorted(row[0] for row in await cursor.fetchall())


async def transfer_balance(conn, run_id: str, sender: str, receiver: str, amount: int):
    row = await fetch_one(
        conn,
        "SELECT balance FROM run_agents WHERE run_id=%s AND agent_id=%s",
        (run_id, sender),
    )
    if row is None or int(row[0]) < amount:
        raise HTTPException(409)
    await conn.execute(
        "UPDATE run_agents SET balance = balance - %s WHERE run_id=%s AND agent_id=%s",
        (amount, run_id, sender),
    )
    await conn.execute(
        "UPDATE run_agents SET balance = balance + %s WHERE run_id=%s AND agent_id=%s",
        (amount, run_id, receiver),
    )


async def ensure_agent_exists(conn, run_id: str, agent_id: str) -> None:
    row = await fetch_one(
        conn,
        "SELECT 1 FROM run_agents WHERE run_id=%s AND agent_id=%s",
        (run_id, agent_id),
    )
    if row is None:
        raise HTTPException(422)


async def process_runtime_event(
    conn,
    run_row,
    scenario: dict[str, Any],
    events: list[dict[str, Any]],
    initial_trust: dict[tuple[str, str], float],
    event: dict[str, Any],
):
    run_id = run_row[0]
    tick = event["tick"]
    event_id = event["id"]
    kind = event["kind"]
    dialogues: list[dict[str, Any]] = []
    visible = event.get(
        "visible_to", sorted(agent["id"] for agent in scenario["agents"])
    )
    visible = await subsystem_runtime.active_only(conn, run_id, list(visible))
    p_source = "reported" if kind == "message" else "direct"
    p_speaker = event.get("speaker") if kind == "message" else None
    p_text = event.get("text")
    for agent_id in visible:
        await conn.execute(
            "INSERT INTO perceptions (run_id, agent_id, event_id, tick, source, "
            "speaker, text) VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (run_id, agent_id, event_id, tick, p_source, p_speaker, p_text),
        )
    loans = {item["id"]: item for item in events if item["kind"] == "lend"}
    if kind == "lend":
        lender = event["from"]
        borrower = event["to"]
        amount = int(event["amount"])
        due = int(event["due_tick"])
        await transfer_balance(conn, run_id, lender, borrower, amount)
        for agent_id in visible:
            if agent_id == lender:
                text = f"I lent {borrower} {amount} units, due on day {due}."
                importance, affect, pinned = 0.9, 0.1, True
            elif agent_id == borrower:
                text = f"I borrowed {amount} units from {lender}, due on day {due}."
                importance, affect, pinned = 0.8, 0.2, False
            else:
                continue
            await runtime_create_memory(
                conn,
                run_id,
                f"{event_id}_{agent_id}",
                agent_id,
                "episodic",
                text,
                "direct",
                [event_id],
                importance,
                affect,
                tick,
                pinned,
            )
        lender_memory = f"{event_id}_{lender}"
        await runtime_belief_revise(
            conn,
            run_id,
            lender,
            borrower,
            "loan_status",
            "open",
            0.9,
            lender_memory,
            tick,
            None,
        )
        trust_initial = initial_trust.get((lender, borrower), 0.0)
        await runtime_relationship_update(
            conn,
            run_id,
            lender,
            borrower,
            tick,
            trust_initial,
            0.3,
            0.1,
            lender_memory,
        )
    elif kind == "overdue":
        loan = loans.get(event["loan_id"])
        if loan is None:
            raise HTTPException(422)
        if await subsystem_runtime.loan_closed(conn, run_id, event["loan_id"]):
            return dialogues
        lender = loan["from"]
        borrower = loan["to"]
        for agent_id in visible:
            if agent_id == lender:
                text = f"The deadline passed without payment from {borrower}."
                importance, affect = 0.8, 0.6
            elif agent_id == borrower:
                text = f"I missed the deadline to repay {lender}."
                importance, affect = 0.7, 0.5
            else:
                continue
            await runtime_create_memory(
                conn,
                run_id,
                f"{event_id}_{agent_id}",
                agent_id,
                "episodic",
                text,
                "direct",
                [event_id],
                importance,
                affect,
                tick,
                False,
            )
        late_memory = f"{event_id}_{lender}"
        await runtime_belief_revise(
            conn,
            run_id,
            lender,
            borrower,
            "loan_status",
            "overdue",
            0.95,
            late_memory,
            tick,
            None,
        )
        await runtime_emotion_appraise(
            conn,
            run_id,
            lender,
            tick,
            "default",
            0.8,
            late_memory,
            int(scenario["ticks_per_day"]),
        )
        await runtime_relationship_update(
            conn,
            run_id,
            lender,
            borrower,
            tick,
            -0.3,
            -0.6,
            -0.3,
            late_memory,
        )
    elif kind == "repay":
        loan = loans.get(event["loan_id"])
        if loan is None:
            raise HTTPException(422)
        if await subsystem_runtime.loan_closed(conn, run_id, event["loan_id"]):
            return dialogues
        lender = loan["from"]
        borrower = loan["to"]
        amount = int(event["amount"])
        await transfer_balance(conn, run_id, borrower, lender, amount)
        for agent_id in visible:
            if agent_id == lender:
                text = f"I received {amount} units from {borrower} on day {tick}."
                importance, affect = 0.9, 0.8
            elif agent_id == borrower:
                text = f"I repaid {amount} units to {lender} on day {tick}."
                importance, affect = 0.8, 0.5
            else:
                continue
            await runtime_create_memory(
                conn,
                run_id,
                f"{event_id}_{agent_id}",
                agent_id,
                "episodic",
                text,
                "direct",
                [event_id],
                importance,
                affect,
                tick,
                False,
            )
        payment_memory = f"{event_id}_{lender}"
        loan_memory = f"{event['loan_id']}_{lender}"
        await runtime_belief_revise(
            conn,
            run_id,
            lender,
            borrower,
            "loan_status",
            "paid",
            0.99,
            payment_memory,
            tick,
            loan_memory,
        )
        await runtime_emotion_appraise(
            conn,
            run_id,
            lender,
            tick,
            "repayment",
            0.9,
            payment_memory,
            int(scenario["ticks_per_day"]),
        )
        await runtime_relationship_update(
            conn,
            run_id,
            lender,
            borrower,
            tick,
            0.1,
            0.5,
            0.2,
            payment_memory,
        )
    elif kind == "observation":
        importance = float(event.get("importance", 0.5))
        affect = float(event.get("affect", 0.0))
        for agent_id in visible:
            await runtime_create_memory(
                conn,
                run_id,
                f"{event_id}_{agent_id}",
                agent_id,
                "episodic",
                event["text"],
                "direct",
                [event_id],
                importance,
                affect,
                tick,
                False,
            )
    elif kind == "message":
        importance = float(event.get("importance", 0.5))
        affect = float(event.get("affect", 0.1))
        for agent_id in visible:
            await runtime_create_memory(
                conn,
                run_id,
                f"{event_id}_{agent_id}",
                agent_id,
                "social",
                event["text"],
                "reported",
                [event_id],
                importance,
                affect,
                tick,
                False,
            )
        if event.get("expects_reply") is True:
            speaker = event.get("speaker")
            subject_id = event.get("subject_id")
            prompt = event.get("text")
            if (
                isinstance(speaker, str)
                and isinstance(subject_id, str)
                and isinstance(prompt, str)
                and prompt
            ):
                for responder in visible:
                    if responder == speaker:
                        continue
                    if await paired.active_controller(conn, run_id, responder):
                        # A human controls this resident: never let a model speak.
                        dialogues.append(
                            paired.awaiting_event(
                                event_id, tick, responder, speaker, subject_id
                            )
                        )
                        continue
                    profile = await fetch_one(
                        conn,
                        "SELECT provider, model, mode, cassette_id "
                        "FROM agent_model_profiles "
                        "WHERE run_id=%s AND agent_id=%s",
                        (run_id, responder),
                    )
                    if profile is None:
                        continue
                    envelope = await invoke_model_with_conn(
                        conn,
                        run_id,
                        responder,
                        tick,
                        speaker,
                        subject_id,
                        prompt,
                        profile[0],
                        profile[1],
                        profile[2],
                        profile[3],
                    )
                    dialogue_id = f"reply_{event_id}_{responder}"
                    response = envelope["response"]
                    dialogue = {
                        "id": dialogue_id,
                        "kind": "dialogue",
                        "tick": tick,
                        "speaker": responder,
                        "to": speaker,
                        "subject_id": subject_id,
                        "text": response["text"],
                        "action": response["action"],
                        "loan_belief": response["loan_belief"],
                        "evidence_memory_ids": response["evidence_memory_ids"],
                        "provider": envelope["provider"],
                        "model": envelope["model"],
                        "mode": envelope["mode"],
                        "cassette_id": envelope["cassette_id"],
                        "from_cassette": envelope["from_cassette"],
                        "request_digest": envelope["request_digest"],
                        "usage": envelope["usage"],
                    }
                    if envelope.get("budget_exhausted"):
                        dialogue["budget_exhausted"] = True
                    dialogues.append(dialogue)
                    if response["action"] == "say" and response["text"]:
                        text = response["text"]
                        await conn.execute(
                            "INSERT INTO perceptions (run_id, agent_id, event_id, "
                            "tick, source, speaker, text) "
                            "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                            (
                                run_id,
                                responder,
                                dialogue_id,
                                tick,
                                "direct",
                                responder,
                                text,
                            ),
                        )
                        await conn.execute(
                            "INSERT INTO perceptions (run_id, agent_id, event_id, "
                            "tick, source, speaker, text) "
                            "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                            (
                                run_id,
                                speaker,
                                dialogue_id,
                                tick,
                                "reported",
                                responder,
                                text,
                            ),
                        )
                        await runtime_create_memory(
                            conn,
                            run_id,
                            f"{dialogue_id}_{responder}",
                            responder,
                            "social",
                            text,
                            "direct",
                            [dialogue_id],
                            0.6,
                            0.1,
                            tick,
                            False,
                        )
                        await runtime_create_memory(
                            conn,
                            run_id,
                            f"{dialogue_id}_{speaker}",
                            speaker,
                            "social",
                            text,
                            "reported",
                            [dialogue_id],
                            0.5,
                            0.1,
                            tick,
                            False,
                        )
    elif kind == "wage":
        sender = event["from"]
        receiver = event["to"]
        amount = int(event["amount"])
        await ensure_agent_exists(conn, run_id, sender)
        await ensure_agent_exists(conn, run_id, receiver)
        await transfer_balance(conn, run_id, sender, receiver, amount)
        for agent_id in (sender, receiver):
            if agent_id == sender:
                text = f"I paid {amount} units to {receiver} as wages."
                importance, affect = 0.6, 0.1
            else:
                text = f"I received {amount} units from {sender} as wages."
                importance, affect = 0.7, 0.3
            await runtime_create_memory(
                conn,
                run_id,
                f"{event_id}_{agent_id}",
                agent_id,
                "episodic",
                text,
                "direct",
                [event_id],
                importance,
                affect,
                tick,
                False,
            )
    elif kind == "hire":
        employer = event["employer"]
        employee = event["employee"]
        job_id = event.get("job_id", event_id)
        wage = int(event["wage"])
        pay_every = int(event.get("pay_every", 1))
        await ensure_agent_exists(conn, run_id, employer)
        await ensure_agent_exists(conn, run_id, employee)
        if employer == employee or wage < 1 or pay_every < 1:
            raise HTTPException(422)
        existing_job = await fetch_one(
            conn,
            "SELECT 1 FROM run_jobs WHERE run_id=%s AND job_id=%s",
            (run_id, job_id),
        )
        if existing_job is not None:
            raise HTTPException(409)
        await conn.execute(
            "INSERT INTO run_jobs (run_id, job_id, employer_id, employee_id, "
            "wage, pay_every, started_tick, ended_tick, status) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,NULL,'active')",
            (run_id, job_id, employer, employee, wage, pay_every, tick),
        )
        for agent_id in (employer, employee):
            if agent_id == employer:
                text = (
                    f"I hired {employee} for {wage} units every {pay_every} "
                    f"tick(s) ({job_id})."
                )
                importance, affect = 0.7, 0.3
            else:
                text = (
                    f"I now work for {employer} at {wage} units every "
                    f"{pay_every} tick(s) ({job_id})."
                )
                importance, affect = 0.7, 0.4
            await runtime_create_memory(
                conn,
                run_id,
                f"{event_id}_{agent_id}",
                agent_id,
                "episodic",
                text,
                "direct",
                [event_id],
                importance,
                affect,
                tick,
                False,
            )
    elif kind == "fire":
        job = await fetch_one(
            conn,
            "SELECT employer_id, employee_id, status FROM run_jobs "
            "WHERE run_id=%s AND job_id=%s",
            (run_id, event["job_id"]),
        )
        if job is None:
            raise HTTPException(422)
        if job[2] != "active":
            raise HTTPException(409)
        employer, employee = job[0], job[1]
        await conn.execute(
            "UPDATE run_jobs SET status='ended', ended_tick=%s "
            "WHERE run_id=%s AND job_id=%s",
            (tick, run_id, event["job_id"]),
        )
        for agent_id in (employer, employee):
            if agent_id == employer:
                text = f"I ended {employee}'s job ({event['job_id']})."
                importance, affect = 0.6, 0.2
            else:
                text = f"My job with {employer} ended ({event['job_id']})."
                importance, affect = 0.6, 0.4
            await runtime_create_memory(
                conn,
                run_id,
                f"{event_id}_{agent_id}",
                agent_id,
                "episodic",
                text,
                "direct",
                [event_id],
                importance,
                affect,
                tick,
                False,
            )
    elif kind == "sell_property":
        prop = await fetch_one(
            conn,
            "SELECT owner_id, title FROM run_properties "
            "WHERE run_id=%s AND property_id=%s",
            (run_id, event["property_id"]),
        )
        if prop is None:
            raise HTTPException(422)
        seller = event["from"]
        buyer = event["to"]
        price = int(event["price"])
        if prop[0] != seller or seller == buyer or price < 0:
            raise HTTPException(409)
        await ensure_agent_exists(conn, run_id, seller)
        await ensure_agent_exists(conn, run_id, buyer)
        await transfer_balance(conn, run_id, buyer, seller, price)
        await conn.execute(
            "UPDATE run_properties SET owner_id=%s, tenant_id=NULL "
            "WHERE run_id=%s AND property_id=%s",
            (buyer, run_id, event["property_id"]),
        )
        for agent_id in (seller, buyer):
            if agent_id == seller:
                text = f"I sold {event['property_id']} to {buyer} for {price} units."
                importance, affect = 0.8, 0.2
            else:
                text = (
                    f"I bought {event['property_id']} from {seller} for {price} units."
                )
                importance, affect = 0.8, 0.3
            await runtime_create_memory(
                conn,
                run_id,
                f"{event_id}_{agent_id}",
                agent_id,
                "episodic",
                text,
                "direct",
                [event_id],
                importance,
                affect,
                tick,
                False,
            )
    elif kind == "lease":
        property_id = str(event["property_id"])
        prop = await fetch_one(
            conn,
            "SELECT owner_id, rent, rent_every FROM run_properties "
            "WHERE run_id=%s AND property_id=%s",
            (run_id, property_id),
        )
        if prop is None:
            raise HTTPException(422)
        owner = event["from"]
        tenant = event["to"]
        if prop[0] != owner or owner == tenant:
            raise HTTPException(409)
        await ensure_agent_exists(conn, run_id, owner)
        await ensure_agent_exists(conn, run_id, tenant)
        await conn.execute(
            "UPDATE run_properties SET tenant_id=%s, rent_started_tick=%s "
            "WHERE run_id=%s AND property_id=%s",
            (tenant, tick, run_id, property_id),
        )
        for agent_id in (owner, tenant):
            if agent_id == owner:
                text = (
                    f"I leased {property_id} to {tenant} at {int(prop[1])} "
                    f"units every {int(prop[2])} tick(s)."
                )
                importance, affect = 0.7, 0.2
            else:
                text = (
                    f"I leased {property_id} from {owner} at {int(prop[1])} "
                    f"units every {int(prop[2])} tick(s)."
                )
                importance, affect = 0.7, 0.3
            await runtime_create_memory(
                conn,
                run_id,
                f"{event_id}_{agent_id}",
                agent_id,
                "episodic",
                text,
                "direct",
                [event_id],
                importance,
                affect,
                tick,
                False,
            )
    elif kind == "rent":
        tenant = event["from"]
        owner = event["to"]
        property_id = str(event["property_id"])
        amount = int(event["amount"])
        await ensure_agent_exists(conn, run_id, tenant)
        await ensure_agent_exists(conn, run_id, owner)
        await transfer_balance(conn, run_id, tenant, owner, amount)
        for agent_id in (tenant, owner):
            if agent_id == tenant:
                text = f"I paid {amount} units rent to {owner} for {property_id}."
                importance, affect = 0.7, 0.2
            else:
                text = (
                    f"I received {amount} units rent from {tenant} for {property_id}."
                )
                importance, affect = 0.7, 0.3
            await runtime_create_memory(
                conn,
                run_id,
                f"{event_id}_{agent_id}",
                agent_id,
                "episodic",
                text,
                "direct",
                [event_id],
                importance,
                affect,
                tick,
                False,
            )
    elif kind == missed_payments.KIND:
        await missed_payments.remember(conn, run_id, event, visible)
    elif kind == "price":
        good_id = str(event["good_id"])
        price = int(event["price"])
        if price < 0:
            raise HTTPException(422)
        await conn.execute(
            "INSERT INTO run_market (run_id, good_id, price) VALUES (%s,%s,%s) "
            "ON CONFLICT (run_id, good_id) DO UPDATE SET price=EXCLUDED.price",
            (run_id, good_id, price),
        )
    elif kind == "trade":
        buyer = event["buyer"]
        seller = event["seller"]
        good_id = str(event["good_id"])
        quantity = int(event["quantity"])
        await ensure_agent_exists(conn, run_id, buyer)
        await ensure_agent_exists(conn, run_id, seller)
        if buyer == seller or quantity < 1:
            raise HTTPException(422)
        unit_price = event.get("unit_price")
        if unit_price is None:
            row = await fetch_one(
                conn,
                "SELECT price FROM run_market WHERE run_id=%s AND good_id=%s",
                (run_id, good_id),
            )
            if row is None:
                raise HTTPException(422)
            price = int(row[0])
        else:
            price = int(unit_price)
        if price < 0:
            raise HTTPException(422)
        total = quantity * price
        if total > 1_000_000_000:
            raise HTTPException(422)
        await transfer_balance(conn, run_id, buyer, seller, total)
        for agent_id in (buyer, seller):
            if agent_id == buyer:
                text = f"I bought {quantity} {good_id} from {seller} at {price} each."
                importance, affect = 0.6, 0.2
            else:
                text = f"I sold {quantity} {good_id} to {buyer} at {price} each."
                importance, affect = 0.6, 0.2
            await runtime_create_memory(
                conn,
                run_id,
                f"{event_id}_{agent_id}",
                agent_id,
                "episodic",
                text,
                "direct",
                [event_id],
                importance,
                affect,
                tick,
                False,
            )
    elif kind == "move":
        state = await load_world_state(conn, run_id)
        if state is None:
            raise HTTPException(422)
        try:
            state = world_model.apply_move(state, event)
        except world_model.WorldError:
            raise HTTPException(422) from None
        await save_world_state(conn, run_id, state)
    elif kind == "block":
        state = await load_world_state(conn, run_id)
        if state is None:
            raise HTTPException(422)
        try:
            state = world_model.apply_block(state, event)
        except world_model.WorldError:
            raise HTTPException(409) from None
        await save_world_state(conn, run_id, state)
    else:
        raise HTTPException(422)
    return dialogues


async def load_world_state(conn, run_id: str) -> dict[str, Any] | None:
    row = await fetch_one(
        conn, "SELECT state FROM run_world WHERE run_id=%s", (run_id,)
    )
    return row[0] if row else None


async def save_world_state(conn, run_id: str, state: dict[str, Any]) -> None:
    await conn.execute(
        "INSERT INTO run_world (run_id, state) VALUES (%s,%s) "
        "ON CONFLICT (run_id) DO UPDATE SET state=EXCLUDED.state",
        (run_id, Jsonb(state)),
    )


async def record_derived_event(conn, run_id: str, tick: int, event: dict[str, Any]):
    seq_row = await fetch_one(
        conn,
        "SELECT COALESCE(MAX(seq), 0) + 1 FROM run_events WHERE run_id=%s",
        (run_id,),
    )
    seq = int(seq_row[0]) if seq_row else 1
    await conn.execute(
        "INSERT INTO run_events (run_id, seq, tick, event_id, kind, payload) "
        "VALUES (%s,%s,%s,%s,%s,%s)",
        (run_id, seq, tick, event["id"], event["kind"], Jsonb(event)),
    )
    await append_stream(conn, run_id, tick, "event", event)


async def world_tick(conn, run_id: str, scenario: dict[str, Any], tick: int) -> None:
    state = await load_world_state(conn, run_id)
    config = world_config(scenario)
    if state is None or config is None:
        return
    try:
        inactive = await subsystem_runtime.inactive_set(conn, run_id)
        before = state
        state, derived = world_model.step(state, config, tick, inactive)
        effects: list[dict[str, Any]] = []
        if config["need_memories"]:
            state, relief, effects = world_needs.episodes(
                before, state, derived, config, tick, inactive
            )
            derived.extend(relief)
    except world_model.WorldError, KeyError:
        raise HTTPException(503) from None
    await save_world_state(conn, run_id, state)
    for event in derived:
        await record_derived_event(conn, run_id, tick, event)
    if effects:
        await world_needs_apply(conn, run_id, tick, effects)


async def world_needs_apply(conn, run_id: str, tick: int, effects) -> None:
    """Apply need-episode effects through the subsystem effect path."""
    run_row = await get_run_row(conn, run_id)
    if run_row is None:
        raise HTTPException(503)
    agent_ids = {row[0] for row in await get_run_agents(conn, run_id)}
    for effect in effects:
        await subsystem_runtime.apply_effect(
            conn, run_row, "world", tick, agent_ids, effect
        )


async def scheduled_rent_events(conn, run_id: str, tick: int) -> list[dict[str, Any]]:
    rows = await fetch_all(
        conn,
        "SELECT property_id, owner_id, tenant_id, rent, rent_every, "
        "rent_started_tick FROM run_properties "
        "WHERE run_id=%s AND tenant_id IS NOT NULL AND rent > 0 "
        "AND rent_started_tick <= %s AND NOT EXISTS (SELECT 1 FROM run_agent_status "
        "AS s WHERE s.run_id=run_properties.run_id AND NOT s.active "
        "AND s.agent_id IN (owner_id, tenant_id)) ORDER BY property_id",
        (run_id, tick),
    )
    events: list[dict[str, Any]] = []
    for row in rows:
        rent_every = int(row[4])
        if (tick - int(row[5])) % rent_every != 0:
            continue
        events.append(
            {
                "id": f"rent_{row[0]}_{tick}",
                "kind": "rent",
                "tick": tick,
                "property_id": row[0],
                "from": row[2],
                "to": row[1],
                "amount": int(row[3]),
                "visible_to": [row[2], row[1]],
            }
        )
    return events


async def scheduled_wage_events(conn, run_id: str, tick: int) -> list[dict[str, Any]]:
    rows = await fetch_all(
        conn,
        "SELECT job_id, employer_id, employee_id, wage, pay_every, started_tick "
        "FROM run_jobs WHERE run_id=%s AND status='active' "
        "AND started_tick <= %s AND (ended_tick IS NULL OR ended_tick >= %s) "
        "AND NOT EXISTS (SELECT 1 FROM run_agent_status AS s WHERE "
        "s.run_id=run_jobs.run_id AND NOT s.active "
        "AND s.agent_id IN (employer_id, employee_id)) ORDER BY job_id",
        (run_id, tick, tick),
    )
    events: list[dict[str, Any]] = []
    for row in rows:
        pay_every = int(row[4])
        if (tick - int(row[5])) % pay_every != 0:
            continue
        events.append(
            {
                "id": f"wage_{row[0]}_{tick}",
                "kind": "wage",
                "tick": tick,
                "job_id": row[0],
                "from": row[1],
                "to": row[2],
                "amount": int(row[3]),
                "visible_to": [row[1], row[2]],
            }
        )
    return events


async def apply_tick_event(
    conn,
    run_id: str,
    scenario: dict[str, Any],
    all_events: list[dict[str, Any]],
    initial_trust: dict[tuple[str, str], float],
    tick: int,
    event: dict[str, Any],
):
    if await subsystem_runtime.handle_event(conn, run_id, scenario, tick, event):
        return
    run_row = await get_run_row(conn, run_id)
    if run_row is None:
        raise HTTPException(503)
    dialogues = await process_runtime_event(
        conn, run_row, scenario, all_events, initial_trust, event
    )
    seq_row = await fetch_one(
        conn,
        "SELECT COALESCE(MAX(seq), 0) + 1 FROM run_events WHERE run_id=%s",
        (run_id,),
    )
    seq = int(seq_row[0]) if seq_row else 1
    await conn.execute(
        "INSERT INTO run_events (run_id, seq, tick, event_id, kind, payload) "
        "VALUES (%s,%s,%s,%s,%s,%s)",
        (run_id, seq, tick, event["id"], event["kind"], Jsonb(event)),
    )
    await append_stream(conn, run_id, tick, "event", event)
    for dialogue in dialogues:
        if dialogue["kind"] != "dialogue":
            await record_derived_event(conn, run_id, tick, dialogue)
            continue
        seq_row = await fetch_one(
            conn,
            "SELECT COALESCE(MAX(seq), 0) + 1 FROM run_events WHERE run_id=%s",
            (run_id,),
        )
        seq = int(seq_row[0]) if seq_row else 1
        await conn.execute(
            "INSERT INTO run_events (run_id, seq, tick, event_id, kind, payload) "
            "VALUES (%s,%s,%s,%s,%s,%s)",
            (
                run_id,
                seq,
                tick,
                dialogue["id"],
                "dialogue",
                Jsonb(dialogue),
            ),
        )
        await append_stream(conn, run_id, tick, "dialogue", dialogue)


def intervention_events_from_row(run_row) -> list[dict[str, Any]]:
    stored = run_row[12]
    if isinstance(stored, list):
        return [item for item in stored if isinstance(item, dict)]
    if isinstance(stored, dict):
        return [stored]
    return []


async def process_tick(
    conn,
    run_row,
    scenario: dict[str, Any],
    events: list[dict[str, Any]],
    initial_trust: dict[tuple[str, str], float],
    tick: int,
    intervention_events: list[dict[str, Any]] | None = None,
):
    run_id = run_row[0]
    await conn.execute(
        "UPDATE runs SET current_tick=%s WHERE run_id=%s", (tick, run_id)
    )
    for outcome in await paired.reply_outcome_events(conn, run_id, tick):
        await record_derived_event(conn, run_id, tick, outcome)
    injected = intervention_events or []
    all_events = list(events) + list(injected)
    tick_events = [event for event in events if event["tick"] == tick]
    tick_events.extend(event for event in injected if event.get("tick") == tick)
    for event in tick_events:
        await apply_tick_event(
            conn, run_id, scenario, all_events, initial_trust, tick, event
        )
    for event in await scheduled_rent_events(conn, run_id, tick):
        event = await missed_payments.screen(conn, run_id, scenario, event)
        await apply_tick_event(
            conn, run_id, scenario, all_events, initial_trust, tick, event
        )
    for event in await scheduled_wage_events(conn, run_id, tick):
        event = await missed_payments.screen(conn, run_id, scenario, event)
        await apply_tick_event(
            conn, run_id, scenario, all_events, initial_trust, tick, event
        )
    await world_tick(conn, run_id, scenario, tick)
    await subsystem_runtime.step_all(conn, run_row, scenario, tick)
    await embedding_models.flush_pending(conn, run_id)
    retired = await runtime_maintenance(conn, run_id, tick, int(run_row[4]))
    await append_stream(
        conn, run_id, tick, "maintenance", {"tick": tick, "retired": retired}
    )
    await conn.execute(
        "UPDATE runs SET current_tick=%s WHERE run_id=%s", (tick, run_id)
    )
    current_row = await get_run_row(conn, run_id)
    if current_row is None:
        raise HTTPException(503)
    digest, _ = await write_checkpoint(conn, current_row, tick)
    await append_stream(
        conn, run_id, tick, "checkpoint", {"tick": tick, "state_digest": digest}
    )


@app.post("/runs")
async def create_run(request: Request):
    payload = await read_json(request)
    data = parse_model(RunCreateRequest, payload)
    scenario = load_scenario(data.scenario)
    if data.scenario != scenario["id"] or data.branch not in scenario["branches"]:
        raise HTTPException(422)
    seed = int(scenario["seed"])
    ticks_per_day = int(scenario["ticks_per_day"])
    last_tick = int(scenario["last_tick"])
    disabled = subsystem_runtime.normalize_disabled(scenario, data.disabled_subsystems)
    embedding = embedding_models.config_dict(data.embedding)
    async with request.app.state.pool.connection() as conn, conn.transaction():
        existing = await get_run_row(conn, data.run_id)
        if existing is not None:
            if (
                existing[1] == data.scenario
                and existing[2] == data.branch
                and existing[3] == seed
                and existing[4] == ticks_per_day
                and existing[5] == last_tick
                and existing[7] is None
                and existing[9] is None
                and subsystem_runtime.same_disabled(existing, disabled)
                and await embedding_models.same_primary(conn, data.run_id, embedding)
            ):
                return run_view(existing, await get_run_agents(conn, data.run_id))
            raise HTTPException(409)
        if len(scenario["agents"]) > max_residents():
            raise HTTPException(422)
        for agent in scenario["agents"]:
            balance = int(agent["balance"])
            if balance < 0:
                raise HTTPException(422)
        cursor = await conn.execute(
            "INSERT INTO runs (run_id, scenario, branch, seed, ticks_per_day, "
            "last_tick, current_tick, parent_run_id, fork_tick) "
            "VALUES (%s,%s,%s,%s,%s,%s,0,NULL,NULL) "
            "ON CONFLICT (run_id) DO NOTHING RETURNING run_id",
            (
                data.run_id,
                data.scenario,
                data.branch,
                seed,
                ticks_per_day,
                last_tick,
            ),
        )
        inserted = await cursor.fetchone()
        if inserted is None:
            existing = await get_run_row(conn, data.run_id)
            if existing is not None and (
                existing[1] == data.scenario
                and existing[2] == data.branch
                and existing[3] == seed
                and existing[4] == ticks_per_day
                and existing[5] == last_tick
                and existing[7] is None
                and existing[9] is None
                and subsystem_runtime.same_disabled(existing, disabled)
                and await embedding_models.same_primary(conn, data.run_id, embedding)
            ):
                return run_view(existing, await get_run_agents(conn, data.run_id))
            raise HTTPException(409)
        for agent in scenario["agents"]:
            await conn.execute(
                "INSERT INTO run_agents (run_id, agent_id, balance, persona) "
                "VALUES (%s,%s,%s,%s)",
                (
                    data.run_id,
                    agent["id"],
                    int(agent["balance"]),
                    agent.get("persona", ""),
                ),
            )
        jobs, properties, market = validate_scenario_society(scenario)
        for job in jobs:
            await conn.execute(
                "INSERT INTO run_jobs (run_id, job_id, employer_id, employee_id, "
                "wage, pay_every, started_tick, ended_tick, status) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    data.run_id,
                    job["id"],
                    job["employer"],
                    job["employee"],
                    job["wage"],
                    job["pay_every"],
                    job["start_tick"],
                    job["end_tick"],
                    "active",
                ),
            )
        for prop in properties:
            await conn.execute(
                "INSERT INTO run_properties (run_id, property_id, title, owner_id, "
                "rent, rent_every, rent_started_tick, tenant_id) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    data.run_id,
                    prop["id"],
                    prop["title"],
                    prop["owner"],
                    prop["rent"],
                    prop["rent_every"],
                    prop["rent_started_tick"],
                    prop["tenant"],
                ),
            )
        for good in market:
            await conn.execute(
                "INSERT INTO run_market (run_id, good_id, price) VALUES (%s,%s,%s)",
                (data.run_id, good["id"], good["price"]),
            )
        config = world_config(scenario)
        if config is not None:
            await save_world_state(conn, data.run_id, world_model.initial_state(config))
        await subsystem_runtime.initialize_run(conn, data.run_id, scenario, disabled)
        await embedding_models.register_primary(conn, data.run_id, embedding)
        run_row = await get_run_row(conn, data.run_id)
        if run_row is None:
            raise HTTPException(503)
        digest, _ = await write_checkpoint(conn, run_row, 0)
        await append_stream(
            conn, data.run_id, 0, "checkpoint", {"tick": 0, "state_digest": digest}
        )
        return run_view(run_row, await get_run_agents(conn, data.run_id))


@app.post("/runs/{run_id}/state")
async def query_run_state(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(RunStateRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn:
        run_row = await get_run_row(conn, run_id)
        if run_row is None:
            raise HTTPException(404)
        return run_view(run_row, await get_run_agents(conn, run_id))


@app.post("/runs/{run_id}/advance")
async def advance_run(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(AdvanceRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn, conn.transaction():
        run_row = await fetch_one(
            conn,
            f"SELECT {RUN_COLUMNS} FROM runs WHERE run_id=%s FOR UPDATE",
            (run_id,),
        )
        if run_row is None:
            raise HTTPException(404)
        stored = None
        if data.request_id is not None:
            stored = await paired.load_advance_request(conn, run_id, data.request_id)
        decision = paired.advance_decision(
            None if stored is None else stored[0],
            data.until_tick,
            data.expected_tick,
            run_row[6],
            run_row[5],
        )
        if decision == paired.REPLAY and stored is not None:
            return stored[1]
        if decision not in (paired.ADVANCE, paired.NOOP):
            raise HTTPException(409)
        from_tick = int(run_row[6])
        if data.until_tick > run_row[6]:
            scenario = load_scenario(run_row[1])
            events = scenario_events(scenario, run_row[2])
            initial_trust = {
                (item["from"], item["to"]): float(item["value"])
                for item in scenario.get("initial_trust", [])
            }
            while run_row[6] < data.until_tick:
                tick = run_row[6] + 1
                started = time.perf_counter_ns()
                await process_tick(
                    conn,
                    run_row,
                    scenario,
                    events,
                    initial_trust,
                    tick,
                    intervention_events_from_row(run_row),
                )
                await paired.record_tick_timing(
                    conn, run_id, tick, (time.perf_counter_ns() - started) // 1000
                )
                run_row = await get_run_row(conn, run_id)
                if run_row is None:
                    raise HTTPException(503)
        view = run_view(run_row, await get_run_agents(conn, run_id))
        if data.request_id is None and data.expected_tick is None:
            return view
        view["advance"] = paired.advance_receipt(
            data.request_id, data.expected_tick, from_tick, data.until_tick
        )
        if data.request_id is not None:
            await paired.store_advance_request(
                conn,
                run_id,
                data.request_id,
                data.until_tick,
                data.expected_tick,
                from_tick,
                view,
                Jsonb,
            )
        return view


@app.post("/runs/{run_id}/ownership")
async def query_ownership(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(RunStateRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn:
        run_row = await get_run_row(conn, run_id)
        if run_row is None:
            raise HTTPException(404)
        return await paired.ownership_view(conn, run_id, int(run_row[6]))


@app.post("/runs/{run_id}/timings")
async def query_timings(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(RunStateRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn:
        if await get_run_row(conn, run_id) is None:
            raise HTTPException(404)
        return await paired.timings_view(conn, run_id)


@app.post("/runs/{run_id}/checkpoints/query")
async def query_checkpoint(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(CheckpointQueryRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn:
        row = await fetch_one(
            conn,
            "SELECT state_digest, snapshot FROM checkpoints "
            "WHERE run_id=%s AND tick=%s",
            (run_id, data.tick),
        )
    if row is None:
        raise HTTPException(404)
    return {
        "version": 1,
        "run_id": run_id,
        "tick": data.tick,
        "state_digest": row[0],
        "snapshot": row[1],
    }


@app.post("/runs/{run_id}/checkpoints")
async def create_current_checkpoint(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(RunStateRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn, conn.transaction():
        run_row = await fetch_one(
            conn,
            f"SELECT {RUN_COLUMNS} FROM runs WHERE run_id=%s FOR UPDATE",
            (run_id,),
        )
        if run_row is None:
            raise HTTPException(404)
        snapshot = await build_snapshot(conn, run_row, run_row[6])
        digest = state_digest(snapshot)
        existing = await fetch_one(
            conn,
            "SELECT state_digest, snapshot FROM checkpoints "
            "WHERE run_id=%s AND tick=%s",
            (run_id, run_row[6]),
        )
        if existing is None:
            await conn.execute(
                "INSERT INTO checkpoints (run_id, tick, state_digest, snapshot) "
                "VALUES (%s,%s,%s,%s)",
                (run_id, run_row[6], digest, Jsonb(snapshot)),
            )
        elif existing[0] != digest:
            await conn.execute(
                "UPDATE checkpoints SET state_digest=%s, snapshot=%s "
                "WHERE run_id=%s AND tick=%s",
                (digest, Jsonb(snapshot), run_id, run_row[6]),
            )
        return {
            "version": 1,
            "run_id": run_id,
            "tick": run_row[6],
            "state_digest": digest,
            "snapshot": snapshot,
        }


async def stream_batch(conn, run_id: str, after_seq: int, limit: int) -> dict[str, Any]:
    rows = await fetch_all(
        conn,
        "SELECT seq, tick, kind, payload FROM run_stream "
        "WHERE run_id=%s AND seq > %s ORDER BY seq LIMIT %s",
        (run_id, after_seq, limit + 1),
    )
    has_more = len(rows) > limit
    selected = rows[:limit]
    entries = [
        {
            "version": 1,
            "run_id": run_id,
            "seq": row[0],
            "tick": row[1],
            "kind": row[2],
            "payload": row[3],
        }
        for row in selected
    ]
    next_seq = entries[-1]["seq"] if entries else after_seq
    return {
        "version": 1,
        "run_id": run_id,
        "after_seq": after_seq,
        "next_seq": next_seq,
        "has_more": has_more,
        "entries": entries,
    }


@app.post("/runs/{run_id}/stream")
async def query_stream(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(StreamRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn:
        run_row = await get_run_row(conn, run_id)
        if run_row is None:
            raise HTTPException(404)
        return await stream_batch(conn, run_id, data.after_seq, data.limit)


@app.get("/stream/subscribers")
async def stream_subscribers(request: Request):
    return request.app.state.stream_hub.stats()


@app.websocket("/runs/{run_id}/stream/ws")
async def stream_websocket(websocket: WebSocket, run_id: str):
    await websocket.accept()
    raw_after = websocket.query_params.get("after_seq", "0")
    try:
        after_seq = int(raw_after)
    except ValueError:
        await websocket.close(code=4400)
        return
    if after_seq < 0 or after_seq > MAX_I32:
        await websocket.close(code=4400)
        return
    pool = websocket.app.state.pool
    async with pool.connection() as conn:
        run_row = await get_run_row(conn, run_id)
    if run_row is None:
        await websocket.close(code=4404)
        return
    try:
        await websocket.send_text(
            json.dumps(
                {
                    "version": 1,
                    "run_id": run_id,
                    "type": "ready",
                    "after_seq": after_seq,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )

        async def read(cursor: int) -> dict[str, Any]:
            async with pool.connection() as conn:
                return await stream_batch(conn, run_id, cursor, 100)

        hub = websocket.app.state.stream_hub
        await stream_live.follow(websocket, hub, run_id, after_seq, read)
    except WebSocketDisconnect:
        return


def command_response(data: CommandRequest, tick: int) -> dict[str, Any]:
    return {
        "version": 1,
        "run_id": data.run_id,
        "command_id": data.command_id,
        "tick": tick,
        "accepted": True,
        "kind": data.kind,
        "agent_id": data.agent_id,
        "to": data.to,
        "event_id": data.command_id,
    }


def command_matches(kind: str, payload: Any, data: CommandRequest) -> bool:
    if not isinstance(payload, dict) or payload.get("source") != "participant":
        return False
    if data.kind == "say":
        return (
            kind == "dialogue"
            and payload.get("kind") == "dialogue"
            and payload.get("speaker") == data.agent_id
            and payload.get("to") == data.to
            and payload.get("text") == data.text
        )
    return (
        kind == "command"
        and payload.get("action") == "transfer"
        and payload.get("from") == data.agent_id
        and payload.get("to") == data.to
        and payload.get("amount") == data.amount
    )


@app.post("/runs/{run_id}/commands")
async def run_command(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(CommandRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    if data.agent_id == data.to:
        raise HTTPException(422)
    if data.kind == "say":
        if (
            data.amount is not None
            or not isinstance(data.text, str)
            or not data.text.strip()
            or len(data.text) > 1000
        ):
            raise HTTPException(422)
    elif data.text is not None or data.amount is None:
        raise HTTPException(422)
    async with request.app.state.pool.connection() as conn, conn.transaction():
        run_row = await fetch_one(
            conn,
            f"SELECT {RUN_COLUMNS} FROM runs WHERE run_id=%s FOR UPDATE",
            (run_id,),
        )
        if run_row is None:
            raise HTTPException(404)
        agents = await get_run_agents(conn, run_id)
        agent_ids = {row[0] for row in agents}
        if data.agent_id not in agent_ids or data.to not in agent_ids:
            raise HTTPException(404)
        existing = await fetch_one(
            conn,
            "SELECT tick, kind, payload FROM run_events "
            "WHERE run_id=%s AND event_id=%s",
            (run_id, data.command_id),
        )
        if existing is not None:
            if command_matches(existing[1], existing[2], data):
                return command_response(data, int(existing[0]))
            raise HTTPException(409)
        slot = await fetch_one(
            conn,
            "SELECT controller FROM run_slots WHERE run_id=%s AND agent_id=%s",
            (run_id, data.agent_id),
        )
        if slot is not None and slot[0] != data.controller:
            raise HTTPException(403)
        await subsystem_runtime.ensure_active(conn, run_id, [data.agent_id, data.to])
        if run_row[6] == 0 or run_row[6] >= run_row[5]:
            raise HTTPException(409)
        tick = int(run_row[6])
        if data.kind == "say":
            dialogue = {
                "id": data.command_id,
                "kind": "dialogue",
                "tick": tick,
                "speaker": data.agent_id,
                "to": data.to,
                "subject_id": None,
                "text": data.text,
                "action": "say",
                "source": "participant",
            }
            for agent_id, source in (
                (data.agent_id, "direct"),
                (data.to, "reported"),
            ):
                await conn.execute(
                    "INSERT INTO perceptions (run_id, agent_id, event_id, tick, "
                    "source, speaker, text) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                    (
                        run_id,
                        agent_id,
                        data.command_id,
                        tick,
                        source,
                        data.agent_id,
                        data.text,
                    ),
                )
            seq_row = await fetch_one(
                conn,
                "SELECT COALESCE(MAX(seq), 0) + 1 FROM run_events WHERE run_id=%s",
                (run_id,),
            )
            await conn.execute(
                "INSERT INTO run_events (run_id, seq, tick, event_id, kind, payload) "
                "VALUES (%s,%s,%s,%s,%s,%s)",
                (
                    run_id,
                    int(seq_row[0]),
                    tick,
                    data.command_id,
                    "dialogue",
                    Jsonb(dialogue),
                ),
            )
            await append_stream(conn, run_id, tick, "dialogue", dialogue)
            await runtime_create_memory(
                conn,
                run_id,
                f"{data.command_id}_{data.agent_id}",
                data.agent_id,
                "social",
                data.text,
                "direct",
                [data.command_id],
                0.6,
                0.1,
                tick,
                False,
            )
            await runtime_create_memory(
                conn,
                run_id,
                f"{data.command_id}_{data.to}",
                data.to,
                "social",
                data.text,
                "reported",
                [data.command_id],
                0.5,
                0.1,
                tick,
                False,
            )
        else:
            await transfer_balance(
                conn, run_id, data.agent_id, data.to, int(data.amount)
            )
            event = {
                "id": data.command_id,
                "kind": "command",
                "tick": tick,
                "action": "transfer",
                "from": data.agent_id,
                "to": data.to,
                "amount": int(data.amount),
                "visible_to": [data.agent_id, data.to],
                "source": "participant",
            }
            for agent_id in (data.agent_id, data.to):
                await conn.execute(
                    "INSERT INTO perceptions (run_id, agent_id, event_id, tick, "
                    "source, speaker, text) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                    (
                        run_id,
                        agent_id,
                        data.command_id,
                        tick,
                        "direct",
                        None,
                        None,
                    ),
                )
            seq_row = await fetch_one(
                conn,
                "SELECT COALESCE(MAX(seq), 0) + 1 FROM run_events WHERE run_id=%s",
                (run_id,),
            )
            await conn.execute(
                "INSERT INTO run_events (run_id, seq, tick, event_id, kind, payload) "
                "VALUES (%s,%s,%s,%s,%s,%s)",
                (
                    run_id,
                    int(seq_row[0]),
                    tick,
                    data.command_id,
                    "command",
                    Jsonb(event),
                ),
            )
            await append_stream(conn, run_id, tick, "event", event)
            await runtime_create_memory(
                conn,
                run_id,
                f"{data.command_id}_{data.agent_id}",
                data.agent_id,
                "episodic",
                f"I transferred {data.amount} units to {data.to}.",
                "direct",
                [data.command_id],
                0.7,
                0.1,
                tick,
                False,
            )
            await runtime_create_memory(
                conn,
                run_id,
                f"{data.command_id}_{data.to}",
                data.to,
                "episodic",
                f"I received {data.amount} units from {data.agent_id}.",
                "direct",
                [data.command_id],
                0.7,
                0.1,
                tick,
                False,
            )
        await embedding_models.flush_pending(conn, run_id)
        snapshot = await build_snapshot(conn, run_row, tick)
        digest = state_digest(snapshot)
        cursor = await conn.execute(
            "UPDATE checkpoints SET state_digest=%s, snapshot=%s "
            "WHERE run_id=%s AND tick=%s",
            (digest, Jsonb(snapshot), run_id, tick),
        )
        if cursor.rowcount == 0:
            await conn.execute(
                "INSERT INTO checkpoints (run_id, tick, state_digest, snapshot) "
                "VALUES (%s,%s,%s,%s)",
                (run_id, tick, digest, Jsonb(snapshot)),
            )
        await append_stream(
            conn, run_id, tick, "checkpoint", {"tick": tick, "state_digest": digest}
        )
        return command_response(data, tick)


async def rewrite_current_checkpoint(conn, run_row, tick: int) -> str:
    snapshot = await build_snapshot(conn, run_row, tick)
    digest = state_digest(snapshot)
    cursor = await conn.execute(
        "UPDATE checkpoints SET state_digest=%s, snapshot=%s "
        "WHERE run_id=%s AND tick=%s",
        (digest, Jsonb(snapshot), run_row[0], tick),
    )
    if cursor.rowcount == 0:
        await conn.execute(
            "INSERT INTO checkpoints (run_id, tick, state_digest, snapshot) "
            "VALUES (%s,%s,%s,%s)",
            (run_row[0], tick, digest, Jsonb(snapshot)),
        )
    await append_stream(
        conn,
        run_row[0],
        tick,
        "checkpoint",
        {"tick": tick, "state_digest": digest},
    )
    return digest


async def record_slot_event(
    conn,
    run_id: str,
    tick: int,
    kind: str,
    agent_id: str,
    controller: str,
    actor: str | None = None,
) -> dict[str, Any]:
    seq_row = await fetch_one(
        conn,
        "SELECT COALESCE(MAX(seq), 0) + 1 FROM run_events WHERE run_id=%s",
        (run_id,),
    )
    seq = int(seq_row[0]) if seq_row else 1
    event_id = f"{kind}_{agent_id}_{seq}"
    payload: dict[str, Any] = {
        "id": event_id,
        "kind": kind,
        "tick": tick,
        "agent_id": agent_id,
        "controller": controller,
    }
    if actor is not None:
        payload["actor"] = actor
    await conn.execute(
        "INSERT INTO run_events (run_id, seq, tick, event_id, kind, payload) "
        "VALUES (%s,%s,%s,%s,%s,%s)",
        (run_id, seq, tick, event_id, kind, Jsonb(payload)),
    )
    await append_stream(conn, run_id, tick, "event", payload)
    return payload


def slot_response(
    run_id: str,
    agent_id: str,
    controller: str,
    status: str,
    tick: int,
    event_id: str | None = None,
) -> dict[str, Any]:
    response: dict[str, Any] = {
        "version": 1,
        "run_id": run_id,
        "agent_id": agent_id,
        "controller": controller,
        "status": status,
        "tick": tick,
    }
    if event_id is not None:
        response["event_id"] = event_id
    return response


@app.post("/runs/{run_id}/slots/claim")
async def claim_slot(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(SlotRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn, conn.transaction():
        run_row = await fetch_one(
            conn,
            f"SELECT {RUN_COLUMNS} FROM runs WHERE run_id=%s FOR UPDATE",
            (run_id,),
        )
        if run_row is None:
            raise HTTPException(404)
        agents = await get_run_agents(conn, run_id)
        if data.agent_id not in {row[0] for row in agents}:
            raise HTTPException(404)
        existing = await fetch_one(
            conn,
            "SELECT controller, claimed_tick FROM run_slots "
            "WHERE run_id=%s AND agent_id=%s",
            (run_id, data.agent_id),
        )
        tick = int(run_row[6])
        if existing is not None:
            if existing[0] == data.controller:
                return slot_response(
                    run_id, data.agent_id, data.controller, "claimed", tick
                )
            raise HTTPException(409)
        if tick >= int(run_row[5]):
            raise HTTPException(409)
        await subsystem_runtime.ensure_active(conn, run_id, [data.agent_id])
        other = await fetch_one(
            conn,
            "SELECT agent_id FROM run_slots WHERE run_id=%s AND controller=%s",
            (run_id, data.controller),
        )
        if other is not None:
            raise HTTPException(409)
        await conn.execute(
            "INSERT INTO run_slots (run_id, agent_id, controller, claimed_tick) "
            "VALUES (%s,%s,%s,%s)",
            (run_id, data.agent_id, data.controller, tick),
        )
        event = await record_slot_event(
            conn, run_id, tick, "slot_claim", data.agent_id, data.controller
        )
        await rewrite_current_checkpoint(conn, run_row, tick)
        return slot_response(
            run_id,
            data.agent_id,
            data.controller,
            "claimed",
            tick,
            str(event["id"]),
        )


@app.post("/runs/{run_id}/slots/release")
async def release_slot(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(SlotRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn, conn.transaction():
        run_row = await fetch_one(
            conn,
            f"SELECT {RUN_COLUMNS} FROM runs WHERE run_id=%s FOR UPDATE",
            (run_id,),
        )
        if run_row is None:
            raise HTTPException(404)
        agents = await get_run_agents(conn, run_id)
        if data.agent_id not in {row[0] for row in agents}:
            raise HTTPException(404)
        existing = await fetch_one(
            conn,
            "SELECT controller FROM run_slots WHERE run_id=%s AND agent_id=%s",
            (run_id, data.agent_id),
        )
        if existing is None or existing[0] != data.controller:
            raise HTTPException(409)
        tick = int(run_row[6])
        await conn.execute(
            "DELETE FROM run_slots WHERE run_id=%s AND agent_id=%s",
            (run_id, data.agent_id),
        )
        event = await record_slot_event(
            conn, run_id, tick, "slot_release", data.agent_id, data.controller
        )
        await rewrite_current_checkpoint(conn, run_row, tick)
        return slot_response(
            run_id,
            data.agent_id,
            data.controller,
            "released",
            tick,
            str(event["id"]),
        )


async def fork_policy_matches(
    conn, run_id: str, fork_run_id: str, tick: int, policy: dict[str, Any]
) -> bool:
    """A fork retry with a policy switch must match the fork's stored policy."""
    rows = [
        await fetch_one(
            conn,
            "SELECT snapshot FROM checkpoints WHERE run_id=%s AND tick=%s",
            (source, tick),
        )
        for source in (run_id, fork_run_id)
    ]
    if rows[0] is None or rows[1] is None:
        return False
    status, expected = model_budget.apply_fork_policy(rows[0][0], policy, tick)
    return status == 0 and model_budget.policy_view(
        expected
    ) == model_budget.policy_view(rows[1][0])


def validate_fork_policy(policy: ForkPolicy) -> None:
    agents = [item.agent_id for item in policy.profiles]
    scopes = [item.agent_id for item in policy.budgets]
    if len(set(agents)) != len(agents) or len(set(scopes)) != len(scopes):
        raise HTTPException(422)
    for item in policy.profiles:
        validate_model_configuration(
            item.provider, item.model, item.mode, item.cassette_id
        )


async def create_fork_run(
    conn,
    parent,
    fork_run_id: str,
    tick: int,
    branch: str | None,
    intervention: tuple[str, str, str, Any] | None = None,
    policy: dict[str, Any] | None = None,
):
    run_id = parent[0]
    scenario = load_scenario(parent[1])
    target_branch = branch if branch is not None else parent[2]
    if target_branch not in scenario["branches"]:
        raise HTTPException(422)
    branch_changed = target_branch != parent[2]
    if intervention is not None:
        effective_intervention = intervention
    elif parent[9] is not None:
        effective_intervention = (parent[9], parent[10], parent[11], parent[12])
    else:
        effective_intervention = None
    existing = await get_run_row(conn, fork_run_id)
    if existing is not None:
        if (
            existing[7] == run_id
            and existing[8] == tick
            and existing[2] == target_branch
            and (
                (effective_intervention is None and existing[9] is None)
                or (
                    effective_intervention is not None
                    and existing[9] == effective_intervention[0]
                    and existing[10] == effective_intervention[1]
                    and existing[11] == effective_intervention[2]
                    and existing[12] == effective_intervention[3]
                )
            )
        ):
            if policy is not None and not await fork_policy_matches(
                conn, run_id, fork_run_id, tick, policy
            ):
                raise HTTPException(409)
            return run_view(existing, await get_run_agents(conn, fork_run_id))
        raise HTTPException(409)
    checkpoint = await fetch_one(
        conn,
        "SELECT state_digest, snapshot FROM checkpoints WHERE run_id=%s AND tick=%s",
        (run_id, tick),
    )
    if checkpoint is None:
        raise HTTPException(404)
    snapshot = checkpoint[1]
    if snapshot.get("tick") != tick or snapshot.get("scenario") != parent[1]:
        raise HTTPException(503)
    fork_digest = checkpoint[0]
    if branch_changed:
        snapshot = json.loads(json.dumps(snapshot))
        snapshot["branch"] = target_branch
        fork_digest = state_digest(snapshot)
    if policy is not None:
        status, snapshot = model_budget.apply_fork_policy(snapshot, policy, tick)
        if status:
            raise HTTPException(status)
        fork_digest = state_digest(snapshot)
    rewritten = branch_changed or policy is not None
    await conn.execute(
        "INSERT INTO runs (run_id, scenario, branch, seed, ticks_per_day, "
        "last_tick, current_tick, parent_run_id, fork_tick, intervention_id, "
        "intervention_actor, intervention_origin, intervention_event) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (
            fork_run_id,
            snapshot["scenario"],
            target_branch,
            int(snapshot["seed"]),
            int(snapshot["ticks_per_day"]),
            parent[5],
            tick,
            run_id,
            tick,
            effective_intervention[0] if effective_intervention else None,
            effective_intervention[1] if effective_intervention else None,
            effective_intervention[2] if effective_intervention else None,
            Jsonb(effective_intervention[3]) if effective_intervention else None,
        ),
    )
    for agent in snapshot["agents"]:
        await conn.execute(
            "INSERT INTO run_agents (run_id, agent_id, balance, persona) "
            "VALUES (%s,%s,%s,%s)",
            (
                fork_run_id,
                agent["agent_id"],
                int(agent["balance"]),
                agent["persona"],
            ),
        )
    for item in snapshot.get("jobs", []):
        await conn.execute(
            "INSERT INTO run_jobs (run_id, job_id, employer_id, employee_id, "
            "wage, pay_every, started_tick, ended_tick, status) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                fork_run_id,
                item["job_id"],
                item["employer_id"],
                item["employee_id"],
                item["wage"],
                item["pay_every"],
                item["started_tick"],
                item["ended_tick"],
                item["status"],
            ),
        )
    for item in snapshot.get("properties", []):
        await conn.execute(
            "INSERT INTO run_properties (run_id, property_id, title, owner_id, "
            "rent, rent_every, rent_started_tick, tenant_id) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                fork_run_id,
                item["property_id"],
                item["title"],
                item["owner_id"],
                item.get("rent", 0),
                item.get("rent_every", 1),
                item.get("rent_started_tick", 1),
                item.get("tenant_id"),
            ),
        )
    for item in snapshot.get("market", []):
        await conn.execute(
            "INSERT INTO run_market (run_id, good_id, price) VALUES (%s,%s,%s)",
            (fork_run_id, item["good_id"], item["price"]),
        )
    if isinstance(snapshot.get("world"), dict):
        world_state = {
            key: value for key, value in snapshot["world"].items() if key != "clock"
        }
        await save_world_state(conn, fork_run_id, world_state)
    await subsystem_runtime.restore_fork(conn, run_id, fork_run_id, snapshot)
    for item in snapshot.get("slots", []):
        await conn.execute(
            "INSERT INTO run_slots (run_id, agent_id, controller, claimed_tick) "
            "VALUES (%s,%s,%s,%s)",
            (
                fork_run_id,
                item["agent_id"],
                item["controller"],
                item["claimed_tick"],
            ),
        )
    for item in snapshot.get("model_profiles", []):
        await conn.execute(
            "INSERT INTO agent_model_profiles (run_id, agent_id, provider, "
            "model, mode, cassette_id, updated_tick) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (
                fork_run_id,
                item["agent_id"],
                item["provider"],
                item["model"],
                item["mode"],
                item["cassette_id"],
                item["updated_tick"],
            ),
        )
    await model_budget.restore_fork(conn, fork_run_id, snapshot)
    await context_budget.restore_fork(conn, fork_run_id, snapshot)
    for item in snapshot["perceptions"]:
        await conn.execute(
            "INSERT INTO perceptions (run_id, agent_id, event_id, tick, "
            "source, speaker, text) VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (
                fork_run_id,
                item["agent_id"],
                item["event_id"],
                item["tick"],
                item["source"],
                item["speaker"],
                item["text"],
            ),
        )
    for item in snapshot["memories"]:
        lexical_literal = None
        if item["embedding_model"] == EMBEDDING_MODEL:
            embedding = embed(item["text"])
            if embedding is None:
                raise HTTPException(503)
            lexical_literal = vector_literal(embedding)
        await conn.execute(
            "INSERT INTO memories (run_id, memory_id, agent_id, kind, text, "
            "source, importance, affect, created_tick, pinned, retired_tick, "
            "last_used_tick, embedding_model, embedding) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::vector)",
            (
                fork_run_id,
                item["memory_id"],
                item["agent_id"],
                item["kind"],
                item["text"],
                item["source"],
                item["importance"],
                item["affect"],
                item["created_tick"],
                item["pinned"],
                item["retired_tick"],
                item["last_used_tick"],
                item["embedding_model"],
                lexical_literal,
            ),
        )
    await embedding_models.copy_for_fork(conn, run_id, fork_run_id)
    for item in snapshot["memory_evidence"]:
        await conn.execute(
            "INSERT INTO memory_evidence (run_id, memory_id, agent_id, "
            "event_id) VALUES (%s,%s,%s,%s)",
            (
                fork_run_id,
                item["memory_id"],
                item["agent_id"],
                item["event_id"],
            ),
        )
    for item in snapshot["memory_unpins"]:
        await conn.execute(
            "INSERT INTO memory_unpins (run_id, memory_id, agent_id, "
            "unpinned_tick) VALUES (%s,%s,%s,%s)",
            (
                fork_run_id,
                item["memory_id"],
                item["agent_id"],
                item["unpinned_tick"],
            ),
        )
    for item in snapshot["beliefs"]:
        await conn.execute(
            "INSERT INTO beliefs (run_id, agent_id, subject_id, predicate, "
            "value, confidence, evidence_memory_id, valid_from_tick, "
            "valid_until_tick, settles_memory_id) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                fork_run_id,
                item["agent_id"],
                item["subject_id"],
                item["predicate"],
                item["value"],
                item["confidence"],
                item["evidence_memory_id"],
                item["valid_from_tick"],
                item["valid_until_tick"],
                item["settles_memory_id"],
            ),
        )
    for item in snapshot["relationships"]:
        await conn.execute(
            "INSERT INTO relationships (run_id, agent_id, target_id, "
            "valid_from_tick, valid_until_tick, trust, affection, attraction, "
            "delta, affection_delta, attraction_delta, evidence_memory_id) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                fork_run_id,
                item["agent_id"],
                item["target_id"],
                item["valid_from_tick"],
                item["valid_until_tick"],
                item["trust"],
                item["affection"],
                item["attraction"],
                item["delta"],
                item["affection_delta"],
                item["attraction_delta"],
                item["evidence_memory_id"],
            ),
        )
    for item in snapshot["profiles"]:
        await conn.execute(
            "INSERT INTO agent_profiles (run_id, agent_id, valid_from_tick, "
            "valid_until_tick, openness, conscientiousness, extraversion, "
            "agreeableness, neuroticism) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                fork_run_id,
                item["agent_id"],
                item["valid_from_tick"],
                item["valid_until_tick"],
                item["openness"],
                item["conscientiousness"],
                item["extraversion"],
                item["agreeableness"],
                item["neuroticism"],
            ),
        )
    for item in snapshot["emotions"]:
        await conn.execute(
            "INSERT INTO emotion_states (run_id, agent_id, tick, ticks_per_day, "
            "appraisal, intensity, source_memory_id, valence, arousal) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                fork_run_id,
                item["agent_id"],
                item["tick"],
                item["ticks_per_day"],
                item["appraisal"],
                item["intensity"],
                item["source_memory_id"],
                item["valence"],
                item["arousal"],
            ),
        )
    for item in snapshot["reflection_sources"]:
        await conn.execute(
            "INSERT INTO reflection_sources (run_id, memory_id, agent_id, "
            "supporting_memory_id) VALUES (%s,%s,%s,%s)",
            (
                fork_run_id,
                item["memory_id"],
                item["agent_id"],
                item["supporting_memory_id"],
            ),
        )
    for item in snapshot["events"]:
        await conn.execute(
            "INSERT INTO run_events (run_id, seq, tick, event_id, kind, payload) "
            "VALUES (%s,%s,%s,%s,%s,%s)",
            (
                fork_run_id,
                item["seq"],
                item["tick"],
                item["event_id"],
                item["kind"],
                Jsonb(item["payload"]),
            ),
        )
    if rewritten:
        await conn.execute(
            "INSERT INTO checkpoints (run_id, tick, state_digest, snapshot) "
            "SELECT %s, tick, state_digest, snapshot FROM checkpoints "
            "WHERE run_id=%s AND tick < %s",
            (fork_run_id, run_id, tick),
        )
        await conn.execute(
            "INSERT INTO checkpoints (run_id, tick, state_digest, snapshot) "
            "VALUES (%s,%s,%s,%s)",
            (fork_run_id, tick, fork_digest, Jsonb(snapshot)),
        )
    else:
        await conn.execute(
            "INSERT INTO checkpoints (run_id, tick, state_digest, snapshot) "
            "SELECT %s, tick, state_digest, snapshot FROM checkpoints "
            "WHERE run_id=%s AND tick <= %s",
            (fork_run_id, run_id, tick),
        )
    await conn.execute(
        "INSERT INTO run_stream (run_id, seq, tick, kind, payload) "
        "SELECT %s, seq, tick, kind, payload FROM run_stream "
        "WHERE run_id=%s AND tick <= %s ORDER BY seq",
        (fork_run_id, run_id, tick),
    )
    if rewritten:
        await conn.execute(
            "UPDATE run_stream SET payload=%s WHERE run_id=%s AND seq = ("
            "SELECT MAX(seq) FROM run_stream "
            "WHERE run_id=%s AND kind='checkpoint' AND tick=%s)",
            (
                Jsonb({"tick": tick, "state_digest": fork_digest}),
                fork_run_id,
                fork_run_id,
                tick,
            ),
        )
    fork_row = await get_run_row(conn, fork_run_id)
    if fork_row is None:
        raise HTTPException(503)
    return run_view(fork_row, await get_run_agents(conn, fork_run_id))


@app.post("/runs/{run_id}/fork")
async def fork_run(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(ForkRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    if data.fork_run_id == run_id:
        raise HTTPException(409)
    if data.policy is not None:
        validate_fork_policy(data.policy)
    async with request.app.state.pool.connection() as conn, conn.transaction():
        parent = await fetch_one(
            conn,
            f"SELECT {RUN_COLUMNS} FROM runs WHERE run_id=%s FOR UPDATE",
            (run_id,),
        )
        if parent is None:
            raise HTTPException(404)
        return await create_fork_run(
            conn,
            parent,
            data.fork_run_id,
            data.tick,
            data.branch,
            policy=None if data.policy is None else data.policy.model_dump(),
        )


@app.post("/runs/{run_id}/interventions")
async def create_intervention(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(InterventionRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    if data.fork_run_id == run_id:
        raise HTTPException(409)
    if (data.event is None) == (data.events is None):
        raise HTTPException(422)
    raw_events: list[dict[str, Any]]
    if data.event is not None:
        raw_events = [data.event]
    else:
        raw_events = list(data.events or [])
    if not raw_events or len(raw_events) > 20:
        raise HTTPException(422)
    async with request.app.state.pool.connection() as conn, conn.transaction():
        parent = await fetch_one(
            conn,
            f"SELECT {RUN_COLUMNS} FROM runs WHERE run_id=%s FOR UPDATE",
            (run_id,),
        )
        if parent is None:
            raise HTTPException(404)
        scenario = load_scenario(parent[1])
        target_branch = data.branch if data.branch is not None else parent[2]
        if target_branch not in scenario["branches"]:
            raise HTTPException(422)
        scenario_ids = {str(item.get("id")) for item in scenario["events"]}
        scenario_ids.update(
            str(item.get("id")) for item in scenario["branches"][target_branch]
        )
        seen_ids: set[str] = set()
        for raw in raw_events:
            validate_scenario_event(raw, scenario, data.tick + 1, int(parent[5]))
            event_id = str(raw["id"])
            if event_id in scenario_ids or event_id in seen_ids:
                raise HTTPException(422)
            seen_ids.add(event_id)
            clash = await fetch_one(
                conn,
                "SELECT 1 FROM run_events WHERE run_id=%s AND event_id=%s",
                (run_id, event_id),
            )
            if clash is not None:
                raise HTTPException(422)
        augmented_events = []
        for index, raw in enumerate(raw_events):
            augmented = {
                **raw,
                "actor": data.actor,
                "origin": data.origin,
                "intervention_id": data.intervention_id,
                "source": "intervention",
            }
            augmented_events.append((int(raw["tick"]), index, augmented))
        augmented_events.sort(key=lambda item: (item[0], item[1]))
        stored_events = [item[2] for item in augmented_events]
        return await create_fork_run(
            conn,
            parent,
            data.fork_run_id,
            data.tick,
            data.branch,
            (data.intervention_id, data.actor, data.origin, stored_events),
        )


@app.post("/runs/{run_id}/benchmark")
async def run_benchmark(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(BenchmarkRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn:
        run_row = await get_run_row(conn, run_id)
        if run_row is None:
            raise HTTPException(404)
        if run_row[9] is not None:
            raise HTTPException(409)
        agents = await get_run_agents(conn, run_id)
        balances = [{"agent_id": row[0], "balance": int(row[1])} for row in agents]
        checkpoint = await fetch_one(
            conn,
            "SELECT state_digest FROM checkpoints WHERE run_id=%s AND tick=%s",
            (run_id, int(run_row[6])),
        )
        if checkpoint is None:
            raise HTTPException(409)
        event_row = await fetch_one(
            conn, "SELECT COUNT(*) FROM run_events WHERE run_id=%s", (run_id,)
        )
        stream_row = await fetch_one(
            conn, "SELECT COUNT(*) FROM run_stream WHERE run_id=%s", (run_id,)
        )
        return {
            "version": 1,
            "run_id": run_id,
            "scenario": run_row[1],
            "branch": run_row[2],
            "seed": run_row[3],
            "ticks_per_day": run_row[4],
            "last_tick": run_row[5],
            "current_tick": run_row[6],
            "completed": run_row[6] == run_row[5],
            "eligible": True,
            "excluded_reason": None,
            "final_digest": checkpoint[0],
            "total_balance": sum(item["balance"] for item in balances),
            "balances": balances,
            "event_count": int(event_row[0]) if event_row else 0,
            "stream_entries": int(stream_row[0]) if stream_row else 0,
        }


# Model providers, cassettes and structured responses — Phase 7 -----------


MODEL_SYSTEM_TEXT = (
    "You are an Anga resident. Answer using only your own memories and beliefs. "
    "Return JSON with keys action, text, loan_belief, evidence_memory_ids. "
    "action is say or wait; loan_belief is unknown, open, overdue or paid; "
    "evidence_memory_ids must be IDs from the provided memories."
)


# Sent instead when the run limits the context (docs/models.md).
LIMITED_SYSTEM_TEXT = (
    "You are an Anga resident. Answer using only your own memories and beliefs, "
    "in the language of the question. Read every memory before answering: an old "
    "one is as good as a recent one. Only when two memories give different values "
    "for the same thing, such as a home, a job or a debt, the one with the "
    "smaller days_ago is true now. days_ago is how many days ago it happened: 0 "
    "is today, 1 is yesterday. times is how many times the same thing happened; "
    "without it, it happened once. Say that number when asked how often or how "
    "many times. A memory that is a question is something you were asked, not "
    "something that happened. Return JSON with keys action, text, loan_belief, "
    "evidence_memory_ids. action is say or wait; loan_belief is open, overdue or "
    "paid only when the question is about a loan or debt, otherwise unknown; "
    "evidence_memory_ids lists only the memories that support your answer, by "
    "their IDs. outdated true means that a later memory replaced it: it is no "
    "longer true now, so use it only when asked about the past."
)


def env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except ValueError:
        value = default
    return max(minimum, min(maximum, value))


def model_timeout() -> float:
    try:
        value = float(os.environ.get("ANGA_MODEL_TIMEOUT_SECONDS", "10"))
    except ValueError:
        value = 10.0
    return max(0.1, min(120.0, value))


def local_policy_output(context: dict[str, Any]) -> dict[str, Any]:
    belief = context["loan_belief"]
    subject = context["subject_id"]
    if belief is None:
        return {
            "action": "wait",
            "text": "",
            "loan_belief": "unknown",
            "evidence_memory_ids": [],
        }
    value = belief["value"]
    evidence = [belief["evidence_memory_id"]]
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


def validate_generated_output(
    value: Any, allowed_memory_ids: set[str]
) -> dict[str, Any]:
    try:
        parsed = GeneratedModelResponse.model_validate(value)
    except ValidationError:
        raise HTTPException(502) from None
    if parsed.action == "say" and not parsed.text.strip():
        raise HTTPException(502)
    for memory_id in parsed.evidence_memory_ids:
        if memory_id not in allowed_memory_ids:
            raise HTTPException(502)
    return parsed.model_dump()


async def build_model_context(conn, data: ModelRespondRequest) -> dict[str, Any]:
    belief_row = await fetch_one(
        conn,
        BELIEF_SELECT + "WHERE b.run_id=%s AND b.agent_id=%s AND b.subject_id=%s "
        "AND b.predicate='loan_status' AND b.valid_from_tick <= %s "
        "AND (b.valid_until_tick IS NULL OR b.valid_until_tick > %s) "
        "ORDER BY b.valid_from_tick DESC LIMIT 1",
        (
            data.run_id,
            data.agent_id,
            data.subject_id,
            data.tick,
            data.tick,
        ),
    )
    loan_belief = None
    if belief_row is not None:
        loan_belief = {
            "predicate": "loan_status",
            "value": belief_row[2],
            "confidence": float(belief_row[3]),
            "evidence_memory_id": belief_row[4],
            "evidence_source": belief_row[8],
        }
    emotion_row = await fetch_emotion_at_or_before(
        conn, data.run_id, data.agent_id, data.tick
    )
    emotion = None
    if emotion_row is not None:
        elapsed_days = (data.tick - emotion_row[0]) / float(emotion_row[1])
        decay = 2.0 ** (-elapsed_days / 3.0)
        valence = round6(float(emotion_row[5]) * decay)
        arousal = round6(float(emotion_row[6]) * decay)
        emotion = {
            "valence": valence,
            "arousal": arousal,
            "label": emotion_label(valence, arousal),
            "last_appraisal_tick": emotion_row[0],
            "last_appraisal": emotion_row[2],
            "source_memory_id": emotion_row[4],
        }
    relationship_row = await fetch_relationship_at(
        conn, data.run_id, data.agent_id, data.subject_id, data.tick
    )
    relationship = None
    if relationship_row is not None:
        relationship = {
            "target_id": relationship_row[0],
            "trust": float(relationship_row[1]),
            "affection": float(relationship_row[2]),
            "attraction": float(relationship_row[3]),
        }
    evidence = await evidence_map(conn, data.run_id, data.agent_id)
    memory_rows = await fetch_all(
        conn,
        "SELECT memory_id, agent_id, kind, text, source, importance, affect, "
        "created_tick, pinned, retired_tick, last_used_tick, embedding_model "
        "FROM memories WHERE run_id=%s AND agent_id=%s AND created_tick <= %s "
        "AND (retired_tick IS NULL OR retired_tick > %s) ORDER BY memory_id",
        (data.run_id, data.agent_id, data.tick, data.tick),
    )
    memories = [
        {
            "memory_id": row[0],
            "kind": row[2],
            "source": row[4],
            "text": row[3],
            "evidence": evidence.get(row[0], []),
            "created_tick": row[7],
            "pinned": bool(row[8]),
        }
        for row in memory_rows
    ]
    return {
        "agent_id": data.agent_id,
        "tick": data.tick,
        "to": data.to,
        "subject_id": data.subject_id,
        "prompt": data.prompt,
        "loan_belief": loan_belief,
        "emotion": emotion,
        "relationship": relationship,
        "memories": memories,
    }


def model_context_prompt(
    data: ModelRespondRequest, context: dict[str, Any]
) -> tuple[str, str]:
    context_text = json.dumps(
        context, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    user_text = (
        f"Question from {data.to} to {data.agent_id} at tick {data.tick} "
        f"about {data.subject_id}: {data.prompt}\nContext: {context_text}"
    )
    limited = "memories_omitted" in context
    return LIMITED_SYSTEM_TEXT if limited else MODEL_SYSTEM_TEXT, user_text


async def call_langchain_once(
    provider: str,
    model_name: str,
    system_text: str,
    user_text: str,
) -> tuple[str, dict[str, int]] | None:
    """One provider attempt; None on a timeout, transport or provider error.

    Retries and their 50 ms pause live in ``model_budget.call_with_budget``,
    which charges every attempt to the run's budgets.
    """
    timeout = model_timeout()
    max_tokens = env_int("ANGA_MODEL_MAX_OUTPUT_TOKENS", 512, 1, 4096)
    if provider == "openai-compatible":
        base_url = os.environ.get("ANGA_OPENAI_BASE_URL", "https://api.openai.com/v1")
        api_key = os.environ.get("ANGA_OPENAI_API_KEY", "unused") or "unused"
    elif provider == "ollama":
        base_url = (
            os.environ.get("ANGA_OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
            + "/v1"
        )
        api_key = os.environ.get("ANGA_OLLAMA_API_KEY", "ollama") or "ollama"
    else:
        raise HTTPException(422)
    try:
        chat = ChatOpenAI(
            model=model_name,
            base_url=base_url,
            api_key=api_key,
            temperature=0,
            max_tokens=max_tokens,
            timeout=timeout,
            max_retries=0,
        )
        result = await chat.ainvoke(
            [
                SystemMessage(content=system_text),
                HumanMessage(content=user_text),
            ]
        )
        content = result.content
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict) and "text" in item:
                    parts.append(str(item["text"]))
                else:
                    parts.append(str(item))
            content_text = "".join(parts)
        else:
            content_text = str(content)
        usage = getattr(result, "usage_metadata", None) or {}
        return content_text, {
            "input_tokens": int(usage.get("input_tokens", 0) or 0),
            "output_tokens": int(usage.get("output_tokens", 0) or 0),
        }
    except OpenAIError, httpx.HTTPError, OSError, TimeoutError, ValueError:
        return None


def model_response_envelope(
    data: ModelRespondRequest,
    digest: str,
    from_cassette: bool,
    output: dict[str, Any],
    usage: dict[str, Any],
    context_use: dict[str, Any] | None = None,
) -> dict[str, Any]:
    envelope = {
        "version": 1,
        "run_id": data.run_id,
        "agent_id": data.agent_id,
        "tick": data.tick,
        "provider": data.provider,
        "model": data.model,
        "mode": data.mode,
        "cassette_id": data.cassette_id,
        "request_digest": digest,
        "from_cassette": from_cassette,
        "response": output,
        "usage": {
            "input_tokens": int(usage.get("input_tokens", 0)),
            "output_tokens": int(usage.get("output_tokens", 0)),
        },
    }
    if context_use is not None:
        envelope["context"] = context_use
    return envelope


def validate_model_configuration(
    provider: str, model: str, mode: str, cassette_id: str | None
) -> None:
    if provider == "local-policy-v1":
        if model != "local-policy-v1":
            raise HTTPException(422)
    elif model == "local-policy-v1":
        raise HTTPException(422)
    if mode == "live":
        if cassette_id is not None:
            raise HTTPException(422)
    elif cassette_id is None:
        raise HTTPException(422)


async def log_model_call(
    conn,
    run_id: str,
    agent_id: str,
    tick: int,
    provider: str,
    model: str,
    mode: str,
    cassette_id: str | None,
    digest: str,
    from_cassette: bool,
    usage: dict[str, Any],
) -> None:
    await conn.execute(
        "INSERT INTO model_calls (run_id, agent_id, tick, provider, model, mode, "
        "cassette_id, request_digest, from_cassette, input_tokens, output_tokens) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (
            run_id,
            agent_id,
            tick,
            provider,
            model,
            mode,
            cassette_id,
            digest,
            from_cassette,
            int(usage.get("input_tokens", 0)),
            int(usage.get("output_tokens", 0)),
        ),
    )


async def invoke_model_with_conn(
    conn,
    run_id: str,
    agent_id: str,
    tick: int,
    to: str,
    subject_id: str,
    prompt: str,
    provider: str,
    model: str,
    mode: str,
    cassette_id: str | None,
) -> dict[str, Any]:
    validate_model_configuration(provider, model, mode, cassette_id)
    data = ModelRespondRequest(
        version=1,
        run_id=run_id,
        agent_id=agent_id,
        tick=tick,
        to=to,
        subject_id=subject_id,
        prompt=prompt,
        provider=cast(
            Literal["local-policy-v1", "openai-compatible", "ollama"], provider
        ),
        model=model,
        mode=cast(Literal["live", "record", "replay"], mode),
        cassette_id=cassette_id,
    )
    run_row = await get_run_row(conn, run_id)
    if run_row is None:
        raise HTTPException(404)
    if data.tick > run_row[6]:
        raise HTTPException(409)
    known_agents = {row[0] for row in await get_run_agents(conn, run_id)}
    if (
        data.agent_id not in known_agents
        or data.to not in known_agents
        or data.subject_id not in known_agents
    ):
        raise HTTPException(404)
    context = await build_model_context(conn, data)
    context_use = await context_budget.apply(conn, data, context, int(run_row[4]))
    allowed_memory_ids = {item["memory_id"] for item in context["memories"]}
    system_text, user_text = model_context_prompt(data, context)
    digest = state_digest(
        {
            "task": "respond",
            "provider": data.provider,
            "model": data.model,
            "system": system_text,
            "user": user_text,
        }
    )
    if data.mode == "replay":
        cassette = await fetch_one(
            conn,
            "SELECT provider, model, response, usage FROM model_cassettes "
            "WHERE cassette_id=%s AND request_digest=%s",
            (data.cassette_id, digest),
        )
        if cassette is None:
            raise HTTPException(404)
        if cassette[0] != data.provider or cassette[1] != data.model:
            raise HTTPException(409)
        output = validate_generated_output(cassette[2], allowed_memory_ids)
        usage = cassette[3]
        await log_model_call(
            conn,
            data.run_id,
            data.agent_id,
            data.tick,
            data.provider,
            data.model,
            data.mode,
            data.cassette_id,
            digest,
            True,
            usage,
        )
        return model_response_envelope(data, digest, True, output, usage, context_use)
    usage: dict[str, Any]
    if data.provider == "local-policy-v1":
        output = validate_generated_output(
            local_policy_output(context), allowed_memory_ids
        )
        usage = {"input_tokens": 0, "output_tokens": 0}
    else:
        status, result = await model_budget.call_with_budget(
            os.environ["ANGA_DB_URL"],
            data.run_id,
            data.agent_id,
            data.provider,
            data.model,
            env_int("ANGA_MODEL_MAX_RETRIES", 1, 0, 5) + 1,
            lambda: call_langchain_once(
                data.provider, data.model, system_text, user_text
            ),
        )
        if status == model_budget.EXHAUSTED:
            # No provider call, no cassette, no model_calls row.
            envelope = model_response_envelope(
                data,
                digest,
                False,
                dict(model_budget.EXHAUSTED_OUTPUT),
                {"input_tokens": 0, "output_tokens": 0},
            )
            envelope["budget_exhausted"] = True
            return envelope
        if result is None:
            raise HTTPException(502)
        content_text, usage = result
        try:
            raw_output = json.loads(content_text)
        except ValueError:
            raise HTTPException(502) from None
        output = validate_generated_output(raw_output, allowed_memory_ids)
    if data.mode == "record":
        await conn.execute(
            "INSERT INTO model_cassettes (cassette_id, request_digest, provider, "
            "model, response, usage) VALUES (%s,%s,%s,%s,%s,%s) "
            "ON CONFLICT (cassette_id, request_digest) DO UPDATE SET "
            "provider=EXCLUDED.provider, model=EXCLUDED.model, "
            "response=EXCLUDED.response, usage=EXCLUDED.usage",
            (
                data.cassette_id,
                digest,
                data.provider,
                data.model,
                Jsonb(output),
                Jsonb(usage),
            ),
        )
    await log_model_call(
        conn,
        data.run_id,
        data.agent_id,
        data.tick,
        data.provider,
        data.model,
        data.mode,
        data.cassette_id,
        digest,
        False,
        usage,
    )
    return model_response_envelope(data, digest, False, output, usage, context_use)


async def invoke_model_provider(
    pool,
    run_id: str,
    agent_id: str,
    tick: int,
    to: str,
    subject_id: str,
    prompt: str,
    provider: str,
    model: str,
    mode: str,
    cassette_id: str | None,
) -> dict[str, Any]:
    async with pool.connection() as conn, conn.transaction():
        envelope = await invoke_model_with_conn(
            conn,
            run_id,
            agent_id,
            tick,
            to,
            subject_id,
            prompt,
            provider,
            model,
            mode,
            cassette_id,
        )
    if envelope.get("budget_exhausted"):
        raise HTTPException(429)
    return envelope


@app.post("/runs/{run_id}/agents/{agent_id}/respond")
async def model_respond(run_id: str, agent_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(ModelRespondRequest, payload)
    if data.run_id != run_id or data.agent_id != agent_id:
        raise HTTPException(409)
    validate_model_configuration(data.provider, data.model, data.mode, data.cassette_id)
    return await invoke_model_provider(
        request.app.state.pool,
        data.run_id,
        data.agent_id,
        data.tick,
        data.to,
        data.subject_id,
        data.prompt,
        data.provider,
        data.model,
        data.mode,
        data.cassette_id,
    )


def model_profile_view(run_id: str, agent_id: str, row) -> dict[str, Any]:
    return {
        "version": 1,
        "run_id": run_id,
        "agent_id": agent_id,
        "provider": row[0],
        "model": row[1],
        "mode": row[2],
        "cassette_id": row[3],
        "updated_tick": row[4],
    }


@app.post("/runs/{run_id}/agents/{agent_id}/model-profile")
async def set_model_profile(run_id: str, agent_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(ModelProfileSetRequest, payload)
    if data.run_id != run_id or data.agent_id != agent_id:
        raise HTTPException(409)
    validate_model_configuration(data.provider, data.model, data.mode, data.cassette_id)
    async with request.app.state.pool.connection() as conn, conn.transaction():
        run_row = await get_run_row(conn, run_id)
        if run_row is None:
            raise HTTPException(404)
        agent_row = await fetch_one(
            conn,
            "SELECT 1 FROM run_agents WHERE run_id=%s AND agent_id=%s",
            (run_id, agent_id),
        )
        if agent_row is None:
            raise HTTPException(404)
        existing = await fetch_one(
            conn,
            "SELECT provider, model, mode, cassette_id, updated_tick "
            "FROM agent_model_profiles WHERE run_id=%s AND agent_id=%s",
            (run_id, agent_id),
        )
        if existing is not None and (
            existing[0] == data.provider
            and existing[1] == data.model
            and existing[2] == data.mode
            and existing[3] == data.cassette_id
        ):
            return model_profile_view(run_id, agent_id, existing)
        cursor = await conn.execute(
            "INSERT INTO agent_model_profiles (run_id, agent_id, provider, model, "
            "mode, cassette_id, updated_tick) VALUES (%s,%s,%s,%s,%s,%s,%s) "
            "ON CONFLICT (run_id, agent_id) DO UPDATE SET "
            "provider=EXCLUDED.provider, model=EXCLUDED.model, "
            "mode=EXCLUDED.mode, cassette_id=EXCLUDED.cassette_id, "
            "updated_tick=EXCLUDED.updated_tick "
            "RETURNING provider, model, mode, cassette_id, updated_tick",
            (
                run_id,
                agent_id,
                data.provider,
                data.model,
                data.mode,
                data.cassette_id,
                run_row[6],
            ),
        )
        row = await cursor.fetchone()
        if row is None:
            raise HTTPException(503)
        return model_profile_view(run_id, agent_id, row)


@app.post("/runs/{run_id}/agents/{agent_id}/model-profile/query")
async def query_model_profile(run_id: str, agent_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(ModelProfileQueryRequest, payload)
    if data.run_id != run_id or data.agent_id != agent_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn:
        run_row = await get_run_row(conn, run_id)
        if run_row is None:
            raise HTTPException(404)
        agent_row = await fetch_one(
            conn,
            "SELECT 1 FROM run_agents WHERE run_id=%s AND agent_id=%s",
            (run_id, agent_id),
        )
        if agent_row is None:
            raise HTTPException(404)
        row = await fetch_one(
            conn,
            "SELECT provider, model, mode, cassette_id, updated_tick "
            "FROM agent_model_profiles WHERE run_id=%s AND agent_id=%s",
            (run_id, agent_id),
        )
    return {
        "version": 1,
        "run_id": run_id,
        "agent_id": agent_id,
        "profile": model_profile_view(run_id, agent_id, row) if row else None,
    }


@app.post("/runs/{run_id}/agents/{agent_id}/reply")
async def model_reply(run_id: str, agent_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(ModelReplyRequest, payload)
    if data.run_id != run_id or data.agent_id != agent_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn:
        profile = await fetch_one(
            conn,
            "SELECT provider, model, mode, cassette_id "
            "FROM agent_model_profiles WHERE run_id=%s AND agent_id=%s",
            (run_id, agent_id),
        )
    if profile is None:
        provider, model, mode, cassette_id = (
            "local-policy-v1",
            "local-policy-v1",
            "live",
            None,
        )
    else:
        provider, model, mode, cassette_id = (
            profile[0],
            profile[1],
            profile[2],
            profile[3],
        )
    return await invoke_model_provider(
        request.app.state.pool,
        data.run_id,
        data.agent_id,
        data.tick,
        data.to,
        data.subject_id,
        data.prompt,
        provider,
        model,
        mode,
        cassette_id,
    )


@app.post("/runs/{run_id}/models/usage")
async def query_model_usage(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(RunStateRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn:
        run_row = await get_run_row(conn, run_id)
        if run_row is None:
            raise HTTPException(404)
        row = await fetch_one(
            conn,
            "SELECT COUNT(*), "
            "COALESCE(SUM(CASE WHEN from_cassette THEN 1 ELSE 0 END), 0), "
            "COALESCE(SUM(CASE WHEN from_cassette THEN 0 ELSE 1 END), 0), "
            "COALESCE(SUM(input_tokens), 0), "
            "COALESCE(SUM(output_tokens), 0) "
            "FROM model_calls WHERE run_id=%s",
            (run_id,),
        )
    if row is None:
        raise HTTPException(503)
    return {
        "version": 1,
        "run_id": run_id,
        "calls": int(row[0]),
        "replayed_calls": int(row[1]),
        "provider_calls": int(row[2]),
        "input_tokens": int(row[3]),
        "output_tokens": int(row[4]),
    }


@app.post("/runs/{run_id}/models/budget")
async def set_model_budget(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(ModelBudgetSetRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn, conn.transaction():
        if await get_run_row(conn, run_id) is None:
            raise HTTPException(404)
        status = await model_budget.set_budget(
            conn, run_id, data.agent_id, data.call_limit, data.token_limit
        )
        if status:
            raise HTTPException(status)
    return {
        "version": 1,
        "run_id": run_id,
        "agent_id": data.agent_id,
        "call_limit": data.call_limit,
        "token_limit": data.token_limit,
    }


@app.post("/runs/{run_id}/models/context")
async def set_model_context(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(ModelContextSetRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn, conn.transaction():
        if await get_run_row(conn, run_id) is None:
            raise HTTPException(404)
        await context_budget.set_limit(conn, run_id, data.token_limit)
    return {"version": 1, "run_id": run_id, "token_limit": data.token_limit}


@app.post("/runs/{run_id}/models/accounting")
async def query_model_accounting(run_id: str, request: Request):
    payload = await read_json(request)
    data = parse_model(ModelAccountingRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    keys = [(item.provider, item.model) for item in data.prices]
    if len(set(keys)) != len(keys):
        raise HTTPException(422)
    async with request.app.state.pool.connection() as conn:
        run_row = await get_run_row(conn, run_id)
        if run_row is None:
            raise HTTPException(404)
        view = await model_budget.accounting(
            conn, run_id, run_row[6], [item.model_dump() for item in data.prices]
        )
        view["context_token_limit"] = await context_budget.load_limit(conn, run_id)
        return view


def main() -> None:
    import sys

    if sys.argv[1:] == ["init-db"]:
        from .schema import init_db_main

        init_db_main()
        return
    if sys.argv[1:2] in (["export"], ["import"]):
        from .portable import main as portable_main

        portable_main(sys.argv[1:])
        return
    uvicorn.run(
        app,
        host=os.environ.get("ANGA_HOST", "127.0.0.1"),
        port=int(os.environ.get("ANGA_PORT", "8101")),
    )
