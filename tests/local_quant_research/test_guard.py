"""Exercise only public commands against the synthetic six-asset fixture."""
import json
import pytest

from test_allocation import allocation, MATRIX
from test_gold import LOCAL, SCRIPTS, cli

pytestmark = pytest.mark.real


def snapshot(root):
    return cli(root, SCRIPTS + "research/market_data/cli.py", "receive-mixed",
               "--source", root, "--root", root / ".local/market-data",
               *(part for s in MATRIX["M"] for part in ("--security", s)))["snapshot"]


@pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)
def test_annual(allocation):
    root, _ = allocation
    out = root / "year.json"
    result = cli(root, LOCAL, "guard-run", "--snapshot", snapshot(root),
                 "--start", "2025-01-02", "--broker", "700000", "--out", out)
    assert result["bank_interest"] == 12000
    assert result["broker_interest"] <= 28000
    assert cli(root, LOCAL, "guard-verify", "--source", out)["verified"]
    daily = cli(root, LOCAL, "guard-read", "--source", out)["daily"]
    assert daily[-1]["equity"] == result["equity"]
    assert daily[0]["broker"] == 700000
    assert daily[-1]["bank"] == 300000
    assert daily[-1]["cash"] >= 0
    data = json.loads(out.read_text())
    data["daily"][0]["cash"] += 1
    out.write_text(json.dumps(data))
    assert "digest" in cli(root, LOCAL, "guard-verify", "--source", out, ok=False)
    for d in daily:
        assert d["equity"] == pytest.approx(d["assets"] - d["bank"] - d["broker"]
                                             - d["bank_interest"] - d["broker_interest"])
    assert any(d["repaid"] > 0 for d in daily)


@pytest.mark.parametrize("allocation", ["stock"], indirect=True)
def test_cash_only(allocation):
    root, _ = allocation
    out = root / "bank.json"
    result = cli(root, LOCAL, "guard-run", "--snapshot", snapshot(root),
                 "--start", "2024-01-02", "--broker", "0", "--out", out)
    assert result["broker_interest"] == 0 and result["warning"] is None
    assert result["bank_interest"] == 12032.88
    rows = cli(root, LOCAL, "guard-read", "--source", out)["daily"]
    assert all(row["broker"] == 0 and row["ratio"] is None for row in rows)
    assert any(row["pending"] > 1 for row in rows)
