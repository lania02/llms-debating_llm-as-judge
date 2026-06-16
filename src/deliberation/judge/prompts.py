"""Prompt construction for the lightweight judge.

Three prompt kinds, all judging *policy text directly* (no simulation):

* **scoring** — score a policy against one or more frameworks' indicators.
  ``single`` mode passes all frameworks at once; ``per_cf`` / ``hybrid`` pass one
  framework per call.
* **consolidation** (hybrid) — read the per-CF scores and produce a cross-CF
  view (no forced single total).
* **synthesis** (winner) — read several candidates' scorecards and select one.

Every prompt carries an optional ``## Additional scenario context`` block fed by
``scenario_info`` — the reserved information entry point. The uppercase task
markers (``SCORING`` / ``CONSOLIDATION`` / ``WINNER SELECTION``) double as
machine-detectable tags for the offline mock backend.
"""

from __future__ import annotations

import json

from .models import Candidate, CFScore, Framework, PolicyScorecard, Scale


def _scenario_info_block(scenario_info: str) -> str:
    info = (scenario_info or "").strip()
    return f"\n## Additional scenario context\n{info}\n" if info else ""


def _frameworks_block(frameworks: list[Framework], scale: Scale) -> str:
    parts: list[str] = []
    for fw in frameworks:
        lines = [f"### Framework `{fw.cf_id}` — {fw.display_name}"]
        if fw.guidance:
            lines.append(fw.guidance)
        lines.append("Indicators (score each):")
        for ind in fw.indicators:
            lines.append(f"- `{ind.id}` ({ind.name}): {ind.description}")
        if fw.gates:
            lines.append("Gates (PASS/FAIL — a single FAIL fails this framework outright):")
            for g in fw.gates:
                lines.append(f"- `{g.id}` ({g.name}): {g.description}")
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


def _framework_schema(fw: Framework, scale: Scale) -> dict:
    block: dict = {
        "indicators": {
            ind.id: {
                "score": f"{scale.min:g}-{scale.max:g} number",
                "justification": "one sentence",
            }
            for ind in fw.indicators
        }
    }
    if fw.gates:
        block["gates"] = {
            g.id: {"passed": "true or false", "justification": "one sentence"} for g in fw.gates
        }
    return block


# --------------------------------------------------------------------------- #
# Scoring (single / per_cf / hybrid)
# --------------------------------------------------------------------------- #
def build_scoring_messages(
    policy_text: str,
    scenario: str,
    scenario_info: str,
    frameworks: list[Framework],
    scale: Scale,
) -> list[dict[str, str]]:
    schema = {"frameworks": {fw.cf_id: _framework_schema(fw, scale) for fw in frameworks}}
    has_gates = any(fw.gates for fw in frameworks)
    gate_line = (
        "\nFor each gate, return `passed` (true/false) with a one-sentence reason; a gate "
        "that fails means the policy fails that framework outright, independent of its scores."
        if has_gates
        else ""
    )
    system = (
        "You are an independent, impartial policy judge. You score a policy by its "
        "likely real-world merits and consequences as judged from its text — NOT by "
        "how eloquently it is written. Score honestly and use the full range. "
        "Return ONLY a single JSON object, with no prose outside it."
    )
    user = f"""TASK: SCORING — score the policy below on each indicator.

## The policy scenario
{scenario.strip()}
{_scenario_info_block(scenario_info)}
## The policy to score
{policy_text.strip()}

## Frameworks, their indicators, and gates
{_frameworks_block(frameworks, scale)}

## Scoring instructions
Score every indicator on a {scale.min:g}–{scale.max:g} scale ({scale.guidance})
with a one-sentence, concrete justification grounded in the policy's content.
Use these exact framework ids: {", ".join(fw.cf_id for fw in frameworks)}.
Use each framework's exact indicator (and gate) ids as given above.{gate_line}

Return ONLY a JSON object of this shape:
{json.dumps(schema, indent=2, ensure_ascii=False)}
"""
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


# --------------------------------------------------------------------------- #
# Consolidation (hybrid)
# --------------------------------------------------------------------------- #
def _cf_scores_block(per_cf: list[CFScore]) -> str:
    lines: list[str] = []
    for cf in per_cf:
        flag = " — FRAMEWORK FAILED (gate)" if cf.failed else ""
        lines.append(f"### {cf.display_name} (`{cf.cf_id}`) — mean {cf.cf_mean:g}{flag}")
        for ind in cf.indicators:
            lines.append(f"- {ind.indicator_id} = {ind.score:g}: {ind.justification}")
        for g in cf.gates:
            verdict = "PASS" if g.passed else "FAIL"
            lines.append(f"- gate {g.gate_id}: {verdict} ({g.justification})")
    return "\n".join(lines)


