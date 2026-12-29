# Memories that stopped being true

Status: **tried and not adopted** (2026-12-28). The engines keep `context-v2`.

## Result

Step 1 below was implemented in both engines (commit `26308ff`) and measured on
seeds 41 to 43, which nobody had used, with the same model and limit. The mark
followed the generator's replaced facts; the rule over real beliefs was checked
separately in both engines. Right answers:

| Question | `context-v2` | with `outdated: true` |
|---|---|---|
| **fact that changed, about now** | **87/108** | **85/108** |
| value just before the current one | 34/108 | 28/108 |
| old fact | 108/108 | 108/108 |
| asked in the other language | 105/108 | 104/108 |
| how many times | 72/72 | 72/72 |
| yesterday | 70/72 | 69/72 |

- For the present, 13 answers were gained and 15 lost (exact sign test,
  p = 0.85). The gain of the first experiment, reported below, **did not
  repeat**.
- With the old values discredited, the model often took another memory of the
  same person as the answer: "sold fish at the market" for a job, "said money
  is tight this month" for a debt.
- In the reference experiments the rule would mark 30 of 1,104 memories, in 5
  of 28 runs: illnesses that ended and rumors that were corrected.

The condition for keeping it was an improvement about the present, so the code
was removed. It is worth trying again only with a larger chat model or if real
runs show residents answering with old facts. All answers are in
[answers-qwen3.5-9b-outdated.jsonl](../retrieval-eval/results/answers-qwen3.5-9b-outdated.jsonl)
(`context-v3` is the marked version). The rest of this page is the proposal as
it was written before that measurement.

## Problem

A resident remembers "Olga started working at the market" and, later, "Olga
started working at the bakery". Both memories are active and both go to the
chat model. With `context-v2` the prompt says that the smaller `days_ago` is
true now, and the local 9B model of the
[answers evaluation](../retrieval-eval/README.md#answers-of-a-chat-model-2026-12-28)
still missed 26 of 108 questions about a home, job or debt that had changed.

## Would marking help?

A throwaway experiment told the prompt which memories had been replaced, taken
from the generator of the synthetic lives. Same model, same lives (seeds 31 to
33; 300, 1,000 and 5,000 memories), limit of 2,000 estimated tokens:

| Replaced memories | Right about now | Right about before |
|---|---|---|
| sent as today | 82/108 | 27/108 |
| sent with `outdated: true` | 94/108 | 24/108 |
| left out | 99/108 | 6/108 |

The answers are in
[outdated-first-experiment.jsonl](../retrieval-eval/results/outdated-first-experiment.jsonl)
(`now`, `mark` and `drop` are the three rows).

"Before" asks for the value just before the current one ("Where did Olga live
before the current home?").

- Marking helps with the present (14 gained, 2 lost; exact sign test,
  p = 0.004) and does not measurably change the past (10 gained, 13 lost).
- Leaving them out is not measurably better than marking for the present and
  makes the resident forget the past.
- This is a **ceiling**: the experiment knew every replacement. The model is
  poor at questions about the past in every row; marking does not fix that.

## Proposal

Mark, never remove, and take the mark from what the engine already stores.

A belief has a subject, a predicate, a value, the memory behind it and the
ticks when it was held. Revising it closes the old row. So a memory is
outdated at tick T when both are true:

1. it is the evidence of a belief closed at or before T;
2. it is not the evidence of any belief still held at T.

It is computed when the context is built. No table, column, migration or model
call is needed; both engines run the same query, and forks and past ticks work
because beliefs already keep their history. The memory goes to the model with
`outdated: true` and one more sentence in the system message. Only runs with a
[context budget](models.md#context-budget) change; the revision becomes
`context-v3`, so cassettes recorded with `context-v2` miss again.

`loan_status` stays out of the rule. "I lent Joao 50 units" is something that
happened and holds the amount; it is still true after the loan is overdue or
paid, and the reply already receives the current `loan_belief`.

### What it covers

| Origin of the fact | Covered |
|---|---|
| Subsystem beliefs: health, partner, owner, faith, opinion of a candidate, rumors | yes |
| Memory written through the API, with the belief revised by the caller | yes |
| `hire`, `fire`, `lease`, `sell_property` | no: the engine writes the memory and no belief |
| Free text with no belief ("Olga now lives in...") | no |

## Alternatives

- **A chat model reads each memory and names its fact.** Covers free text, but
  adds one paid call per memory, can mark a true memory as outdated, and needs
  its own record and replay to keep runs reproducible.
- **Similar text with a different value means replacement.** Cheap, but
  "Fabio lent me a net" and "Fabio lent me a boat" are similar and both true.
  It would need its own measurement before being trusted.
- **Leave replaced memories out.** Rejected by the table above.

## Steps

1. Add the rule and the mark to both engines, with a shared fixture and a check
   against real beliefs. Move the experiment into `answers.py`, creating the
   facts as beliefs, and use new seeds. Keep it only if questions about the
   present improve and the other kinds do not get worse.
2. Decide about `hire`, `fire`, `lease` and `sell_property`. Writing beliefs
   for them changes the snapshots and digests of existing scenarios, so it
   must be a separate change, opt-in per run.
3. Consider free text only if real runs show many replaced facts without a
   belief.

## Risks

- A belief can be revised for a wrong reason, such as a rumor. The mark then
  repeats that mistake; the memory is still sent, so the model sees both.
- A memory that supports two facts is not marked while one of them holds. This
  is deliberate: it is better to miss a mark than to discredit a true memory.
- How many memories the current scenarios would mark was not counted. Step 1
  must report it.
