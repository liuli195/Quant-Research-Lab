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


def cli(root, script, *args, ok=True, timeout=120):
    result = subprocess.run([root / ".venv/Scripts/python.exe", script, *args],
                            cwd=root, text=True, capture_output=True, timeout=timeout)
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
    symbol, category = options.get("asset", (GOLD, "gold"))
    source = dict(name="joinquant", environment="research")
    market = root / ".local/market-data"
    prices = root / "prices.csv"
    with prices.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=MARKET_DATA_FIELDS)
        writer.writeheader()
        last = previous = 9
        for i, day in enumerate(days):
            close = 9 if "cycle" in options or i >= 120 else (9 + i * .005 if i < 109 else
                     [10, 10.4, 10.6, 10.8, 11, 11.1, 9, 8, 8, 8, 8][i-109])
            overrides = options.get(i, {})
            if "cycle" in options:
                if day in options["cycle"]:
                    close = 10
                if i and days[i-1] in options["cycle"]:
                    overrides = {"open": 8, "low": 8}
                if i >= 6 and days[i-6] in options["cycle"]:
                    overrides = {"open": 10, "high": 10}
            row = dict(date=day, security=symbol, open=last, close=close,
                                 pre_close=previous, high=max(last, close)+.01,
                                 low=min(last, close)-.01, paused=0, volume=10000,
                                 money=100000, factor=1, high_limit=15, low_limit=5)
            if overrides.get("paused"):
                row["close"] = previous
            row.update(overrides)
            writer.writerow(row)
            previous = row["close"]
            last = close
    details = dict(source=source, asset_type="etf", frequency="1d",
                   price_semantics=dict(fq=None, skip_paused=False))
    actions = None
    if options.get("split"):
        actions = root / "actions.csv"
        with actions.open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=CORPORATE_ACTION_FIELDS)
            writer.writeheader()
            action = dict(source_event_id="FUND_DIVIDEND:101", security=symbol,
                                 event_type="split", announcement_date=days[1],
                                 record_date=days[2], ex_date=days[3], effective_date=days[3],
                                 status="active", knowledge_cutoff_date=days[-1], split_ratio=2,
                                 source="joinquant.finance.FUND_DIVIDEND",
                                 source_record_sha256="b"*64)
            writer.writerow({**action, **options.get("event", {})})
    batch = import_batch(csv_path=prices, corporate_actions_csv_path=actions, root=market,
                         manifest=dict(
        **details, schema_version=1, fields=list(MARKET_DATA_FIELDS),
        export_code_sha256="a"*64, corporate_actions=dict(
            source=dict(name="joinquant", dataset="finance.FUND_DIVIDEND"),
            knowledge_cutoff_date=days[-1], status="complete" if actions else "verified_empty")))
    selection = SnapshotSelection(**details, securities=(symbol,), start_date=days[0],
                                  end_date=days[-1], fields=MARKET_DATA_FIELDS)
    snap = create_snapshot(batch_ids=(batch.batch_id,), selection=selection, root=market)
    project = json.loads((root / folder / "project-run.json").read_text())
    project.update(snapshot_id=snap.snapshot_id, declared_inputs=[],
                   snapshot_requirements=json.loads(snap.path.read_text())["selection"],
                   scenario_config="case.json")
    scenario = json.loads((root / folder / "baseline.json").read_text(encoding="utf8"))
    scenario.pop("quote_unit")
    scenario.update(initial_cash=1000000, start_date=days[110], end_date=days[-1],
                    universe=[dict(security=symbol, asset_group=category)],
                    calendar=days, next_session="2019-01-14", phase="experiment", one_way_slippage=.0005,
                    minimum_fee=5, execution=dict(additional_delay_days=0))

    def run(group, ok=True, **changes):
        from dataclasses import replace
        last = days.index(changes.pop("cut")) if "cut" in changes else len(days)-1
        if last < len(days)-1:
            short = create_snapshot(batch_ids=(batch.batch_id,), root=market,
                                    selection=replace(selection, end_date=days[last]))
            project.update(snapshot_id=short.snapshot_id,
                           snapshot_requirements=json.loads(short.path.read_text())["selection"])
            changes.update(calendar=days[:last+1], end_date=days[last], next_session=days[last+1])
        else:
            project.update(snapshot_id=snap.snapshot_id, snapshot_requirements=json.loads(
                snap.path.read_text())["selection"])
        if changes.pop("drift", False):
            source_text = prices.read_text()
            prices.write_text(source_text.replace(",10000,", ",12345,", 1))
            # Independent second data centre. The first one rejects conflicting imports.
            market.rename(root / "original-market")
            changed = import_batch(csv_path=prices, root=market, manifest=dict(
                **details, schema_version=1, fields=list(MARKET_DATA_FIELDS),
                export_code_sha256="b"*64, corporate_actions=dict(
                    source=dict(name="joinquant", dataset="finance.FUND_DIVIDEND"),
                    knowledge_cutoff_date=days[-1], status="verified_empty")))
            new = create_snapshot(batch_ids=(changed.batch_id,), root=market, selection=selection)
            project.update(snapshot_id=new.snapshot_id)
        case = dict(scenario, gold_group=group, **changes)
        if group in ("G04", "G05", "G06", "G07", "G08", "G09", "G11"):
            project.update(project_id="strategy-003", strategy=dict(
                root="joinquant/strategies/strategy-003/research",
                module="turtle_etf.strategy", symbol="MODULE"))
            case.update(project_id="strategy-003")
            case.pop("logic_sha256")
            case.pop("parameters")
            if group == "G06":
                case.setdefault("stop_n", 2.)
            else:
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


ANALYZE = SCRIPTS + "analyze_quant_robustness.py"


def rounds(root, package, *args):
    return cli(root, ANALYZE, "metric", "--package", package, "--metric", "rounds", *args)["study"]


def test_open_round(gold):
    root, run = gold
    result = rounds(root, run("G00"))
    assert result["complete"] == 0 and result["win_rate"] is None
    assert result["unclosed"]["net"] == pytest.approx(-200399.44995)
    assert result["performance"]["observations"] == 10
    assert len(result["exclusions"]) == 7
    assert result["slippage"] == pytest.approx(499.5)
    assert result["exclusions"]["round_1"]["status"] == "not_applicable"


CYCLE = dict(days=pd.bdate_range("2022-07-01", "2025-12-31").strftime("%Y-%m-%d").tolist(),
             cycle=["2022-12-30", "2024-02-02", "2024-06-07", "2025-02-07"])


@pytest.mark.parametrize("gold", [CYCLE], indirect=True)
def test_seven_exclusions(gold):
    root, run = gold
    options = dict(start_date="2023-01-01", next_session="2026-01-01")
    package = run("G02", **options)
    reference = run("G00", **options)
    result = rounds(root, package, "--reference", reference)
    assert result["complete"] == 4 and result["profit_factor"] is None
    assert result["reference"]["up_month_count"] > 0
    cuts = result["exclusions"]
    assert all(item["status"] == "complete" for item in cuts.values())
    ledger = pd.read_parquet(package / "data/balances.parquet")
    equity = pd.Series(ledger.total_value.to_numpy(), index=pd.to_datetime(ledger.time).dt.normalize())
    factors = equity / equity.shift(fill_value=1000000)
    # The fixture has one opening and one liquidation per round.
    fills = pd.read_parquet(package / "data/orders.parquet")
    pairs = []
    for buy, sale in zip(fills.iloc[::2].itertuples(), fills.iloc[1::2].itertuples(), strict=True):
        profit = (sale.price-buy.price)*buy.filled - sale.commission - buy.commission
        pairs.append((buy.time[:10], sale.time[:10], profit))
    winners = sorted(pairs, key=lambda row: -row[2])
    def best(fmt):
        totals = factors.groupby(factors.index.strftime(fmt)).prod()
        return totals.sort_values(ascending=False, kind="stable").index.tolist()
    years, months = best("%Y"), best("%Y-%m")
    expected = dict(year_1=years[:1], year_2=years[:2], fixed_2025=["2025"],
                    month_1=months[:1], month_3=months[:3])
    for key, cut in cuts.items():
        if key.startswith("round_"):
            selected = winners[:int(key[-1])]
            assert [(r["start"], r["end"]) for r in cut["removed"]] == [
                (start, end) for start, end, _ in selected]
            assert [r["net"] for r in cut["removed"]] == pytest.approx([r[2] for r in selected])
        else:
            assert cut["removed"] == expected[key]
        kept = factors.copy()
        for item in cut["removed"]:
            if isinstance(item, str):
                kept = kept.drop(kept.loc[item].index)
            else:
                kept = kept.drop(kept.loc[item["start"]:item["end"]].index)
        wealth = kept.cumprod()
        assert cut["days"] == len(kept)
        assert cut["metrics"]["cumulative_return"] == pytest.approx(wealth.iloc[-1]-1)
        assert cut["metrics"]["cagr"] == pytest.approx(wealth.iloc[-1] ** (252/len(kept))-1)
        assert cut["metrics"]["max_drawdown"] == pytest.approx(
            (wealth / wealth.cummax().clip(lower=1) - 1).min())
    assert cuts["year_1"]["removed"] == ["2024"]
    assert cuts["fixed_2025"]["removed"] == ["2025"]
    assert cuts["month_3"]["metrics"]["cumulative_return"] == pytest.approx(
        cuts["round_3"]["removed"][0]["net"] / cuts["round_3"]["removed"][0]["opening"],
        abs=.002)
    assert cuts["round_3"]["days"] == len(pd.bdate_range("2023-01-01", "2025-12-31")) - 18


