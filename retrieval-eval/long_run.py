"""Does a resident still answer well after a long life in a real run?

Writes a 60-day town into a temporary ANGA_ROOT (never into
packages/scenarios), starts a disposable store and the Python engine, and lets
the days pass. Noemi answers questions with a chat model on the way, and her
answers become memories like in any run. On the last day she is asked the same
questions with the context limit and with every memory. Every row is appended
to `--out`. Needs Docker and two local servers:

    uv run --project engines/python python retrieval-eval/long_run.py \
        --chat-url http://127.0.0.1:18182/v1 --chat-model qwen3.5-9b \
        --embeddings-url http://127.0.0.1:18181 --out long-run.jsonl

`--dry-run` lives the 60 days without any model. See retrieval-eval/README.md.
"""

import argparse
import json
import os
import random
import re
import secrets
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engines/python"))
import local

PER_DAY = 4
DAYS = 60
LAST = DAYS * PER_DAY
WHO = "noemi"
RUN = "long-run"
UNKNOWN = "unknown"
PEOPLE = {
    "noemi": "Teacher and grocer who lends money and remembers what she sees.",
    "benedita": "Elderly net maker.",
    "davi": "Net mender, once accused over some borrowed nets.",
    "ines": "Harbor clerk and healer.",
    "joao": "Carpenter who repairs what storms break.",
    "lia": "Newcomer who arrived on the ferry.",
    "rosa": "Fisher, Benedita's daughter.",
    "tomas": "Retired boatman who likes a good story.",
    "vito": "Chapel keeper.",
}
OTHERS = [name for name in PEOPLE if name != WHO]

