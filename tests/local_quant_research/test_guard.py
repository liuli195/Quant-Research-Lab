"""Exercise only public commands against the synthetic six-asset fixture."""
import json
import pytest

from test_allocation import allocation, MATRIX
from test_gold import LOCAL, SCRIPTS, cli

pytestmark = pytest.mark.real


def snapshot(root):
    import shutil
    from pathlib import Path
    folder = Path("joinquant/strategies/strategy-002/guard")
    shutil.copytree(Path(__file__).resolve().parents[2] / folder, root / folder, dirs_exist_ok=True)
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
    assert result["settlement"]["unpaid"] == 0
    assert result["settlement"]["bank_paid"] == 312000
    assert result["broker_interest"] <= 28000
    assert cli(root, LOCAL, "guard-verify", "--source", out)["verified"]
    daily = cli(root, LOCAL, "guard-read", "--source", out)["daily"]
    assert daily[-1]["equity"] == result["equity"]
    assert daily[0]["broker"] == 700000
    assert daily[-1]["bank"] == 300000
    assert daily[-1]["cash"] >= 0
    data = json.loads(out.read_text())
    original = out.read_text()
    data["daily"][0]["cash"] += 1
    out.write_text(json.dumps(data))
    assert "digest" in cli(root, LOCAL, "guard-verify", "--source", out, ok=False)
    import hashlib
    del data["digest"]
    data["digest"] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    out.write_text(json.dumps(data))
    assert "balance" in cli(root, LOCAL, "guard-verify", "--source", out, ok=False)
    data = json.loads(original)
    data["summary"]["settlement"]["unpaid"] += 1
    del data["digest"]
    data["digest"] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    out.write_text(json.dumps(data))
    assert "terminal" in cli(root, LOCAL, "guard-verify", "--source", out, ok=False)
    out.write_text(original)
    assert cli(root, LOCAL, "guard-verify", "--source", out)["verified"]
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


def replace_path(root, curve):
    import pandas as pd
    file = root / "prices.csv"
    prices = pd.read_csv(file, float_precision="round_trip", dtype={"high_limit":float})
    for symbol in MATRIX["M"]:
        ix = prices.index[(prices.security == symbol) & (prices.date >= "2025-01-02")]
        last = prices.loc[ix[0], "pre_close"]
        for i, j in enumerate(ix):
            close = last * curve(i)
            prices.loc[j, ["pre_close", "open", "close", "high", "low", "high_limit", "low_limit"]] = [
                last, last, close, max(last, close), min(last, close), last*1.1, last*.9]
            last = close
    prices.to_csv(file, index=False)


@pytest.mark.parametrize("allocation", ["stock"], indirect=True)
def test_deficit(allocation):
    root, _ = allocation
    replace_path(root, lambda i: .92 if 10 <= i < 23 else 1.)
    result = cli(root, LOCAL, "guard-run", "--snapshot", snapshot(root),
                 "--start", "2025-01-02", "--broker", "350000", "--cost", "delay",
                 "--out", root / "deficit.json")
    assert result["net"] < 0 and not result["success"]
    assert result["settlement"]["unpaid"] == pytest.approx(-result["net"], abs=.01)
    assert result["settlement"]["broker_paid"] > 0
