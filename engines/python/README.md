# Angá Python

FastAPI engine using LangGraph/LangChain Core for recorded decisions and
owner-scoped memory primitives. The memory layer stores perceptions, memories,
evidence and pgvector embeddings in PostgreSQL 19; retrieval and maintenance
expose the Phase 2 contract described in `docs/contract.md` and
`docs/memory.md`. Phase 3 adds deterministic belief revision, trust history and
reflection primitives; Phase 4 adds Big Five profiles, emotion appraisal/decay
and relationship dimensions; see `docs/cognition.md`. Phases 5–6 add the
atomic tick runtime, automatic policy, checkpoints, stream and fork; see
`docs/runtime.md`. Phase 7 adds LangChain OpenAI-compatible/Ollama providers,
structured response validation and persistent record/replay cassettes; Phase 8
adds persisted agent model profiles, profile-driven replies and usage audit;
Phase 9 adds automatic tick replies/dialogue memories and model-profile
checkpoint/fork restoration; Phase 10 adds the WebSocket live stream; see
`docs/models.md` and `docs/websocket.md`.

`local.py` owns disposable-store setup, the integration suites and teardown.
See the [monorepo instructions](../../README.md) for the root `make` commands.
