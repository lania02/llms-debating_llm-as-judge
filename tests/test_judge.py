"""Offline tests for the lightweight judge — MockBackend, no network.

Covers: indicators.yaml loading, candidate extraction, JSON extraction, all four
modes (single/per_cf/hybrid/winner) filling the table, weighted means, the
scenario_info entry point, markdown + CSV rendering, and a JSON round-trip.
"""

from __future__ import annotations

import asyncio

from deliberation.judge import (
    extract_candidates,
    judge_transcript,
    load_indicators,
    parse_indicators,
    render_csv,
    render_markdown,
    score_policy,
)
from deliberation.judge.judge import extract_json
from deliberation.judge.mock import MockBackend
from deliberation.judge.models import PolicyScorecard, WinnerReport
from deliberation.models import Round, Transcript, Turn

INDICATORS = {
    "scale": {"min": 0, "max": 10, "guidance": "0 low, 10 high"},
    "frameworks": [
        {
            "cf_id": "mill",
            "display_name": "Mill",
            "indicators": [
                {"id": "poverty_reduction", "name": "Poverty reduction",
                 "description": "x", "weight": 2.0},
                {"id": "depth_of_relief", "name": "Depth of relief", "description": "y"},
            ],
        },
        {
            "cf_id": "rawls",
            "display_name": "Rawls",
            "indicators": [{"id": "maximin", "name": "Maximin", "description": "z"}],
            "gates": [
                {"id": "basic_rights", "name": "Basic rights", "description": "no breach"}
            ],
        },
    ],
}


def _iset():
    return parse_indicators(INDICATORS)


def _transcript() -> Transcript:
    t = Transcript(scenario="How should the city respond to street homelessness?")
    t.add_round(
        Round(
            index=0,
            turns=[
                Turn(cf_id="mill", round_idx=0, proposal="Housing First", justification="Welfare."),
                Turn(cf_id="aristotle", round_idx=0, proposal="Pathways", justification="Growth."),
            ],
        )
    )
    return t


def test_load_real_indicators() -> None:
    iset = load_indicators()  # the packaged indicators.yaml
    assert set(iset.cf_ids()) == {"mill", "rawls", "aristotle", "kant", "nussbaum", "confucius"}
    assert all(fw.indicators for fw in iset.frameworks)
    # the two hard-fail frameworks carry gates
    assert iset.framework("rawls").gate_ids() == ["basic_rights"]
    assert iset.framework("kant").gate_ids() == ["treats_as_ends"]


def test_extract_json_fenced_and_bare() -> None:
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('noise {"a": 2} trailing') == {"a": 2}


def test_extract_candidates() -> None:
    cands = extract_candidates(_transcript())
    assert [c.candidate_id for c in cands] == ["mill", "aristotle"]


def _assert_full_table(card: PolicyScorecard, iset) -> None:
    assert {c.cf_id for c in card.per_cf} == set(iset.cf_ids())
    for fw in iset.frameworks:
        cf = next(c for c in card.per_cf if c.cf_id == fw.cf_id)
        assert [i.indicator_id for i in cf.indicators] == fw.indicator_ids()


def test_mode_single() -> None:
    iset = _iset()
    backend = MockBackend(iset)
    card = asyncio.run(
        score_policy("Adopt Housing First.", "scenario", iset, backend, mode="single")
    )
    assert backend.calls == 1  # one call for the whole table
    _assert_full_table(card, iset)
    assert card.consolidation is None
    # weighted mean: mill = (7*2 + 6*1)/3 = 6.667
    mill = next(c for c in card.per_cf if c.cf_id == "mill")
    assert abs(mill.cf_mean - 6.667) < 0.01
    # rawls has a gate; the mock passes it
    rawls = next(c for c in card.per_cf if c.cf_id == "rawls")
    assert [g.gate_id for g in rawls.gates] == ["basic_rights"]
    assert rawls.gates[0].passed is True
    assert rawls.failed is False