def analyze(root, packages, plan=None, prior=None, reference=None, reference_prior=None):
    from scripts.research.market_data.benchmark_sets import BENCHMARK_IDS, write_benchmark_set
    from tests.quant_analysis.test_unified_analysis import _benchmark_sources, _standard_plan_document

    case = json.loads((packages[0] / "config/scenario.json").read_text())
    dates = pd.to_datetime(pd.read_parquet(packages[0] / "data/results.parquet").time).dt.normalize()
    data = write_benchmark_set(
        market_data_root=root / ".local/market-data",
        rows=[dict(time=day.date().isoformat(), benchmark_id=name,
                   returns=0. if i == 0 else .001 * (-1)**i)
              for i, day in enumerate(dates) for name in BENCHMARK_IDS],
        sources=_benchmark_sources(), start_date=dates[0].date(), end_date=dates.iloc[-1].date())
    if plan is None:
        plan = _standard_plan_document()
        plan["analyses"]["rolling"]["window_years"] = 3
        plan["analyses"]["position_shocks"][0]["asset_group_shocks"] = {case["universe"][0]["asset_group"]: -.1}
        plan["analyses"]["fixed_periods"] = [dict(id="sample", start=case.get("validation_start", case["start_date"]),
                                                end=case["end_date"])]
    plan.update(strategy_id=case["project_id"], baseline_config="baseline.json")
    (root / "baseline.json").write_text(json.dumps(case))
    (root / "plan.json").write_text(json.dumps(plan))
    (root / "benchmark-location").write_text(str(data.root / "manifest.json"))
    output = cli(root, ANALYZE, "run", "--repository", root, "--analysis-plan", "plan.json",
                 "--benchmark-manifest", data.root / "manifest.json",
                 *(("--prior-package", prior) if prior else ()),
                 *(("--reference", reference) if reference else ()),
                 *(("--reference-prior", reference_prior) if reference_prior else ()),
                 *(arg for path in packages for arg in ("--package", path)))
    folder = root / ".local/standard-strategy-analysis" / output["analysis_id"]
    delivery = cli(root, ANALYZE, "report", "--repository", root, "--workspace", folder)
    report = (root / delivery["report"]).read_text(encoding="utf8")
    if prior:
        assert signature(prior) in report and "仅统计" in report
    assert "完整持仓与集中度" in report and "仍盈利" in report and "年化与回撤比" in report
    return json.loads((folder / "deterministic-analysis.json").read_text(encoding="utf8"))


@pytest.mark.parametrize("gold", [WIDE], indirect=True)
def test_round_report(gold):
    root, run = gold
    package = run("G04")
    study = analyze(root, [package])["single_asset"]
    assert study == rounds(root, package)
    assert study["stop_events"][0]["loss_below_stop"] > 0
    assert study["complete"] == 1 and study["longest_loss_streak"] == 1
    assert study["rounds"][0]["buys"] == 4 and study["rounds"][0]["exit"] == "stop"
    assert study["rounds"][0]["giveback"] > 0


def test_empty_account(gold):
    root, run = gold
    result = rounds(root, run("G02", initial_cash=100))
    assert result["complete"] == 0 and result["unclosed"] is None
    assert result["unfilled"]["lot_or_cash"] > 0 and result["exposure"] == 0


def test_missing_attribution_preserves_performance(gold):
    from tests.local_quant_research.test_analysis_data_views import _write_result_package
    root, _ = gold
    case = dict(project_id="minimal", scenario_id="baseline", gold_group="G02",
                initial_cash=100, calendar=["2024-01-02", "2024-01-03"],
                universe=[dict(security=GOLD, asset_group="gold")])
    package = _write_result_package(root / "no-events", strategy_id="minimal", scenario=case)
    study = rounds(root, package)
    assert study["status"] == "evidence_insufficient"
    assert study["performance"]["cumulative_return"] == pytest.approx(.1)


@pytest.mark.parametrize("gold", [{**CYCLE, "cycle": []}], indirect=True)
def test_ties_and_partial_periods(gold):
    root, run = gold
    study = rounds(root, run("G00", start_date="2022-07-01", next_session=None,
                             initial_cash=100))
    assert study["exclusions"]["year_2"]["removed"] == ["2023", "2024"]
    assert study["exclusions"]["month_1"]["removed"] == ["2022-08"]


@pytest.mark.parametrize("gold", [{**WIDE, 114: {"close": 8, "low": 7.9}}], indirect=True)
def test_cross_year_round(gold):
    root, run = gold
    study = rounds(root, run("G03"))
    assert study["rounds"][0]["exit"] == "average"
    assert study["rounds"][0]["exit_signal"] == "2019-01-04"
    assert study["rounds"][0]["start"] == "2018-12-31"
    assert study["rounds"][0]["end"] == "2019-01-07"
    assert study["rounds"][0]["net"] == pytest.approx(study["net"])


@pytest.mark.parametrize("gold", [{110: {"close": 12, "high": 12}}], indirect=True)
def test_partial_reduction(gold):
    root, run = gold
    result = rounds(root, run("G01"))
    assert result["unclosed"]["sells"] == 1 and not result["complete"]
    assert result["unclosed"]["net"] == pytest.approx(result["net"])


def test_mixed_pressure_rejected(gold):
    from tests.quant_analysis.test_unified_analysis import _standard_plan_document
    root, run = gold
    run("G04")
    plan = _standard_plan_document()
    plan.update(strategy_id="strategy-003", baseline_config="case.json")
    plan["scenarios"].append(dict(scenario_id="bad", dimension="parameter",
                                   overrides={"turtle": {"entry_days": 50, "exit_days": 25}}))
    (root / "plan.json").write_text(json.dumps(plan))
    assert "single change" in cli(root, ANALYZE, "expand", "--repository", root,
                                   "--analysis-plan", "plan.json", ok=False)


@pytest.mark.parametrize("group", ["G00", "G01", "G02", "G03", "G04", "G05", "G06", "G07", "G08", "G09", "G10", "G11", "G12", "G13"])
@pytest.mark.parametrize("gold", [WIDE], indirect=True)
def test_group_report(gold, repo_root, group):
    root, run = gold
    template = repo_root / SCRIPTS / "../references/gold-plan.json"
    plan = json.loads(template.read_text())
    managed = group in ("G07", "G08", "G09")
    hold = run("G00", start_date="2018-08-27") if managed else None
    base = run(group, start_date="2018-08-27")
    scenario = json.loads((base / "config/scenario.json").read_text())
    plan.update(strategy_id=scenario["project_id"], baseline_config="case.json")
    plan["analyses"]["fixed_periods"] = [dict(id="fixture", start="2018-08-27", end="2019-01-11")]
    plan["analyses"]["bootstrap"].update(paths=24, horizon_days=70)
    if group == "G05":
        plan["scenarios"] = [s for s in plan["scenarios"] if "entry-days" not in s["scenario_id"]]
    elif group == "G06":
        plan["scenarios"] = plan["scenarios"][:4] + [
            dict(scenario_id=key, dimension="parameter", overrides=dict(stop_n=value))
            for key, value in (("stop-low", 1.5), ("stop-high", 2.5))]
    elif group != "G04":
        plan["scenarios"] = plan["scenarios"][:4]
    (root / "plan.json").write_text(json.dumps(plan))
    expanded = cli(root, ANALYZE, "expand", "--repository", root, "--analysis-plan", "plan.json")
    assert expanded["all_challenges"]
    assert len(expanded["scenarios"]) == {"G04": 12, "G05": 10, "G06": 6}.get(group, 4)
    packages = [base]
    for entry in expanded["scenarios"][1:]:
        params = dict(entry["params"])
        assert params.pop("gold_group") == group
        packages.append(run(group, **params))
    if managed:
        for entry, candidate in zip(expanded["scenarios"], packages):
            settings = dict(entry["params"])
            settings.pop("gold_group")
            original = run("G04", **settings)
            pair = rounds(root, candidate, "--turtle-reference", original)["turtle_reference"]
            assert pair["original"]["scenario"] == entry["scenario_id"]
        assert rounds(root, base, "--reference", hold, "--turtle-reference",
                      run("G04", start_date="2018-08-27"))["reference"]
    result = analyze(root, packages, plan, reference=hold)
    report = result["robustness"]
    assert len(report["cost_execution"]) == len(report["bootstrap"]) == 3
    assert len(report["position_shocks"]) == len(report["cvar"]) == 3
    assert report["asset_deletion_status"] == "not_applicable"
    if managed:
        assert not any("missing_hold_reference" in row["reasons"] for row in result["evidence_rows"])
    elif group != "G00":
        assert any("missing_hold_reference" in row["reasons"] for row in result["evidence_rows"])
    assert len(result["challenge_results"]) == len(packages)-1
    assert result["pre_vibe_recommendation"]["decision"] != "recommend_joinquant_confirmation"
    assert len(result["single_asset"]["exclusions"]) == 7
    assert any(item["dimension"] == "rolling_gate" and item["status"] == "evidence_insufficient"
               for item in result["evidence_rows"])
    if group == "G00":
        def first(i):
            return pd.read_parquet(packages[i] / "data/orders.parquet").iloc[0]
        assert first(1).commission / first(1).filled == pytest.approx(2*first(0).commission/first(0).filled)
        assert first(2).price > first(0).price
        assert first(3).time > first(0).time
        failure = cli(root, ANALYZE, "run", "--repository", root, "--analysis-plan", "plan.json",
                      "--benchmark-manifest", (root / "benchmark-location").read_text(),
                      "--package", base, ok=False)
        assert "missing=" in failure


