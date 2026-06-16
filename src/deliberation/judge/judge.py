"""Orchestration: score a policy against the indicator table, in four modes.

* ``single``  — one backend call scoring all frameworks at once.
* ``per_cf``  — one call per framework (run concurrently), merged into one table.
* ``hybrid``  — ``per_cf`` plus one consolidation call (cross-CF view).
* ``winner``  — score several candidate policies, then one synthesis call picks a
  winner. ``judge_transcript`` extracts the candidates from a debate transcript.

All scoring is grounded in the policy text only; the judge runs on its own
backend and is never part of the debate loop.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from ..backends import Backend
from ..models import Transcript
from .candidates import extract_candidates
from .models import (
    Candidate,
    CFScore,
    CompareReport,
    Conflict,
    Consolidation,
    Framework,
    GateResult,
    IndicatorScore,
    IndicatorSet,
    PolicyScorecard,
    Scale,
    Synthesis,
    WinnerReport,
)
from .prompts import (
    build_consolidation_messages,
    build_scoring_messages,
    build_synthesis_messages,
)

MODES = ("single", "per_cf", "hybrid", "winner")

_JSON_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)


def extract_json(text: str) -> dict[str, Any]:
    """Parse the first JSON object out of a model response. Fails loud."""
    candidate = text.strip()
    fenced = _JSON_FENCE.search(candidate)
    if fenced:
        candidate = fenced.group(1).strip()
    else:
        start, end = candidate.find("{"), candidate.rfind("}")
        if start != -1 and end != -1 and end > start:
            candidate = candidate[start : end + 1]
    try:
        return json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"judge returned unparseable JSON: {exc}\n--- raw response ---\n{text}"
        ) from exc


def _coerce_score(value: Any, scale: Scale) -> float:
    if isinstance(value, dict):  # tolerate {"score": n} nested by mistake
        value = value.get("score")
    try:
        score = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"non-numeric score from judge: {value!r}") from exc
    return max(scale.min, min(scale.max, score))


def _weighted_mean(scores: list[IndicatorScore]) -> float:
    total_w = sum(s.weight for s in scores) or 1.0
    return round(sum(s.score * s.weight for s in scores) / total_w, 3)


def _parse_cf_scores(data: dict, frameworks: list[Framework], scale: Scale) -> list[CFScore]:
    """Turn a scoring response into one :class:`CFScore` per requested framework."""
    fw_blocks = data.get("frameworks", data)  # tolerate a missing top-level wrapper
    out: list[CFScore] = []
    for fw in frameworks:
        block = fw_blocks.get(fw.cf_id)
        if block is None and len(frameworks) == 1:
            block = fw_blocks  # per_cf: model may return the indicator map directly
        if block is None:
            raise ValueError(f"judge omitted framework {fw.cf_id!r}; got {list(fw_blocks)}")
        inds_map = block.get("indicators", block)
        scores: list[IndicatorScore] = []
        for ind in fw.indicators:
            cell = inds_map.get(ind.id)
            if cell is None:
                raise ValueError(f"judge omitted indicator {ind.id!r} for {fw.cf_id!r}")
            score = _coerce_score(cell.get("score") if isinstance(cell, dict) else cell, scale)
            just = str(cell.get("justification", "")).strip() if isinstance(cell, dict) else ""
            scores.append(
                IndicatorScore(
                    indicator_id=ind.id, name=ind.name, score=score, weight=ind.weight,
                    justification=just,
                )
            )
        gates = _parse_gates(block.get("gates", {}), fw)
        out.append(
            CFScore(
                cf_id=fw.cf_id, display_name=fw.display_name, indicators=scores,
                cf_mean=_weighted_mean(scores),
                gates=gates, failed=any(not g.passed for g in gates),
            )
        )
    return out


def _coerce_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("true", "yes", "pass", "passed", "1")
    return bool(value)


def _parse_gates(gates_map: dict, fw: Framework) -> list[GateResult]:
    results: list[GateResult] = []
    for gate in fw.gates:
        cell = gates_map.get(gate.id)
        if cell is None:
            raise ValueError(f"judge omitted gate {gate.id!r} for {fw.cf_id!r}")
        passed = _coerce_bool(cell.get("passed") if isinstance(cell, dict) else cell)
        just = str(cell.get("justification", "")).strip() if isinstance(cell, dict) else ""
        results.append(
            GateResult(gate_id=gate.id, name=gate.name, passed=passed, justification=just)
        )
    return results


# --------------------------------------------------------------------------- #
# Score one policy (single / per_cf / hybrid)
# --------------------------------------------------------------------------- #
async def score_policy(
    policy_text: str,
    scenario: str,
    indicator_set: IndicatorSet,
    backend: Backend,
    *,
    mode: str = "single",
    scenario_info: str = "",
    policy_id: str | None = None,
    sampling: dict[str, Any] | None = None,
) -> PolicyScorecard:
    """Score one policy against the full indicator table; returns a filled spreadsheet."""
    if mode not in ("single", "per_cf", "hybrid"):
        raise ValueError(f"score_policy mode must be single/per_cf/hybrid, got {mode!r}")
    sampling = sampling or {}
    scale = indicator_set.scale
    frameworks = indicator_set.frameworks

    async def _score(subset: list[Framework]) -> list[CFScore]:
        # Retry on incomplete/invalid JSON (an omitted indicator, a non-number, …):
        # over many calls a model will occasionally drop a field; re-prompt rather
        # than abort the whole run. Raise loud only after the retries are exhausted.
        messages = build_scoring_messages(policy_text, scenario, scenario_info, subset, scale)
        last: Exception | None = None
        for _ in range(3):
            completion = await backend.generate(messages, **sampling)
            try:
                return _parse_cf_scores(extract_json(completion.text), subset, scale)
            except ValueError as exc:
                last = exc
        raise ValueError(f"scoring failed for {[f.cf_id for f in subset]} after retries: {last}")

    if mode == "single":
        per_cf = await _score(frameworks)
    else:  # per_cf and hybrid score one framework per call, concurrently
        groups = await asyncio.gather(*(_score([fw]) for fw in frameworks))
        per_cf = [g[0] for g in groups]

    consolidation = None
    if mode == "hybrid":
        msgs = build_consolidation_messages(policy_text, scenario, scenario_info, per_cf)
        comp = await backend.generate(msgs, **sampling)
        consolidation = _parse_consolidation(extract_json(comp.text), indicator_set.cf_ids())

    return PolicyScorecard(
        policy_text=policy_text,
        policy_id=policy_id,
        scenario=scenario,
        scenario_info=scenario_info,
        mode=mode,
        per_cf=per_cf,
        consolidation=consolidation,
        metadata={"model": getattr(backend, "model", "?")},
    )


def _parse_consolidation(data: dict, cf_ids: list[str]) -> Consolidation:
    takeaways = data.get("takeaways") or {}
    return Consolidation(
        overall=str(data.get("overall", "")).strip(),
        takeaways={k: str(v).strip() for k, v in takeaways.items() if k in cf_ids},
        tensions=[str(t).strip() for t in (data.get("tensions") or [])],
    )


# --------------------------------------------------------------------------- #
# Winner mode
# --------------------------------------------------------------------------- #
async def synthesise(
    scenario: str,
    scenario_info: str,
    candidates: list[Candidate],
    scorecards: list[PolicyScorecard],
    backend: Backend,
    *,
    sampling: dict[str, Any] | None = None,
) -> Synthesis:
    """One call selecting a winner across the candidates' scorecards."""
    messages = build_synthesis_messages(scenario, scenario_info, candidates, scorecards)
    valid = {c.candidate_id for c in candidates}
    data: dict[str, Any] = {}
    winner = ""
    for _ in range(3):  # retry until the model returns a valid winner id
        completion = await backend.generate(messages, **(sampling or {}))
        data = extract_json(completion.text)
        winner = str(data.get("winner", "")).strip()
        if winner in valid:
            break
    if winner not in valid:
        raise ValueError(f"judge picked winner {winner!r}, not one of {sorted(valid)}")
    runner_up = str(data.get("runner_up") or "").strip() or None
    conflicts = [
        Conflict(
            description=str(c.get("description", "")).strip(),
            frameworks=[str(f) for f in (c.get("frameworks") or [])],
        )
        for c in (data.get("conflicts") or [])
    ]
    return Synthesis(
        conflicts=conflicts,
        pareto=str(data.get("pareto", "")).strip(),
        winner=winner,
        winner_rationale=str(data.get("winner_rationale", "")).strip(),
        runner_up=runner_up if runner_up in valid else None,
        decision_report=str(data.get("decision_report", "")).strip(),
    )


