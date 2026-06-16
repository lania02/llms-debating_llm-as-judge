"""Extract candidate policies from a debate :class:`Transcript`.

In the lightweight design, the policies under evaluation are exactly the
debating agents' *final* proposals — one candidate per agent. The judge then
scores each candidate against every framework's indicators and picks a winner.
"""

from __future__ import annotations

from ..models import Transcript
from .models import Candidate


def extract_candidates(
    transcript: Transcript, *, display_names: dict[str, str] | None = None
) -> list[Candidate]:
    """One :class:`Candidate` per agent, built from that agent's last turn.

    Order follows first appearance in the debate, so the candidate list is
    deterministic for a given transcript.
    """
    display_names = display_names or {}
    last_turn: dict[str, object] = {}
    order: list[str] = []
    for rnd in transcript.rounds:
        for turn in rnd.turns:
            if turn.cf_id not in last_turn:
                order.append(turn.cf_id)
            last_turn[turn.cf_id] = turn

    candidates: list[Candidate] = []
    for cf_id in order:
        turn = last_turn[cf_id]
        candidates.append(
            Candidate(
                candidate_id=cf_id,
                proposed_by=display_names.get(cf_id, cf_id),
                proposal=turn.proposal,  # type: ignore[attr-defined]
                justification=turn.justification,  # type: ignore[attr-defined]
            )
        )
    if not candidates:
        raise ValueError("transcript has no turns; nothing to judge")
    return candidates
