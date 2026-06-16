"""Render a scored report as markdown or CSV (the "spreadsheet").

``render_markdown`` / ``render_csv`` dispatch on the report type:
:class:`PolicyScorecard` (modes single/per_cf/hybrid) renders one policy's filled
table; :class:`WinnerReport` (winner mode) renders a candidate × indicator matrix
plus the winner decision.
"""

from __future__ import annotations

import csv
import io

from .models import CompareReport, PolicyScorecard, WinnerReport


# --------------------------------------------------------------------------- #
# Markdown
# --------------------------------------------------------------------------- #
def render_markdown(report: PolicyScorecard | WinnerReport | CompareReport) -> str:
    if isinstance(report, CompareReport):
        return _compare_markdown(report)
    if isinstance(report, WinnerReport):
        return _winner_markdown(report)
    return _scorecard_markdown(report)


def _scenario_info_md(scenario_info: str) -> list[str]:
    info = (scenario_info or "").strip()
    return [f"\n> **Added context:** {info}"] if info else []


def _scorecard_markdown(r: PolicyScorecard) -> str:
    lines = [f"# Judge scorecard (`{r.mode}` mode)", ""]
    if r.policy_id:
        lines.append(f"**Policy:** `{r.policy_id}`")
    lines.append(f"> {r.policy_text.strip()}")
    lines += _scenario_info_md(r.scenario_info)
    lines.append("")
    lines.append("## Indicator table")
    lines.append("| Framework | Indicator | Score | Justification |")
    lines.append("|---|---|---|---|")
    for cf in r.per_cf:
        for ind in cf.indicators:
            lines.append(
                f"| {cf.cf_id} | {ind.name} | {ind.score:g} | {ind.justification} |"
            )
        verdict = " — **FAILED (gate)**" if cf.failed else ""
        lines.append(
            f"| **{cf.cf_id}** | **(weighted mean)** | **{cf.cf_mean:g}**{verdict} | |"
        )
        for g in cf.gates:
            mark = "PASS" if g.passed else "**FAIL**"
            lines.append(f"| {cf.cf_id} | _gate: {g.name}_ | {mark} | {g.justification} |")
    if r.consolidation:
        c = r.consolidation
        lines.append("\n## Consolidation (cross-framework)")
        lines.append(c.overall)
        if c.takeaways:
            lines.append("\n**Takeaways:**")
            for cf_id, t in c.takeaways.items():
                lines.append(f"- `{cf_id}`: {t}")
        if c.tensions:
            lines.append("\n**Tensions:**")
            for t in c.tensions:
                lines.append(f"- {t}")
    lines.append("")
    return "\n".join(lines)


def _winner_markdown(r: WinnerReport) -> str:
    cand_ids = [c.candidate_id for c in r.candidates]
    win = r.synthesis.winner
    lines = ["# Judge report (`winner` mode)", ""]
    winner = next((c for c in r.candidates if c.candidate_id == win), None)
    lines.append(f"## Decision: **{win}**" + (f" — {winner.proposed_by}" if winner else ""))
    if r.synthesis.runner_up:
        lines.append(f"*Runner-up:* `{r.synthesis.runner_up}`")
    lines += _scenario_info_md(r.scenario_info)
    lines.append("")
    lines.append(r.synthesis.winner_rationale)
    lines.append("\n## Candidate policies")
    for c in r.candidates:
        mark = " **(winner)**" if c.candidate_id == win else ""
        lines.append(f"- **`{c.candidate_id}`** ({c.proposed_by}){mark}: {c.proposal}")

    # candidate × indicator matrix, grouped by framework
    lines.append("\n## Scorecard matrix (per framework — not averaged across frameworks)")
    header = "| Indicator | " + " | ".join(f"`{cid}`" for cid in cand_ids) + " |"
    sep = "|" + "---|" * (len(cand_ids) + 1)
    by_cand = {sc.policy_id: sc for sc in r.scorecards}
    for fw in r.scorecards[0].per_cf:  # framework order from the first scorecard
        lines.append(f"\n### {fw.display_name} (`{fw.cf_id}`)")
        lines.append(header)
        lines.append(sep)
        ind_ids = [(i.indicator_id, i.name) for i in fw.indicators]
        for iid, name in ind_ids:
            row = [name]
            for cid in cand_ids:
                cf = next(c for c in by_cand[cid].per_cf if c.cf_id == fw.cf_id)
                cell = next((i for i in cf.indicators if i.indicator_id == iid), None)
                row.append(f"{cell.score:g}" if cell else "—")
            lines.append("| " + " | ".join(row) + " |")
        means = ["**mean**"]
        has_gates = any(
            next(c for c in by_cand[cid].per_cf if c.cf_id == fw.cf_id).gates for cid in cand_ids
        )
        for cid in cand_ids:
            cf = next(c for c in by_cand[cid].per_cf if c.cf_id == fw.cf_id)
            means.append(f"**{cf.cf_mean:g}**")
        lines.append("| " + " | ".join(means) + " |")
        if has_gates:  # show the hard-gate verdict row for frameworks that have gates
            gate_row = ["_gate_"]
            for cid in cand_ids:
                cf = next(c for c in by_cand[cid].per_cf if c.cf_id == fw.cf_id)
                gate_row.append("**FAIL**" if cf.failed else "pass")
            lines.append("| " + " | ".join(gate_row) + " |")

    lines.append("\n## Trade-offs between frameworks")
    if r.synthesis.conflicts:
        for cf in r.synthesis.conflicts:
            tag = f" _({', '.join(cf.frameworks)})_" if cf.frameworks else ""
            lines.append(f"- {cf.description}{tag}")
    else:
        lines.append("- (none surfaced)")
    lines.append(f"\n**Pareto:** {r.synthesis.pareto}")
    lines.append("\n## Decision report")
    lines.append(r.synthesis.decision_report)
    lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Compare mode — set the modes side by side
