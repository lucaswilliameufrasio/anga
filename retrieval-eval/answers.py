"""Does a chat model answer better with the memories a small context keeps?

Asks a local chat model the questions of long_memory.py with the prompt the
engines send, under four ways to fill the context: `none`, `recent`,
the engine's current rule (`context-v3`) and `everything`. Answers are graded by the expressions written
in long_memory.py. Each answer is appended to `--out`, so an interrupted run
continues where it stopped. Usage, with OpenAI-compatible local servers:

    uv run --project engines/python python retrieval-eval/answers.py \
        --chat-url http://127.0.0.1:18182/v1 \
        --embeddings-url http://127.0.0.1:18181/v1 \
        --cells 300:none 300:recent 300:context-v3 300:everything \
        --out answers.jsonl

See retrieval-eval/README.md.
"""

import argparse
import importlib.util
import json
import math
import re
import sys
import time
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

from fastapi import HTTPException

import anga_python as core
from anga_python import context_budget

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from long_memory import TICKS_PER_DAY, build

# The script next to this one shares its name with the engine module.
spec = importlib.util.spec_from_file_location(
    "coverage_script", HERE / "context_budget.py"
)
assert spec is not None and spec.loader is not None
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)

ABSTAIN = re.compile(
    r"(don't|do not|cannot|can't|no|não|nenhum\w*|sem) "
    r"(\w+ ){0,3}(know|recall|remember|memor\w+|information|record|sei|lembro|"
    r"lembranç\w+|tenho|há|informaç\w+|registro\w*)",
    re.IGNORECASE,
)


def prompt(question: dict, now: int, memories: list[dict], omitted: int | None):
    data = core.ModelRespondRequest(
        version=1,
        run_id="eval",
        agent_id="resident",
        tick=now,
        to="maria",
        subject_id=question["person"].lower(),
        prompt=question["text"],
    )
    context = {
        "agent_id": data.agent_id,
        "tick": now,
        "to": data.to,
        "subject_id": data.subject_id,
        "prompt": data.prompt,
        "loan_belief": None,
        "emotion": None,
        "relationship": None,
        "memories": memories,
    }
    if omitted is not None:
        context["memories_omitted"] = omitted
    return core.model_context_prompt(data, context)


def choose(way: str, life: dict, question: dict, vectors: dict, limit: int):
    known = ("none", "recent", "everything", context_budget.REVISION)
    if way not in known:
        raise SystemExit(f"unknown way {way!r}; use one of {known}")
    views = [coverage.view(item) for item in life["memories"]]
    if way == "none":
        return prompt(question, life["now"], [], None), []
    if way == "everything":
        views.sort(key=lambda item: item["memory_id"])
        return prompt(question, life["now"], views, None), views
    ranked = {}
    for item in life["memories"]:
        score = float(item["tick"])
        if way == context_budget.REVISION:
            asked = vectors[question["text"]]
            distance = 1.0 - math.sumprod(asked, vectors[item["text"]])
            age = life["now"] - item["tick"]
            score = context_budget.score(distance, age, TICKS_PER_DAY)
        ranked[item["id"]] = (score, False)
    system, user = prompt(question, life["now"], [], len(views))
    candidates = context_budget.prepare(
        views,
        ranked,
        None,
        question["text"],
        life["now"],
        TICKS_PER_DAY,
        set(life["replaced"]) if way == context_budget.REVISION else set(),
    )
    fixed = len(system.encode()) + len(user.encode())
    sent, omitted = context_budget.select(
        candidates, limit * context_budget.BYTES_PER_TOKEN - fixed
    )
    omitted += len(views) - len(candidates)
    return prompt(question, life["now"], sent, omitted), sent