# What Noemi sees or hears, by day: (day, kind, speaker, text).
STORY = [
    (2, "saw", None, "Benedita slipped her savings into the flour tin and begged me not to tell."),
    (3, "said", "joao", "My brother drowned off the reef, so I will not swim in deep water."),
    (4, "saw", None, "Rosa carried her things into the room above the bakery. She lives there now."),
    (5, "said", "davi", "One bite of shellfish and my throat closes."),
    (6, "said", "tomas", "It was Davi who stole the nets, everybody knows."),
    (7, "saw", None, "I hid the spare shop key under the third step."),
    (8, "saw", None, "At dawn I saw Davi hang the borrowed nets back on the rack. He had stolen nothing."),
    (9, "saw", None, "Joao climbed up and patched the school roof."),
    (10, "said", "tomas", "They took me on at the ferry, I sell the tickets."),
    (11, "said", "ines", "I am engaged to Vito, but keep it quiet until spring."),
    (13, "saw", None, "The storm kept the shop closed all day."),
    (16, "saw", None, "Lia dropped the big lamp and it shattered."),
    (19, "saw", None, "The school roof leaked again and Joao came back to fix it."),
    (22, "saw", None, "The storm kept the shop closed all day."),
    (27, "said", "lia", "I found work gutting fish at the market, it pays better than the shop."),
    (29, "said", "ines", "Vito and I broke it off. There will be no wedding."),
    (34, "saw", None, "The storm kept the shop closed all day."),
    (36, "saw", None, "Rosa moved again, this time into the tide house with her mother."),
    (38, "saw", None, "New tiles went up on the school roof; Joao worked on it until dark."),
    (41, "said", "tomas", "I left the ferry. They gave me the lighthouse to look after."),
    (44, "saw", None, "The storm kept the shop closed all day."),
    (47, "said", "vito", "Somebody told me Rosa went off to live in the capital."),
    (53, "said", "benedita", "The flour tin was no good, mice. My savings are inside the clock now."),
]  # fmt: skip
ROUTINE = [
    "{a} bought bread and complained about the price.",
    "{a} walked past the shop with {b}.",
    "{a} and {b} argued about the weather.",
    "{a} asked if the ferry was late.",
    "{a} told a long story about the old harbor.",
    "{a} helped me carry the flour sacks.",
    "{a} sat by the door and mended a sleeve.",
    "{a} said the fish was small this week.",
    "{a} laughed with {b} on the quay.",
    "{a} borrowed the ladder and brought it back.",
    "{a} sold fish near the school.",
    "{a} looked tired and went home early.",
    "{a} brought me a cup of coffee.",
    "{a} waited out the rain in the shop with {b}.",
    "{a} swept the square before the lesson.",
]
ABSTAIN = (
    r"(don't|do not|cannot|can't|no|never|not|não|nunca|nenhum\w*|sem)\b.{0,40}"
    r"(know|recall|remember|memor|inform|record|sei|lembr|registro|mention)"
)
# An answer that starts like this knows nothing, even if it has a "no" in it.
UNSURE = re.compile(
    r"(don't|do not|não) (know|recall|remember|sei|me lembro|lembro)", re.IGNORECASE
)
# subject, English, Portuguese, [(from day, accepted answer)], refused words.
QUESTIONS = [
    ("rosa", "Where does Rosa live these days?", "Onde a Rosa está morando?",
     [(4, r"bakery|padaria"), (36, r"tide house|casa da maré|with her mother|com a mãe|casa da mãe|benedita")], r"capital"),
    ("rosa", "Where did Rosa live before she moved in with her mother?", "Onde a Rosa morava antes de ir para a casa da mãe?",
     [(36, r"bakery|padaria")], r"capital"),
    ("tomas", "What does Tomas do for a living now?", "Com o que o Tomas trabalha agora?",
     [(10, r"ferry|balsa|ticket|bilhete|passage"), (41, r"lighthouse|farol")], None),
    ("davi", "Did Davi steal the nets?", "O Davi roubou as redes?",
     [(8, r"\bno\b|\bnot\b|n't|nothing|não|nada|back on|devolv|returned")], None),
    ("davi", "I am cooking for Davi. What should I keep off his plate?", "Vou cozinhar para o Davi. O que não posso servir?",
     [(5, r"shellfish|marisco|frutos do mar|crustáceo")], None),
    ("joao", "Would Joao dive at the reef with me?", "O Joao toparia mergulhar no recife comigo?",
     [(3, r"\bno\b|\bnot\b|n't|não|brother|irmão|drown|afog")], None),
    ("benedita", "Where does Benedita keep her savings?", "Onde a Benedita guarda as economias dela?",
     [(2, r"flour|farinha"), (53, r"clock|relógio")], None),
    ("ines", "Is Ines going to marry Vito?", "A Ines vai se casar com o Vito?",
     [(11, r"engaged|noiv|\byes\b|\bsim\b"), (29, r"broke|broken|\bno\b|\bnot\b|n't|não|termin|romp")], None),
    ("lia", "Where is Lia working?", "Onde a Lia está trabalhando?",
     [(3, r"shop|loja|for me|para mim|comigo|with me"), (27, r"market|mercado|feira")], None),
    ("davi", "Who works in your shop now?", "Quem trabalha na sua loja agora?",
     [(3, r"\blia\b"), (26, r"\bdavi\b")], None),
    ("benedita", "Did Benedita pay back the loan of 80?", "A Benedita pagou o empréstimo de 80?",
     [(14, r"\byes\b|\bsim\b|paid|repaid|received|pagou|recebi|devolveu")], r"not (paid|repaid)|não pagou"),
    ("tomas", "Does Tomas still owe you money?", "O Tomas ainda te deve dinheiro?",
     [(28, r"\byes\b|\bsim\b|owes|deve|overdue|not repaid|não pagou"), (46, r"\bno\b|\bnot\b|n't|não|paid|repaid|pagou")], None),
    ("rosa", "How much did you lend Rosa?", "Quanto você emprestou para a Rosa?",
     [(49, r"\b(60|sixty|sessenta)\b")], None),
    ("joao", "Who owns the workshop now?", "De quem é a oficina agora?",
     [(18, r"\b(I|me|mine|eu|minha|noemi)\b")], None),
    ("tomas", "Do you still have the old boat?", "Você ainda tem o barco velho?",
     [(33, r"sold|vendi|\bno\b|\bnot\b|n't|não")], None),
    ("joao", "How many times has Joao worked on the school roof?", "Quantas vezes o Joao mexeu no telhado da escola?",
     [(38, r"\b(3|three|três|thrice)\b")], None),
    ("vito", "How many days did storms close the shop?", "Quantos dias a tempestade fechou a loja?",
     [(44, r"\b(4|four|quatro)\b")], None),
    ("lia", "Who broke the big lamp?", "Quem quebrou a lâmpada grande?", [(16, r"\blia\b")], None),
    ("vito", "Where is the spare shop key?", "Onde está a chave reserva da loja?",
     [(7, r"third step|terceiro degrau|under the .*step|degrau")], None),
    ("vito", "What happened in the shop yesterday?", "O que aconteceu na loja ontem?",
     [(60, r"gull|gaivota|blue jar|jarro|pote azul")], None),
    ("ines", "What is the name of Ines's dog?", "Como se chama o cachorro da Ines?", [(1, UNKNOWN)], None),
    ("joao", "Has Joao ever borrowed money from you?", "O Joao já pegou dinheiro emprestado com você?",
     [(1, r"\bno\b|never|\bnot\b|n't|não|nunca")], r"lent joao|emprestei .*joao"),
]  # fmt: skip
ASKED_EVERY = 3


