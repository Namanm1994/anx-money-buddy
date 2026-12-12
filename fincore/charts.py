"""render_chart (D19): the LLM picks a chart kind and fact ids from THIS turn; code builds
the chart spec from those facts. Unknown ids or mixed units are rejected, so a chart can
only ever show exact, tool-computed numbers."""
from __future__ import annotations

from fincore.facts import FactSheet

CHART_KINDS = {"bar", "hbar", "line"}
MAX_POINTS = 24


def build_chart(facts: FactSheet, kind: str, fact_ids: list[str], title: str,
                labels: list[str] | None = None) -> dict:
    if kind not in CHART_KINDS:
        raise ValueError(f"kind must be one of {sorted(CHART_KINDS)}")
    if not fact_ids or len(fact_ids) > MAX_POINTS:
        raise ValueError(f"give between 1 and {MAX_POINTS} fact ids")
    if labels is not None and len(labels) != len(fact_ids):
        raise ValueError("labels must match fact_ids one to one")
    missing = [fid for fid in fact_ids if facts.get(fid) is None]
    if missing:
        raise ValueError(f"unknown fact ids {missing}: use ids returned by tools in this turn")
    picked = [facts.get(fid) for fid in fact_ids]
    units = {f.kind for f in picked}  # type: ignore[union-attr]
    if len(units) > 1 or units & {"date", "month"}:
        raise ValueError("all facts in one chart must share one numeric unit (money, percent or count)")
    data = [{"fact_id": f.id, "label": (labels[i] if labels else f.label)[:60], "value": float(f.value),
             "display": f.display} for i, f in enumerate(picked)]  # type: ignore[union-attr]
    return {"kind": kind, "title": title[:80] or "Chart", "unit": units.pop(), "data": data}
