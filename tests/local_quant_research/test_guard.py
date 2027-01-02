"""Exercise only public commands against the synthetic six-asset fixture."""
import json
import pytest

from test_allocation import allocation, MATRIX
from test_gold import LOCAL, SCRIPTS, cli

pytestmark = pytest.mark.real


def snapshot(root, *, command=cli):
    import shutil
    from pathlib import Path
    folder = Path("joinquant/strategies/strategy-002/guard")
    shutil.copytree(Path(__file__).resolve().parents[2] / folder, root / folder, dirs_exist_ok=True)
    return command(root, SCRIPTS + "research/market_data/cli.py", "receive-mixed",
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


@pytest.mark.parametrize("allocation", ["stock"], indirect=True)
def test_recovery(allocation):
    root, _ = allocation
    replace_path(root, lambda i: .92 if i == 110 else 1.09 if i == 111 else 1.003)
    source = snapshot(root)
    for wait, defer in [(0, 0), (20, 0), (0, 20), (20, 20)]:
        out = root / f"p{wait}-{defer}.json"
        cli(root, LOCAL, "guard-run", "--snapshot", source, "--start", "2025-01-02",
            "--broker", "700000", "--rule", "1", "--line", "6",
            "--wait", str(wait), "--defer", str(defer), "--out", out)
        days = cli(root, LOCAL, "guard-read", "--source", out)["daily"]
        assert days[111]["held"] == days[111]["broker"] == 0
        first = next(i for i in range(112, len(days)) if days[i]["held"] > 0)
        assert first == 112 + wait
        done = next(i for i in range(first, len(days)) if days[i]["cash_done"])
        assert all(d["broker"] == 0 for d in days[111:done+1])
        assert next(i for i in range(done, len(days)) if days[i]["drawn"] > 0) == done + defer + 1


@pytest.mark.parametrize("allocation", ["stock"], indirect=True)
def test_locked_delay(allocation):
    import pandas as pd
    root, _ = allocation
    replace_path(root, lambda i: .91 if i == 10 else 1.)
    file = root / "prices.csv"
    prices = pd.read_csv(file, float_precision="round_trip")
    day = sorted(set(prices.date[prices.date >= "2025-01-02"]))[12]
    prices.loc[prices.date == day, "low_limit"] = prices.loc[prices.date == day, "open"]
    prices.to_csv(file, index=False)
    out = root / "locked.json"
    cli(root, LOCAL, "guard-run", "--snapshot", snapshot(root), "--start", "2025-01-02",
        "--broker", "350000", "--rule", "5", "--line", "8",
        "--cost", "delay", "--out", out)
    days = cli(root, LOCAL, "guard-read", "--source", out)["daily"]
    assert days[12]["held"] > 0 and days[12]["broker"] > 0
    assert days[13]["held"] == days[13]["broker"] == 0
    assert days[13]["flat_day"] == 13


@pytest.mark.parametrize("allocation", ["stock"], indirect=True)
def test_retry_spacing(allocation):
    import pandas as pd
    root, _ = allocation
    replace_path(root, lambda i: .91 if i == 110 else 1.099 if i == 111 else 1.003)
    file = root / "prices.csv"
    prices = pd.read_csv(file, float_precision="round_trip")
    day = sorted(set(prices.date[prices.date >= "2025-01-02"]))[112]
    prices.loc[prices.date == day, "paused"] = 1
    prices.to_csv(file, index=False)
    source = snapshot(root)
    for cost, wait in [("normal", 0), ("delay", 20)]:
        out = root / (cost + ".json")
        cli(root, LOCAL, "guard-run", "--snapshot", source, "--start", "2025-01-02",
            "--broker", "0", "--rule", "3", "--line", "7", "--wait", str(wait),
            "--cost", cost, "--out", out)
        days = cli(root, LOCAL, "guard-read", "--source", out)["daily"]
        if wait:
            assert days[113]["flat_day"] == 113
            assert all(not d["held"] for d in days[113:134])
        else:
            assert days[113]["held"] > 0
            assert all(d["cap"] <= .25 for d in days[113:134])
        assert all(not d["broker"] for d in days)


ANALYSIS = SCRIPTS + "analyze_quant_robustness.py"


@pytest.mark.parametrize("allocation", ["stock"], indirect=True)
def test_plan(allocation):
    root, _ = allocation
    plan = cli(root, ANALYSIS, "guard-plan")
    assert len(plan["cases"]) == 243 and len(plan["original"]) == 75
    assert len([k for k in plan["cases"] if k.startswith("0-")]) == 49
    assert len(set(x["seed"] for x in plan["paths"])) == 1000
    assert len(set(x["family"] for x in plan["paths"])) == 13


@pytest.mark.parametrize("allocation", ["stock"], indirect=True)
def test_batch(allocation):
    root, _ = allocation
    source = snapshot(root)
    out = root / "batch"
    args = ("--snapshot", source, "--start", "2025-01-02", "--workspace", out,
            "--case", "70-base", "--case", "70-6-5-20-20")
    assert "duplicate" in cli(root, ANALYSIS, "guard-batch", *args, "--seed", "625",
                              "--seed", "625", ok=False)
    history = root / "observed"
    cli(root, ANALYSIS, "guard-batch", *args, "--workspace", history, "--seed", "-1")
    result = cli(root, ANALYSIS, "guard-batch", *args, "--seed", "100", "--seed", "625")
    assert result["completed"] == 2
    assert cli(root, ANALYSIS, "guard-batch", *args, "--seed", "625")["reused"] == 1
    days = cli(root, ANALYSIS, "guard-replay", "--workspace", history, "--seed", "-1",
               "--case", "70-base")["daily"]
    single = root / "solo.json"
    cli(root, LOCAL, "guard-run", "--snapshot", source, "--start", "2025-01-02",
        "--broker", "700000", "--out", single)
    assert days == cli(root, LOCAL, "guard-read", "--source", single)["daily"]
    assert "mismatch" in cli(root, ANALYSIS, "guard-batch", *args, "--seed", "625",
                             "--case", "0-base", ok=False)


@pytest.mark.parametrize("allocation", ["stock"], indirect=True)
def test_shapes(allocation):
    root, _ = allocation
    source = snapshot(root)
    seeds = [0, *range(100, 1000, 75)]
    out = root / "shapes"
    result = cli(root, ANALYSIS, "guard-batch", "--snapshot", source, "--workspace", out,
                 "--start", "2025-01-02", "--case", "35-4-6-20-20",
                 *(x for seed in seeds for x in ("--seed", str(seed))))
    assert result["completed"] == 13
    paths = [json.loads((out / f"{i}.json").read_text()) for i in seeds]
    assert len({p["path"]["family"] for p in paths}) == 13
    assert paths[8]["limits"] >= 3
    assert paths[5]["worst"] == pytest.approx(-.20)
    for path, loss in zip(paths[1:7], [-.30,-.30,-.30,-.30,-.20,-.30]):
        assert path["worst"] == pytest.approx(loss)
    replay = cli(root, ANALYSIS, "guard-replay", "--workspace", out, "--seed", "625",
                 "--case", "35-4-6-20-20")
    assert replay["evidence"]["prices"] == paths[8]["prices"]
    assert all(p["valid"] for p in paths)


@pytest.mark.parametrize("allocation", ["stock"], indirect=True)
def test_pairs(allocation):
    root, _ = allocation
    source = snapshot(root)
    folder = root / "pairs"
    args = ("--workspace", folder, "--seed", "625", "--seed", "400")
    group = ["70-base", "70-1-6-20-20", "70-1-6-0-20", "70-1-6-20-0", "70-1-6-0-0",
             "0-base", "0-1-6-20-na", "0-1-6-0-na"]
    cli(root, ANALYSIS, "guard-batch", *args, "--snapshot", source, "--start", "2025-01-02",
        *(x for k in group for x in ("--case", k)))
    out = root / "report.json"
    assert "incomplete" in cli(root, ANALYSIS, "guard-report", "--workspace", folder,
                               "--out", out, ok=False)
    response = cli(root, ANALYSIS, "guard-report", *args, "--sample", "--out", out)
    report = json.loads(out.read_text())
    assert response["paths"] == 2 and response["sample"]
    assert report["groups"]["all"]["cases"]["70-base"]["paths"] == 2
    assert report["groups"]["all_six"]["cases"]["70-base"]["paths"] == 1
    pairs = report["groups"]["all"]["pairs"]
    assert sum(p["effect"] == "wait" for p in pairs) == 3
    assert sum(p["effect"] == "defer" for p in pairs) == 2
    assert all("0-" != p["left"][:2] for p in pairs if p["effect"] == "defer")
    assert report["groups"]["locked"]["cases"]["70-base"]["paths"] == 1
    # Controlled report fixture at the cent boundary, without trading another path.
    import hashlib
    path = folder / "625.json"
    fixture = json.loads(path.read_text())
    def seal():
        fixture.pop("digest", None)
        fixture["digest"] = hashlib.sha256(json.dumps(fixture, sort_keys=True).encode()).hexdigest()
        path.write_text(json.dumps(fixture))
    rows = fixture["rows"]
    for index, key in enumerate(group[:3]):
        net = [500000., 499999.99, 500000.][index]
        entry = rows[key]
        entry.update(net=net, equity=net + entry["exit_cost"], success=index == 0, blocked=index == 2)
        entry["settlement"]["unpaid"] = 0
        entry["settlement"]["liquid"] = net + entry["settlement"]["broker_due"] + entry["settlement"]["bank_due"]
    rows[group[2]].update(exits=2, first_exit=10, restored=40, episodes=[
        dict(sessions=30, dates=dict(exit="2025-01-16", restored="2025-03-06")),
        dict(sessions=None, dates=dict(exit="2025-12-25", restored=None))])
    seal()
    args = ("--workspace", folder, "--seed", "625")
    cents = root / "cents.json"
    cli(root, ANALYSIS, "guard-report", *args, "--sample", "--out", cents)
    all_rows = json.loads(cents.read_text())["groups"]["all"]
    assert all_rows["cases"][group[0]]["protected"] == 1
    assert all_rows["cases"][group[1]]["shortfall"] == pytest.approx(.01)
    assert all_rows["cases"][group[2]]["protected"] == 0
    assert all_rows["cases"][group[2]]["incomplete"] == 1
    assert all_rows["cases"][group[2]]["recovery_days"] == 30
    assert all_rows["cases"][group[2]]["exit_rounds"] == 2
    assert any(p["harmed"] for p in all_rows["pairs"])
    del rows[group[2]]
    seal()
    assert "mismatch" in cli(root, ANALYSIS, "guard-report", *args, "--sample",
                             "--out", root / "bad.json", ok=False)
    assert not (root / "bad.json").exists()
