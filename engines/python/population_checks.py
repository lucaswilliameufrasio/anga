"""Population cap on new runs (``ANGA_MAX_RESIDENTS``), in both engines."""

import json
import tempfile
from pathlib import Path

from subsystem_checks.client import advance, check, create, fork, state


def crowd(size):
    return {
        "version": 1,
        "id": f"crowd-{size}",
        "seed": 1,
        "ticks_per_day": 4,
        "last_tick": 2,
        "agents": [
            {"id": f"r{index:04d}", "balance": 1, "persona": "Resident."}
            for index in range(size)
        ],
        "events": [],
        "branches": {"main": []},
    }


def verify(commands, start, stack, free_port):
    root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
    folder = root / "packages/scenarios"
    folder.mkdir(parents=True)
    for size in (3, 256, 257):
        (folder / f"crowd-{size}.json").write_text(json.dumps(crowd(size)))

    for engine, (command, db, _) in commands.items():
        urls = []
        for limit in ("", "257", "2"):
            env = {"ANGA_ROOT": str(root), "ANGA_MAX_RESIDENTS": limit}
            urls.append(start(engine, command, db, free_port(), stack, env)[1])
        default, raised, lowered = urls
        create(default, "crowd-ok", "crowd-256", "main")
        create(default, "crowd-over", "crowd-257", "main", expected=422)
        create(raised, "crowd-over", "crowd-257", "main")
        create(lowered, "crowd-small", "crowd-3", "main", expected=422)
        # Lowering the cap never strands a run that already exists.
        create(default, "crowd-over", "crowd-257", "main")
        advance(default, "crowd-over", 1)
        fork(default, "crowd-over", "crowd-over-fork", 1)
        view = state(default, "crowd-over-fork")
        check(len(view["agents"]) == 257, f"{engine}: fork lost residents")
        print(f"{engine}: population cap OK")
