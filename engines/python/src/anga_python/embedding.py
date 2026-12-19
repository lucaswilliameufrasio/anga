"""Deterministic, dependency-free local embeddings for offline parity tests.

This is a lexical feature-hash embedder, not a semantic model. It keeps the
Phase 2 retrieval pipeline runnable and reproducible without provider keys.
"""

DIMENSION = 32
EMBEDDING_MODEL = "local-hash-v1"


def embed(text: str) -> list[int] | None:
    """Hash ASCII alphanumeric tokens into a signed 32-dimensional vector."""
    counts = [0] * DIMENSION
    token = bytearray()
    found = False

    def flush() -> None:
        nonlocal found
        if not token:
            return
        found = True
        digest = 2166136261
        for byte in token:
            digest ^= byte
            digest = (digest * 16777619) & 0xFFFFFFFF
        bucket = digest % DIMENSION
        if digest & 0x80000000:
            counts[bucket] -= 1
        else:
            counts[bucket] += 1
        token.clear()

    for char in text:
        if char.isascii() and char.isalnum():
            token.append(ord(char.lower()))
        else:
            flush()
    flush()
    if not found:
        return None
    if not any(counts):
        counts[0] = 1
    return counts


def vector_literal(values: list[int]) -> str:
    return "[" + ",".join(str(value) for value in values) + "]"