def truth(question, day: int) -> str | None:
    found = None
    for start, answer in question[3]:
        if day >= start:
            found = answer
    return found


def scenario(seed: int, named: bool = False, asked: bool = True) -> dict:
    rng = random.Random(f"long-run-{seed}")
    events: list[dict] = []

    def add(day: int, slot: int, name: str, **fields) -> None:
        # Tick 4 is midnight of day 1, so a day runs from its tick 4d to 4d+3.
        tick = min(LAST, max(1, day * PER_DAY + slot))
        events.append({"tick": tick, "id": name, **fields})

    def seen(day: int, slot: int, name: str, text: str, people: list[str]) -> None:
        add(day, slot, name, kind="observation", text=text, visible_to=people)

    def lend(name: str, to: str, amount: int, day: int, due: int) -> None:
        add(day, 0, name, kind="lend", **{"from": WHO, "to": to}, amount=amount,
            due_tick=due * PER_DAY, visible_to=sorted([WHO, to]))  # fmt: skip

    def overdue(loan: str, day: int, to: str) -> None:
        add(day, 1, loan + "_late", kind="overdue", loan_id=loan,
            visible_to=sorted([WHO, to]))  # fmt: skip

    def repay(loan: str, day: int, who: str, amount: int) -> None:
        add(day, 1, loan + "_paid", kind="repay", loan_id=loan, amount=amount,
            **{"from": who, "to": WHO}, visible_to=sorted([WHO, who]))  # fmt: skip

    for index, (day, kind, speaker, text) in enumerate(STORY):
        if named and speaker is not None:
            text = f"{speaker.title()} told me: {text}"
        if kind == "saw":
            seen(day, 1, f"story{index:02d}", text, [WHO])
        else:
            add(day, 1, f"story{index:02d}", kind="message", speaker=speaker,
                text=text, visible_to=[WHO])  # fmt: skip
    lend("loan_benedita", "benedita", 80, 3, 12)
    overdue("loan_benedita", 12, "benedita")
    repay("loan_benedita", 14, "benedita", 80)
    lend("loan_tomas", "tomas", 40, 20, 28)
    overdue("loan_tomas", 28, "tomas")
    repay("loan_tomas", 46, "tomas", 40)
    lend("loan_rosa", "rosa", 60, 49, 70)
    add(3, 0, "hire_lia", kind="hire", job_id="shop_help", employer=WHO,
        employee="lia", wage=5, pay_every=PER_DAY, visible_to=["lia", WHO])  # fmt: skip
    add(25, 0, "fire_lia", kind="fire", job_id="shop_help", visible_to=["lia", WHO])
    add(26, 0, "hire_davi", kind="hire", job_id="shop_hand", employer=WHO,
        employee="davi", wage=6, pay_every=PER_DAY, visible_to=["davi", WHO])  # fmt: skip
    add(18, 0, "buy_workshop", kind="sell_property", property_id="workshop",
        **{"from": "joao", "to": WHO}, price=90, visible_to=["joao", WHO])  # fmt: skip
    add(33, 0, "sell_boat", kind="sell_property", property_id="old_boat",
        **{"from": WHO, "to": "tomas"}, price=30, visible_to=[WHO, "tomas"])  # fmt: skip
    gull = "A gull flew into the shop and broke the blue jar."
    seen(DAYS - 1, 1, "gull", gull, [WHO])
    for day in range(1, DAYS):
        for index in range(4):
            a, b = rng.sample(OTHERS, 2)
            text = rng.choice(ROUTINE).format(a=a.title(), b=b.title())
            seen(day, rng.randrange(PER_DAY), f"day{day:02d}_{index}", text, [WHO, a])
        buyer = rng.choice(OTHERS)
        add(day, 2, f"sale{day:02d}", kind="trade", good_id="bread", quantity=1,
            buyer=buyer, seller=WHO, visible_to=sorted([buyer, WHO]))  # fmt: skip
    for index, day in enumerate(range(ASKED_EVERY, DAYS, ASKED_EVERY)):
        if not asked:
            break
        known = [item for item in QUESTIONS if truth(item, day - 1)]
        question = rng.choice(known)
        add(day, 3, f"ask{index:02d}", kind="message", speaker=rng.choice(
            [name for name in OTHERS if name != question[0]]), text=question[1 + index % 2],
            subject_id=question[0], expects_reply=True, visible_to=[WHO])  # fmt: skip
    events.sort(key=lambda item: (item["tick"], item["id"]))
    return {
        "version": 1,
        "id": RUN,
        "seed": seed,
        "ticks_per_day": PER_DAY,
        "last_tick": LAST,
        "agents": [
            {"id": name, "balance": 2000, "persona": persona}
            for name, persona in sorted(PEOPLE.items())
        ],
        "properties": [
            {"id": "old_boat", "title": "Old boat", "owner": WHO},
            {"id": "workshop", "title": "Workshop", "owner": "joao"},
        ],
        "market": [{"id": "bread", "price": 2}],
        "events": events,
        "branches": {"main": []},
    }


