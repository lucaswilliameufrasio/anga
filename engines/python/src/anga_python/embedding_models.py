"""Optional semantic embedding models beside `local-hash-v1` (docs/memory.md).

A run chooses its embedding model once, at creation; forks inherit it. The
default `local-hash-v1` keeps its vector in `memories.embedding`. Any other
model calls an OpenAI-compatible `/embeddings` endpoint, quantizes the floats
to integers with `quantize`, and stores the vector in `memory_embeddings`.
`record` and `replay` modes keep quantized vectors in `embedding_cassettes`
keyed by a content digest, so a replayed run makes no HTTP call. The Rust
engine mirrors this module in engines/rust/src/embedding_models.rs.
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import os
from typing import Any, Literal

import httpx
from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

import anga_python as core

from .embedding import DIMENSION, EMBEDDING_MODEL, embed, vector_literal

LEXICAL: dict[str, Any] = {
    "provider": EMBEDDING_MODEL,
    "model": EMBEDDING_MODEL,
    "dimension": DIMENSION,
    "mode": "live",
    "cassette_id": None,
}
# Quantization: q = sign(f) * floor(|f| * SCALE + 0.5) in binary64, clamped
# to +-LIMIT so every stored integer is exact in pgvector's float4.
SCALE = 1_000_000.0
LIMIT = 16_777_216
# Most texts sent in one provider request.
BATCH = 64
CONFIG_KEYS = ("provider", "model", "dimension", "mode", "cassette_id")


class EmbeddingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    provider: Literal["local-hash-v1", "openai-compatible", "ollama"]
    model: str
    dimension: int = Field(ge=1, le=4096)
    mode: Literal["live", "record", "replay"] = "live"
    cassette_id: str | None = None

    @field_validator("model")
    @classmethod
    def validate_model(cls, value: str) -> str:
        return core.check_id(value)

    @field_validator("cassette_id")
    @classmethod
    def validate_cassette(cls, value: str | None) -> str | None:
        return None if value is None else core.check_id(value)


class BackfillRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    version: int = Field(ge=1, le=1)
    run_id: str
    embedding: EmbeddingConfig
    limit: int = Field(default=BATCH, ge=1, le=1000)

    @field_validator("run_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        return core.check_id(value)


# Pure rules ------------------------------------------------------------------


def config_dict(config: EmbeddingConfig | None) -> dict[str, Any]:
    """Validated configuration as a plain dict; None means local-hash-v1."""
    if config is None:
        return dict(LEXICAL)
    value = config.model_dump()
    if value["provider"] == EMBEDDING_MODEL:
        if value != LEXICAL:
            raise HTTPException(422)
    elif value["model"] == EMBEDDING_MODEL:
        raise HTTPException(422)
    if (value["mode"] == "live") != (value["cassette_id"] is None):
        raise HTTPException(422)
    return value


def model_key(config: dict[str, Any]) -> str:
    """Stored model name: one key per vector space."""
    if config["provider"] == EMBEDDING_MODEL:
        return EMBEDDING_MODEL
    return f"{config['provider']}:{config['model']}:{config['dimension']}"


def is_lexical(config: dict[str, Any]) -> bool:
    return config["provider"] == EMBEDDING_MODEL


def quantize(value: float) -> int:
    # Clamp before flooring: a huge finite float overflows to infinity here.
    magnitude = math.floor(min(abs(value) * SCALE + 0.5, LIMIT))
    return -magnitude if value < 0 else magnitude


def quantize_vector(values: Any, dimension: int) -> list[int] | None:
    """Provider floats as integers, or None when the vector is malformed."""
    if not isinstance(values, list) or len(values) != dimension:
        return None
    result = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        try:
            number = float(value)
        except OverflowError:
            return None
        if not math.isfinite(number):
            return None
        result.append(quantize(number))
    if not any(result):
        result[0] = 1
    return result


def request_digest(config: dict[str, Any], text: str) -> str:
    """Content digest of one embedding request (Phase 6 canonical bytes)."""
    payload = {
        "task": "embed",
        "provider": config["provider"],
        "model": config["model"],
        "dimension": config["dimension"],
        "text": text,
    }
    return hashlib.sha256(core.canonical_bytes(payload)).hexdigest()


# Provider ------------------------------------------------------------------


def provider_endpoint(provider: str) -> tuple[str, str]:
    """Base URL and key, with the same environment as the chat providers."""
    if provider == "openai-compatible":
        base = os.environ.get("ANGA_OPENAI_BASE_URL", "https://api.openai.com/v1")
        key = os.environ.get("ANGA_OPENAI_API_KEY", "unused") or "unused"
        return base.rstrip("/"), key
    base = os.environ.get("ANGA_OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    key = os.environ.get("ANGA_OLLAMA_API_KEY", "ollama") or "ollama"
    return base.rstrip("/") + "/v1", key


def parse_provider_response(
    payload: Any, count: int, dimension: int
) -> list[list[int]] | None:
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        return None
    items = payload["data"]
    if len(items) != count:
        return None
    vectors: list[list[int] | None] = [None] * count
    for position, item in enumerate(items):
        if not isinstance(item, dict):
            return None
        index = item.get("index", position)
        if isinstance(index, bool) or not isinstance(index, int):
            return None
        if not 0 <= index < count or vectors[index] is not None:
            return None
        vectors[index] = quantize_vector(item.get("embedding"), dimension)
        if vectors[index] is None:
            return None
    return [vector for vector in vectors if vector is not None]


async def call_provider(config: dict[str, Any], texts: list[str]) -> list[list[int]]:
    """One `/embeddings` request with the chat timeout and retry conventions.

    The request goes through httpx rather than LangChain's OpenAIEmbeddings:
    that client tokenizes inputs with tiktoken and asks for base64 float32
    vectors, while parity with Rust needs the decimal floats of the reply.
    """
    base_url, api_key = provider_endpoint(config["provider"])
    timeout = core.model_timeout()
    retries = core.env_int("ANGA_MODEL_MAX_RETRIES", 1, 0, 5)
    body = {"model": config["model"], "input": texts, "encoding_format": "float"}
    headers = {"Authorization": f"Bearer {api_key}"}
    for attempt in range(retries + 1):
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(
                    base_url + "/embeddings", json=body, headers=headers
                )
            if response.status_code == 200:
                vectors = parse_provider_response(
                    response.json(), len(texts), config["dimension"]
                )
                if vectors is not None:
                    return vectors
        except httpx.HTTPError, OSError, ValueError:
            pass
        if attempt < retries:
            await asyncio.sleep(0.05)
    raise HTTPException(502)


async def embed_texts(
    conn, config: dict[str, Any], texts: list[str]
) -> list[list[int]]:
    """Vectors for `texts` in order: lexical, cassette or provider."""
    if is_lexical(config):
        vectors = []
        for text in texts:
            vector = embed(text)
            if vector is None:
                raise HTTPException(422)
            vectors.append(vector)
        return vectors
    unique = sorted(set(texts))
    found: dict[str, list[int]] = {}
    key = model_key(config)
    if config["mode"] != "live":
        digests = {text: request_digest(config, text) for text in unique}
        rows = await core.fetch_all(
            conn,
            "SELECT request_digest, embedding_model, dimension, vector "
            "FROM embedding_cassettes WHERE cassette_id=%s AND request_digest = ANY(%s)",
            (config["cassette_id"], list(digests.values())),
        )
        stored = {row[0]: row for row in rows}
        for text, digest in digests.items():
            row = stored.get(digest)
            if row is None:
                continue
            if row[1] != key or row[2] != config["dimension"]:
                raise HTTPException(409)
            found[text] = [int(value) for value in row[3]]
    missing = [text for text in unique if text not in found]
    if missing and config["mode"] == "replay":
        raise HTTPException(404)
    for start in range(0, len(missing), BATCH):
        chunk = missing[start : start + BATCH]
        vectors = await call_provider(config, chunk)
        for text, vector in zip(chunk, vectors, strict=True):
            found[text] = vector
        if config["mode"] == "record":
            async with conn.transaction():
                for text, vector in zip(chunk, vectors, strict=True):
                    await conn.execute(
                        "INSERT INTO embedding_cassettes (cassette_id, request_digest, "
                        "embedding_model, dimension, vector) VALUES (%s,%s,%s,%s,%s) "
                        "ON CONFLICT (cassette_id, request_digest) DO NOTHING",
                        (
                            config["cassette_id"],
                            request_digest(config, text),
                            key,
                            config["dimension"],
                            vector,
                        ),
                    )
    return [found[text] for text in texts]


# Persistence ---------------------------------------------------------------


CONFIG_COLUMNS = "provider, model, dimension, mode, cassette_id"


def row_config(row) -> dict[str, Any]:
    return dict(zip(CONFIG_KEYS, row[:5], strict=True))


async def run_config(conn, run_id: str) -> dict[str, Any]:
    """The run's primary model; no row means local-hash-v1."""
    row = await core.fetch_one(
        conn,
        f"SELECT {CONFIG_COLUMNS} FROM run_embedding_models "
        "WHERE run_id=%s AND is_primary",
        (run_id,),
    )
    return dict(LEXICAL) if row is None else row_config(row)