@pytest.mark.parametrize("gold", [CYCLE], indirect=True)
def test_rolling_calendar_and_real_block_sizes(gold, repo_root):
    root, run = gold
    package = run("G02", start_date="2023-01-01", next_session="2026-01-01")
    plan = json.loads((repo_root / SCRIPTS / "../references/gold-plan.json").read_text())
    plan["scenarios"] = plan["scenarios"][:1]
    plan["analyses"]["fixed_periods"] = [dict(id="full", start="2023-01-01", end="2025-12-31")]
    result = analyze(root, [package], plan)
    report = result["robustness"]
    assert report["periods"][-1]["metrics"]["window_count"] == 1
    assert all(row["metrics"]["paths"] == 10000 for row in report["bootstrap"])
    assert all(row["metrics"]["horizon_days"] == 756 for row in report["bootstrap"])
    assert any("incomplete_challenge_plan" in item["reasons"] for item in result["evidence_rows"])
    assert result["pre_vibe_recommendation"]["decision"] == "revise_before_joinquant"


def test_immutable_gate(gold, repo_root):
    root, run = gold
    run("G04")
    plan = json.loads((repo_root / SCRIPTS / "../references/gold-plan.json").read_text())
    plan["baseline_config"] = "case.json"
    for section, key, value in [(plan["thresholds"], "max_drawdown_abs_max", .5),
                                (plan["analyses"]["rolling"], "window_years", 1)]:
        section[key], old = value, section[key]
        (root / "plan.json").write_text(json.dumps(plan))
        assert "threshold" in cli(root, ANALYZE, "expand", "--repository", root,
                                  "--analysis-plan", "plan.json", ok=False)
        section[key] = old

    assert "fixed period outside" in cli_with_plan(root, plan)


def cli_with_plan(root, plan):
    (root / "plan.json").write_text(json.dumps(plan))
    return cli(root, ANALYZE, "expand", "--repository", root, "--analysis-plan", "plan.json", ok=False)


def test_tail_too_short(gold, repo_root):
    root, run = gold
    base = run("G00", start_date="2019-01-09")
    plan = json.loads((repo_root / SCRIPTS / "../references/gold-plan.json").read_text())
    plan["scenarios"] = plan["scenarios"][:1]
    plan["analyses"]["fixed_periods"] = [dict(id="short", start="2019-01-09", end="2019-01-11")]
    result = analyze(root, [base], plan)
    assert all(row["status"] == "evidence_insufficient"
               for row in result["robustness"]["cvar"] + result["robustness"]["bootstrap"])


def signature(package):
    return json.loads((package / "manifest.json").read_text(encoding="utf8"))["package_sha256"]


@pytest.mark.parametrize("gold", [WIDE], indirect=True)
def test_carry(gold):
    root, run = gold
    prior = run("G04", cut="2018-12-31")
    package = run("G04", phase="carry", validation_start="2019-01-01", prior_sha256=signature(prior))
    assert package == run("G04", phase="carry", validation_start="2019-01-01",
                          prior_sha256=signature(prior))
    study = rounds(root, package, "--prior-package", prior)
    assert study["performance"]["observations"] == 9
    assert study["complete"] == 0 and study["cross_boundary"]["buys"] == 3
    assert study["cross_boundary"]["exit"] == "stop"
    assert study["cross_boundary"]["net"] == pytest.approx(study["net"])


@pytest.mark.parametrize("group", ["G00", "G01", "G02", "G03", "G04", "G05", "G06"])
@pytest.mark.parametrize("gold", [WIDE], indirect=True)
def test_two_validation_modes(gold, group):
    root, run = gold
    prior = run(group, cut="2018-12-31")
    common = dict(validation_start="2019-01-01", prior_sha256=signature(prior))
    for phase in ("carry", "independent"):
        start = "2018-12-31" if phase == "carry" else "2019-01-01"
        package = run(group, phase=phase, start_date=start, **common)
        result = analyze(root, [package], prior=prior)
        assert result["validation"]["phase"] == phase
        assert result["baseline"]["metrics"]["observations"] == 9
        assert result["single_asset"]["performance"]["observations"] == 9
        balance = pd.read_parquet(package / "data/balances.parquet")
        initial = balance.total_value.iloc[0] if phase == "carry" else 1000000
        assert result["single_asset"]["net"] == pytest.approx(balance.total_value.iloc[-1]-initial)
        if phase == "independent" and group != "G00":
            assert balance.cash.iloc[0] == 1000000
            assert result["single_asset"]["cross_boundary"] is None
        assert result["pre_vibe_recommendation"]["decision"] == "validation_only"
        cli(root, LOCAL, "verify", "--source", package)
        cli(root, LOCAL, "read", "--source", package, "--table", "positions")


def test_history_drift(gold):
    root, run = gold
    prior = run("G00", cut="2018-12-31")
    case = dict(phase="carry", validation_start="2019-01-01", prior_sha256=signature(prior))
    assert "invalid_validation_boundary" in run("G00", phase="independent", ok=False)
    changed = run("G00", drift=True, **case)
    args = ("metric", "--metric", "rounds", "--package", changed)
    assert "historical prices changed" in cli(root, ANALYZE, *args, "--prior-package", prior, ok=False)
    assert "requires prior" in cli(root, ANALYZE, *args, ok=False)
    assert "prior identity" in cli(root, ANALYZE, *args, "--prior-package", changed, ok=False)


def test_validated_comparison(gold):
    root, run = gold
    def carry(group, **settings):
        prior = run(group, cut="2018-12-31", **settings)
        package = run(group, phase="carry", validation_start="2019-01-01",
                      prior_sha256=signature(prior), **settings)
        return prior, package
    prior, package = carry("G02")
    query = ("metric", "--package", package, "--prior-package", prior)
    value = cli(root, ANALYZE, *query, "--metric", "cumulative_return")
    assert value["coverage"] == 9
    assert "outside" in cli(root, ANALYZE, *query, "--metric", "max_drawdown",
                            "--start", "2018-12-31", ok=False)
    original, held = carry("G00")
    result = cli(root, ANALYZE, *query, "--metric", "rounds", "--reference", held,
                 "--reference-prior", original)["study"]
    assert result["reference"]["reference"]["observations"] == 9
    full = analyze(root, [package], prior=prior, reference=held, reference_prior=original)
    assert full["single_asset"] == result
    assert result["performance"]["cumulative_return"] == value["rows"][0]["value"]
    for settings in (dict(initial_cash=2000000), dict(start_date="2018-12-28")):
        other, wrong = carry("G00", **settings)
        assert "reference differs" in cli(root, ANALYZE, *query, "--metric", "rounds",
            "--reference", wrong, "--reference-prior", other, ok=False)


def test_prior_dates_and_opening(gold):
    root, run = gold
    prior = run("G00", cut="2018-12-31")
    common = dict(phase="carry", validation_start="2019-01-01", prior_sha256=signature(prior))
    calendar = json.loads((root / "case.json").read_text())["calendar"]
    assert "market_mismatch" in run("G00", calendar=calendar, ok=False, **common)
    other = run("G00", initial_cash=1230000, **common)
    assert "frozen settings" in cli(root, ANALYZE, "metric", "--metric", "rounds",
        "--package", other, "--prior-package", prior, ok=False)


def test_unverified_initial_balance(gold):
    from tests.local_quant_research.test_analysis_data_views import _write_result_package
    root, _ = gold
    case = dict(project_id="minimal", scenario_id="baseline", gold_group="G02",
                initial_cash=101, calendar=["2024-01-02", "2024-01-03"],
                universe=[dict(security=GOLD, asset_group="gold")])
    package = _write_result_package(root / "wrong-opening", strategy_id="minimal", scenario=case)
    assert "unverified opening" in cli(root, ANALYZE, "metric", "--package", package,
                                        "--metric", "rounds", ok=False)


AI = ("159819.XSHE", "china_sync_equity")
NASDAQ = ("513100.XSHG", "cross_border_tech_equity")


def verify_hold(root, package):
    coverage = cli(root, SCRIPTS + "research/market_data/cli.py", "coverage",
                   "--root", ".local/market-data", "--config", "run.json")
    assert coverage["missing"] == []
    cli(root, LOCAL, "verify", "--source", package)
    cli(root, LOCAL, "read", "--source", package, "--table", "positions")
    balances = pd.read_parquet(package / "data/balances.parquet")
    prices = pd.read_csv(root / "prices.csv").iloc[110:]
    cash = 1000000 - 99900*10.005*1.0001
    shares = [99900]*4 + [499500]*6 if prices.security.iloc[0] == NASDAQ[0] else [99900]*10
    assert balances.cash.tolist() == pytest.approx([cash]*10)
    assert balances.total_value.tolist() == pytest.approx(
        (cash + prices.close * shares).tolist(), abs=.001)
    assert rounds(root, package)["net"] == pytest.approx(balances.total_value.iloc[-1] - 1000000)


@pytest.mark.parametrize("gold", [{"asset": AI}, {}], indirect=True)
def test_three_hold(gold):
    root, run = gold
    package = run("G00")
    verify_hold(root, package)
    orders = pd.read_parquet(package / "data/orders.parquet")
    assert orders.security.tolist() == [pd.read_csv(root / "prices.csv").security.iloc[0]]
    assert orders.filled.tolist() == [99900]
    assert "market_mismatch" in run("G00", ok=False, universe=[dict(security=AI[0], asset_group="gold")])