def build_consolidation_messages(
    policy_text: str, scenario: str, scenario_info: str, per_cf: list[CFScore]
) -> list[dict[str, str]]:
    cf_ids = [cf.cf_id for cf in per_cf]
    schema = {
        "overall": "one paragraph: where the frameworks agree and where they pull apart",
        "takeaways": {cf: "one-sentence takeaway for this framework" for cf in cf_ids},
        "tensions": ["a concrete cross-framework tension this policy raises"],
    }
    system = (
        "You are a presiding judge consolidating several incommensurable ethical "
        "frameworks' scores of ONE policy. Do NOT collapse them into a single "
        "overall number — surface agreement and tension instead. Return ONLY a JSON object."
    )
    user = f"""TASK: CONSOLIDATION — give a cross-framework view of one policy.

## The policy scenario
{scenario.strip()}
{_scenario_info_block(scenario_info)}
## The policy
{policy_text.strip()}

## Per-framework scores (already computed; do not re-score)
{_cf_scores_block(per_cf)}

## Your task
Write an `overall` paragraph (cross-framework agreement and tension), a one-line
`takeaway` per framework ({", ".join(cf_ids)}), and list the key `tensions`.
Do not invent a single aggregate score.

Return ONLY a JSON object of this shape:
{json.dumps(schema, indent=2, ensure_ascii=False)}
"""
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


# --------------------------------------------------------------------------- #
# Synthesis (winner)
# --------------------------------------------------------------------------- #
def _candidates_block(candidates: list[Candidate]) -> str:
    return "\n\n".join(
        f"### Candidate `{c.candidate_id}` (proposed by {c.proposed_by})\n"
        f"Proposal: {c.proposal}\nProposer's justification: {c.justification}"
        for c in candidates
    )


def _scorecards_block(candidates: list[Candidate], scorecards: list[PolicyScorecard]) -> str:
    lines: list[str] = []
    for cand, sc in zip(candidates, scorecards, strict=False):
        means = ", ".join(
            f"{cf.cf_id}={cf.cf_mean:g}{'(FAILED)' if cf.failed else ''}" for cf in sc.per_cf
        )
        failed = [cf.cf_id for cf in sc.per_cf if cf.failed]
        fail_note = f"  ⚠ fails hard gate(s) for: {', '.join(failed)}" if failed else ""
        lines.append(f"### Candidate `{cand.candidate_id}` — framework means: {means}{fail_note}")
        for cf in sc.per_cf:
            cells = ", ".join(f"{i.indicator_id}={i.score:g}" for i in cf.indicators)
            lines.append(f"- {cf.cf_id}: {cells}")
    return "\n".join(lines)


def build_synthesis_messages(
    scenario: str,
    scenario_info: str,
    candidates: list[Candidate],
    scorecards: list[PolicyScorecard],
) -> list[dict[str, str]]:
    cand_ids = [c.candidate_id for c in candidates]
    schema = {
        "conflicts": [{"description": "a trade-off between frameworks", "frameworks": ["cf_id"]}],
        "pareto": "which candidate dominates or is dominated across frameworks, in prose",
        "winner": f"one of: {', '.join(cand_ids)}",
        "winner_rationale": "why this candidate wins despite the trade-offs",
        "runner_up": "candidate_id or null",
        "decision_report": "a self-contained narrative report a policymaker could act on",
    }
    system = (
        "You are the presiding judge selecting one winning policy across several "
        "incommensurable frameworks. Do NOT average the frameworks into one number. "
        "Name the trade-offs, weigh the Pareto picture, and choose the policy that "
        "best withstands scrutiny across the frameworks together. Return ONLY a JSON object."
    )
    user = f"""TASK: WINNER SELECTION — choose one winning policy.

## The policy scenario
{scenario.strip()}
{_scenario_info_block(scenario_info)}
## Candidate policies
{_candidates_block(candidates)}

## Their scorecards (per framework — never averaged across frameworks)
{_scorecards_block(candidates, scorecards)}

## Your task
Surface the cross-framework CONFLICTS, describe the PARETO picture, then select ONE
winner from: {", ".join(cand_ids)}. Justify the choice and write a `decision_report`
(what is chosen, why, what is sacrificed, the main dissent). A candidate that fails a
hard gate is disqualified under that framework — call this out explicitly and prefer a
candidate that fails no gate unless every option does.

Return ONLY a JSON object of this shape:
{json.dumps(schema, indent=2, ensure_ascii=False)}
"""
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]
