"""Deterministic long lives of one resident, with questions of known answer.

`build(size, seed)` returns memories (oldest first) and questions. Every
question lists the memories a reader needs to answer it. Nothing here calls a
model. Kinds of question:

  old       one fact seen once, long ago, asked in other words
  crossed   the same, asked in the other language
  changed   a fact that changed several times: the newest version is needed
  recent    what happened in the last day with one person
  count     every occurrence is needed ("how many times ...")

Most memories are routine: repeated daily events and facts about other people
that share words with the questions. The same questions were also asked before
(`size // 250` times each) and remembered, as the engine does: they match a
question better than its answer and can crowd it out.
"""

import random

PEOPLE = [
    "Ada",
    "Bruno",
    "Cora",
    "Davi",
    "Elisa",
    "Fabio",
    "Gina",
    "Hugo",
    "Iara",
    "Jonas",
    "Katia",
    "Luan",
    "Marta",
    "Nilo",
    "Olga",
    "Paulo",
    "Rita",
    "Saulo",
    "Tereza",
    "Ugo",
    "Vera",
    "Wagner",
    "Yara",
    "Zeca",
]
# (kind of fact, English memory, Portuguese memory, English question, Portuguese question)
FACTS = [
    (
        "{p} broke an arm falling from the ladder.",
        "{p} quebrou o braço ao cair da escada.",
        "What injury did {p} suffer?",
        "Que machucado {p} sofreu?",
    ),
    (
        "{p} hid a brass key under the flower pot.",
        "{p} escondeu uma chave de latão embaixo do vaso.",
        "Where can I find what {p} uses to open the door?",
        "Onde está aquilo que {p} usa para abrir a porta?",
    ),
    (
        "{p} is allergic to shrimp.",
        "{p} tem alergia a camarão.",
        "Which food makes {p} ill?",
        "Que comida faz mal para {p}?",
    ),
    (
        "{p} got married in the chapel by the sea.",
        "{p} se casou na capela perto do mar.",
        "Where was the wedding of {p}?",
        "Onde foi o casamento de {p}?",
    ),
    (
        "{p} was fired from the shipyard.",
        "{p} foi demitido do estaleiro.",
        "Why is {p} out of work?",
        "Por que {p} está sem trabalho?",
    ),
    (
        "{p} is secretly writing a novel.",
        "{p} está escrevendo um romance em segredo.",
        "What is the hidden project of {p}?",
        "Qual é o projeto escondido de {p}?",
    ),
    (
        "{p} grew up on an island without electricity.",
        "{p} cresceu numa ilha sem luz elétrica.",
        "What was the childhood of {p} like?",
        "Como foi a infância de {p}?",
    ),
    (
        "{p} is terrified of thunder.",
        "{p} morre de medo de trovão.",
        "What frightens {p}?",
        "O que assusta {p}?",
    ),
    (
        "{p} lied about the missing money.",
        "{p} mentiu sobre o dinheiro que sumiu.",
        "Can {p} be trusted to tell the truth?",
        "Dá para confiar que {p} fala a verdade?",
    ),
    (
        "{p} saved a child from drowning.",
        "{p} salvou uma criança que se afogava.",
        "What brave thing did {p} do?",
        "Que ato de coragem {p} teve?",
    ),
]
# Asked about the value just before the current one, in the order of CHANGING.
BEFORE = [
    (
        "Where did {p} live before the current home?",
        "Onde {p} morava antes da casa atual?",
    ),
    (
        "What was the job of {p} before the current one?",
        "Qual era o emprego de {p} antes do atual?",
    ),
    (
        "How much was the debt of {p} to me before the current amount?",
        "De quanto era a dívida de {p} comigo antes do valor atual?",
    ),
]
CHANGING = [
    (
        "{p} now lives in the {v} house.",
        "{p} agora mora na casa {v}.",
        "Where does {p} live today?",
        "Onde {p} mora hoje?",
        (
            ("blue", "azul"),
            ("yellow", "amarela"),
            ("stone", "de pedra"),
            ("corner", "da esquina"),
        ),
    ),
    (
        "{p} started working at the {v}.",
        "{p} começou a trabalhar {v}.",
        "What is the current job of {p}?",
        "Qual é o emprego atual de {p}?",
        (
            ("bakery", "na padaria"),
            ("harbor", "no porto"),
            ("school", "na escola"),
            ("market", "na feira"),
        ),
    ),
    (
        "{p} owes me {v} coins now.",
        "{p} agora me deve {v} moedas.",
        "How much is the debt of {p} to me at present?",
        "De quanto é a dívida de {p} comigo no momento?",
        (
            ("ten", "dez"),
            ("thirty", "trinta"),
            ("five", "cinco"),
            ("sixty", "sessenta"),
        ),
    ),
]
COUNTED = [
    (
        "{p} arrived late to the meeting.",
        "{p} chegou atrasado à reunião.",
        "How many times was {p} not on time?",
        "Quantas vezes {p} não foi pontual?",
    ),
    (
        "{p} lent me a fishing net.",
        "{p} me emprestou uma rede de pesca.",
        "How often did {p} let me borrow equipment?",
        "Com que frequência {p} me cedeu equipamento?",
    ),
]
RECENT = [
    (
        "{p} brought me hot soup.",
        "{p} me trouxe sopa quente.",
        "What did {p} do for me yesterday?",
        "O que {p} fez por mim ontem?",
    ),
    (
        "{p} argued with me about the noise.",
        "{p} discutiu comigo por causa do barulho.",
        "What happened with {p} yesterday?",
        "O que aconteceu com {p} ontem?",
    ),
]
ROUTINE = [
    ("I got hungry at the market.", "Fiquei com fome na feira."),
    ("I greeted {p} at the square.", "Cumprimentei {p} na praça."),
    ("{p} sold fish at the market.", "{p} vendeu peixe na feira."),
    ("{p} talked about the weather.", "{p} falou sobre o tempo."),
    ("The tide was high this morning.", "A maré estava alta hoje cedo."),
    ("{p} walked past my house.", "{p} passou em frente à minha casa."),
    ("{p} asked me about the price of bread.", "{p} me perguntou o preço do pão."),
    ("{p} worked late at the harbor.", "{p} trabalhou até tarde no porto."),
    (
        "{p} said the money is short this month.",
        "{p} disse que o dinheiro está curto este mês.",
    ),
    ("I slept badly.", "Dormi mal."),
]
# What a right answer says, as regular expressions in both languages. Written
# before any model was run; answers.py grades with them.
FACT_ANSWERS = [
    r"\barm\b|braço",
    r"\bpot\b|vaso",
    r"shrimp|camar",
    r"chapel|capela",
    r"fired|dismissed|shipyard|demitid|estaleiro",
    r"novel|romance|\bbook\b|livro",
    r"island|ilha|electric|elétrica|sem luz",
    r"thunder|trov",
    r"\bl(ied|ies|ying|iar)\b|ment(iu|ir|iroso)",
    r"child|criança",
]
RECENT_ANSWERS = [r"soup|sopa", r"nois|barulho|argu|discuti"]
NUMBERS = {
    1: "one|uma?",
    2: "two|dois|duas",
    3: "three|três",
    4: "four|quatro",
    5: "five|cinco",
    6: "six|seis",
    10: "ten|dez",
    30: "thirty|trinta",
    60: "sixty|sessenta",
}


