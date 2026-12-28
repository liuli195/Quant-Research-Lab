"""M09 index and recovery at the public command boundary, isolated markets only."""
import pytest

from test_allocation import allocation
from test_gold import LOCAL, cli
from test_guard import ANALYSIS, snapshot
from test_multiyear import START, END, alter

pytestmark = [pytest.mark.real, pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)]


def test_index(allocation):
    root, _ = allocation
    out = root / "index.json"
    cli(root, LOCAL, "guard-run", "--pure-index", "--start", START, "--until", END,
        "--snapshot", snapshot(root), "--out", out)
    result = cli(root, LOCAL, "guard-read", "--source", out)
    assert result["summary"]["warm"] == 36
    days = result["daily"]
    # Flat prices over dividend ex-date, split and payment; no second credit.
    assert [row["value"] for row in days[:8]] == pytest.approx([1000.]*8)
    assert days[0]["before"] == pytest.approx(result["warm"][-1]["weights"])
    assert days[8]["value"] > 1000 and days[8]["opening"] != days[8]["weights"]
    assert days[9]["before"] == pytest.approx(days[8]["weights"])
    assert days[20]["ma20"] == pytest.approx(sum(r["value"] for r in days[1:21])/20)
    for row in days:
        if row["target"]:
            distance = sum(abs(a-b) for a,b in zip(row["before"],row["target"]))
            assert row["traded"] == (distance > .10)
    assert any(row["traded"] for row in days)
    assert result["daily"][82]["ma120"] is None
    assert result["daily"][83]["ma120"] > 0
    assert cli(root, LOCAL, "guard-verify", "--source", out)["verified"]
    alter(out, lambda d:d["daily"][0].update(value=9))
    assert "mismatch" in cli(root, LOCAL, "guard-verify", "--source", out, ok=False)