def split_case(**event):
    days = pd.bdate_range(end="2022-01-21", periods=120).strftime("%Y-%m-%d").tolist()
    options = dict(asset=NASDAQ, days=days, split=True, event=dict(
        source_event_id="FUND_DIVIDEND:79074", record_date=days[112], effective_date=days[113],
        ex_date=days[113], announcement_date=days[114], split_ratio=5))
    options["event"].update(event)
    options[112] = dict(close=10.602)
    options[113] = dict(open=10.602, high=10.602, low=10.602, close=10.602, paused=1, money=0, volume=0)
    for i, (prev, close) in enumerate(zip([2.12, 2.2, 1.8, 1.6, 1.6, 1.6],
                                           [2.2, 1.8, 1.6, 1.6, 1.6, 1.6]), 114):
        options[i] = dict(open=prev, pre_close=prev, high=max(prev, close)+.002,
                          low=min(prev, close)-.002, close=close, high_limit=3, low_limit=1)
    return options


@pytest.mark.parametrize("gold", [split_case()], indirect=True)
def test_three_split(gold):
    root, run = gold
    package = run("G00", next_session="2022-01-24")
    verify_hold(root, package)
    positions = pd.read_parquet(package / "data/positions.parquet")
    assert positions.amount.tolist() == [99900]*4 + [499500]*6
    assert positions.iloc[4].avg_cost == pytest.approx(2.001)
    assert positions.iloc[4].today_amount == 0
    assert positions.iloc[4].price == pytest.approx(2.2)
    assert len(pd.read_parquet(package / "data/orders.parquet")) == 1
    result = cli(root, ANALYZE, "metric", "--metric", "rounds", "--package", package)["study"]
    assert result["unclosed"]["buys"] == 1
    assert result["net"] == pytest.approx(499500*1.6 - 99900*10.005*1.0001)


@pytest.mark.parametrize("gold", [
    split_case(split_ratio=4), split_case(announcement_date="2022-01-17"),
    split_case(source_event_id="unknown"), {**split_case(), "split": False},
    {**split_case(), 114: {**split_case()[114], "pre_close": 2.0}},
], indirect=True)
def test_three_refuse_split(gold):
    assert "market_mismatch" in gold[1]("G00", ok=False)


@pytest.mark.parametrize("gold", [split_case()], indirect=True)
def test_three_paused_hold(gold):
    root, run = gold
    package = run("G00", start_date="2022-01-13", next_session="2022-01-24")
    orders = pd.read_parquet(package / "data/orders.parquet")
    assert orders.match_time.str[:10].tolist() == ["2022-01-14"]
    assert orders.filled.tolist() == [471400]
    assert orders.price.iloc[0] == pytest.approx(2.12106)
    coverage = cli(root, SCRIPTS + "research/market_data/cli.py", "coverage",
                   "--root", ".local/market-data", "--config", "run.json")
    assert coverage["missing"] == []


@pytest.mark.parametrize("gold", [
    {"asset": AI, 115: {"pre_close": 2}},
    {115: {"pre_close": 2}},
    {**split_case(), 112: {"close": 10.8}},
], indirect=True)
def test_three_unexplained(gold):
    assert "market_mismatch" in gold[1]("G00", ok=False)


@pytest.mark.parametrize("gold,trend", [({"asset": AI}, 20), (split_case(), 40)], indirect=["gold"])
def test_three_weekly(gold, trend):
    root, run = gold
    package = run("G01", next_session="2022-01-24" if trend == 40 else "2019-01-14")
    basis = events(package)[0]["basis"]
    assert (basis["trend_days"], basis["crowd_start"]) == (trend, .6)
    assert basis["single_rank_neutral"] and "crowd" in basis["short_windows"]
    assert rounds(root, package)["status"] == "complete"


@pytest.mark.parametrize("gold", [{**split_case(), **WIDE}], indirect=True)
@pytest.mark.parametrize("group,delay", [("G04", 0), ("G05", 1), ("G07", 1)])
def test_three_turtle(gold, group, delay):
    root, run = gold
    package = run(group, next_session="2022-01-24", execution=dict(additional_delay_days=delay))
    rows = events(package)
    assert rows[3]["units"] == rows[2]["units"] > 0
    assert rows[4]["first_fill"] == pytest.approx(rows[2]["first_fill"] / 5)
    assert rows[4]["first_n"] == pytest.approx(rows[2]["first_n"] / 5)
    assert rows[4]["stop"] >= rows[2]["stop"] / 5 - 1e-9
    orders = pd.read_parquet(package / "data/orders.parquet")
    assert not orders.time.str.startswith("2022-01-13").any()
    assert (orders.filled % 100 == 0).all()
    assert orders.action.iloc[-1] == "close"
    assert orders.price.iloc[-1] == pytest.approx(1.8 * .9995 if not delay else 1.6 * .9995)
    study = rounds(root, package)
    assert study["complete"] == 1 and study["rounds"][0]["buys"] >= 2
    assert study["stop_events"][0]["stop"] < 3


@pytest.mark.parametrize("gold", [split_case()], indirect=True)
@pytest.mark.parametrize("group", ["G02", "G03"])
def test_three_weekly_hold_through_split(gold, group):
    root, run = gold
    package = run(group, next_session="2022-01-24")
    verify_hold(root, package)


@pytest.mark.parametrize("gold", [{**WIDE, "asset": AI}], indirect=True)
def test_three_ai_entry(gold):
    root, run = gold
    package = run("G05")
    assert rounds(root, package)["rounds"][0]["buys"] == 4
    assert pd.read_parquet(package / "data/orders.parquet").security.unique().tolist() == [AI[0]]


@pytest.mark.parametrize("gold", [split_case()], indirect=True)
def test_three_wait_for_resumption(gold):
    root, run = gold
    package = run("G05", start_date="2022-01-13", next_session="2022-01-24")
    rows = events(package)
    assert rows[0]["decision"] == 2 and rows[0]["units"] == 0
    assert rows[1]["units"] == 1
    assert rows[1]["first_n"] == pytest.approx(rows[0]["frozen_n"] / 5)
    assert rows[1]["quantity"] == rows[0]["quantity"] * 5
    assert rounds(root, package)["status"] == "complete"


@pytest.mark.parametrize("gold", [split_case()], indirect=True)
def test_three_delayed_split(gold):
    root, run = gold
    package = run("G05", start_date="2022-01-12", next_session="2022-01-24",
                  execution=dict(additional_delay_days=1))
    rows = events(package)
    assert rows[1]["decision"] == 2
    assert rows[2]["decision"] == 1 and rows[2]["units"] == 1
    assert rows[1]["signal"] == rows[2]["action"] == 1
    assert rows[1]["planned"] * 5 == rows[2]["quantity"]
    assert rows[1]["signal_n"] == pytest.approx(rows[2]["frozen_n"] * 5)


@pytest.mark.parametrize("gold", [{**split_case(), 116: {**split_case()[116], "low_limit": 1.8}}],
                         indirect=True)
def test_three_blocked_split(gold):
    root, run = gold
    package = run("G04", next_session="2022-01-24")
    rows = events(package)
    assert rows[6]["decision"] == 3 and rows[7]["action"] == -1
    assert rows[6]["protecting"] == rows[7]["protecting"]
    orders = pd.read_parquet(package / "data/orders.parquet")
    # The remaining cash buys one more actual lot after the split.
    assert orders.filled.tolist() == [99900, 100, 499600]
    assert orders.action.tolist() == ["open", "open", "close"]
    assert rounds(root, package)["complete"] == 1


@pytest.mark.parametrize("gold", [{**{i: {"low": 9, "high": 10} for i in range(110)}, "asset": AI}], indirect=True)
@pytest.mark.parametrize("delay", [0, 1])
def test_fixed_entry(gold, delay):
    root, run = gold
    package = run("G06", execution=dict(additional_delay_days=delay))
    cli(root, LOCAL, "verify", "--source", package)
    cli(root, LOCAL, "read", "--source", package, "--table", "orders")
    orders = pd.read_parquet(package / "data/orders.parquet")
    assert orders.action.tolist() == ["open", "close"]
    assert orders.filled.iloc[0] == (96000 if delay else 99900)
    rows = events(package)
    entry = rows[delay]
    # The entire warm-up range is exactly one; the fill day has a different range.
    assert entry["frozen_n"] == pytest.approx(1.)
    stop = 8.4052 if delay else 8.005
    buy, sell = (10.4052, 7.996) if delay else (10.005, 8.9955)
    qty = 96000 if delay else 99900
    assert orders.commission.tolist() == pytest.approx([qty * buy * .0001, qty * sell * .0001])
    assert all(row["stop"] == pytest.approx(stop) for row in rows[delay:6+delay])
    assert all(row["units"] == 1 for row in rows[delay:6+delay])
    assert rounds(root, package)["rounds"][0]["exit"] == "average"


@pytest.mark.parametrize("gold", [split_case()], indirect=True)
def test_fixed_split_stop(gold):
    root, run = gold
    package = run("G06", next_session="2022-01-24")
    rows = events(package)
    assert rows[4]["stop"] == pytest.approx(rows[0]["stop"] / 5)
    assert rows[5]["signal"] == -1
    orders = pd.read_parquet(package / "data/orders.parquet")
    assert orders.filled.tolist() == [99900, 499500]
    assert orders.commission.tolist() == pytest.approx([99.94995, 499500 * 1.7991 * .0001])
    study = rounds(root, package)
    assert study["rounds"][0]["exit"] == "stop"
    assert study["stop_events"][0]["price"] == pytest.approx(1.8 * .9995)


@pytest.mark.parametrize("gold", [{110: {"high_limit": 10}, 116: {"low_limit": 9},
                                   117: {"high": 12, "close": 12}}], indirect=True)
