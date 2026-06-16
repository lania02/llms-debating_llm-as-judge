"""CLI for the lightweight judge.

    # score one policy, offline, all four ways:
    python -m deliberation.judge.run --mock --mode single  --policy "Adopt Housing First..."
    python -m deliberation.judge.run --mock --mode hybrid  --policy-file p.txt
    python -m deliberation.judge.run --mock --mode winner  --transcript outputs/transcript.jsonl

    # live (litellm), with extra scenario context injected into every prompt:
    python -m deliberation.judge.run --mode per_cf --policy-file p.txt \
        --scenario-info "Budget €10M; 40% of rough sleepers are undocumented."

``single`` / ``per_cf`` / ``hybrid`` score a single policy (``--policy`` /
``--policy-file``). ``winner`` scores every candidate in a debate transcript
(``--transcript``) and selects one. Output is printed, and written to ``--out``
as markdown + CSV + JSON when given.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from pathlib import Path

from ..models import Transcript
from .indicators import DEFAULT_INDICATORS, load_indicators
from .judge import judge_transcript, score_policy
from .models import report_to_json
from .report import render_csv, render_markdown

logger = logging.getLogger(__name__)

DEFAULT_SCENARIO = "scenarios/homelessness_bcn_explicit.md"


def _read(path: str) -> str:
    return Path(path).read_text(encoding="utf-8")


def _resolve_scenario_info(args: argparse.Namespace) -> str:
    if args.scenario_info_file:
        return _read(args.scenario_info_file)
    return args.scenario_info or ""


def _build_backend(args: argparse.Namespace, indicator_set, candidate_ids=None):
    if args.mock:
        from .mock import MockBackend

        return MockBackend(indicator_set, candidate_ids=candidate_ids)
    # Live: AGNES (OpenAI-compatible) via the openai SDK. Credentials from .env.
    import os

    from ..run import make_backend

    return make_backend(
        {
            "provider": "openai",
            "model": args.model,
            "base_url": args.base_url or os.environ.get("AGNES_API_BASE_URL"),
            "api_key": os.environ.get("AGNES_API_KEY"),
            "temperature": args.temperature,
        }
    )


async def _run(args: argparse.Namespace) -> None:
    indicator_set = load_indicators(args.indicators)
    scenario_info = _resolve_scenario_info(args)

    if args.mode in ("winner", "compare"):
        transcript = Transcript.from_jsonl(args.transcript)
        from .candidates import extract_candidates

        cand_ids = [c.candidate_id for c in extract_candidates(transcript)]
        backend = _build_backend(args, indicator_set, candidate_ids=cand_ids)
        if args.mode == "winner":
            report = await judge_transcript(
                transcript, indicator_set, backend,
                scenario_info=scenario_info, inner_mode=args.inner_mode,
            )
        else:
            from .judge import compare_transcript

            report = await compare_transcript(
                transcript, indicator_set, backend, scenario_info=scenario_info,
            )
    else:
        if args.policy_file:
            policy = _read(args.policy_file)
        elif args.policy:
            policy = args.policy
        else:
            raise SystemExit("modes single/per_cf/hybrid need --policy or --policy-file")
        scenario = _read(args.scenario_file)
        backend = _build_backend(args, indicator_set)
        report = await score_policy(
            policy, scenario, indicator_set, backend,
            mode=args.mode, scenario_info=scenario_info,
        )

    md = render_markdown(report)
    print(md)

    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "report.md").write_text(md, encoding="utf-8")
        (out / "report.csv").write_text(render_csv(report), encoding="utf-8")
        report_to_json(report, str(out / "report.json"))
        logger.info("wrote report.md / report.csv / report.json to %s", out)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Lightweight LLM-as-judge over policy text.")
    p.add_argument(
        "--mode",
        choices=["single", "per_cf", "hybrid", "winner", "compare"],
        default="single",
    )
    p.add_argument("--policy", default=None, help="Policy text (modes single/per_cf/hybrid).")
    p.add_argument("--policy-file", default=None, help="File with the policy text.")
    p.add_argument("--transcript", default=None, help="Debate transcript JSONL (winner mode).")
    p.add_argument("--scenario-file", default=DEFAULT_SCENARIO, help="Scenario markdown file.")
    p.add_argument("--scenario-info", default=None, help="Extra scenario context for all prompts.")
    p.add_argument("--scenario-info-file", default=None, help="File with extra scenario context.")
    p.add_argument("--indicators", default=DEFAULT_INDICATORS, help="Indicator table YAML.")
    p.add_argument("--inner-mode", choices=["single", "per_cf", "hybrid"], default="single",
                   help="How each candidate is scored in winner mode (default: single).")
    p.add_argument("--model", default="agnes-2.0-flash", help="Judge model (AGNES, live).")
    p.add_argument("--base-url", default=None,
                   help="OpenAI-compatible base URL (else $AGNES_API_BASE_URL).")
    p.add_argument("--temperature", type=float, default=0.2)
    p.add_argument("--mock", action="store_true", help="Use the offline mock backend.")
    p.add_argument("--out", default=None, help="Directory to write report.md/.csv/.json.")
    p.add_argument("--log-level", default="INFO")
    args = p.parse_args(argv)

    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # Print UTF-8 safely even on a legacy Windows console (cp1252/cp936).
    try:
        import sys

        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except Exception:  # pragma: no cover - best effort
        pass
    from ..run import load_dotenv

    load_dotenv()  # AGNES_API_KEY / AGNES_API_BASE_URL for the live backend
    if args.mode in ("winner", "compare") and not args.transcript:
        raise SystemExit(f"{args.mode} mode needs --transcript")

    asyncio.run(_run(args))


if __name__ == "__main__":
    main()