# --------------------------------------------------------------------------- #
def _compare_means(report: CompareReport):
    """mean[mode][candidate_id][cf_id] -> cf_mean, and failed[...]; missing cells absent."""
    mean: dict[str, dict[str, dict[str, float]]] = {}
    failed: dict[str, dict[str, dict[str, bool]]] = {}
    for mode in report.scoring_modes:
        mean[mode], failed[mode] = {}, {}
        for cid, sc in report.by_mode[mode].items():
            mean[mode][cid] = {cf.cf_id: cf.cf_mean for cf in sc.per_cf}
            failed[mode][cid] = {cf.cf_id: cf.failed for cf in sc.per_cf}
    return mean, failed


def _any_scorecard(r: CompareReport):
    for mode in r.scoring_modes:
        for sc in r.by_mode[mode].values():
            return sc
    return None


def _compare_markdown(r: CompareReport) -> str:
    modes = r.scoring_modes
    cand_ids = [c.candidate_id for c in r.candidates]
    sample = _any_scorecard(r)
    fw_ids = r.metadata.get("frameworks") or (
        [cf.cf_id for cf in sample.per_cf] if sample else []
    )
    mean, failed = _compare_means(r)

    def cell(m, cid, fw):
        return mean.get(m, {}).get(cid, {}).get(fw)

    lines = ["# Judge mode comparison (`compare`)", ""]
    lines.append(f"Scoring modes compared: {', '.join('`'+m+'`' for m in modes)}"
                 + (" + `winner`" if r.winner else ""))
    if r.scenario_info.strip():
        lines.append(f"\n> **Added context:** {r.scenario_info.strip()}")

    # --- reliability / data completeness (the first finding) -----------
    lines.append("\n## Data completeness by mode")
    lines.append("| Mode | candidates scored | cells filled |")
    lines.append("|---|---|---|")
    n_fw = len(fw_ids)
    for m in modes:
        scored = len(r.by_mode.get(m, {}))
        cells_filled = sum(len(sc.per_cf) for sc in r.by_mode.get(m, {}).values())
        lines.append(f"| `{m}` | {scored}/{len(cand_ids)} | {cells_filled}/{len(cand_ids)*n_fw} |")
    if r.failures:
        lines.append("\nFailed cells (mode / candidate — even after retries):")
        for f in r.failures:
            lines.append(f"- {f}")

    lines.append("\n## Candidate policies")
    for c in r.candidates:
        lines.append(f"- **`{c.candidate_id}`** ({c.proposed_by}): {c.proposal}")

    # --- per-framework means, modes side by side ------------------------
    lines.append("\n## Framework means by mode (per candidate)")
    spreads: list[float] = []
    for fw in fw_ids:
        lines.append(f"\n### `{fw}`")
        lines.append("| Candidate | " + " | ".join(modes) + " | spread |")
        lines.append("|" + "---|" * (len(modes) + 2))
        for cid in cand_ids:
            vals = [cell(m, cid, fw) for m in modes]
            present = [v for v in vals if v is not None]
            spread = (max(present) - min(present)) if len(present) >= 2 else None
            if spread is not None:
                spreads.append(spread)
            cells = " | ".join("—" if v is None else f"{v:g}" for v in vals)
            sp = "n/a" if spread is None else f"{spread:.2g}"
            lines.append(f"| `{cid}` | {cells} | {sp} |")

    # --- per-framework leader under each mode (ranking agreement) -------
    lines.append("\n## Per-framework leader by mode (does the ranking agree?)")
    lines.append("| Framework | " + " | ".join(modes) + " | agree? |")
    lines.append("|" + "---|" * (len(modes) + 2))
    rank_disagreements = 0
    for fw in fw_ids:
        leaders = []
        for m in modes:
            avail = [cid for cid in cand_ids if cell(m, cid, fw) is not None]
            leaders.append(max(avail, key=lambda cid: cell(m, cid, fw)) if avail else None)
        named = [x for x in leaders if x is not None]
        agree = len(set(named)) <= 1 and len(named) == len(modes)
        if named and len(set(named)) > 1:
            rank_disagreements += 1
        lines.append(
            f"| `{fw}` | " + " | ".join("—" if x is None else f"`{x}`" for x in leaders)
            + f" | {'yes' if agree else '**NO**'} |"
        )

    # --- gate verdicts across modes ------------------------------------
    gated = [fw for fw in fw_ids if sample and any(
        cf.gates for cf in sample.per_cf if cf.cf_id == fw
    )]
    if gated:
        lines.append("\n## Hard-gate verdicts across modes")
        lines.append("| Framework | Candidate | " + " | ".join(modes) + " |")
        lines.append("|" + "---|" * (len(modes) + 2))
        for fw in gated:
            for cid in cand_ids:
                cells = []
                for m in modes:
                    fv = failed.get(m, {}).get(cid, {})
                    cells.append("—" if fw not in fv else ("FAIL" if fv[fw] else "pass"))
                lines.append(f"| `{fw}` | `{cid}` | " + " | ".join(cells) + " |")

    # --- winner mode ---------------------------------------------------
    if r.winner:
        lines.append("\n## `winner` mode verdict")
        lines.append(f"**Winner:** `{r.winner.winner}`"
                     + (f" · runner-up `{r.winner.runner_up}`" if r.winner.runner_up else ""))
        lines.append(f"\n{r.winner.winner_rationale}")

    # --- divergence summary --------------------------------------------
    avg_spread = sum(spreads) / len(spreads) if spreads else 0.0
    lines.append("\n## Divergence summary")
    lines.append(
        f"- Mean spread of `cf_mean` across the scoring modes (per candidate×framework, "
        f"where ≥2 modes agree on having the cell): **{avg_spread:.2f}** points on 0–10 "
        f"(max {max(spreads, default=0):.2g})."
    )
    lines.append(
        f"- Per-framework ranking disagreements among the scoring modes: "
        f"**{rank_disagreements}/{len(fw_ids)}** frameworks."
    )
    lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# CSV (the literal spreadsheet)
