"""Deterministic pseudo-randomness shared with the Rust engine.

``draw`` hashes ``"<seed>:<tick>:<key>"`` (UTF-8) with SHA-256, reads the
first eight digest bytes as a big-endian unsigned integer and reduces it
modulo ``bound``. The same inputs always give the same value in both
engines; ``packages/fixtures/subsystem-rng.json`` pins the results.
"""

from __future__ import annotations

import hashlib

MAX_BOUND = 1_000_000_000


class RngError(ValueError):
    """Invalid draw arguments."""


def draw(seed: int, tick: int, key: str, bound: int) -> int:
    """Return an integer in ``0..bound-1`` derived from seed, tick and key."""
    if isinstance(bound, bool) or not isinstance(bound, int):
        raise RngError("bound must be an integer")
    if bound < 1 or bound > MAX_BOUND:
        raise RngError("bound out of range")
    digest = hashlib.sha256(f"{seed}:{tick}:{key}".encode()).digest()
    return int.from_bytes(digest[:8], "big") % bound


def chance(seed: int, tick: int, key: str, permille: int) -> bool:
    """True with probability ``permille / 1000`` (0 never, 1000 always)."""
    return draw(seed, tick, key, 1000) < permille