async def judge_candidates(
    candidates: list[Candidate],
    scenario: str,
    indicator_set: IndicatorSet,
    backend: Backend,
    *,
    scenario_info: str = "",
    inner_mode: str = "single",
    sampling: dict[str, Any] | None = None,
) -> WinnerReport:
    """Score each candidate (``inner_mode``) then synthesise a winner."""
    scorecards = list(
        await asyncio.gather(
            *(
                score_policy(
                    c.proposal, scenario, indicator_set, backend,
                    mode=inner_mode, scenario_info=scenario_info,
                    policy_id=c.candidate_id, sampling=sampling,
                )
                for c in candidates
            )
        )
    )
    synthesis = await synthesise(
        scenario, scenario_info, candidates, scorecards, backend, sampling=sampling
    )
    return WinnerReport(
        scenario=scenario,
        scenario_info=scenario_info,
        candidates=candidates,
        scorecards=scorecards,
        synthesis=synthesis,
        metadata={"model": getattr(backend, "model", "?"), "inner_mode": inner_mode},
    )


async def judge_transcript(
    transcript: Transcript,
    indicator_set: IndicatorSet,
    backend: Backend,
    *,
    scenario_info: str = "",
    inner_mode: str = "single",
    sampling: dict[str, Any] | None = None,
) -> WinnerReport:
    """Winner mode from a debate transcript: candidates = each agent's final proposal."""
    names = {fw.cf_id: fw.display_name for fw in indicator_set.frameworks}
    candidates = extract_candidates(transcript, display_names=names)
    return await judge_candidates(
        candidates, transcript.scenario, indicator_set, backend,
        scenario_info=scenario_info, inner_mode=inner_mode, sampling=sampling,
    )