# --------------------------------------------------------------------------- #
def render_csv(report: PolicyScorecard | WinnerReport | CompareReport) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    if isinstance(report, CompareReport):
        w.writerow(["mode", "candidate", "framework", "indicator_id", "indicator_name",
                    "score", "weight", "justification", "cf_mean", "framework_failed"])
        for mode in report.scoring_modes:
            for sc in report.by_mode[mode].values():
                for cf in sc.per_cf:
                    for ind in cf.indicators:
                        w.writerow(
                            [mode, sc.policy_id, cf.cf_id, ind.indicator_id, ind.name,
                             ind.score, ind.weight, ind.justification, cf.cf_mean, cf.failed]
                        )
        return buf.getvalue()
    if isinstance(report, WinnerReport):
        w.writerow(
            ["candidate", "framework", "indicator_id", "indicator_name",
             "score", "weight", "justification"]
        )
        for sc in report.scorecards:
            for cf in sc.per_cf:
                for ind in cf.indicators:
                    w.writerow([sc.policy_id, cf.cf_id, ind.indicator_id, ind.name,
                                ind.score, ind.weight, ind.justification])
    else:
        w.writerow(
            ["framework", "indicator_id", "indicator_name", "score", "weight", "justification"]
        )
        for cf in report.per_cf:
            for ind in cf.indicators:
                w.writerow([cf.cf_id, ind.indicator_id, ind.name, ind.score,
                            ind.weight, ind.justification])
    return buf.getvalue()
