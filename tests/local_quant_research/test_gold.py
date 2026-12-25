"""Synthetic prices only. Exercise the published local research commands."""
import csv
import json
import shutil
import subprocess

import pandas as pd
import pytest

from scripts.research.market_data.contracts import CORPORATE_ACTION_FIELDS, SnapshotSelection
from scripts.research.market_data.query import MARKET_DATA_FIELDS
from scripts.research.market_data.storage import create_snapshot, import_batch

GOLD = "518880.XSHG"
SCRIPTS = ".agents/skills/quant-research/scripts/"
LOCAL = SCRIPTS + "research/local_quant_research/cli.py"
pytestmark = pytest.mark.real


def cli(root, script, *args, ok=True):
    result = subprocess.run([root / ".venv/Scripts/python.exe", script, *args],
                            cwd=root, text=True, capture_output=True, timeout=120)
    assert (result.returncode == 0) == ok, result.stderr + result.stdout
    return json.loads(result.stdout) if ok else result.stderr + result.stdout


@pytest.fixture
def gold(repo_root, isolated_research_repo, request):
    root = isolated_research_repo
    shutil.copytree(repo_root / SCRIPTS, root / SCRIPTS, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__"))
    folder = "joinquant/strategies/strategy-001/research"
    shutil.copytree(repo_root / folder, root / folder)
    days = pd.bdate_range(end="2019-01-11", periods=120).strftime("%Y-%m-%d").tolist()
    options = getattr(request, "param", {})
    if "days" in options:
        days = options["days"]
    source = dict(name="joinquant", environment="research")
    market = root / ".local/market-data"
    prices = root / "prices.csv"
    with prices.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=MARKET_DATA_FIELDS)
        writer.writeheader()
        last = 9
        for i, day in enumerate(days):
            close = (9 + i * .005 if i < 109 else
                     [10, 10.4, 10.6, 10.8, 11, 11.1, 9, 8, 8, 8, 8][i-109])
            overrides = getattr(request, "param", {}).get(i, {})
            row = dict(date=day, security=GOLD, open=last, close=close,
                                 pre_close=last, high=max(last, close)+.01,
                                 low=min(last, close)-.01, paused=0, volume=10000,
                                 money=100000, factor=1, high_limit=15, low_limit=5)
            writer.writerow({**row, **overrides})
            last = close
    details = dict(source=source, asset_type="etf", frequency="1d",
                   price_semantics=dict(fq=None, skip_paused=False))
    actions = None
    if options.get("split"):
        actions = root / "actions.csv"
        with actions.open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=CORPORATE_ACTION_FIELDS)
            writer.writeheader()
            writer.writerow(dict(source_event_id="FUND_DIVIDEND:101", security=GOLD,
                                 event_type="split", announcement_date=days[1],
                                 record_date=days[2], ex_date=days[3], effective_date=days[3],
                                 status="active", knowledge_cutoff_date=days[-1], split_ratio=2,
                                 source="joinquant.finance.FUND_DIVIDEND",
                                 source_record_sha256="b"*64))
    batch = import_batch(csv_path=prices, corporate_actions_csv_path=actions, root=market,
                         manifest=dict(
        **details, schema_version=1, fields=list(MARKET_DATA_FIELDS),
        export_code_sha256="a"*64, corporate_actions=dict(
            source=dict(name="joinquant", dataset="finance.FUND_DIVIDEND"),
            knowledge_cutoff_date=days[-1], status="complete" if actions else "verified_empty")))
    selection = SnapshotSelection(**details, securities=(GOLD,), start_date=days[0],
                                  end_date=days[-1], fields=MARKET_DATA_FIELDS)
    snap = create_snapshot(batch_ids=(batch.batch_id,), selection=selection, root=market)
    project = json.loads((root / folder / "project-run.json").read_text())
    project.update(snapshot_id=snap.snapshot_id, declared_inputs=[],
                   snapshot_requirements=json.loads(snap.path.read_text())["selection"],
                   scenario_config="case.json")
    scenario = json.loads((root / folder / "baseline.json").read_text(encoding="utf8"))
    scenario.pop("quote_unit")
    scenario.update(initial_cash=1000000, start_date=days[110], end_date=days[-1],
                    universe=[dict(security=GOLD, asset_group="gold")],
                    calendar=days, next_session="2019-01-14", phase="experiment", one_way_slippage=.0005,
                    minimum_fee=5, execution=dict(additional_delay_days=0))

    def run(group, ok=True, **changes):
        case = dict(scenario, gold_group=group, **changes)
        if group in ("G04", "G05"):
            project.update(project_id="strategy-003", strategy=dict(
                root="joinquant/strategies/strategy-003/research",
                module="turtle_etf.strategy", symbol="MODULE"))
            case.update(project_id="strategy-003")
            case.pop("logic_sha256")
            case.pop("parameters")
            case.setdefault("turtle", dict(entry_days=55, exit_days=20, stop_n=2., add_n=.5))
        (root / "case.json").write_text(json.dumps(case))
        (root / "run.json").write_text(json.dumps(project))
        result = cli(root, LOCAL, "run", "--config", "run.json", ok=ok)
        if not ok:
            return result
        assert result["status"] == "complete"
        return root / result["run_path"]
    return root, run