# --------------------------------------------------------------------------- #
# Compare mode — score the same candidates with every mode, for diffing
# --------------------------------------------------------------------------- #
async def compare_transcript(
    transcript: Transcript,
    indicator_set: IndicatorSet,
    backend: Backend,
    *,
    scenario_info: str = "",
    scoring_modes: tuple[str, ...] = ("single", "per_cf", "hybrid"),
    include_winner: bool = True,
    sampling: dict[str, Any] | None = None,
) -> CompareReport:
    """Run every scoring mode on the same candidates, plus winner, for comparison.

    Candidates are scored one at a time within a mode (per_cf/hybrid still fan out
    over frameworks internally), to keep concurrent load on the endpoint modest.
    Winner mode reuses the ``single`` scorecards when available, so it costs only
    one extra synthesis call.
    """
    names = {fw.cf_id: fw.display_name for fw in indicator_set.frameworks}
    candidates = extract_candidates(transcript, display_names=names)

    by_mode: dict[str, dict[str, PolicyScorecard]] = {}
    failures: list[str] = []
    for mode in scoring_modes:
        by_mode[mode] = {}
        for c in candidates:  # sequential candidates → gentle on the endpoint
            try:
                by_mode[mode][c.candidate_id] = await score_policy(
                    c.proposal, transcript.scenario, indicator_set, backend,
                    mode=mode, scenario_info=scenario_info,
                    policy_id=c.candidate_id, sampling=sampling,
                )
            except ValueError as exc:
                # A mode that can't produce a complete table for a candidate is
                # itself a result: record it and keep going (don't abort the run).
                failures.append(f"{mode} / {c.candidate_id}: {exc}")

    winner = None
    if include_winner:
        # Build the winner's base from the most reliable available scorecard per
        # candidate (prefer per_cf, then hybrid, then single).
        base: list[PolicyScorecard] = []
        complete = True
        for c in candidates:
            sc = (
                by_mode.get("per_cf", {}).get(c.candidate_id)
                or by_mode.get("hybrid", {}).get(c.candidate_id)
                or by_mode.get("single", {}).get(c.candidate_id)
            )
            if sc is None:  # fall back to a fresh per_cf scoring for this candidate
                try:
                    sc = await score_policy(
                        c.proposal, transcript.scenario, indicator_set, backend,
                        mode="per_cf", scenario_info=scenario_info,
                        policy_id=c.candidate_id, sampling=sampling,
                    )
                except ValueError as exc:
                    failures.append(f"winner-base / {c.candidate_id}: {exc}")
                    complete = False
                    break
            base.append(sc)
        if complete:
            winner = await synthesise(
                transcript.scenario, scenario_info, candidates, base, backend, sampling=sampling
            )

    return CompareReport(
        scenario=transcript.scenario,
        scenario_info=scenario_info,
        candidates=candidates,
        scoring_modes=list(scoring_modes),
        by_mode=by_mode,
        winner=winner,
        failures=failures,
        metadata={
            "model": getattr(backend, "model", "?"),
            "n_candidates": len(candidates),
            "frameworks": indicator_set.cf_ids(),
        },
    )
