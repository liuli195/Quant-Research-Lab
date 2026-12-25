"""Synthetic prices only. Exercise the published local research commands."""
import csv
import json
import shutil
import subprocess

import pandas as pd
import pytest

from scripts.research.market_data.contracts import SnapshotSelection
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
    batch = import_batch(csv_path=prices, root=market, manifest=dict(
        **details, schema_version=1, fields=list(MARKET_DATA_FIELDS),
        export_code_sha256="a"*64, corporate_actions=dict(
            source=dict(name="joinquant", dataset="finance.FUND_DIVIDEND"),
            knowledge_cutoff_date=days[-1], status="verified_empty")))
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
                    minimum_fee=5, delay_days=0)

    def run(group, ok=True, **changes):
        case = dict(scenario, gold_group=group, **changes)
        (root / "case.json").write_text(json.dumps(case))
        (root / "run.json").write_text(json.dumps(project))
        result = cli(root, LOCAL, "run", "--config", "run.json", ok=ok)
        if not ok:
            return result
        assert result["status"] == "complete"
        return root / result["run_path"]
    return root, run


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
    orders = pd.read_parquet(package / "data/orders.parquet")
    assert orders.time.iloc[0][:10] == "2018-12-31"
    assert orders.filled.iloc[0] > 0
    if group != "G01":
        assert len(orders) == 1


def test_delay_and_reject_overrun(gold):
    root, run = gold
    package = run("G00", initial_cash=1050, delay_days=1)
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