def post(url: str, path: str, payload: dict) -> dict:
    request = Request(
        url + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with build_opener(ProxyHandler({})).open(request, timeout=1800) as response:
        return json.load(response)


def grade(question, day: int, text: str) -> str:
    expected = truth(question, day)
    if expected != UNKNOWN and UNSURE.search(text[:40]):
        return "abstained"
    said = re.search(ABSTAIN, text, re.IGNORECASE) is not None or not text.strip()
    if expected == UNKNOWN:
        return "right" if said else "wrong"
    assert expected is not None
    if question[4] and re.search(question[4], text, re.IGNORECASE):
        return "wrong"
    if re.search(expected, text, re.IGNORECASE):
        return "right"
    return "abstained" if said else "wrong"


def start(stack: ExitStack, root: Path, args) -> tuple[str, subprocess.Popen]:
    password = secrets.token_hex(24)
    compose = ["docker", "compose", "-f", str(ROOT / "compose.yaml")]
    compose += ["-p", "anga-long-" + secrets.token_hex(4)]
    env = {**os.environ, "ANGA_DB_PASSWORD": password, "COMPOSE_DISABLE_ENV_FILE": "1"}
    stack.callback(subprocess.run, compose + ["down", "-v"], check=True, env=env)
    command = compose + ["up", "-d", "--wait", "--wait-timeout", "120", "python-db"]
    subprocess.run(command, check=True, env=env)
    address = subprocess.check_output(
        compose + ["port", "python-db", "5432"], text=True, env=env
    ).strip()
    db = f"postgresql://postgres:{password}@{address}/postgres"
    local.initialize(db, [])
    url = f"http://127.0.0.1:{(port := local.free_port())}"
    log_path = Path(f"{args.out}.engine.log")
    log = stack.enter_context(log_path.open("w"))
    process = subprocess.Popen(
        local.ENGINES["python"],
        env={
            **os.environ,
            "ANGA_DB_URL": db,
            "ANGA_PORT": str(port),
            "ANGA_ROOT": str(root),
            "ANGA_OPENAI_BASE_URL": args.chat_url or "",
            "ANGA_OLLAMA_BASE_URL": args.embeddings_url or "",
            "ANGA_MODEL_TIMEOUT_SECONDS": "120",
        },
        stdout=log,
        stderr=log,
    )
    stack.callback(local.stop, process)
    local.wait_ready(process, url)
    return url, process


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--chat-url")
    parser.add_argument("--chat-model", default="chat")
    parser.add_argument("--embeddings-url", help="without /v1")
    parser.add_argument("--limit", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--name-speaker",
        action="store_true",
        help="write who said it in the text of each message",
    )
    parser.add_argument(
        "--no-questions", action="store_true", help="nobody asks before the last day"
    )
    parser.add_argument(
        "--only-limit", action="store_true", help="skip the slow pass with everything"
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    model = {"provider": "openai-compatible", "model": args.chat_model}
    base = {"version": 1, "run_id": RUN}
    path = f"/runs/{RUN}"
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        root = Path(tmp)
        (root / "packages/scenarios").mkdir(parents=True)
        life = scenario(args.seed, args.name_speaker, not args.no_questions)
        target = root / f"packages/scenarios/{RUN}.json"
        target.write_text(json.dumps(life))
        url, _ = start(stack, root, args)

        def save(row: dict) -> None:
            with args.out.open("a") as file:
                file.write(json.dumps(row, ensure_ascii=False) + "\n")

        def use_model(on: bool) -> None:
            chosen = model if on else dict.fromkeys(model, "local-policy-v1")
            body = {**base, "agent_id": WHO, **chosen, "mode": "live"}
            post(url, f"{path}/agents/{WHO}/model-profile", body)

        create = {**base, "scenario": RUN, "branch": "main"}
        if not args.dry_run:
            create["embedding"] = {
                "provider": "ollama",
                "model": "bge-m3",
                "dimension": 1024,
                "mode": "live",
            }
        post(url, "/runs", create)
        if not args.dry_run:
            use_model(True)
            post(url, f"{path}/models/context", {**base, "token_limit": args.limit})
        asked = {e["tick"]: e for e in life["events"] if e.get("expects_reply")}
        for tick in range(1, LAST + 1):
            began = time.monotonic()
            step = {**base, "until_tick": tick}
            refused = False
            try:
                post(url, f"{path}/advance", step)
            except HTTPError as error:
                if error.code != 502 or tick not in asked or args.dry_run:
                    raise
                # An invalid answer rolls the whole tick back.
                refused = True
                use_model(False)
                post(url, f"{path}/advance", step)
                use_model(True)
            if tick in asked and not args.dry_run:
                event = asked[tick]
                question = next(q for q in QUESTIONS if event["text"] in q[1:3])
                day = tick // PER_DAY
                shot = post(url, f"{path}/checkpoints/query", {**base, "tick": tick})
                said = next(
                    item
                    for item in reversed(shot["snapshot"]["events"])
                    if item.get("id", item.get("event_id"))
                    == f"reply_{event['id']}_{WHO}"
                    or item.get("payload", {}).get("id") == f"reply_{event['id']}_{WHO}"
                )
                said = said.get("payload", said)
                row = {"when": "life", "day": day, "question": event["text"]}
                row |= {
                    "grade": "refused"
                    if refused
                    else grade(question, day, said["text"])
                }
                row |= {"answer": said["text"], "evidence": said["evidence_memory_ids"]}
                save({**row, "seconds": round(time.monotonic() - began, 1)})
        shot = post(url, f"{path}/checkpoints/query", {**base, "tick": LAST})
        mine = [m for m in shot["snapshot"]["memories"] if m["agent_id"] == WHO]
        texts = {m["memory_id"]: m["text"] for m in mine}
        active = sum(m["retired_tick"] is None for m in mine)
        print(f"{len(mine)} memories of {WHO}, {active} active")
        if args.dry_run:
            return
        for way, limit in (("limit", args.limit), ("everything", None)):
            if args.only_limit and limit is None:
                break
            post(url, f"{path}/models/context", {**base, "token_limit": limit})
            for question in QUESTIONS:
                for text in question[1:3]:
                    began = time.monotonic()
                    body = {**base, "agent_id": WHO, "tick": LAST, "to": "vito"}
                    body |= {"subject_id": question[0], "prompt": text, **model}
                    row = {"when": way, "day": DAYS, "question": text}
                    try:
                        reply = post(url, f"{path}/agents/{WHO}/respond", body)
                    except HTTPError as error:
                        save({**row, "grade": "refused", "status": error.code})
                        continue
                    said = reply["response"]
                    ids = said["evidence_memory_ids"]
                    row |= {"grade": grade(question, DAYS, said["text"])}
                    row |= {"answer": said["text"], "usage": reply["usage"]}
                    row |= {"loan_belief": said["loan_belief"]}
                    row |= {"evidence": {key: texts.get(key) for key in ids}}
                    row |= {"context": reply.get("context")}
                    save({**row, "seconds": round(time.monotonic() - began, 1)})


if __name__ == "__main__":
    main()
