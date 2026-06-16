"""Lightweight LLM-as-judge: score policy text against an indicator table.

Scores a policy directly from its text (no simulation), filling a spreadsheet of
per-framework indicators. Four modes:

* ``single``  — one call, the whole table.
* ``per_cf``  — one call per framework, merged.
* ``hybrid``  — ``per_cf`` plus a cross-framework consolidation.
* ``winner``  — score several candidate policies (e.g. each debating agent's final
  proposal) and select one winner.

The indicator table lives in ``indicators.yaml`` — the fastest thing to iterate.
"""

from __future__ import annotations

from .candidates import extract_candidates
from .indicators import DEFAULT_INDICATORS, load_indicators, parse_indicators
from .judge import (
    MODES,
    compare_transcript,
    extract_json,
    judge_candidates,
    judge_transcript,
    score_policy,
    synthesise,
)
from .models import (
    Candidate,
    CFScore,
    CompareReport,
    Conflict,
    Consolidation,
    Framework,
    Gate,
    GateResult,
    Indicator,
    IndicatorScore,
    IndicatorSet,
    PolicyScorecard,
    Scale,
    Synthesis,
    WinnerReport,
    report_to_json,
)
from .report import render_csv, render_markdown

__all__ = [
    "MODES",
    "DEFAULT_INDICATORS",
    "Candidate",
    "CFScore",
    "CompareReport",
    "Conflict",
    "Consolidation",
    "Framework",
    "Gate",
    "GateResult",
    "Indicator",
    "IndicatorScore",
    "IndicatorSet",
    "PolicyScorecard",
    "Scale",
    "Synthesis",
    "WinnerReport",
    "compare_transcript",
    "extract_candidates",
    "extract_json",
    "judge_candidates",
    "judge_transcript",
    "load_indicators",
    "parse_indicators",
    "render_csv",
    "render_markdown",
    "report_to_json",
    "score_policy",
    "synthesise",
]