def events(package):
    data = json.loads((package / "manifest.json").read_text(encoding="utf8"))
    extension, = data["extensions"].values()
    return [json.loads(s) for s in pd.read_parquet(
        package / extension["files"][0]["path"]).details_json]


def test_hold(gold):
    root, run = gold
    package = run("G00")
    orders = pd.read_parquet(package / "data/orders.parquet")
    assert len(orders) == 1
    order = orders.iloc[0]
    assert order.filled == 99900
    assert order.price == pytest.approx(10.005)
    assert order.commission == pytest.approx(99.94995)

    cli(root, LOCAL, "verify", "--source", package)
    cli(root, LOCAL, "read", "--source", package, "--table", "orders")
    cli(root, SCRIPTS + "research/market_data/cli.py", "coverage",
        "--root", ".local/market-data", "--config", "run.json")


@pytest.mark.parametrize("group", ["G01", "G02", "G03"])
def test_weekly(gold, group):
    root, run = gold
    package = run(group)
    cli(root, LOCAL, "verify", "--source", package)
    cli(root, LOCAL, "read", "--source", package, "--table", "orders")
    cli(root, SCRIPTS + "research/market_data/cli.py", "coverage",
        "--root", ".local/market-data", "--config", "run.json")
    if group == "G01":
        basis = events(package)[0]["basis"]
        assert basis["trend_days"] == 100 and basis["crowd_start"] == .8
        assert basis["single_rank_neutral"] and "crowd" in basis["short_windows"]
        assert 0 < basis["risk_scale"] <= 1
    orders = pd.read_parquet(package / "data/orders.parquet")
    assert orders.time.iloc[0][:10] == "2018-12-31"
    assert orders.filled.iloc[0] > 0
    if group != "G01":
        assert len(orders) == 1


def test_delay_and_reject_overrun(gold):
    root, run = gold
    package = run("G00", initial_cash=1050, execution=dict(additional_delay_days=1))
    order = pd.read_parquet(package / "data/orders.parquet").iloc[0]
    assert order.commission == 5 and order.filled == 100
    assert order.price == pytest.approx(10.4052)
    assert "market_mismatch" in run("G00", end_date="2019-01-10", ok=False)


@pytest.mark.parametrize("gold", [{110: {"paused": 1}}], indirect=True)
def test_pause_then_buy(gold):
    _, run = gold
    order = pd.read_parquet(run("G00") / "data/orders.parquet").iloc[0]
    assert order.time[:10] == "2019-01-01"


@pytest.mark.parametrize("gold", [{114: {"close": 8, "low": 7.9}}], indirect=True)
def test_week_exit(gold):
    _, run = gold
    orders = pd.read_parquet(run("G03") / "data/orders.parquet")
    assert orders.action.tolist() == ["open", "close"]
    assert orders.price.iloc[-1] == pytest.approx(11.1 * .9995)


@pytest.mark.parametrize("gold", [{
    110: {"high_limit": 10}, 111: {"high_limit": 10.4},
    112: {"high_limit": 10.6}, 113: {"high_limit": 10.8},
    114: {"high_limit": 11, "close": 9.5, "low": 9.4}
}], indirect=True)
def test_lost_entry_cancels_blocked_buy(gold):
    _, run = gold
    assert pd.read_parquet(run("G03") / "data/orders.parquet").empty


@pytest.mark.parametrize("gold", [{"split": True}, {"days": pd.bdate_range(
    end="2026-01-02", periods=120).strftime("%Y-%m-%d").tolist()}], indirect=True)
def test_refuse_split_and_synthetic_overrun(gold):
    assert "market_mismatch" in gold[1]("G00", ok=False)


@pytest.mark.parametrize("changes,reason", [
    ({"calendar": None}, "missing_calendar"), ({"next_session": None}, "missing_next_session"),
    ({"calendar": ["2019-01-11"]}, "market_mismatch")])