class FailGateBackend(MockBackend):
    """Like MockBackend, but every gate FAILS — to exercise the hard-fail path."""

    def _scoring(self) -> str:
        import json

        frameworks = {}
        for fw in self.indicator_set.frameworks:
            inds = {i.id: {"score": 8, "justification": "ok"} for i in fw.indicators}
            block = {"indicators": inds}
            if fw.gates:
                block["gates"] = {
                    g.id: {"passed": False, "justification": "breach"} for g in fw.gates
                }
            frameworks[fw.cf_id] = block
        return json.dumps({"frameworks": frameworks})


def test_gate_failure_marks_framework_failed() -> None:
    iset = _iset()
    backend = FailGateBackend(iset)
    card = asyncio.run(score_policy("p", "s", iset, backend, mode="single"))
    rawls = next(c for c in card.per_cf if c.cf_id == "rawls")
    assert rawls.failed is True  # gate failed -> framework fails despite an 8/10 indicator
    assert rawls.gates[0].passed is False
    mill = next(c for c in card.per_cf if c.cf_id == "mill")
    assert mill.failed is False  # mill has no gate
    assert "FAILED" in render_markdown(card)


def test_mode_per_cf() -> None:
    iset = _iset()
    backend = MockBackend(iset)
    card = asyncio.run(score_policy("p", "s", iset, backend, mode="per_cf"))
    assert backend.calls == len(iset.frameworks)  # one call per framework
    _assert_full_table(card, iset)
    assert card.consolidation is None


def test_mode_hybrid_has_consolidation() -> None:
    iset = _iset()
    backend = MockBackend(iset)
    card = asyncio.run(
        score_policy("p", "s", iset, backend, mode="hybrid", scenario_info="Budget 10M.")
    )
    assert backend.calls == len(iset.frameworks) + 1  # per-CF + consolidation
    _assert_full_table(card, iset)
    assert card.consolidation is not None
    assert card.consolidation.overall
    assert set(card.consolidation.takeaways) <= set(iset.cf_ids())
    assert card.scenario_info == "Budget 10M."
    # renders + CSV without error
    assert "Consolidation" in render_markdown(card)
    assert "indicator_id" in render_csv(card)


def test_mode_winner() -> None:
    iset = _iset()
    transcript = _transcript()
    cand_ids = [c.candidate_id for c in extract_candidates(transcript)]
    backend = MockBackend(iset, candidate_ids=cand_ids)
    report = asyncio.run(judge_transcript(transcript, iset, backend))

    # one scoring call per candidate (single inner mode) + one synthesis call
    assert backend.calls == len(cand_ids) + 1
    assert report.synthesis.winner in cand_ids
    assert [sc.policy_id for sc in report.scorecards] == cand_ids
    for sc in report.scorecards:
        _assert_full_table(sc, iset)

    md = render_markdown(report)
    assert report.synthesis.winner in md
    assert "candidate" in render_csv(report)

    # JSON round-trip
    blob = report.model_dump_json()
    assert WinnerReport.model_validate_json(blob) == report


def test_mode_compare() -> None:
    from deliberation.judge import CompareReport, compare_transcript

    iset = _iset()
    transcript = _transcript()
    cand_ids = [c.candidate_id for c in extract_candidates(transcript)]
    backend = MockBackend(iset, candidate_ids=cand_ids)
    report = asyncio.run(compare_transcript(transcript, iset, backend))

    # every scoring mode produced a scorecard per candidate (keyed by candidate id)
    assert set(report.scoring_modes) == {"single", "per_cf", "hybrid"}
    for mode in report.scoring_modes:
        assert set(report.by_mode[mode]) == set(cand_ids)
    assert report.failures == []
    assert report.winner is not None
    assert report.winner.winner in cand_ids

    md = render_markdown(report)
    assert "mode comparison" in md.lower()
    assert "Divergence summary" in md
    assert "mode" in render_csv(report).splitlines()[0]

    blob = report.model_dump_json()
    assert CompareReport.model_validate_json(blob) == report
