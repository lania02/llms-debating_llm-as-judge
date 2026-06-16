"""Load the indicator table (``indicators.yaml``) into an :class:`IndicatorSet`.

The packaged ``indicators.yaml`` sits next to this module and is the default; a
caller may point at any other file to swap rubrics without touching code.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from .models import Framework, Gate, Indicator, IndicatorSet, Scale

DEFAULT_INDICATORS = str(Path(__file__).with_name("indicators.yaml"))


def parse_indicators(data: dict) -> IndicatorSet:
    scale = Scale(**(data.get("scale") or {}))
    frameworks: list[Framework] = []
    for fw in data.get("frameworks", []):
        indicators = [
            Indicator(
                id=ind["id"],
                name=ind.get("name", ind["id"]),
                description=ind["description"],
                weight=float(ind.get("weight", 1.0)),
            )
            for ind in fw.get("indicators", [])
        ]
        if not indicators:
            raise ValueError(f"framework {fw.get('cf_id')!r} defines no indicators")
        gates = [
            Gate(id=g["id"], name=g.get("name", g["id"]), description=g["description"])
            for g in fw.get("gates", [])
        ]
        frameworks.append(
            Framework(
                cf_id=fw["cf_id"],
                display_name=fw.get("display_name", fw["cf_id"]),
                guidance=(fw.get("guidance") or "").strip(),
                indicators=indicators,
                gates=gates,
            )
        )
    if not frameworks:
        raise ValueError("indicator set defines no frameworks")
    return IndicatorSet(scale=scale, frameworks=frameworks)


def load_indicators(path: str = DEFAULT_INDICATORS) -> IndicatorSet:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return parse_indicators(data)
