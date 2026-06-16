"""Data models for the lightweight LLM-as-judge.

Two artefacts, one shared scoring core:

* :class:`PolicyScorecard` — the output of ``single`` / ``per_cf`` / ``hybrid``
  mode: one policy scored against the whole indicator table (the "filled
  spreadsheet"), optionally with a cross-CF :class:`Consolidation`.
* :class:`WinnerReport` — the output of ``winner`` mode: several candidate
  policies each scored, plus a :class:`Synthesis` that selects one winner.

The indicator *definition* (:class:`IndicatorSet`) is loaded from
``indicators.yaml`` and is independent of these scored outputs.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


# --------------------------------------------------------------------------- #
# The indicator table definition (loaded from indicators.yaml)
# --------------------------------------------------------------------------- #
class Indicator(BaseModel):
    id: str
    name: str
    description: str
    weight: float = 1.0


class Gate(BaseModel):
    """A PASS/FAIL hard condition. A failed gate fails the whole framework."""

    id: str
    name: str
    description: str


class Framework(BaseModel):
    cf_id: str
    display_name: str
    guidance: str = ""
    indicators: list[Indicator]
    gates: list[Gate] = Field(default_factory=list)

    def indicator_ids(self) -> list[str]:
        return [i.id for i in self.indicators]

    def gate_ids(self) -> list[str]:
        return [g.id for g in self.gates]


class Scale(BaseModel):
    min: float = 0.0
    max: float = 10.0
    guidance: str = ""


class IndicatorSet(BaseModel):
    scale: Scale = Field(default_factory=Scale)
    frameworks: list[Framework]

    def cf_ids(self) -> list[str]:
        return [f.cf_id for f in self.frameworks]

    def framework(self, cf_id: str) -> Framework:
        for f in self.frameworks:
            if f.cf_id == cf_id:
                return f
        raise KeyError(f"no framework {cf_id!r} in indicator set")


# --------------------------------------------------------------------------- #
# Scored outputs
# --------------------------------------------------------------------------- #
class IndicatorScore(BaseModel):
    """One filled cell of the spreadsheet."""

    indicator_id: str
    name: str
    score: float  # on the configured scale; higher = better realises the indicator
    weight: float = 1.0
    justification: str = ""


class GateResult(BaseModel):
    """One framework's verdict on one PASS/FAIL gate for one policy."""

    gate_id: str
    name: str
    passed: bool
    justification: str = ""


class CFScore(BaseModel):
    """One framework's row-group for one policy: indicator cells, gates, a mean."""

    cf_id: str
    display_name: str
    indicators: list[IndicatorScore]
    cf_mean: float  # weighted mean of the indicator scores (derived, not LLM-asked)
    gates: list[GateResult] = Field(default_factory=list)
    failed: bool = False  # True if any gate failed -> the policy fails this framework


class Consolidation(BaseModel):
    """The hybrid-mode cross-CF view of one policy — no forced single total."""

    overall: str  # one paragraph: agreement and tension across frameworks
    takeaways: dict[str, str] = Field(default_factory=dict)  # cf_id -> one-line takeaway
    tensions: list[str] = Field(default_factory=list)


class Candidate(BaseModel):
    """A policy under evaluation (winner mode: one per debating agent)."""

    candidate_id: str
    proposed_by: str
    proposal: str
    justification: str = ""


class PolicyScorecard(BaseModel):
    """One policy scored against the full indicator table (modes 1–3)."""

    policy_text: str
    policy_id: str | None = None  # set when this is a named candidate
    scenario: str
    scenario_info: str = ""
    mode: str
    per_cf: list[CFScore]
    consolidation: Consolidation | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    def cf_means(self) -> dict[str, float]:
        return {c.cf_id: c.cf_mean for c in self.per_cf}


# --- winner mode ----------------------------------------------------------- #
class Conflict(BaseModel):
    description: str
    frameworks: list[str] = Field(default_factory=list)


class Synthesis(BaseModel):
    conflicts: list[Conflict]
    pareto: str
    winner: str  # candidate_id
    winner_rationale: str
    runner_up: str | None = None
    decision_report: str


class WinnerReport(BaseModel):
    """Several candidate policies scored, with one selected as winner (mode 4)."""

    scenario: str
    scenario_info: str = ""
    mode: str = "winner"
    candidates: list[Candidate]
    scorecards: list[PolicyScorecard]  # one per candidate, in candidate order
    synthesis: Synthesis
    metadata: dict[str, Any] = Field(default_factory=dict)


class CompareReport(BaseModel):
    """Mode comparison: the same candidates scored by every mode, for diffing.

    ``by_mode`` maps a scoring mode (single/per_cf/hybrid) to one
    :class:`PolicyScorecard` per candidate; ``winner`` is the verdict of winner
    mode over the same candidates. This is what ``--mode compare`` produces so
    the four methods can be set side by side on identical inputs.
    """

    scenario: str
    scenario_info: str = ""
    mode: str = "compare"
    candidates: list[Candidate]
    scoring_modes: list[str]
    by_mode: dict[str, dict[str, PolicyScorecard]]  # mode -> {candidate_id: scorecard}
    winner: Synthesis | None = None
    failures: list[str] = Field(default_factory=list)  # (mode/candidate) cells that failed
    metadata: dict[str, Any] = Field(default_factory=dict)


# --------------------------------------------------------------------------- #
# (de)serialisation helpers — work for any report type
# --------------------------------------------------------------------------- #
def report_to_json(report: PolicyScorecard | WinnerReport | CompareReport, path: str) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(report.model_dump_json(indent=2), encoding="utf-8")
