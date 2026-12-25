"""Deterministic 4-neighbour shortest paths on the world grid.

Mirrors ``engines/rust/src/world_path.rs``. Cells are integer ``(x, y)``
pairs; a distance field holds, for every cell, the number of steps to the
target or ``-1`` when the cell is blocked or cut off. Blocked cells are never
entered. Ties between equally short moves prefer east, west, south, north,
which on a grid without obstacles is the legacy "X first, then Y" walk.
"""

from __future__ import annotations

from collections import deque
from typing import Any

# East, west, south, north: the fixed tie-breaking order.
NEIGHBOURS = ((1, 0), (-1, 0), (0, 1), (0, -1))


def blocked_grid(width: int, height: int, obstacles: list[dict[str, Any]]) -> bytearray:
    """One byte per cell (``y * width + x``), 1 when any rectangle covers it."""
    grid = bytearray(width * height)
    for rect in obstacles:
        x, y, w, h = rect["x"], rect["y"], rect["width"], rect["height"]
        for row in range(y, y + h):
            start = row * width + x
            grid[start : start + w] = b"\x01" * w
    return grid


def distance_field(
    width: int, height: int, blocked: bytearray, target: tuple[int, int]
) -> list[int]:
    size = width * height
    field = [-1] * size
    tx, ty = target
    origin = ty * width + tx
    if blocked[origin]:
        return field
    field[origin] = 0
    queue = deque([origin])
    pop, push = queue.popleft, queue.append
    while queue:
        index = pop()
        step = field[index] + 1
        x = index % width
        # Flat-index neighbours; the order does not change BFS distances.
        if x + 1 < width and field[index + 1] < 0 and not blocked[index + 1]:
            field[index + 1] = step
            push(index + 1)
        if x > 0 and field[index - 1] < 0 and not blocked[index - 1]:
            field[index - 1] = step
            push(index - 1)
        below = index + width
        if below < size and field[below] < 0 and not blocked[below]:
            field[below] = step
            push(below)
        above = index - width
        if above >= 0 and field[above] < 0 and not blocked[above]:
            field[above] = step
            push(above)
    return field


def path_distance(field: list[int], width: int, height: int, x: int, y: int):
    """Steps from ``(x, y)`` to the field's target, or ``None`` if cut off.

    A resident standing on a blocked cell (closed under them) may step off it
    onto any reachable neighbour.
    """
    here = field[y * width + x]
    if here >= 0:
        return here
    best = None
    for dx, dy in NEIGHBOURS:
        nx, ny = x + dx, y + dy
        if 0 <= nx < width and 0 <= ny < height:
            value = field[ny * width + nx]
            if value >= 0 and (best is None or value + 1 < best):
                best = value + 1
    return best


def next_cell(
    field: list[int], width: int, height: int, x: int, y: int, tx: int, ty: int
) -> tuple[int, int]:
    """One step toward the target along a shortest path.

    The reachable neighbour with the smallest distance wins, ties in
    ``NEIGHBOURS`` order. When no neighbour is reachable (the resident is cut
    off from every place) it steps as on an empty grid, X first then Y.
    """
    best: tuple[int, int] | None = None
    best_value = -1
    for dx, dy in NEIGHBOURS:
        nx, ny = x + dx, y + dy
        if 0 <= nx < width and 0 <= ny < height:
            value = field[ny * width + nx]
            if value >= 0 and (best is None or value < best_value):
                best, best_value = (nx, ny), value
    if best is not None:
        return best
    if x != tx:
        return (x + (1 if tx > x else -1), y)
    return (x, y + (1 if ty > y else -1))


def places_connected(
    width: int, height: int, blocked: bytearray, cells: list[tuple[int, int]]
) -> bool:
    """True when no cell is blocked and every cell reaches every other."""
    if any(blocked[y * width + x] for x, y in cells):
        return False
    field = distance_field(width, height, blocked, cells[0])
    return all(field[y * width + x] >= 0 for x, y in cells)
