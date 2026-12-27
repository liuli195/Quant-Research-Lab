"""Dynamic funding diagnostics through the two public research commands."""
import pytest

from test_allocation import allocation
from test_gold import LOCAL, cli
from test_guard import ANALYSIS, replace_path, snapshot

pytestmark = [pytest.mark.real, pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)]


def single(root, source, scheme, cost="normal"):
    out = root / f"{scheme}-{cost}.json"
    cli(root, LOCAL, "guard-run", "--snapshot", source, "--start", "2025-01-02",
        "--funding", scheme, "--cost", cost, "--out", out)
    assert cli(root, LOCAL, "guard-verify", "--source", out)["verified"]
    return cli(root, LOCAL, "guard-read", "--source", out)


def test_no_phantom_loan(allocation):
    root, _ = allocation
    replace_path(root, lambda i: .999)
    data = single(root, snapshot(root), "E")
    assert data["summary"]["broker_interest"] == 0
    assert data["summary"]["bank_interest"] == 12000
    assert data["daily"][0]["held"] > 760000
    assert all(d["broker"] == 0 for d in data["daily"])


@pytest.mark.parametrize("scheme", ["D", "E", "F", "G", "fixed-123456"])
def test_credit_cycle(allocation, scheme):
    root, _ = allocation
    replace_path(root, lambda i: 1.004 if i < 55 else .973 if i < 80 else 1.)
    data = single(root, snapshot(root), scheme)
    days = data["daily"]
    assert data["summary"]["bank_interest"] == 12000
    assert days[0]["broker"] == (123456 if scheme.startswith("fixed") else
                                  350000 if scheme in ("D", "F") else 0)
    if scheme.startswith("fixed"):
        assert all(d["broker"] <= 123456.01 for d in days)
        return
    assert max(d["broker"] for d in days) > days[0]["broker"]
    assert days[-1]["broker"] < 1
    assert any(d["repaid"] > 0 for d in days)
    assert all(d["drawn"] <= d["bought"] + .01 for d in days)
    if scheme == "G":
        assert all(d["broker"] == 0 for d in days[:16])
    if scheme == "F":
        assert max(d["target"] for d in days) == 700000


def test_delay_blocked_sale(allocation):
    import pandas as pd
    root, _ = allocation
    replace_path(root, lambda i: .91 if i == 1 else 1.)
    file = root / "prices.csv"
    prices = pd.read_csv(file, float_precision="round_trip")
    date = sorted(set(prices.date[prices.date >= "2025-01-02"]))[3]
    prices.loc[prices.date == date, "low_limit"] = prices.loc[prices.date == date, "open"]
    prices.to_csv(file, index=False)
    data = single(root, snapshot(root), "F", "delay")
    days = data["daily"]
    assert days[0]["held"] == 0 and days[1]["held"] > 0
    assert days[3]["target"] == 0 and days[3]["broker"] > 300000
    assert days[3]["excess_reason"] == "blocked"
    assert data["summary"]["settlement"]["bank_unpaid"] == 0
    assert data["summary"]["settlement"]["broker_unpaid"] == 0
    assert days[4]["broker"] < .01 and days[4]["held"] > 0
    assert days[3]["broker_interest"] > days[2]["broker_interest"]


def test_equity_and_debt_evidence(allocation):
    import json
    import hashlib
    root, _ = allocation
    data = single(root, snapshot(root), "D")
    data["daily"][2]["excess"] += 10000
    data["digest"] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    out = root / "tampered.json"
    out.write_text(json.dumps(data))
    assert "balance" in cli(root, LOCAL, "guard-verify", "--source", out, ok=False)
    data.pop("digest")
    data["daily"][2]["excess"] -= 10000
    data["daily"][0]["excess_reason"] = "other"
    data["digest"] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    out.write_text(json.dumps(data))
    assert "balance" in cli(root, LOCAL, "guard-verify", "--source", out, ok=False)
    data.pop("digest")
    data["daily"][0]["excess_reason"] = None
    data["daily"][2]["broker_interest"] += 10
    data["daily"][2]["equity"] -= 10
    data["digest"] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    out = root / "tampered.json"
    out.write_text(json.dumps(data))
    assert "interest" in cli(root, LOCAL, "guard-verify", "--source", out, ok=False)


def test_frozen_skips(allocation):
    root, _ = allocation
    replace_path(root, lambda i: .999)
    source = snapshot(root)
    actual = single(root, source, "E")["daily"]
    delayed = single(root, source, "E", "delay")["daily"]
    assert sum(d["scheduled"] for d in delayed) < sum(d["scheduled"] for d in actual)
    assert delayed[1]["scheduled"] and not delayed[0]["scheduled"]
