# LLM-as-Judge: comparing the four scoring modes (real AGNES run)

This report compares the judge's four modes — `single`, `per_cf`, `hybrid`,
`winner` — on a **real** debate, scored by a real model. The goal is to decide
which mode to iterate on, since the four are not yet known to be equivalent.

## Setup

| | |
|---|---|
| Scenario | Street homelessness in Barcelona (`scenarios/homelessness_bcn_explicit.md`) |
| Debaters | 4 agents — `mill`, `rawls`, `kant`, `nussbaum` (`configs/agnes_debate.yaml`, T=2) |
| Candidates | the 4 final proposals (all are Housing-First variants, so they are *close*) |
| Judge | AGNES `agnes-2.0-flash` (OpenAI-compatible), temperature 0.2, all **6** frameworks |
| Command | `python -m deliberation.judge.run --mode compare --transcript outputs/transcript_agnes.jsonl` |
| Raw data | `outputs/compare_agnes/{report.md,report.csv,report.json}` |

Each scoring mode produces a `cf_mean` (0–10, weighted mean of a framework's
indicators) for every candidate × framework cell. There are 4 candidates × 6
frameworks = **24 cells per mode**.

## The four methods (mechanics)

| Mode | LLM calls (here) | What it does | Output |
|---|---|---|---|
| `single` | 1 per policy | scores **all 6 frameworks in one call** | one filled table |
| `per_cf` | 6 per policy | scores **one framework per call** (concurrent), merged | one filled table |
| `hybrid` | 6 + 1 per policy | `per_cf` **plus a consolidation call** (cross-framework narrative) | table + consolidation |
| `winner` | (N policies × per_cf) + 1 | scores every candidate, then **1 synthesis call picks a winner** | a decision |

The first three score a single policy; `winner` operates over the whole
candidate set. `compare` runs all of them on the same inputs.

---

## Findings

### 1. `single` is systematically *stingier* than `per_cf` / `hybrid`

Averaged over all 24 candidate×framework cells:

| Mode | mean `cf_mean` | min | max |
|---|---|---|---|
| `single` | **7.61** | 5.8 | 8.67 |
| `per_cf` | **8.07** | 6.2 | 9.67 |
| `hybrid` | **8.05** | 6.2 | 9.5 |

- `per_cf − single = +0.46`, `hybrid − single = +0.44` (consistent direction).
- **`single` is the lowest of the three modes in 20 of 24 cells.**

Why: scoring all six frameworks in one shot induces *implicit normalisation* —
the model spreads its scores across frameworks and compresses them. Scoring a
framework **in isolation** (`per_cf`/`hybrid`) lets the model judge each one on
its own absolute terms, which here is more generous. **The mode changes the
absolute score level**, not just the wording.

### 2. The modes disagree on *which policy is best* in 4 of 6 frameworks

For each framework, the candidate with the highest `cf_mean`:

| Framework | `single` | `per_cf` | `hybrid` | agree? |
|---|---|---|---|---|
| mill (Utilitarian) | `mill` | `mill` | `mill` | yes |
| rawls (Justice) | `mill` | `rawls` | `nussbaum` | **NO** |
| aristotle (Virtue) | `mill` | `mill` | `mill` | yes |
| kant (Deontology) | `mill` | `rawls` | `kant` | **NO** |
| nussbaum (Capability) | `kant` | `rawls` | `kant` | **NO** |
| confucius (Confucian) | `mill` | `nussbaum` | `rawls` | **NO** |

This is the most important finding. **`single` exhibits a halo / anchor bias**:
it names `mill` — the globally strongest candidate — the leader in **5 of 6
frameworks**, even under Rawls and Confucius where a justice- or relational-
oriented policy should win. Holding all frameworks in one context, the model
lets one strong candidate dominate every column.

`per_cf` and `hybrid`, judging each framework independently, let each framework
pick its *own* champion (leaders are spread across `mill`/`rawls`/`nussbaum`/
`kant`). Because the four candidates are close Housing-First variants, small
score differences flip the ranking — so **when policies are similar, the choice
of mode matters more for the verdict, not less.**