def test_missing_evidence(gold, changes, reason):
    assert reason in gold[1]("G02", ok=False, **changes)


@pytest.mark.parametrize("gold", [{i: {"close": 10} for i in range(120)}], indirect=True)
def test_equal_average_and_warmup(gold):
    package = gold[1]("G02", start_date="2018-08-06")
    assert pd.read_parquet(package / "data/orders.parquet").empty
    assert events(package)[4]["signal"] is None
    assert events(package)[-1]["signal"] == 0


@pytest.mark.parametrize("gold", [{"days": pd.bdate_range(
    end="2019-01-10", periods=120).strftime("%Y-%m-%d").tolist()}], indirect=True)
@pytest.mark.parametrize("next_session,expected", [("2019-01-11", None), ("2019-01-14", 0)])
def test_truncated_or_holiday_week(gold, next_session, expected):
    package = gold[1]("G02", next_session=next_session, initial_cash=100)
    assert pd.read_parquet(package / "data/orders.parquet").empty
    assert events(package)[-1]["signal"] == expected


@pytest.mark.parametrize("group", ["G04", "G05"])
@pytest.mark.parametrize("gold", [{100: {"high": 11.8}}], indirect=True)
def test_turtle_entry(gold, group):
    root, run = gold
    package = run(group)
    cli(root, LOCAL, "verify", "--source", package)
    cli(root, LOCAL, "read", "--source", package, "--table", "orders")
    orders = pd.read_parquet(package / "data/orders.parquet")
    if group == "G04":
        assert orders.empty
    else:
        assert orders.action.tolist() == ["open", "open", "close"]
        assert orders.time.iloc[0][:10] == "2018-12-31"
        assert orders.time.iloc[-1][:10] == "2019-01-08"
        assert events(package)[6]["action"] == -1


WIDE = {i: {"low": 8.92} for i in range(80, 110)}


@pytest.mark.parametrize("gold", [WIDE], indirect=True)
@pytest.mark.parametrize("delay", [0, 1])
def test_turtle_four_units(gold, delay):
    _, run = gold
    package = run("G04", execution=dict(additional_delay_days=delay))
    orders = pd.read_parquet(package / "data/orders.parquet")
    assert orders.action.tolist() == ["open"] * 4 + ["close"]
    rows = events(package)
    assert [r["units"] for r in rows[delay:delay+5]] == [1, 2, 3, 4, 4]
    assert rows[6+delay]["action"] == -1
    assert rows[6+delay]["units"] == 0
    assert orders.price.iloc[0] == pytest.approx((10.4 if delay else 10) * 1.0005)
    assert orders.commission.iloc[0] == pytest.approx(orders.price.iloc[0] * orders.filled.iloc[0] * .0001)
    assert all(a["stop"] <= b["stop"] for a, b in zip(rows[:5], rows[1:6]))


@pytest.mark.parametrize("gold", [{**WIDE, 111: {"paused": 1}, 116: {"low_limit": 9}}],
                         indirect=True)
def test_turtle_blocked(gold):
    rows = events(gold[1]("G04"))
    assert rows[1]["units"] == 1 and rows[1]["decision"] == 2
    assert rows[1]["stop"] == rows[0]["stop"]
    assert rows[6]["units"] > 0 and rows[6]["decision"] == 3
    assert rows[7]["action"] == -1 and rows[7]["units"] == 0


@pytest.mark.parametrize("gold", [{**WIDE, 111: {"high_limit": 10.4}}], indirect=True)
def test_turtle_delayed_orphan(gold):
    rows = events(gold[1]("G04", execution=dict(additional_delay_days=1)))
    assert rows[1]["decision"] == 3 and rows[1]["units"] == 0
    assert rows[3]["action"] == 2 and rows[3]["decision"] == 7
    assert not any(row["units"] for row in rows)


@pytest.mark.parametrize("gold", [{90: {"high": 150}}], indirect=True)
def test_turtle_channel(gold):
    _, run = gold
    assert events(run("G05"))[6]["action"] == -2
    assert "market_mismatch" in run("G04", calendar=[], ok=False)


@pytest.mark.parametrize("changes,reason", [
    ({"risk": {"max_weight": .6}}, "conflicting_turtle_config"),
    ({"turtle": {}}, "missing_turtle_rules")])
def test_turtle_reject_ambiguous_rules(gold, changes, reason):
    assert reason in gold[1]("G04", ok=False, **changes)