async def retrieval_config(conn, run_id: str, key: str | None) -> dict[str, Any]:
    """Primary model, or a model registered for the run; 404 otherwise."""
    primary = await run_config(conn, run_id)
    if key is None or key == model_key(primary):
        return primary
    row = await core.fetch_one(
        conn,
        f"SELECT {CONFIG_COLUMNS} FROM run_embedding_models "
        "WHERE run_id=%s AND embedding_model=%s",
        (run_id, key),
    )
    if row is None:
        raise HTTPException(404)
    return row_config(row)


async def register_primary(conn, run_id: str, config: dict[str, Any]) -> None:
    if is_lexical(config):
        return
    await conn.execute(
        "INSERT INTO run_embedding_models (run_id, embedding_model, provider, model, "
        "dimension, mode, cassette_id, is_primary) VALUES (%s,%s,%s,%s,%s,%s,%s,TRUE)",
        (run_id, model_key(config), *(config[key] for key in CONFIG_KEYS)),
    )


async def same_primary(conn, run_id: str, config: dict[str, Any]) -> bool:
    return await run_config(conn, run_id) == config


async def creation_vector(conn, run_id: str, text: str) -> tuple[str, str | None]:
    """Model key and lexical vector literal for a new memory of the run.

    A semantic run gets no literal: its vector is written by `flush_pending`
    or `store_vector`. Text the lexical model rejects is a 422 only in
    lexical runs.
    """
    config = await run_config(conn, run_id)
    if not is_lexical(config):
        return model_key(config), None
    vector = embed(text)
    if vector is None:
        raise HTTPException(422)
    return EMBEDDING_MODEL, vector_literal(vector)