### 3. `hybrid` ≈ `per_cf` on the numbers — its value is the narrative

`hybrid − per_cf = −0.02` on average: the consolidation step **does not change
the scores**. What it adds is a genuine cross-framework layer that `per_cf`
lacks — an `overall` paragraph, a one-line takeaway per framework, and named
tensions, e.g.:

> *"Tension between the ethical demand for unconditional inclusion (Rawls/Kant/
> Confucius) and the practical necessity of fiscal temperance (Aristotle/Mill)."*

So `hybrid` = `per_cf` scores **+** a qualitative synthesis, at the cost of one
extra call. If you only need numbers, `per_cf` suffices; if you need a reviewer-
facing read of the trade-offs, `hybrid` earns its extra call.

### 4. `winner` mode gives a holistic pick that diverges from `single`

`winner` selected **`rawls`** (runner-up `nussbaum`), reasoning explicitly about
trade-offs and hard gates — *"the only candidate that does not fail any hard gate
… a defensible balance of justice, rights, and practical feasibility."*

Note this **disagrees with `single`'s mill-centric ranking**: a single-call
table read naively would crown `mill` almost everywhere, whereas the dedicated
synthesis weighs the frameworks against each other and picks `rawls`. The
selection step is doing real work that a per-framework table does not.

### 5. Hard gates are stable across modes

Both gated frameworks (Rawls: *basic rights*; Kant: *treats-as-ends*) returned
**PASS for every candidate under every mode** — unsurprising, since all four
policies explicitly reject enforcement/criminalisation. The gate verdict did not
flip with mode: gates are the most robust part of the judgment.

### 6. Reliability: `single`'s one-shot output is more fragile

In an earlier run, `single` mode **systematically dropped an indicator**
(`veil_of_ignorance_endorsement` for Rawls) and failed to produce a complete
table for a candidate **even after 3 retries** — the large one-shot JSON is more
prone to omitted fields. `per_cf`/`hybrid`, emitting a small per-framework JSON,
did not have this problem. (The reported run later succeeded 24/24, but the
fragility is real and motivated the per-cell retry + resilience now in the code.)

---

## Interpretation — which mode for what

| Use case | Recommended mode | Why |
|---|---|---|
| Fast iteration on indicators/prompts | `per_cf` | most reliable, per-framework scores on absolute terms, concurrent |
| Cheapest rough pass | `single` | 1 call — but expect compressed scores and a halo toward the strongest candidate; treat its *rankings* with suspicion |
| Reviewer-facing assessment of one policy | `hybrid` | `per_cf` numbers + a cross-framework narrative of the trade-offs |
| Selecting a winner among debated policies | `winner` | the only mode that weighs incommensurable frameworks against each other and respects hard gates |

**Headline:** the four modes are **not interchangeable**. They agree on hard
gates and on the easy framework (utilitarian → `mill`), but they diverge on
absolute score level (`single` ≈ 0.45 pts lower) and, more consequentially, on
**which policy wins a given framework (4/6 disagree)**. `single`'s convenience
comes with a measurable halo bias; `per_cf` is the reliable scoring workhorse;
`hybrid` adds narrative for ~one extra call; `winner` is the right tool when the
deliverable is a decision.

## Caveats

This is **one debate, one seed, one judge model, one scenario, four close
candidates** — directional evidence, not a statistically established result. The
modest average spread (0.70 pts, max 2.2) is partly because the candidates are
all Housing-First variants. To harden these findings: repeat across seeds and
scenarios, use more dissimilar candidate policies, and (the real test) check each
mode's scores against a small human-expert gold set — without that anchor we can
say the modes *differ*, but not yet which is *more correct*.

## Reproduce

```bash
python -m deliberation.run        --config configs/agnes_debate.yaml          # debate → transcript
python -m deliberation.judge.run  --mode compare \
    --transcript outputs/transcript_agnes.jsonl --out outputs/compare_agnes   # 4-mode comparison
```