def test_fixed_block_reentry(gold):
    root, run = gold
    package = run("G06")
    rows = events(package)
    cash = pd.read_parquet(package / "data/balances.parquet").cash
    assert cash.iloc[0] == 1000000 and cash.iloc[6] == cash.iloc[5]
    assert rows[0]["decision"] == 3 and rows[0]["stop"] == 0
    assert rows[1]["units"] == 1
    assert rows[6]["decision"] == 3 and rows[6]["stop"] == rows[1]["stop"]
    assert rows[7]["units"] == 0 and rows[7]["stop"] == 0
    assert rows[8]["units"] == 1 and rows[8]["first_fill"] != rows[1]["first_fill"]
    study = rounds(root, package)
    assert study["rounds"][0]["exit"] == "stop"
    assert study["rounds"][0]["blocked"] == ["2019-01-08"]
    assert [x["basis"] for x in study["stop_events"]][:2] == ["blocked_close", "fill"]


def test_fixed_reject_turtle(gold):
    assert "invalid_fixed_stop" in gold[1]("G06", turtle={"add_n": .5}, ok=False)


@pytest.mark.parametrize("gold", [{90: {"high": 150}, 115: {"close": 9.4}}], indirect=True)
def test_fixed_ignore_channel(gold):
    rows = events(gold[1]("G06"))
    assert rows[5]["units"] == 1 and rows[5]["signal"] == 0
    assert rows[6]["signal"] == -2


@pytest.mark.parametrize("gold", [split_case()], indirect=True)
def test_three_attribution(gold):
    root, run = gold
    package = run("G04", next_session="2022-01-24")
    item, = rounds(root, package)["rounds"]
    first, addition = item["lots"]
    assert item["entry_weight"] == pytest.approx(99900*10.005/1000000)
    assert first["filled"] == 99900 and first["shares"] == 499500
    assert addition["date"] == "2022-01-14" and addition["shares"] == 100
    assert addition["cost"] == pytest.approx(100*2.12106 + 5)
    assert addition["net"] == pytest.approx(100*1.7991*.9999 - addition["cost"])
    assert first["net"] + addition["net"] == pytest.approx(item["net"])
    assert item["exit_signal"] == "2022-01-17"


@pytest.mark.parametrize("gold", [{"asset": AI}], indirect=True)
def test_three_wrong_shock(gold, repo_root):
    root, run = gold
    run("G04")
    plan = json.loads((repo_root / SCRIPTS / "../references/gold-plan.json").read_text())
    plan["baseline_config"] = "case.json"
    plan["analyses"]["fixed_periods"] = [dict(id="sample", start="2018-12-31", end="2019-01-11")]
    assert "shock" in cli_with_plan(root, plan)


@pytest.mark.parametrize("gold", [split_case(), {**WIDE, "asset": AI}], indirect=True)
def test_three_report(gold):
    root, run = gold
    day = "2022-01-24" if pd.read_csv(root / "prices.csv").security.iloc[0] == NASDAQ[0] else "2019-01-14"
    held = run("G00", next_session=day)
    base = run("G04", next_session=day)
    assert "reference" in rounds(root, base, "--reference", held)
    result = analyze(root, [base], reference=held)
    assert result["single_asset"]["reference"]["input"] == signature(held)
    assert result["robustness"]["position_shocks"][0]["metrics"]["worst_account_loss"] > 0
    report = root / ".local/standard-strategy-analysis" / result["analysis_id"]
    content = (report / "standard-strategy-analysis-report.md").read_text(encoding="utf8")
    assert pd.read_csv(root / "prices.csv").security.iloc[0] in content and "G04" in content
    assert signature(held) in content
    assert "分档净贡献" in content and "首笔投入" in content and "止损退出" in content


@pytest.mark.parametrize("gold", [{**WIDE, "asset": AI}], indirect=True)
def test_three_unclosed_lots(gold):
    root, run = gold
    package = run("G05", cut="2019-01-03")
    study = rounds(root, package)
    assert study["complete"] == 0
    lots = study["unclosed"]["lots"]
    assert len(lots) == 4 and all(lot["sell_fee"] == 0 for lot in lots)
    assert sum(lot["net"] for lot in lots) == pytest.approx(study["net"])


