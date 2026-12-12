from decimal import Decimal

import pytest

from fincore.charts import build_chart
from fincore.facts import FactSheet


def test_chart_spec_and_validation():
    f = FactSheet()
    a = f.money(Decimal("100"), "food")
    b = f.money(Decimal("250.5"), "rent")
    p = f.percent(Decimal("10"), "share")
    spec = build_chart(f, "hbar", [a["id"], b["id"]], "Spend", ["Food", "Rent"])
    assert spec["unit"] == "money" and spec["data"][1] == {"fact_id": b["id"], "label": "Rent", "value": 250.5, "display": "₹250.50"}
    for bad in (dict(kind="pie", ids=[a["id"]]), dict(kind="bar", ids=["f99"]), dict(kind="bar", ids=[a["id"], p["id"]]),
                dict(kind="bar", ids=[])):
        with pytest.raises(ValueError):
            build_chart(f, bad["kind"], bad["ids"], "x")
