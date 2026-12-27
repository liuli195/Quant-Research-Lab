"""Continuous guard checks through the public commands on synthetic funds."""
import pytest

from test_allocation import allocation
from test_gold import LOCAL, cli
from test_guard import ANALYSIS, snapshot
from test_multiyear import START, END, single, alter

pytestmark = [pytest.mark.real, pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)]


def guarded(root, source, wait=20, defer=20, end=END):
    out = root / f"protected-{wait}-{defer}-{end}.json"
    cli(root, LOCAL, "guard-run", "--snapshot", source, "--start", START, "--until", end,
        "--funding", "C", "--facility", "capacity", "--rule", "6", "--line", "8",
        "--wait", str(wait), "--defer", str(defer), "--out", out)
    return out, cli(root, LOCAL, "guard-read", "--source", out)["daily"]


def test_single(allocation):
    root, _ = allocation
    source = snapshot(root)
    out, days = guarded(root, source)
    assert days[0]["guard"]["cap"] == 1
    assert cli(root, LOCAL, "guard-verify", "--source", out)["verified"]
    _, base = single(root, source, "C", cap="capacity")
    for day, ref in zip(days, base["daily"], strict=True):
        if day["guard"]["cap"] < 1:
            break
        assert all(day[k] == v for k,v in ref.items())
    alter(out, lambda d: d["daily"][0]["guard"].update(cap=0))
    assert "mismatch" in cli(root, LOCAL, "guard-verify", "--source", out, ok=False)


def test_cross_year(allocation):
    root, _ = allocation
    source = snapshot(root)
    _, days = guarded(root, source, 0, 0)
    cuts = [i for i,r in enumerate(days) if r["guard"]["action"] == -1]
    assert cuts
    for i in cuts:
        d = days[i]["guard"]
        assert d["cap"] == pytest.approx(max(0, (d["value"]/d["peak"]-.92)/.02))
    assert any(r["held"] == 0 and r["broker"] == 0 for r in days[cuts[0]+1:])
    assert all(r["guard"]["peak"] >= a["guard"]["peak"] for a,r in zip(days,days[1:]))
    assert all(r["guard"]["value"] == pytest.approx(
        r["equity"]+1000000+r["bank_interest"]+r["broker_interest"]) for r in days)
    assert any(r["repaid"] and not r["drawn"] for r in days[cuts[0]+1:])
    _, short = guarded(root, source, 0, 0, "2025-12-31")
    assert days[:len(short)] == short


def test_locked_exit(allocation):
    import csv
    root, _ = allocation
    price = root / "prices.csv"
    with price.open() as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        if r["date"] == "2026-01-07":
            r["low_limit"] = r["low"] = r["open"]
    with price.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    source = snapshot(root)
    _, days = guarded(root, source, 20, 0)
    by_date = {r["day"]:r for r in days}
    blocked = by_date["2026-01-07"]
    assert blocked["guard"]["flat"] == -1 and blocked["held"] > 0
    sold = by_date["2026-01-08"]
    assert not sold["held"] and sold["guard"]["flat"] == days.index(sold)
    assert all(not r["bought"] for r in days[days.index(sold):days.index(sold)+21])
    assert by_date["2025-12-31"]["guard"]["cap"] < 1
    assert by_date["2026-01-05"]["broker"] == 0
    cli(root, LOCAL, "guard-run", "--snapshot", source, "--start", START, "--until", END,
        "--funding", "C", "--facility", "fixed", "--rule", "6", "--line", "8",
        "--out", root / "bad.json", ok=False)
