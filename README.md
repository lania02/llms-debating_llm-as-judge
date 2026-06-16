# Multi-Agent CF Deliberation (Minimal Core)

Several LLM agents, each grounded in a distinct **Conceptual Framework (CF)**
(virtue ethics, utilitarianism, Confucianism, …), deliberate on a policy
scenario over `T` rounds. The run produces a **Transcript**: a structured,
losslessly serialisable record of the discussion, designed so it can later be
scored and replayed as a reinforcement-learning rollout without regeneration.

## Install

```bash
conda activate deliberation        # or any Python >= 3.11 environment
pip install -e .
# optional extras:
pip install -e ".[dev]"            # pytest, mypy, ruff
pip install -e ".[local,pretty]"  # vLLM/OpenAI client, rich render()
```

API backends read credentials from environment variables (e.g.
`OPENAI_API_KEY`). Keys are never hard-coded.

## Run

```bash
python -m deliberation.run --config configs/default.yaml
```

This loads the scenario, builds each `CFAgent`, runs a round-robin debate,
writes a JSONL transcript to `output:`, and prints `transcript.render()`.

## Concepts

- **Turn** — one agent's contribution in a round: an *agent-decided, capped
  trajectory of Steps*. Each iteration the agent chooses to call a tool (e.g.
  search the transcript) or to finalise its proposal, up to `max_calls` backend
  calls (default 5).
- **Step** — one call within a turn: an LLM generation (`kind="llm"`) or a
  pure-function tool execution (`kind="tool"`). Every LLM Step keeps the exact
  `messages_sent` and its `Completion` (with optional `logprobs`/`token_ids`),
  so the flattened sequence of LLM Steps is a valid multi-step rollout.
- **Transcript** — `scenario` + `rounds`; round-trips losslessly through
  `to_jsonl` / `from_jsonl`, including all Steps.

## Adding a CF

Drop a folder under `agents/` with a `cf.md` (optional YAML frontmatter for
`cf_id` / `display_name`), optional `agent.yaml` (backend, skills, turn config),
and optional `skills/*.md`. Add a config entry. No core code change is needed.

## Swapping a backend

Edit the agent's `backend:` block in the config (`provider: litellm` or
`provider: vllm`). No code change. Backends are assigned per agent, so
heterogeneous backends are supported (not required).

## Layout

```
src/deliberation/
  models.py     Completion, StepLabel, Step, Turn, Round, Transcript + utilities
  backends.py   Backend (Protocol), LiteLLMBackend, VLLMBackend
  tools.py      Tool + default pure-function transcript tools
  agent.py      CFAgent + folder loader + intra-turn loop + action parsing
  protocols.py  DebateProtocol (Protocol), RoundRobin
  run.py        CLI entry point
```

## LLM-as-Judge (lightweight scorer)

A judge that scores **policy text directly** against an **indicator table** — no
compiler, no simulation, no metric bundle. Conceptually it *fills a spreadsheet*:
for every conceptual framework (CF), it scores a policy on that framework's
indicators (0–10 + a one-line justification). It iterates in seconds, so the
indicators and prompts themselves are the thing you tune. (For the heavier
consequence-grounded judge that runs an ABM, see the companion project's
`docs/PROJECT_OVERVIEW.md`.)

### Four modes (`--mode`)

| Mode | Calls | What it does |
|---|---|---|
| `single` | 1 | One call scores the **whole table** (all CFs at once). |
| `per_cf` | N (one per CF) | Each CF scored in its own call, merged into one table. |
| `hybrid` | N + 1 | `per_cf` plus a **consolidation** call (cross-CF agreement & tension; no forced single total). |
| `winner` | (M×1) + 1 | Score **M candidate policies** from a debate transcript, then one **synthesis** call selects a winner. |
| `compare` | all of the above | Run every mode on the same candidates and **diff them** — score levels, per-framework ranking agreement, gate consistency, divergence summary. |

```bash
# offline (mock backend) — try every mode without an API key:
python -m deliberation.judge.run --mock --mode single --policy "Adopt Housing First, fund via reallocated enforcement budgets."
python -m deliberation.judge.run --mock --mode hybrid --policy-file policy.txt --out outputs/judge
python -m deliberation.judge.run --mock --mode winner --transcript outputs/transcript_explicit.jsonl

# live (AGNES / OpenAI-compatible via the openai SDK; key in .env), with extra context:
python -m deliberation.judge.run --mode per_cf --policy-file policy.txt \
    --scenario-info "Budget €10M; 40% of rough sleepers are undocumented."

# compare all modes on one debate's candidates:
python -m deliberation.judge.run --mode compare --transcript outputs/transcript_agnes.jsonl --out outputs/compare_agnes
```

A real run of `compare` and what the four modes actually differ on is written up
in **[docs/mode_comparison.md](docs/mode_comparison.md)** (TL;DR: `single`
under-scores ~0.45 pt and has a halo bias; `per_cf` is the reliable workhorse;
`hybrid` adds a narrative for one extra call; `winner` is for picking a decision).

**Backends.** The judge and debaters talk to any OpenAI-compatible endpoint
(default **AGNES** `agnes-2.0-flash`) via the `openai` SDK; credentials load from
`.env` (`AGNES_API_KEY` / `AGNES_API_BASE_URL`). `--mock` needs no key.

`--out <dir>` writes `report.md`, `report.csv` (the literal spreadsheet) and
`report.json`. `--scenario-info` / `--scenario-info-file` is the reserved entry
point for extra context — it is injected into every prompt.

- **Indicators** live in `src/deliberation/judge/indicators.yaml` — id / name /
  description (+ optional `weight`) per CF, plus the scoring scale. **Edit this
  file to change what the judge measures**; per-CF means are a weighted average
  of the indicator scores. Six frameworks ship: **Utilitarianism (Mill)**,
  **Justice as Fairness (Rawls)**, **Virtue Ethics (Aristotle)**, **Categorical
  Imperative (Kant)**, **Capability Approach (Nussbaum)**, **Confucian Ethics**.
- **Hard-fail gates.** A framework may declare `gates` — PASS/FAIL conditions
  (e.g. Rawls: basic rights respected; Kant: treats people as ends, not objects).
  A single failed gate marks the framework **FAILED** for that policy outright —
  an immediate fail, *not* a low score — independent of its indicator means.
- **Frameworks are never averaged together** — each CF stays a separate row
  group; `winner`/`hybrid` surface the trade-offs (and any gate failures)
  explicitly instead of a hidden mean. The judge runs on its own backend and
  never joins the debate loop.

> Each of the judge's six frameworks now has a matching **debate agent** in
> `agents/` — `mill`, `rawls`, `aristotle`, `kant`, `nussbaum`, `confucius` —
> all wired into `configs/default.yaml`, so the debate panel and the judge panel
> line up.

```
src/deliberation/judge/
  indicators.yaml  the indicator table (the spreadsheet definition) — tune this
  models.py        IndicatorSet + scored outputs (PolicyScorecard, WinnerReport)
  indicators.py    load indicators.yaml
  candidates.py    extract candidate policies from a Transcript (winner mode)
  prompts.py       scoring / consolidation / synthesis prompts (+ scenario_info)
  judge.py         orchestration (4 modes) + robust JSON parsing
  mock.py          offline MockBackend for --mock
  report.py        render markdown / CSV (the spreadsheet)
  run.py           CLI entry point
```

## Scope

In scope: the deliberation core **plus a lightweight LLM-as-judge** (`judge/`).
**Out of scope** (clean seams left): the heavier consequence-grounded judge
(ABM-in-the-loop), credit assignment, and RL training.