async def accepts_text(conn, run_id: str, text: str) -> bool:
    config = await run_config(conn, run_id)
    return not is_lexical(config) or embed(text) is not None


async def store_vector(
    conn, run_id: str, memory_id: str, config: dict[str, Any], vector: list[int]
) -> None:
    await conn.execute(
        "INSERT INTO memory_embeddings (run_id, memory_id, embedding_model, "
        "dimension, embedding) VALUES (%s,%s,%s,%s,%s::vector) "
        "ON CONFLICT (run_id, memory_id, embedding_model) DO NOTHING",
        (
            run_id,
            memory_id,
            model_key(config),
            config["dimension"],
            vector_literal(vector),
        ),
    )


MISSING_VECTOR = (
    "NOT EXISTS (SELECT 1 FROM memory_embeddings AS e WHERE e.run_id=m.run_id "
    "AND e.memory_id=m.memory_id AND e.embedding_model=%s) "
    "AND NOT (m.embedding_model=%s AND m.embedding IS NOT NULL)"
)


async def pending_memories(conn, run_id: str, key: str) -> list[tuple[str, str]]:
    rows = await core.fetch_all(
        conn,
        f"SELECT m.memory_id, m.text FROM memories AS m WHERE m.run_id=%s AND {MISSING_VECTOR} "
        "ORDER BY m.memory_id",
        (run_id, key, key),
    )
    return [(row[0], row[1]) for row in rows]


async def flush_pending(conn, run_id: str) -> None:
    """Embed, in batches, every memory of a semantic run that has no vector.

    Called at the end of each tick and command, inside their transaction: a
    provider failure aborts the whole tick, so no memory is left half written.
    """
    config = await run_config(conn, run_id)
    if is_lexical(config):
        return
    pending = await pending_memories(conn, run_id, model_key(config))
    if not pending:
        return
    vectors = await embed_texts(conn, config, [text for _, text in pending])
    for (memory_id, _), vector in zip(pending, vectors, strict=True):
        await store_vector(conn, run_id, memory_id, config, vector)


async def missing_for_retrieval(
    conn, run_id: str, agent_id: str, tick: int, key: str
) -> int:
    """Active memories of the agent at `tick` with no vector for `key`."""
    row = await core.fetch_one(
        conn,
        "SELECT count(*) FROM memories AS m WHERE m.run_id=%s AND m.agent_id=%s "
        "AND m.created_tick <= %s AND (m.retired_tick IS NULL OR m.retired_tick > %s) "
        f"AND {MISSING_VECTOR}",
        (run_id, agent_id, tick, tick, key, key),
    )
    return int(row[0]) if row else 0


