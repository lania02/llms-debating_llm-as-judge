"""An offline mock backend so ``--mock`` exercises every mode without a network.

It detects the task from the prompt's uppercase marker
(``SCORING`` / ``CONSOLIDATION`` / ``WINNER SELECTION``) and returns a
well-formed, deterministic JSON response of the right shape for that task. Scores
follow a fixed repeating pattern so the rendered table is non-trivial.
"""

from __future__ import annotations

from typing import Any

from ..models import Completion
from .models import IndicatorSet

_SCORE_CYCLE = [7.0, 6.0, 8.0, 5.0, 9.0]


class MockBackend:
    """Backend protocol impl returning canned, schema-valid JSON per task."""

    model = "mock"

    def __init__(self, indicator_set: IndicatorSet, candidate_ids: list[str] | None = None) -> None:
        self.indicator_set = indicator_set
        self.candidate_ids = candidate_ids or []
        self.calls = 0

    async def generate(self, messages: list[dict[str, Any]], **sampling: Any) -> Completion:
        self.calls += 1
        blob = "\n".join(m.get("content", "") for m in messages)
        if "WINNER SELECTION" in blob:
            return Completion(text=self._synthesis())
        if "CONSOLIDATION" in blob:
            return Completion(text=self._consolidation())
        return Completion(text=self._scoring())

    # --- canned responses ---------------------------------------------
    def _scoring(self) -> str:
        import json

        n = 0
        frameworks: dict[str, Any] = {}
        for fw in self.indicator_set.frameworks:
            inds: dict[str, Any] = {}
            for ind in fw.indicators:
                inds[ind.id] = {
                    "score": _SCORE_CYCLE[n % len(_SCORE_CYCLE)],
                    "justification": f"mock score for {ind.id}",
                }
                n += 1
            block: dict[str, Any] = {"indicators": inds}
            if fw.gates:  # mock passes every gate by default
                block["gates"] = {
                    g.id: {"passed": True, "justification": f"mock gate {g.id} passes"}
                    for g in fw.gates
                }
            frameworks[fw.cf_id] = block
        return "```json\n" + json.dumps({"frameworks": frameworks}) + "\n```"

    def _consolidation(self) -> str:
        import json

        cf_ids = self.indicator_set.cf_ids()
        return json.dumps(
            {
                "overall": "Mock consolidation: frameworks broadly agree, tension on coercion.",
                "takeaways": {cf: f"mock takeaway for {cf}" for cf in cf_ids},
                "tensions": ["welfare scale vs. relational dignity"],
            }
        )

    def _synthesis(self) -> str:
        import json

        cids = self.candidate_ids
        return json.dumps(
            {
                "conflicts": [{"description": "mock conflict", "frameworks": cids[:1]}],
                "pareto": "mock Pareto picture.",
                "winner": cids[0] if cids else "",
                "winner_rationale": "mock rationale.",
                "runner_up": cids[1] if len(cids) > 1 else None,
                "decision_report": "mock decision report.",
            }
        )