@pytest.mark.parametrize("asset,start", [
    ((GOLD, "gold"), "2014-01-01"), (NASDAQ, "2014-01-01"),
    ((GOLD, "gold"), "2021-02-26"), (NASDAQ, "2021-02-26"), (AI, "2021-02-26"),
])
def test_three_plan_counts(repo_root, isolated_research_repo, asset, start):
    root = isolated_research_repo
    shutil.copytree(repo_root / SCRIPTS, root / SCRIPTS, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__"))
    template = repo_root / SCRIPTS / "../references/gold-plan.json"
    total = 0
    for i, expected in enumerate((4, 4, 4, 4, 12, 10, 6, 4, 4, 4)):
        plan = json.loads(template.read_text())
        project = "strategy-001" if i < 4 else "strategy-003"
        plan.update(strategy_id=project)
        plan["analyses"]["fixed_periods"] = [dict(id="study", start=start, end="2025-12-31")]
        for shock in plan["analyses"]["position_shocks"]:
            shock["asset_group_shocks"] = {asset[1]: shock["asset_group_shocks"]["gold"]}
        base = dict(project_id=project, scenario_id="baseline", phase="experiment", gold_group=f"G0{i}",
                    universe=[dict(security=asset[0], asset_group=asset[1])], start_date=start,
                    end_date="2025-12-31", initial_cash=1000000, commission=.0001, minimum_fee=5,
                    one_way_slippage=.0005, execution=dict(additional_delay_days=0))
        if i in (4, 5):
            base["turtle"] = dict(entry_days=55, exit_days=20, stop_n=2., add_n=.5)
            if i == 5:
                plan["scenarios"] = [s for s in plan["scenarios"] if "entry-days" not in s["scenario_id"]]
        else:
            plan["scenarios"] = plan["scenarios"][:4]
            if i >= 7:
                base["turtle"] = dict(entry_days=55, exit_days=20, stop_n=2., add_n=.5)
            if i == 6:
                base["stop_n"] = 2.
                plan["scenarios"].extend(dict(scenario_id=key, dimension="parameter", overrides=dict(stop_n=value))
                                         for key, value in (("stop-low", 1.5), ("stop-high", 2.5)))
        (root / "baseline.json").write_text(json.dumps(base))
        (root / "plan.json").write_text(json.dumps(plan))
        result = cli(root, ANALYZE, "expand", "--repository", root, "--analysis-plan", "plan.json")
        assert result["all_challenges"] and len(result["scenarios"]) == expected
        total += len(result["scenarios"])
    assert total == 44 + 12


TREND_DAYS = pd.bdate_range("2013-07-01", "2021-03-05").strftime("%Y-%m-%d").tolist()
TREND = dict(days=TREND_DAYS, cycle=[])
for index in range(len(TREND_DAYS)):
    price = 9 + index * .002
    TREND[index] = dict(open=price, high=price+.01, low=price-.01, close=price)


@pytest.mark.parametrize("gold", [TREND], indirect=True)
def test_three_independent_starts_and_diagnostic(gold, repo_root):
    root, run = gold
    common = run("G00", start_date="2021-02-26", next_session="2021-03-08")
    long = run("G00", start_date="2014-01-01", next_session="2021-03-08")
    for package, first in [(common, "2021-02-26"), (long, "2014-01-01")]:
        buys = pd.read_parquet(package / "data/orders.parquet")
        assert buys.time.iloc[0][:10] == first
        assert 998000 < buys.price.iloc[0]*buys.filled.iloc[0] <= 1000000
    base = run("G02", start_date="2014-01-01", next_session="2021-03-08")
    assert "reference differs" in cli(root, ANALYZE, "metric", "--metric", "rounds", "--package",
                                      base, "--reference", common, ok=False)
    plan = json.loads((repo_root / SCRIPTS / "../references/gold-plan.json").read_text())
    plan.update(strategy_id="strategy-001", baseline_config="case.json")
    plan["scenarios"] = plan["scenarios"][:4]
    plan["analyses"]["position_shocks"] = plan["analyses"]["position_shocks"][:1]
    plan["analyses"]["fixed_periods"] = [dict(id="study", start="2014-01-01", end="2021-03-05")]
    plan["analyses"]["bootstrap"].update(paths=24, horizon_days=70)
    (root / "plan.json").write_text(json.dumps(plan))
    expanded = cli(root, ANALYZE, "expand", "--repository", root, "--analysis-plan", "plan.json")
    assert expanded["all_challenges"]
    packages = [base]
    for entry in expanded["scenarios"][1:]:
        params = entry["params"]
        packages.append(run(params.pop("gold_group"), **params))
    result = analyze(root, packages, plan, reference=long)
    assert any("incomplete_position_shocks" in row["reasons"] for row in result["evidence_rows"])
    assert result["pre_vibe_recommendation"]["decision"] == "recommend_joinquant_confirmation"


def test_three_reference_receipt(gold):
    root, run = gold
    held = run("G00")
    result = analyze(root, [held], reference=held)
    report = root / ".local/standard-strategy-analysis" / result["analysis_id"]
    content = (report / "standard-strategy-analysis-report.md").read_text(encoding="utf8")
    assert f"持有对照结果包内容摘要 `{signature(held)}`" in content
    assert "缺少同基金" not in content


@pytest.mark.parametrize("gold", [WIDE, {**WIDE, "asset": AI}], indirect=True)
def test_scaled_order(gold):
    root, run = gold
    package = run("G07")
    first = events(package)[0]
    cli(root, LOCAL, "verify", "--source", package)
    cli(root, LOCAL, "read", "--source", package, "--table", "orders")
    assert first["action"] == 1
    assert first["order_vol"] == pytest.approx(.11969681779578)
    assert first["raw_order"] > first["quantity"] > 0
    assert first["quantity"] == int(first["raw_order"] * .08 / first["order_vol"] / 100) * 100
    assert rounds(root, package)["rounds"][0]["lots"][0]["filled"] == first["quantity"]


def test_scaled_reject_mixed(gold):
    reason = gold[1]("G07", commission=.0002, minimum_fee=10,
                     execution=dict(additional_delay_days=1), ok=False)
    assert "invalid_managed_scenario" in reason


@pytest.mark.parametrize("gold", [{"cycle": []}], indirect=True)
def test_scaled_history(gold):
    package = gold[1]("G07", start_date="2018-08-01")
    rows = events(package)
    assert rows[0]["volatility"] is None and rows[0]["actual_fill"] == 0
    assert rows[-1]["volatility"] == 0 and rows[-1]["actual_fill"] == 0


# 39 flat returns and one jump of 20% * sqrt(40/252).
FLAT = 10 / (1 + .2 * (40 / 252) ** .5)
RANGE = (20 * .1998 - (10.02 - FLAT)) / 19
TWENTY = {i: dict(open=FLAT, close=FLAT, high=FLAT+RANGE/2, low=FLAT-RANGE/2)
          for i in range(109)}
TWENTY[109] = dict(open=FLAT, high=10.01, low=FLAT-.01)


@pytest.mark.parametrize("gold", [TWENTY], indirect=True)
def test_twenty_percent(gold):
    first = events(gold[1]("G07"))[0]
    assert first["order_vol"] == pytest.approx(.2)
    assert first["raw_order"] == 50000
    assert first["actual_fill"] == 20000


@pytest.mark.parametrize("gold", [TWENTY], indirect=True)
def test_weekly_cap(gold):
    root, run = gold
    package = run("G08")
    rows = events(package)
    assert rows[0]["order_cap"] == pytest.approx(.4)
    assert rows[0]["actual_fill"] == 39900  # 400 lots would exceed 40% after costs
    assert rows[4]["signal"] == rows[5]["action"] == -3
    assert rows[5]["units"] == rows[4]["units"] > 0
    assert rows[5]["stop"] == rows[4]["stop"]
    assert rows[5]["first_fill"] == rows[4]["first_fill"]
    item = rounds(root, package)["rounds"][0]
    assert item["reductions"][0]["shares"] == rows[5]["actual_fill"]
    assert sum(x["net"] for x in item["lots"]) == pytest.approx(item["net"])


@pytest.mark.parametrize("gold", [{**TWENTY, 115: dict(low_limit=11.1)}], indirect=True)
def test_weekly_blocked_upgrade(gold):
    rows = events(gold[1]("G08"))
    assert rows[5]["decision"] == 3 and rows[5]["action"] == -3
    assert rows[5]["signal"] in (-1, -2)
    assert rows[6]["action"] == rows[5]["signal"] and not rows[6]["units"]


@pytest.mark.parametrize("gold", [WIDE], indirect=True)
def test_weekly_lots(gold):
    root, run = gold
    package = run("G08", cut="2019-01-07")
    item = rounds(root, package)["unclosed"]
    assert len(item["lots"]) >= 2
    sale, = item["reductions"]
    total = sum(x["filled"] for x in item["lots"])
    for lot in item["lots"]:
        assert lot["sell_fee"] == pytest.approx(sale["fee"] * lot["filled"] / total)
        assert lot["shares"] == pytest.approx(lot["filled"] * (1-sale["shares"]/total))


@pytest.mark.parametrize("gold", [{**split_case(), **WIDE}], indirect=True)
def test_weekly_delayed_split(gold):
    root, run = gold
    package = run("G08", next_session="2022-01-24", execution=dict(additional_delay_days=1))
    rows = events(package)
    assert rows[4]["split_ratio"] == 5
    assert rows[6]["action"] == -3 and rows[6]["order_cap"] == pytest.approx(.08 / rows[4]["volatility"])
    assert rounds(root, package)["rounds"][0]["reductions"]


@pytest.mark.parametrize("gold", [{**TWENTY, 115: dict(open=6, low=6)}], indirect=True)
def test_cap_gap_cancel(gold):
    rows = events(gold[1]("G08"))
    assert rows[5]["decision"] == 6 and rows[5]["actual_fill"] == 0
    assert rows[5]["frozen_n"] == rows[4]["signal_n"] > 0


@pytest.mark.parametrize("gold", [{**TWENTY, "days": pd.bdate_range(
    end="2019-01-10", periods=120).strftime("%Y-%m-%d").tolist()}], indirect=True)
def test_cap_holiday(gold):
    rows = events(gold[1]("G08", next_session="2019-01-14"))
    assert rows[-1]["week_end"] and rows[-1]["weekly_vol"] == rows[-1]["volatility"]


@pytest.mark.parametrize("gold", [TWENTY], indirect=True)
def test_cap_bad_account(gold):
    root, run = gold
    package = run("G08")
    path = package / "data/orders.parquet"
    trades = pd.read_parquet(path)
    trades.loc[0, "commission"] += 1
    trades.to_parquet(path)
    assert "failed" in cli(root, ANALYZE, "metric", "--package", package,
                           "--metric", "rounds", ok=False)


EXTENDED = {**TWENTY, "days": pd.bdate_range(start="2018-07-30", periods=155).strftime(
    "%Y-%m-%d").tolist()}
for idx in range(110, 155):
    px = 10.4 if idx in (110, 151, 152, 153, 154) else 10
    EXTENDED[idx] = dict(open=10, low=9.99, high=px+.01, close=px)


@pytest.mark.parametrize("gold", [EXTENDED], indirect=True)
def test_cap_release_then_add(gold):
    root, run = gold
    rows = events(run("G08", next_session="2019-03-04"))
    assert rows[5]["action"] == -3 and rows[5]["actual_fill"] > 0
    assert rows[39]["signal_cap"] > rows[34]["signal_cap"]
    assert rows[40]["actual_fill"] == 0
    assert rows[42]["action"] == 2 and rows[42]["units"] == 2


@pytest.mark.parametrize("gold", [TWENTY], indirect=True)
def test_guard(gold):
    root, run = gold
    package = run("G09")
    rows = events(package)
    assert rows[0]["actual_fill"] == 50000
    assert rows[0]["order_cap"] == 1
    assert rows[0]["projected_risk"] > .12 and rows[0]["triggered"]
    assert rows[1]["action"] == -3 and rows[1]["actual_fill"] > 0
    assert rows[1]["guarded"] and rows[1]["units"] == 1
    assert not rows[6]["guarded"]
    assert rounds(root, package)["rounds"][0]["reductions"]


def guard_case(risk):
    # 50,000 shares at 10, plus 250 slippage and 50.025 commission.
    price = 10 / (1 + risk * (1000000 - 300.025) / 500000 * (40 / 252) ** .5)
    width = (20 * .1998 - (10.02 - price)) / 19
    case = {i: dict(open=price, close=price, high=price+width/2, low=price-width/2)
            for i in range(109)}
    case[109] = dict(open=price, high=10.01, low=price-.01)
    return case


@pytest.mark.parametrize("gold,trigger", [(guard_case(.12), False), (guard_case(.12001), True)],
                         indirect=["gold"])
def test_guard_boundary(gold, trigger):
    row = events(gold[1]("G09"))[0]
    assert row["raw_order"] == 50000
    assert row["order_projected"] == pytest.approx(.12001 if trigger else .12)
    assert bool(row["order_triggered"]) == trigger
    assert (row["actual_fill"] < 50000) == trigger


@pytest.mark.parametrize("gold", [TWENTY], indirect=True)
def test_guard_frozen(gold):
    root, run = gold
    rows = events(run("G09", execution=dict(additional_delay_days=1)))
    assert rows[0]["triggered"] and rows[1]["order_cap"] == 1
    assert rows[2]["action"] == -3 and rows[2]["order_triggered"]
    assert rows[2]["order_cap"] == pytest.approx(.08 / rows[0]["volatility"])


@pytest.mark.parametrize("gold", [{**EXTENDED, 115: dict(open=10, high=10.41, close=10.4)}],
                         indirect=True)
def test_guard_release(gold):
    rows = events(gold[1]("G09", next_session="2019-03-04"))
    assert rows[0]["triggered"] and rows[1]["guarded"]
    for index in (4, 9):
        assert rows[index]["actual_risk"] > .08 and rows[index]["guarded"]
    assert rows[14]["actual_risk"] <= .08 and rows[14]["released"] and not rows[14]["guarded"]
    assert any(row["triggered"] for row in rows[15:])


@pytest.mark.parametrize("gold", [{**EXTENDED, **{i: dict(open=10, low_limit=10, low=10,
                          high=10, close=10) for i in range(111, 116)}}], indirect=True)
def test_guard_pending(gold):
    rows = events(gold[1]("G09", next_session="2019-03-04"))
    assert rows[4]["guarded"] and not rows[4]["released"]
    assert rows[4]["decision"] == 3 and rows[6]["action"] == -3


EIGHTY = guard_case(.2 * 500000 / (1000000 - 300.025))
for idx in range(109):
    width = (20 * .12485 - (10.02 - FLAT)) / 19
    EIGHTY[idx].update(high=FLAT + width/2, low=FLAT - width/2)


@pytest.mark.parametrize("gold", [EIGHTY], indirect=True)
def test_guard_eighty(gold):
    row = events(gold[1]("G09"))[0]
    assert row["order_vol"] == pytest.approx(.2)
    assert row["raw_order"] == 80000 and row["order_triggered"]
    assert row["order_cap"] == pytest.approx(.4) and row["actual_fill"] == 39900


@pytest.mark.parametrize("gold", [TWENTY], indirect=True)
def test_turtle_reference(gold):
    root, run = gold
    original, managed = run("G04"), run("G08")
    assert not cli(root, SCRIPTS + "research/market_data/cli.py", "coverage",
                   "--root", ".local/market-data", "--config", "run.json")["missing"]
    cli(root, LOCAL, "verify", "--source", managed)
    cli(root, LOCAL, "read", "--source", managed, "--table", "balances")
    result = rounds(root, managed, "--turtle-reference", original)["turtle_reference"]
    row, = result["windows"]
    assert row["original"]["before"] == row["managed"]["before"] == 1000000
    assert row["original"]["after"] == pytest.approx(1000000 + rounds(root, original)["net"])
    assert result["loss_reduction"] == pytest.approx(1-row["managed"]["return"]/row["original"]["return"])
    assert result["profit_retention"] is None
    assert result["original"]["package"] == signature(original)
    assert result["managed"]["package"] == signature(managed)
    assert result["interventions"]["reductions"] == 1


@pytest.mark.parametrize("gold", [{**split_case(), **WIDE}], indirect=True)
def test_window_split(gold):
    root, run = gold
    original, managed = [run(group, next_session="2022-01-24") for group in ("G04", "G09")]
    result = rounds(root, managed, "--turtle-reference", original)["turtle_reference"]
    assert result["windows"][0]["original"]["before"] == 1000000
    assert result["windows"][0]["original"]["after"] == pytest.approx(
        1000000 + rounds(root, original)["net"])


@pytest.mark.parametrize("gold", [{"cycle": []}], indirect=True)
def test_window_empty(gold):
    root, run = gold
    managed = run("G07")
    result = rounds(root, managed, "--turtle-reference", run("G04"))["turtle_reference"]
    assert result["status"] == "evidence_insufficient" and not result["windows"]
    assert result["profit_retention"] is result["loss_reduction"] is None
    assert result["proportional"] is None


def test_window_mismatch(gold):
    root, run = gold
    managed = run("G08")
    for other, why in [(run("G05"), "G04"), (run("G04", one_way_slippage=.001), "one_way_slippage"),
                       (run("G04", next_session="2019-01-15"), "next_session"),
                       (run("G04", drift=True), "snapshot")]:
        error = cli(root, ANALYZE, "metric", "--metric", "rounds", "--package", managed,
                    "--turtle-reference", other, ok=False)
        assert why in error


# Two isolated breakouts. The first exits up despite the low close that day.
def two_windows():
    days = pd.bdate_range("2018-01-01", periods=266).strftime("%Y-%m-%d").tolist()
    flat = 10 / (1 + (.08 / .6) * (40 / 252) ** .5)
    spread = (20 * .19975 - (10.02 - flat)) / 19
    case = {i: dict(open=flat, close=flat, low=flat-spread/2, high=flat+spread/2)
            for i in range(len(days))}
    for i, price in ((109, 10.015), (259, 8.)):
        case[i] = dict(open=flat, low=flat-.01, high=10.01, close=10.)
        case[i+1] = dict(open=10., low=8.9, high=10.01, close=9.)
        case[i+2] = dict(open=price, low=min(price, flat)-.01, high=max(flat, price)+.01, close=flat)
    case.update(days=days)
    return case


@pytest.mark.parametrize("gold", [two_windows()], indirect=True)
def test_window_signed(gold):
    root, run = gold
    original, managed = [run(group, next_session="2019-02-01") for group in ("G04", "G07")]
    result = rounds(root, managed, "--turtle-reference", original)["turtle_reference"]
    first, second = result["windows"]
    assert first["original"]["return"] > 0 > second["original"]["return"]
    assert first["original"]["exit"]["open"] == 10.015
    assert result["profit_retention"] == pytest.approx(.6)
    assert result["loss_reduction"] == pytest.approx(.4, abs=.0001)
    assert result["flat"] and result["status"] == "complete"
    # Separate starting balances after the first gain cause a small real difference.
    assert not result["proportional"]


GAP = {i: dict(open=9.54, close=9.54, low=9.385, high=9.695) for i in range(109)}
GAP[109] = dict(open=9.54, low=9.53, high=10.01)
GAP[111] = dict(open=14, high=14.01)


@pytest.mark.parametrize("gold", [GAP], indirect=True)
def test_open_limited_add(gold):
    root, run = gold
    original, candidate = [run(group, cut="2019-01-01") for group in ("G04", "G08")]
    rows = events(candidate)
    assert rows[0]["signal_limited"] == 0 and rows[0]["signal"] == 2
    assert 0 < rows[1]["actual_fill"] < rows[0]["planned"]
    result = rounds(root, candidate, "--turtle-reference", original)["turtle_reference"]
    assert result["unclosed"] and not result["windows"]
    assert result["interventions"]["restricted_adds"] == 1
    assert result["interventions"]["events"][0]["reason"] == "open_cap"


# Round one earns 0.6671114% on 500 lots. Round two trades 503 vs 301 lots,
# so the ratios are identical only if each account uses its own starting value.
EXACT = two_windows()
EXACT[111].update(open=10.145509579993531, high=10.16)


@pytest.mark.parametrize("gold", [EXACT], indirect=True)
def test_window_proportional(gold):
    root, run = gold
    original, managed = [run(group, next_session="2019-02-01") for group in ("G04", "G07")]
    result = rounds(root, managed, "--turtle-reference", original)["turtle_reference"]
    assert result["profit_retention"] == pytest.approx(.6)
    assert result["loss_reduction"] == pytest.approx(.4)
    assert result["proportional"] is True

@pytest.mark.parametrize("gold", [TWENTY], indirect=True)
def test_edge_hold(gold):
    root, run = gold
    package = run("G10")
    rows = events(package)
    assert rows[0]["cap"] == pytest.approx(.4)
    assert pd.read_parquet(package / "data/orders.parquet").iloc[0].filled == 39900
    assert rows[5]["cap"] < .4
    cli(root, LOCAL, "verify", "--source", package)
    cli(root, LOCAL, "read", "--source", package, "--table", "orders")


@pytest.mark.parametrize("gold", [EXTENDED], indirect=True)
def test_edge_recover_hold(gold):
    _, run = gold
    rows = events(run("G10", next_session="2019-03-04", execution=dict(additional_delay_days=1)))
    assert rows[0]["actual_fill"] == 0
    assert rows[1]["actual_fill"] == 39900
    assert rows[6]["actual_fill"] < 0
    assert rows[41]["actual_fill"] > 0
    assert rows[41]["plan_row"] == 40 and rows[41]["limit_reason"] == "restore"


def test_edge_hold_history(gold):
    _, run = gold
    rows = events(run("G10", start_date="2018-08-06"))
    assert rows[0]["weekly_vol"] is None and not rows[0]["actual_fill"]
    assert next(x for x in rows if x["actual_fill"])["limit_reason"] == "entry"
    assert "invalid_weekly_conditions" in run("G10", ok=False, next_session=None)


@pytest.mark.parametrize("gold", [{**split_case(), **WIDE}], indirect=True)
def test_edge_split(gold):
    package = gold[1]("G10", next_session="2022-01-24")
    rows = events(package)
    orders = pd.read_parquet(package / "data/orders.parquet")
    assert abs(rows[5]["actual_fill"]) == orders.iloc[1].filled > 0
    assert rows[2]["original_target"] == 1
    assert rows[5]["limit_reason"] == "risk_cut"
    assert orders.iloc[1].commission == pytest.approx(max(5, orders.iloc[1].filled * orders.iloc[1].price * .0001))


@pytest.mark.parametrize("group", ["G12", "G13"])
@pytest.mark.parametrize("gold", [TWENTY], indirect=True)
def test_edge_rotation(gold, group):
    root, run = gold
    package = run(group)
    first = events(package)[0]
    assert first["basis"]["risk_scale"] == 1
    assert first["basis"]["trend_days"] == 100
    assert first["requested"] == pytest.approx(.4 if group == "G13" else 1)
    cli(root, LOCAL, "verify", "--source", package)
    cli(root, LOCAL, "read", "--source", package, "--table", "orders")


@pytest.mark.parametrize("gold,trend", [({"asset": AI}, 20), (split_case(), 40)], indirect=["gold"])
def test_edge_rotation_delay(gold, trend):
    root, run = gold
    opts = dict(execution=dict(additional_delay_days=1),
                next_session="2022-01-24" if trend == 40 else "2019-01-14")
    for group in ("G12", "G13"):
        rows = events(run(group, **opts))
        assert rows[0]["decision"] == 0
        assert rows[1]["basis"]["trend_days"] == trend
        assert rows[1]["basis"]["risk_scale"] == 1
        assert rows[1]["decision"] == 1


QUIET = {"days": pd.bdate_range(end="2019-01-11", periods=520).strftime("%Y-%m-%d").tolist()}
for j in range(520):
    price = .72 + .28 * (j / 509) ** 4
    QUIET[j] = dict(open=1., close=price, high=1.2, low=.6, low_limit=.5, money=10000+j*j)


@pytest.mark.parametrize("gold", [QUIET], indirect=True)
def test_edge_threshold(gold):
    _, run = gold
    opts = dict(start_date=QUIET["days"][510])
    regular = run("G12", **opts)
    limited = run("G13", **opts)
    assert events(limited)[0]["cap"] == 1
    assert 0 < events(regular)[0]["requested"] < 1
    pd.testing.assert_frame_equal(pd.read_parquet(regular / "data/orders.parquet"),
                                  pd.read_parquet(limited / "data/orders.parquet"))


RECOVERY = {**EXTENDED, "days": pd.bdate_range(start="2018-07-30", periods=160).strftime("%Y-%m-%d").tolist()}
for j in range(110, 160):
    RECOVERY[j] = dict(open=10, low=9.99, high=10.1, close=10 + (j-110)*.001)
RECOVERY[110].update(close=10.4, high=10.41)
RECOVERY[155].update(high_limit=10, high=10, close=10)


@pytest.mark.parametrize("gold", [RECOVERY], indirect=True)
def test_edge_retry(gold):
    rows = events(gold[1]("G13", next_session="2019-03-18"))
    assert rows[45]["cap"] == 1 and rows[45]["decision"] == 3
    assert rows[46]["actual_fill"] > 0 and rows[46]["limit_reason"] == "restore"


@pytest.mark.parametrize("gold", [EXTENDED], indirect=True)
def test_edge_turtle(gold):
    root, run = gold
    opts = dict(next_session="2019-03-04")
    original = events(run("G04", **opts))
    package = run("G11", **opts)
    rows = events(package)
    assert rows[0]["actual_fill"] == 39900
    assert rows[5]["limit_reason"] == "risk_cut"
    assert rows[40]["actual_fill"] > 0 and rows[40]["limit_reason"] == "restore"
    assert rows[40]["units"] == rows[39]["units"] == original[40]["units"]
    result = rounds(root, package)
    assert any(r["shares"] == rows[40]["actual_fill"] and r["fee"] >= 5
               for r in result["restorations"])
    for field in ("units", "stop", "signal"):
        assert [x[field] for x in rows] == [x[field] for x in original]
    cli(root, LOCAL, "verify", "--source", package)
    cli(root, LOCAL, "read", "--source", package, "--table", "orders")


@pytest.mark.parametrize("gold", [TWENTY], indirect=True)
def test_edge_turtle_exit(gold):
    _, run = gold
    delayed = events(run("G11", execution=dict(additional_delay_days=1)))
    assert delayed[0]["actual_fill"] == 0 and delayed[1]["actual_fill"] > 0
    assert delayed[7]["requested"] == 0 and delayed[7]["actual_fill"] < 0
    assert delayed[7]["limit_reason"] == "stop"
    assert "invalid_managed_scenario" in run("G11", ok=False,
        turtle=dict(entry_days=50, exit_days=20, stop_n=2., add_n=.5))


SMOOTH = {i: dict(open=10, high=10.1, low=9.9, close=10) for i in range(120)}
SMOOTH[109].update(close=10.11, high=10.12)


@pytest.mark.parametrize("gold", [SMOOTH], indirect=True)
def test_edge_uncapped_turtle(gold):
    _, run = gold
    original = run("G04")
    managed = run("G11")
    assert events(managed)[0]["cap"] == 1
    pd.testing.assert_frame_equal(pd.read_parquet(original / "data/orders.parquet"),
                                  pd.read_parquet(managed / "data/orders.parquet"))


@pytest.mark.parametrize("gold", [{**TWENTY, 110: dict(high_limit=10, high=10, low=9, close=9),
                                   111: dict(open=9, low=9, close=9, high=9.01)}], indirect=True)
def test_edge_cancel(gold):
    rows = events(gold[1]("G11"))
    assert rows[0]["decision"] == 3 and rows[0]["signal"] == 0
    assert rows[1]["actual_fill"] == 0
    assert rows[1]["original_target"] == rows[1]["requested"] == 0
    delayed = events(gold[1]("G11", execution=dict(additional_delay_days=1)))
    assert delayed[2]["original_target"] == delayed[2]["requested"] == 0
    assert delayed[1]["actual_fill"] > 0 and delayed[2]["actual_fill"] < 0


@pytest.mark.parametrize("gold", [{**TWENTY, 113: dict(close=9, low=9),
                                   115: dict(low_limit=11.1, low=11.1, close=11.1)}], indirect=True)
def test_edge_blocked_exit(gold):
    rows = events(gold[1]("G11", execution=dict(additional_delay_days=1)))
    assert rows[5]["decision"] == 3
    assert rows[6]["limit_reason"] == "stop" and rows[6]["actual_fill"] < 0


@pytest.mark.parametrize("gold", [{**split_case(), **WIDE}], indirect=True)
def test_edge_turtle_split(gold):
    _, run = gold
    package = run("G11", next_session="2022-01-24", execution=dict(additional_delay_days=1))
    rows = events(package)
    orders = pd.read_parquet(package / "data/orders.parquet")
    assert rows[4]["split_ratio"] == 5 and rows[3]["actual_fill"] == 0
    assert [abs(x["actual_fill"]) for x in rows if x["actual_fill"]] == orders.filled.tolist()
    short = events(run("G11", cut="2022-01-17", execution=dict(additional_delay_days=1)))
    assert rows[:len(short)] == short


@pytest.mark.parametrize("gold", [{**SMOOTH, 111: dict(open=10, high=10, close=10, low=10,
                                                       money=0, volume=0, paused=1)}], indirect=True)
def test_edge_paused(gold):
    rows = events(gold[1]("G11", execution=dict(additional_delay_days=1)))
    assert rows[1]["decision"] == 2
    assert rows[2]["actual_fill"] > 0


@pytest.mark.parametrize("gold", [{**SMOOTH, "days": pd.bdate_range(end="2019-01-10", periods=120).strftime("%Y-%m-%d").tolist(),
                                   111: dict(open=10, high=10, close=10, low=10, paused=1,
                                             money=0, volume=0)}], indirect=True)
def test_edge_friday(gold):
    rows = events(gold[1]("G11", execution=dict(additional_delay_days=1), next_session="2019-01-11"))
    assert rows[0]["review"] and rows[1]["decision"] == 2
    assert rows[2]["actual_fill"] > 0


@pytest.mark.parametrize("gold", [{**SMOOTH, 113: dict(open=10, close=10.2, high=10.21, low=9.99),
                                   114: dict(open=10.2, high_limit=10.2, high=10.2, low=9.99, close=10)}],
                         indirect=True)
def test_edge_add_cancel(gold):
    rows = events(gold[1]("G11"))
    assert rows[4]["decision"] == 3 and rows[4]["signal"] == 0
    assert rows[5]["original_target"] > 0 and rows[5]["actual_fill"] == 0
    delayed = events(gold[1]("G11", execution=dict(additional_delay_days=1)))
    assert delayed[5]["actual_fill"] > 0 and delayed[6]["actual_fill"] < 0
    assert delayed[6]["requested"] > 0 and delayed[6]["limit_reason"] == "withdrawal"
    assert abs(sum(x["actual_fill"] for x in delayed[:7]) - rows[0]["actual_fill"]) <= 100


def test_edge_pair(gold):
    root, run = gold
    hold = run("G00")
    capped = run("G10")
    pair = rounds(root, capped, "--edge-reference", hold)["edge"]
    assert pair["groups"] == ["G10", "G00"]
    assert pair["annual_points"] == pytest.approx(
        100 * (pair["active"]["cagr"] - pair["reference"]["cagr"]))
    assert pair["drawdown_saved_points"] > 0
    assert pair["recovery"]["reference"]["status"] == "unrecovered"
    assert pair["months"]["down"]["count"] == 1
    assert pair["rolling"]["252"]["status"] == "evidence_insufficient"
    assert pair["synchronized"]["Q"]["status"] == "evidence_insufficient"
    wrong = run("G00", execution=dict(additional_delay_days=1))
    assert "execution" in cli(root, ANALYZE, "metric", "--package", capped, "--metric", "rounds",
                              "--edge-reference", wrong, ok=False)


@pytest.mark.parametrize("gold", [CYCLE], indirect=True)
def test_edge_matrix(gold):
    root, run = gold
    names = ["G00", "G10", "G12", "G13", "G01", "G04", "G11", "G08"]
    packages = {name: run(name, start_date="2023-01-01", next_session="2026-01-01")
                for name in names}
    pairs = [(1, 0), (5, 0), (2, 0), (6, 1), (3, 1), (6, 3), (6, 5),
             (3, 2), (4, 3), (7, 6)]
    assert len(pairs) == len(set(pairs)) == 10
    for i, j in pairs:
        current, reference = names[i], names[j]
        result = rounds(root, packages[current], "--edge-reference", packages[reference])
        pair = result["edge"]
        assert pair["groups"] == [current, reference]
        for row in pair["synchronized"].values():
            assert row["status"] == "complete"
            assert row["active"]["observations"] == row["reference"]["observations"]
        assert result["best_quarter_removed"]["days"] < 730
    assert "unsupported edge pair" in cli(root, ANALYZE, "metric", "--package", packages["G11"],
        "--metric", "rounds", "--edge-reference", packages["G11"], ok=False)


def test_edge_alias(gold):
    root, run = gold
    options = dict(scenario_id="commission-extra", commission=.0002, minimum_fee=10)
    reference = run("G00", **options)
    paired = rounds(root, run("G10", **options), "--edge-reference", reference)
    assert paired["win_rate_status"] == "not_applicable" and paired["win_rate"] is None
    assert paired["edge"]["sources"][0]["scenario"] == "commission-extra"


def test_edge_mislabeled(gold):
    root, run = gold
    costs = dict(commission=.0002, minimum_fee=10)
    reference = run("G00", **costs)
    active = run("G10", **costs)
    assert "edge condition mismatch" in cli(root, ANALYZE, "metric", "--package", active,
        "--metric", "rounds", "--edge-reference", reference, ok=False)