async def copy_for_fork(conn, parent_id: str, fork_id: str) -> None:
    """Forks inherit the parent's models and the vectors of copied memories."""
    await conn.execute(
        "INSERT INTO run_embedding_models (run_id, embedding_model, provider, model, "
        "dimension, mode, cassette_id, is_primary) SELECT %s, embedding_model, provider, "
        "model, dimension, mode, cassette_id, is_primary FROM run_embedding_models "
        "WHERE run_id=%s",
        (fork_id, parent_id),
    )
    await conn.execute(
        "INSERT INTO memory_embeddings (run_id, memory_id, embedding_model, dimension, "
        "embedding) SELECT %s, e.memory_id, e.embedding_model, e.dimension, e.embedding "
        "FROM memory_embeddings AS e JOIN memories AS m "
        "ON m.run_id=%s AND m.memory_id=e.memory_id WHERE e.run_id=%s",
        (fork_id, fork_id, parent_id),
    )


# Endpoints -----------------------------------------------------------------


async def coverage(conn, run_id: str, config: dict[str, Any], primary: bool):
    key = model_key(config)
    total = await core.fetch_one(
        conn, "SELECT count(*) FROM memories WHERE run_id=%s", (run_id,)
    )
    missing = await core.fetch_one(
        conn,
        f"SELECT count(*) FROM memories AS m WHERE m.run_id=%s AND {MISSING_VECTOR}",
        (run_id, key, key),
    )
    memories = int(total[0]) if total else 0
    absent = int(missing[0]) if missing else 0
    return {
        "embedding_model": key,
        **config,
        "primary": primary,
        "memories": memories,
        "embedded": memories - absent,
        "missing": absent,
    }


async def query(run_id: str, request: Request):
    payload = await core.read_json(request)
    data = core.parse_model(core.RunStateRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    async with request.app.state.pool.connection() as conn:
        if await core.get_run_row(conn, run_id) is None:
            raise HTTPException(404)
        primary = await run_config(conn, run_id)
        rows = await core.fetch_all(
            conn,
            f"SELECT {CONFIG_COLUMNS} FROM run_embedding_models "
            "WHERE run_id=%s AND NOT is_primary ORDER BY embedding_model",
            (run_id,),
        )
        models = [await coverage(conn, run_id, primary, True)]
        for row in rows:
            models.append(await coverage(conn, run_id, row_config(row), False))
    models.sort(key=lambda item: item["embedding_model"])
    return {
        "version": 1,
        "run_id": run_id,
        "embedding_model": model_key(primary),
        "models": models,
    }


async def backfill(run_id: str, request: Request):
    """Embed up to `limit` memories that lack a vector for a model.

    Resumable and idempotent: each call commits one batch; vectors are only
    added, never changed, and memory rows are never touched.
    """
    payload = await core.read_json(request)
    data = core.parse_model(BackfillRequest, payload)
    if data.run_id != run_id:
        raise HTTPException(409)
    config = config_dict(data.embedding)
    key = model_key(config)
    async with request.app.state.pool.connection() as conn:
        async with conn.transaction():
            if await core.get_run_row(conn, run_id) is None:
                raise HTTPException(404)
            primary = await run_config(conn, run_id)
            if key == model_key(primary):
                if config != primary:
                    raise HTTPException(409)
            else:
                await conn.execute(
                    "INSERT INTO run_embedding_models (run_id, embedding_model, "
                    "provider, model, dimension, mode, cassette_id, is_primary) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,FALSE) ON CONFLICT DO NOTHING",
                    (run_id, key, *(config[name] for name in CONFIG_KEYS)),
                )
                stored = await retrieval_config(conn, run_id, key)
                if stored != config:
                    raise HTTPException(409)
            pending = await pending_memories(conn, run_id, key)
        unembeddable = []
        if is_lexical(config):
            unembeddable = [
                memory_id for memory_id, text in pending if embed(text) is None
            ]
            pending = [item for item in pending if item[0] not in set(unembeddable)]
        batch = pending[: data.limit]
        # The provider is called outside any transaction.
        vectors = await embed_texts(conn, config, [text for _, text in batch])
        async with conn.transaction():
            embedded = 0
            for (memory_id, _), vector in zip(batch, vectors, strict=True):
                cursor = await conn.execute(
                    "INSERT INTO memory_embeddings (run_id, memory_id, embedding_model, "
                    "dimension, embedding) VALUES (%s,%s,%s,%s,%s::vector) "
                    "ON CONFLICT (run_id, memory_id, embedding_model) DO NOTHING",
                    (
                        run_id,
                        memory_id,
                        key,
                        config["dimension"],
                        vector_literal(vector),
                    ),
                )
                embedded += cursor.rowcount
            remaining = await pending_memories(conn, run_id, key)
    left = [
        memory_id for memory_id, _ in remaining if memory_id not in set(unembeddable)
    ]
    return {
        "version": 1,
        "run_id": run_id,
        "embedding_model": key,
        "embedded": embedded,
        "remaining": len(left),
        "unembeddable": unembeddable,
        "complete": not left,
    }