def ask(url: str, system: str, user: str) -> dict:
    body = {
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0,
        "max_tokens": 512,
    }
    request = Request(
        url + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with build_opener(ProxyHandler({})).open(request, timeout=1800) as response:
        return json.load(response)


def parse(content: str, allowed: set[str]) -> tuple[dict | None, bool]:
    """The answer, tolerating a Markdown fence, and whether the engine takes it."""
    try:
        core.validate_generated_output(json.loads(content), allowed)
        accepted = True
    except HTTPException, ValueError:
        accepted = False
    match = re.search(r"\{.*\}", content, re.DOTALL)
    try:
        value = json.loads(match.group(0)) if match else None
    except ValueError:
        value = None
    return (value if isinstance(value, dict) else None), accepted


def grade(question: dict, answer: dict | None) -> str:
    text = "" if answer is None else str(answer.get("text") or "")
    if re.search(question["answer"], text, re.IGNORECASE):
        if any(re.search(old, text, re.IGNORECASE) for old in question["outdated"]):
            return "outdated"
        return "right"
    if not text.strip() or ABSTAIN.search(text):
        return "abstained"
    if any(re.search(old, text, re.IGNORECASE) for old in question["outdated"]):
        return "outdated"
    return "wrong"


def summarize(rows: list[dict]) -> dict:
    cells: dict[str, list[dict]] = {}
    for row in rows:
        cells.setdefault(row["cell"], []).append(row)
    report = {}
    for cell, items in cells.items():
        kinds: dict[str, list[bool]] = {}
        grades: dict[str, int] = {}
        for item in items:
            kinds.setdefault(item["kind"], []).append(item["grade"] == "right")
            grades[item["grade"]] = grades.get(item["grade"], 0) + 1
        report[cell] = {
            "questions": len(items),
            **{name: round(count / len(items), 3) for name, count in grades.items()},
            "right_by_kind": {
                kind: round(sum(hits) / len(hits), 3) for kind, hits in kinds.items()
            },
            "accepted_by_engine": round(
                sum(item["accepted"] for item in items) / len(items), 3
            ),
            "mean_input_tokens": round(
                sum(item["input_tokens"] for item in items) / len(items)
            ),
        }
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--chat-url")
    parser.add_argument("--embeddings-url")
    parser.add_argument("--cells", nargs="+", default=[], help="size:way")
    parser.add_argument("--seeds", type=int, nargs="+", default=[11])
    parser.add_argument("--limit", type=int, default=2000)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = []
    if args.out.exists():
        rows = [json.loads(line) for line in args.out.read_text().splitlines()]
    done = {(row["cell"], row["seed"], row["index"]) for row in rows}
    for cell in args.cells:
        size, way = cell.split(":")
        for seed in args.seeds:
            life = build(int(size), seed)
            questions = life["questions"] + life["past"]
            vectors = {}
            if way == context_budget.REVISION:
                texts = [item["text"] for item in life["memories"] + questions]
                vectors = coverage.semantic(texts, args.embeddings_url, "bge-m3", 1024)
            for index, question in enumerate(questions):
                if (cell, seed, index) in done:
                    continue
                messages, sent = choose(way, life, question, vectors, args.limit)
                start = time.monotonic()
                reply = ask(args.chat_url, *messages)
                content = reply["choices"][0]["message"]["content"] or ""
                answer, accepted = parse(content, {m["memory_id"] for m in sent})
                row = {
                    "cell": cell,
                    "seed": seed,
                    "index": index,
                    "kind": question["kind"],
                    "question": question["text"],
                    "expected": question["answer"],
                    "grade": grade(question, answer),
                    "accepted": accepted,
                    "content": content,
                    "input_tokens": reply["usage"]["prompt_tokens"],
                    "seconds": round(time.monotonic() - start, 1),
                }
                rows.append(row)
                with args.out.open("a") as file:
                    file.write(json.dumps(row, ensure_ascii=False) + "\n")
    for row in rows:  # grade again, so a corrected rule needs no new model call
        life = build(int(row["cell"].split(":")[0]), row["seed"])
        answer, _ = parse(row["content"], set())
        row["grade"] = grade((life["questions"] + life["past"])[row["index"]], answer)
    json.dump(summarize(rows), sys.stdout, indent=2)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