def number(value: int) -> str:
    return rf"\b({value}|{NUMBERS[value]})\b"


def value_answer(value: tuple[str, str]) -> str:
    for amount, words in NUMBERS.items():
        if value[0] in words.split("|"):
            return number(amount)
    return rf"\b({value[0]}|{value[1].split()[-1]})\b"


TICKS_PER_DAY = 24
PER_DAY = 10


def build(size: int, seed: int) -> dict:
    rng = random.Random(f"long-memory-{seed}-{size}")
    days = size // PER_DAY
    last = days * TICKS_PER_DAY
    memories: list[dict] = []
    questions: list[dict] = []
    replaced: list[str] = []
    past: list[dict] = []

    def remember(text: str, tick: int, importance: float, affect: float) -> str:
        key = f"m{len(memories):05d}"
        memories.append(
            {
                "id": key,
                "text": text,
                "tick": tick,
                "importance": importance,
                "affect": affect,
            }
        )
        return key

    def ask(
        kind: str,
        person: str,
        text: str,
        needed: list[str],
        answer: str,
        outdated: list[str] | None = None,
    ) -> None:
        questions.append(
            {
                "kind": kind,
                "person": person,
                "text": text,
                "needed": needed,
                "answer": answer,
                "outdated": outdated or [],
            }
        )

    def weight() -> tuple[float, float]:
        # Importance does not depend on whether anyone will ask about it.
        return rng.choice((0.3, 0.4, 0.5, 0.6, 0.7)), rng.choice((0.1, 0.2, 0.4))

    def at(first: float, final: float) -> int:
        return rng.randint(max(1, int(last * first)), max(1, int(last * final)))

    pairs = [(fact, person) for fact in FACTS for person in PEOPLE]
    rng.shuffle(pairs)
    for index, (fact, person) in enumerate(pairs[:48]):
        language = rng.randrange(2)
        key = remember(fact[language].format(p=person), at(0.0, 0.7), *weight())
        if index < 24:
            crossed = index % 2
            question = fact[2 + (language ^ crossed)].format(p=person)
            ask(
                "crossed" if crossed else "old",
                person,
                question,
                [key],
                FACT_ANSWERS[FACTS.index(fact)],
            )
    pairs = [(fact, person) for fact in CHANGING for person in PEOPLE]
    rng.shuffle(pairs)
    for index, (fact, person) in enumerate(pairs[:24]):
        language = rng.randrange(2)
        values = rng.sample(fact[4], 4)
        ticks = sorted(rng.sample(range(1, max(5, int(last * 0.9))), 4))
        keys = [
            remember(
                fact[language].format(p=person, v=value[language]), tick, *weight()
            )
            for value, tick in zip(values, ticks, strict=True)
        ]
        replaced += keys[:-1]
        if index < 12:
            ask(
                "changed",
                person,
                fact[2 + language].format(p=person),
                keys[-1:],
                value_answer(values[-1]),
                [value_answer(value) for value in values[:-1]],
            )
            before = BEFORE[CHANGING.index(fact)][language]
            past.append(
                {
                    "kind": "previous",
                    "person": person,
                    "text": before.format(p=person),
                    "needed": keys[-2:],
                    "answer": value_answer(values[-2]),
                    "outdated": [value_answer(value) for value in values[:-2]],
                }
            )
    pairs = [(fact, person) for fact in COUNTED for person in PEOPLE]
    rng.shuffle(pairs)
    for index, (fact, person) in enumerate(pairs[:16]):
        language = rng.randrange(2)
        keys = [
            remember(fact[language].format(p=person), at(0.0, 0.9), *weight())
            for _ in range(rng.randint(3, 6))
        ]
        if index < 8:
            ask(
                "count",
                person,
                fact[2 + language].format(p=person),
                keys,
                number(len(keys)),
            )
    pairs = [(fact, person) for fact in RECENT for person in PEOPLE]
    rng.shuffle(pairs)
    for index, (fact, person) in enumerate(pairs[:40]):
        language = rng.randrange(2)
        yesterday = index < 8
        tick = (
            rng.randint(last - TICKS_PER_DAY, last - 1) if yesterday else at(0.0, 0.9)
        )
        key = remember(fact[language].format(p=person), tick, *weight())
        if yesterday:
            ask(
                "recent",
                person,
                fact[2 + language].format(p=person),
                [key],
                RECENT_ANSWERS[RECENT.index(fact)],
            )
    # The resident also remembers being asked the same thing before.
    for question in questions:
        for _ in range(size // 250):
            remember(question["text"], at(0.0, 0.95), 0.5, 0.1)
    while len(memories) < size:
        text = rng.choice(ROUTINE)[rng.randrange(2)].format(p=rng.choice(PEOPLE))
        remember(text, rng.randint(1, last), rng.choice((0.2, 0.3, 0.5)), 0.1)
    memories.sort(key=lambda item: (item["tick"], item["id"]))
    # `replaced` are the memories a revised belief would mark as outdated.
    # `past` stays apart so that earlier results keep their question numbers.
    return {
        "now": last,
        "memories": memories,
        "questions": questions,
        "replaced": replaced,
        "past": past,
    }
