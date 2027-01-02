"""Exercise 002 through public commands with synthetic market data."""

import csv
import io
import json
import shutil
from functools import cache

import numpy as np
import pandas as pd
import pytest

from scripts.research.market_data.contracts import (
    CORPORATE_ACTION_FIELDS,
    SnapshotSelection,
)
from scripts.research.market_data.query import MARKET_DATA_FIELDS
from scripts.research.market_data.storage import create_snapshot, import_batch, validate_snapshot
from test_gold import cli, LOCAL, SCRIPTS, events

pytestmark = pytest.mark.real
STOCK = "600900.XSHG"
G, N, A, R, B, L, D, S = (
    "518880.XSHG",
    "513100.XSHG",
    "159819.XSHE",
    "512890.XSHG",
    "511260.XSHG",
    "511090.XSHG",
    "159985.XSHE",
    "511010.XSHG",
)


def _market_inputs(style):
    days = (
        pd.bdate_range(
            end="2021-11-15" if style == "reference" else "2024-05-24", periods=120
        )
        .strftime("%Y-%m-%d")
        .tolist()
    )
    crossing = style == "crossing"
    if crossing:
        style = "validation"
    if style == "validation":
        days = pd.bdate_range(end="2021-02-26", periods=101).strftime("%Y-%m-%d").tolist()
        days += ["2024-01-02"] + pd.bdate_range(end="2025-12-31", periods=28).strftime("%Y-%m-%d").tolist()
        holidays = {"04-06", "06-19", "09-25", "05-01", "05-04", "05-05"}
        days += [
            d for d in pd.bdate_range("2026-01-05", "2026-12-25").strftime("%Y-%m-%d")
            if d[5:] not in holidays and not "02-16" <= d[5:] <= "02-23"
            and not "10-01" <= d[5:] <= "10-07"
        ]
    pool = [G, N, A, R, B, L, D, S]
    mixed = style in ("stock", "deferred", "curve_stock")
    prefix = []
    if mixed or style in ("matrix", "missing_meal", "curve", "balance"):
        holidays = set("""
        240209 240212 240213 240214 240215 240216 240404 240405 240501 240502 240503
        240610 240916 240917 241001 241002 241003 241004 241007 250101 250128 250129
        250130 250131 250203 250204 250404 250501 250502 250505 250602 251001 251002
        251003 251006 251007 251008 260101 260102 260216 260217 260218 260219 260220
        260223 260406 260501 260504 260505 260619 260925 261001 261002 261005 261006
        261007
        """.split())
        # Keep fixture events indexed relative to the last 100 pre-trade closes.
        warmup = [d for d in pd.bdate_range("2023-06-13", "2023-12-29").strftime("%Y-%m-%d")
                  if d not in ("2023-06-22", "2023-06-23", "2023-09-29")
                  and not "2023-10-02" <= d <= "2023-10-06"]
        prefix, days = warmup[:-100], warmup[-100:]
        days.extend(day.strftime("%Y-%m-%d") for day in pd.bdate_range("2024-01-02", "2026-12-25")
                    if day.strftime("%y%m%d") not in holidays)
    if mixed:
        pool.append(STOCK)
    with io.StringIO(newline="") as f, io.StringIO(newline="") as h:
        out = csv.DictWriter(f, fieldnames=MARKET_DATA_FIELDS)
        ev = csv.DictWriter(h, fieldnames=CORPORATE_ACTION_FIELDS)
        out.writeheader()
        ev.writeheader()
        for j, symbol in enumerate(pool):
            split = symbol in (N, R)
            reference = style == "reference" and symbol == R
            ratio = 5 if symbol == N else 2
            ex = 129 if crossing and symbol == L else (
                133 if style == "validation" and not split else 103
            )
            if split or symbol in (B, L, S, STOCK):
                ev.writerow(
                    dict(
                        source_event_id="FUND_DIVIDEND:76583"
                        if reference
                        else ("STOCK_DIVIDEND:1" if symbol == STOCK else f"FUND_DIVIDEND:{j + 1}"),
                        security=symbol,
                        event_type="split" if split else "cash_dividend",
                        announcement_date=days[104 if split else 98],
                        record_date=days[ex - 1],
                        ex_date=days[ex],
                        effective_date=days[ex],
                        pay_date=""
                        if split
                        else (
                            "2024-05-28"
                            if style == "trading" and symbol == B
                            else days[ex] if symbol == STOCK and style == "stock" else days[ex + 3 + j % 3]
                        ),
                        status="active",
                        knowledge_cutoff_date=days[-1],
                        split_ratio=ratio if split else "",
                        cash_per_share="" if split else 0.833,
                        source="issuer" if symbol == STOCK else "joinquant.finance.FUND_DIVIDEND",
                        source_record_sha256="37f8d996789ad7083e43f80415ee3f41c922fa7880ddbbe96f3d40ad6464e88d"
                        if reference
                        else str(j) * 64,
                    )
                )
            last = 10.0
            for i, day in enumerate(prefix + days, start=-len(prefix)):
                if style == "missing_meal" and symbol == D and i == 116:
                    continue
                if i == 104 and split:
                    last /= ratio
                    if (style == "bad" and symbol == R) or reference:
                        last -= 0.0185
                if i == ex and symbol in (B, L, S, STOCK):
                    last -= 0.83 if symbol == STOCK else 0.833
                close = (
                    10 * np.exp((0.005 * 2 ** (j % 3)) * (i % 2)) if i < 99 else last
                )
                if style == "balance" and i < 100:
                    # In sorted G order the inverse risks are proportional to 10:5:2:2:1.
                    factor = {D: 1, L: 2, R: 5, N: 5, G: 10}.get(symbol, 1)
                    close = 10 * np.exp(.01 * factor * (i % 2))
                if isinstance(style, float) and i < 100:
                    close = 10 * np.exp(style * np.sqrt(39 / 40 / 252) * (i % 2))
                if style in ("rise", "fall") and i == 99:
                    close = (15 if style == "rise" else 6) if symbol == A else 10
                if reference and i == 99:
                    close = 1.639
                if style == "trading" and symbol == B and i == 104:
                    close = 16
                if style == "validation" and i >= 130:
                    close = last * (0.99 if i % 2 == 0 else 1.011)
                if symbol == STOCK and i == 108:
                    close = 20
                if style in ("curve", "curve_stock"):
                    if day == "2024-06-12" and symbol == D:
                        close = last * 2.30
                    if day == "2025-06-10" and symbol != D:
                        close = last * 1.08
                    if day in ("2025-12-30", "2026-01-06"):
                        close = last * .93
                    if day == "2026-02-04":
                        close = last * 1.2
                    if symbol == STOCK:
                        if i == 108:
                            close = 14
                        if day == "2026-05-12":
                            close = 24
                gap = style == "gap" and symbol == G and i == 106
                out.writerow(
                    dict(
                        date=day,
                        security=symbol,
                        open=19 if gap else last,
                        close=close,
                        pre_close=last,
                        high=max(19 if gap else last, close) + 0.01,
                        low=min(last, close) - 0.01,
                        paused=int(split and i == 103),
                        volume=10000,
                        money=100000,
                        factor=1,
                        high_limit=last
                        if style == "trading" and i == 100 and symbol == L
                        else 25,
                        low_limit=0.5,
                    )
                )
                last = close
        return tuple(prefix), tuple(days), mixed, f.getvalue().encode(), h.getvalue().encode()


@cache
def _curve_stock_inputs():
    return _market_inputs("curve_stock")


@cache
def _script_files(source):
    return tuple(
        (path.relative_to(source), path.read_bytes())
        for path in source.rglob("*")
        if "__pycache__" not in path.parts and path.is_file()
    )


@pytest.fixture
def allocation(repo_root, research_repo_base, request):
    style = getattr(request, "param", "")
    root = research_repo_base
    folder = "joinquant/strategies/strategy-002/research"
    scripts = _script_files(repo_root / SCRIPTS)
    for parent in {path.parent for path, _ in scripts}:
        (root / SCRIPTS / parent).mkdir(parents=True, exist_ok=True)
    for path, content in scripts:
        (root / SCRIPTS / path).write_bytes(content)
    for rel in (folder, "joinquant/strategies/strategy-004/research"):
        shutil.copytree(
            repo_root / rel,
            root / rel,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    market = root / ".local/market-data"
    prefix, days, mixed, bars, events_data = (
        _curve_stock_inputs() if style == "curve_stock" else _market_inputs(style)
    )
    prices = root / "prices.csv"
    actions = root / "actions.csv"
    prices.write_bytes(bars)
    actions.write_bytes(events_data)
    details = dict(
        source=dict(name="offline" if mixed else "joinquant", environment="research"),
        asset_type="mixed" if mixed else "etf",
        frequency="1d",
        price_semantics=dict(fq=None, skip_paused=False),
    )
    manifest = dict(
        **details,
        schema_version=3 if mixed else 1,
        fields=list(MARKET_DATA_FIELDS),
        export_code_sha256="a" * 64,
        corporate_actions=dict(
            source=dict(name="offline", dataset="mixed") if mixed else dict(name="joinquant", dataset="finance.FUND_DIVIDEND"),
            knowledge_cutoff_date=days[-1],
            status="complete",
        ),
    )
    if mixed:
        details["source"].update(stock_origin="fixture:stock", fund_origin="fixture:fund")
        (root / "manifest.json").write_text(json.dumps(manifest))
    else:
        batch_id = import_batch(csv_path=prices, corporate_actions_csv_path=actions,
                                root=market, manifest=manifest).batch_id
    project = json.loads((root / folder / "project-run.json").read_text())
    project["strategy"]["module"] = "allocation"

    def run(group="03", assets=(G, N, A), ok=True, **changes):
        calendar = prefix + days[: changes.pop("limit", len(days))]
        calendar = calendar[changes.pop("offset", 0):]
        selection = SnapshotSelection(
            **details,
            securities=tuple(sorted(assets)),
            start_date=calendar[0],
            end_date=calendar[-1],
            fields=MARKET_DATA_FIELDS,
        )
        if mixed and STOCK in assets:
            received = cli(root, SCRIPTS + "research/market_data/cli.py", "receive-mixed",
                           "--source", root, "--root", market,
                           *(arg for k in assets for arg in ("--security", k)))
            snap = validate_snapshot(received["snapshot"], root=market)
        else:
            if mixed:
                # Use the same verified batch for ETF-only subsets of a mixed comparison.
                received = cli(root, SCRIPTS + "research/market_data/cli.py", "receive-mixed",
                               "--source", root, "--root", market)
                source_id = received["batch"]
            else:
                source_id = batch_id
            snap = create_snapshot(batch_ids=(source_id,), selection=selection, root=market)
        project.update(
            snapshot_id=snap.snapshot_id,
            declared_inputs=[],
            snapshot_requirements=json.loads(snap.path.read_text())["selection"],
            scenario_config="case.json",
        )
        scenario = dict(
            project_id="strategy-002",
            scenario_id="baseline",
            frequency="day",
            initial_cash=1000000,
            start_date=days[100],
            end_date=calendar[-1],
            calendar=calendar,
            universe=[dict(security=s, asset_group="stock" if s == STOCK else "etf") for s in assets],
            allocation_group=group,
            phase="experiment",
            commission=0.0001,
            one_way_slippage=0.0005,
            minimum_fee=5,
            execution=dict(additional_delay_days=0),
        )
        scenario.update(changes)
        (root / "case.json").write_text(json.dumps(scenario))
        (root / "run.json").write_text(json.dumps(project))
        result = cli(root, LOCAL, "run", "--config", "run.json", ok=ok)
        return root / result["run_path"] if ok else result

    return root, run


def test_entitlements(allocation):
    root, run = allocation
    package = run()
    cli(root, LOCAL, "verify", "--source", package)
    p = pd.read_parquet(package / "data/positions.parquet")
    n = p[p.security == N]
    assert n.amount.iloc[4] == 5 * n.amount.iloc[0]
    assert [e["weight"] for e in events(package)[:3]] == pytest.approx(
        [1 / 7, 2 / 7, 4 / 7]
    )
    package = run(assets=(G, N, R, B, D))
    b = pd.read_parquet(package / "data/balances.parquet")
    assert b.total_value.iloc[3] == pytest.approx(b.total_value.iloc[2], abs=0.01)
    pos = pd.read_parquet(package / "data/positions.parquet")
    shares = pos[pos.security == B].amount.iloc[2]
    assert b.cash.iloc[3] - b.aval_cash.iloc[3] == pytest.approx(shares * 0.833)
    assert b.aval_cash.iloc[3] == b.aval_cash.iloc[2]
    assert b.aval_cash.iloc[7] > b.aval_cash.iloc[6]
    assert b.total_value.iloc[7] == pytest.approx(b.total_value.iloc[6], abs=0.01)

    assert b.aval_cash.iloc[7] - b.aval_cash.iloc[6] == pytest.approx(shares * 0.833)
    assert set(pd.read_parquet(package / "data/orders.parquet").security) <= {
        G,
        N,
        R,
        B,
        D,
    }
    assert (
        cli(
            root,
            SCRIPTS + "research/market_data/cli.py",
            "coverage",
            "--root",
            ".local/market-data",
            "--config",
            "run.json",
        )["missing"]
        == []
    )
    cli(root, LOCAL, "read", "--source", package, "--table", "balances")
    other = run(assets=(B, R, N, D, G))
    pd.testing.assert_frame_equal(b, pd.read_parquet(other / "data/balances.parquet"))


@pytest.mark.parametrize(
    "changes,rate,slip,delay",
    [
        (dict(commission=0.0002, minimum_fee=10), 0.0002, 0.0005, 0),
        (dict(one_way_slippage=0.001), 0.0001, 0.001, 0),
        (dict(execution=dict(additional_delay_days=1)), 0.0001, 0.0005, 1),
    ],
)
def test_execution(allocation, changes, rate, slip, delay):
    _, run = allocation
    p = run(assets=(G, N, L, B, S), **changes)
    b = pd.read_parquet(p / "data/balances.parquet")
    o = pd.read_parquet(p / "data/orders.parquet")
    assert o.time.iloc[0][:10] == b.time.iloc[delay][:10]
    assert o.price.iloc[0] == pytest.approx(10 * (1 + slip))
    assert o.commission.iloc[0] == pytest.approx(
        rate * o.price.iloc[0] * o.filled.iloc[0]
    )
    assert (b.aval_cash >= 0).all()
    assert b.aval_cash.iloc[8] == pytest.approx(b.cash.iloc[8])
    assert b.aval_cash.iloc[6] < b.aval_cash.iloc[7] < b.aval_cash.iloc[8]
    assert (o.filled % 100 == 0).all()


@pytest.mark.parametrize("allocation", ["gap"], indirect=True)
def test_frozen(allocation):
    _, run = allocation
    package = run(execution={"additional_delay_days": 1})
    o = pd.read_parquet(package / "data/orders.parquet")
    assert not o.time.str.startswith("2024-05-07").any()
    assert events(package)[18]["deviation"] < 0.10


@pytest.mark.parametrize("allocation", ["trading"], indirect=True)
def test_sold_rights(allocation):
    _, run = allocation
    package = run(assets=(G, B, L, N, R))
    b = pd.read_parquet(package / "data/balances.parquet")
    o = pd.read_parquet(package / "data/orders.parquet")
    p = pd.read_parquet(package / "data/positions.parquet")
    first = p[p.security == B].amount.iloc[0]
    assert not ((o.security == L) & (o.time.str[:10] == b.time.iloc[0][:10])).any()
    assert (o[(o.security == B) & (o.action == "close")].filled > 0).any()
    assert b.cash.iloc[-1] - b.aval_cash.iloc[-1] == pytest.approx(first * 0.833)
    batch = o[o.time.str[:10] == b.time.iloc[5][:10]].action.tolist()
    assert batch[0] == "close" and batch[-1] == "open"


@pytest.mark.parametrize("allocation", ["bad"], indirect=True)
def test_bad_basis(allocation):
    _, run = allocation
    assert "evidence_insufficient" in run(assets=(G, N, R), ok=False)


@pytest.mark.parametrize("allocation", ["reference"], indirect=True)
def test_split_reference(allocation):
    _, run = allocation
    p = run(assets=(G, N, R))
    pos = pd.read_parquet(p / "data/positions.parquet")
    r = pos[pos.security == R]
    assert r.amount.iloc[4] == 2 * r.amount.iloc[3]
    assert r.price.iloc[4] == pytest.approx(0.801)
    assert r.daily_gains.iloc[4] == pytest.approx(
        r.amount.iloc[3] * (2 * 0.801 - 1.639)
    )


POOLS = [
    (G, N, A),
    (G, N, R),
    (G, N, R, B),
    (G, N, R, B, D),
    (G, N, S),
    (G, N, R, L),
    (G, N, R, L, D),
]
ANALYZE = SCRIPTS + "analyze_quant_robustness.py"


@pytest.mark.parametrize("pool", POOLS)
def test_pool(allocation, pool):
    root, run = allocation
    p = run("04", assets=pool)
    info = events(p)[0]
    assert sum(info["weights"]) == pytest.approx(1.0)
    assert info["scale"] == pytest.approx(min(1, 0.08 / info["portfolio_vol"]))
    assert info["weight"] == pytest.approx(info["scale"] * info["weights"][0])
    if pool == POOLS[0]:
        assert info["portfolio_vol"] > 0.12
        assert info["scale"] < 0.67
    if pool == POOLS[6]:
        assert "single change" in compare_pools(root, p, run("04"), ok=False)
    if pool == POOLS[1]:
        other = run("04")
        assert (
            compare_pools(root, p, other)["rolling"]["756"]["status"]
            == "evidence_insufficient"
        )
        bad = run("04", one_way_slippage=0.001)
        assert "mismatch" in compare_pools(root, p, bad, ok=False)


def compare_pools(root, p, other, ok=True):
    return cli(
        root,
        ANALYZE,
        "compare",
        "--package",
        p,
        "--other",
        other,
        "--table",
        "allocation",
        *(["--prior-package", root / "sources.json"] if (root / "sources.json").exists() else []),
        ok=ok,
    )


@pytest.mark.parametrize(
    "pool,group",
    [(POOLS[0], g) for g in ("01", "02", "03", "04", "05", "06")] + [(POOLS[6], "04")],
)
def test_allocation_report(allocation, repo_root, pool, group):
    check_report(allocation, repo_root, pool, group, "experiment")


@pytest.mark.parametrize("allocation", ["validation"], indirect=True)
def test_independent_report(allocation, repo_root):
    check_report(allocation, repo_root, POOLS[6], "04", "independent")


@pytest.mark.parametrize("allocation", ["crossing"], indirect=True)
def test_carry_report(allocation, repo_root):
    check_report(allocation, repo_root, POOLS[6], "04", "carry")


def check_report(allocation, repo_root, pool, group, phase, matrix=None):
    from scripts.research.market_data.benchmark_sets import (
        BENCHMARK_IDS,
        write_benchmark_set,
    )
    from tests.quant_analysis.test_unified_analysis import (
        _benchmark_sources,
        _standard_plan_document,
    )

    root, run = allocation
    plan = _standard_plan_document()
    plan.update(strategy_id="strategy-002", baseline_config="baseline.json")
    plan["scenarios"] = json.loads(
        (repo_root / SCRIPTS / "../references/gold-plan.json").read_text()
    )["scenarios"][:4]
    options = {}
    if matrix:
        plan["analyses"]["position_shocks"][0]["asset_group_shocks"]["stock"] = -.10
    if phase != "experiment":
        refs = {}
        for row in plan["scenarios"]:
            key = row["scenario_id"]
            refs[key] = prior_ref(root, run(group, assets=pool, limit=130, scenario_id=key,
                                      start_date="2024-01-02",
                                      **row["overrides"]))
        options = dict(phase=phase, prior_runs=refs,
                       start_date="2024-01-02" if phase == "carry" else "2026-01-05")
    base = run(group, assets=pool, **options, **({"matrix_pool": matrix} if matrix else {}))
    case = json.loads((root / "case.json").read_text())
    if options:
        (root / "dates.json").write_text(json.dumps(case["calendar"]))
        covered = cli(root, SCRIPTS + "research/market_data/cli.py", "coverage",
                      "--root", ".local/market-data", "--config", "run.json",
                      "--calendar", "dates.json")
        assert not covered["missing"]
    (root / "baseline.json").write_text(json.dumps(case))
    plan["analyses"]["fixed_periods"] = [
        dict(id="all", start="2026-01-05" if options else case["start_date"], end=case["end_date"])
    ]
    plan["analyses"]["rolling"]["window_years"] = 3
    (root / "plan.json").write_text(json.dumps(plan))
    flags = ["--repository", root, "--analysis-plan", "plan.json"]
    expanded = cli(root, ANALYZE, "expand", *flags)
    packages = [base]
    for spec in expanded["scenarios"][1:]:
        packages.append(run(group, assets=pool, **spec["params"]))
    for package in packages:
        assert cli(root, LOCAL, "verify", "--source", package)["status"] == "complete"
        cli(root, LOCAL, "read", "--source", package, "--table", "balances")
    dates = pd.to_datetime(pd.read_parquet(base / "data/results.parquet").time)
    if options:
        dates = dates.iloc[-238:]
    data = write_benchmark_set(
        market_data_root=root / ".local/market-data",
        rows=[
            dict(
                time=d.date().isoformat(),
                benchmark_id=name,
                returns=0.0 if i == 0 else 0.001 * (-1) ** i,
            )
            for i, d in enumerate(dates)
            for name in BENCHMARK_IDS
            if not (options and i == 5 and name == BENCHMARK_IDS[1])
        ],
        sources=_benchmark_sources(),
        start_date=dates.iloc[0].date(),
        end_date=dates.iloc[-1].date(),
    )
    if matrix:
        args = (ANALYZE, "run", *flags, "--benchmark-manifest", data.root / "manifest.json")
        # Correct the input list only. No reruns, even when a package is missing or repeated.
        for bad, message in ((packages[:-1], "missing"), (packages + packages[:1], "unique")):
            error = cli(root, *args, *(arg for p in bad for arg in ("--package", p)), ok=False)
            assert message in error
    out = cli(
        root,
        ANALYZE,
        "run",
        *flags,
        "--benchmark-manifest",
        data.root / "manifest.json",
        *(["--prior-package", root / "sources.json"] if options else []),
        *(arg for p in packages for arg in ("--package", p)),
    )
    workspace = root / ".local/standard-strategy-analysis" / out["analysis_id"]
    delivery = cli(
        root, ANALYZE, "report", "--repository", root, "--workspace", workspace
    )
    assert (root / delivery["report"]).is_file()
    result = json.loads(
        (workspace / "deterministic-analysis.json").read_text(encoding="utf8")
    )
    if matrix:
        text = (root / delivery["report"]).read_text(encoding="utf8")
        heading = {"01": "十池四组", "12": "单只目标上限30% · 8%控仓"}[group]
        assert heading in text and "税前" in text and "756" in text
        assert "2026年延续" in text and "2025年底" in text and "完整区间" in text
        assert STOCK in text and "过户费" in text and "印花税" in text
        accounts = result["matrix"]["accounts"]
        assert len(accounts) == 4
        assert accounts["baseline"]["metrics"]["observations"] == 723
        assert result["matrix"]["from_2026"]["delay"]["metrics"]["observations"] == 238
        balances = pd.read_parquet(base / "data/balances.parquet")
        wealth = np.r_[1_000_000, balances.total_value]
        drawdown = (wealth / np.maximum.accumulate(wealth) - 1).min()
        assert accounts["baseline"]["metrics"]["max_drawdown"] == pytest.approx(drawdown)
        if group == "01":
            assert accounts["baseline"]["recovery"]["recovery"] == "2026-02-04"
            assert drawdown < -.13
        assert drawdown < result["matrix"]["from_2026"]["baseline"]["metrics"]["max_drawdown"]
        trades = pd.read_parquet(base / "data/orders.parquet")
        late = trades.time.str[:4] == "2026"
        for label, mask in (("through_2025", ~late), ("from_2026", late)):
            segment = result["matrix"][label]["baseline"]
            assert segment["fees"] == pytest.approx(trades.commission[mask].sum())
            assert segment["stamp"] > 0, label
            assert segment["stamp"] == pytest.approx(
                (trades.price * trades.filled)[mask & (trades.security == STOCK)
                                               & (trades.action == "close")].sum() * .0005
            )
    elif options:
        text = (root / delivery["report"]).read_text(encoding="utf8")
        assert result["validation"]["phase"] == phase
        assert result["benchmarks"]["alignment"]["common_samples"] == 237
        balance = pd.read_parquet(base / "data/balances.parquet").tail(238)
        if phase == "carry":
            assert "跨年延续" in text and "完整区间" in text
            assert len(result["validation"]["full_period"]) == 4
            assert balance.iloc[0].cash > balance.iloc[0].aval_cash
            assert not events(packages[-1])[-238 * len(pool)].get("asof")
            assert events(packages[-1])[-237 * len(pool)]["asof"] == "2025-12-31"
        else:
            assert balance.iloc[3].cash > balance.iloc[3].aval_cash
        assert balance.iloc[9].cash == pytest.approx(balance.iloc[9].aval_cash)
        assert "238" in text and "修复" in text and "平均仓位" in text
        for security, pnl in result["validation"]["accounts"]["baseline"]["pnl"].items():
            assert security in text and f"{pnl:.2f}" in text
        assert result["baseline"]["metrics"]["observations"] == 238
        assert result["pre_vibe_recommendation"]["decision"] == "validation_only"
    else:
        assert result["baseline"]["metrics"]["observations"] == 20
    assert len(result["robustness"]["cost_execution"]) == 3


@pytest.mark.parametrize(
    "allocation,expected",
    [(0.16, 0.5), (0.08, 1.0), (0.06, 1.0), (0.0, 1.0)],
    indirect=["allocation"],
)
def test_risk_target(allocation, expected):
    _, run = allocation
    first = events(run("04"))[:3]
    assert sum(r["weight"] for r in first) == pytest.approx(expected)
    assert all(r["weight"] == pytest.approx(expected / 3) for r in first)


@pytest.mark.parametrize("allocation", [0.0], indirect=True)
def test_neutral_factors(allocation):
    _, run = allocation
    evidence = events(run("06"))[0]
    assert evidence["scores"] == [0.0, 0.0, 0.0]
    assert evidence["weights"] == pytest.approx([1 / 3] * 3)
    assert "evidence_insufficient" in run("05", assets=POOLS[1], ok=False)
    assert "allocation" in run("07", ok=False)


@pytest.mark.parametrize(
    "left,right",
    [
        ("05", "03"),
        ("06", "04"),
        ("03", "01"),
        ("04", "02"),
        ("02", "01"),
        ("04", "03"),
        ("06", "05"),
    ],
)
def test_mechanism(allocation, left, right):
    root, run = allocation
    p = run(left)
    q = run(right)
    comparison = compare_pools(root, p, q)
    assert comparison["groups"] == [left, right]

    def independent_metrics(package):
        wealth = (
            pd.read_parquet(package / "data/balances.parquet").total_value / 1_000_000
        )
        annual = wealth.iloc[-1] ** (252 / len(wealth)) - 1
        loss = (1 - wealth / wealth.cummax().clip(lower=1.0)).max()
        return annual, loss

    a, x = independent_metrics(p)
    b, y = independent_metrics(q)
    assert comparison["annual_points"] == pytest.approx(100 * (a - b), abs=1e-8)
    assert comparison["drawdown_saved_points"] == pytest.approx(100 * (y - x), abs=1e-8)
    if (left, right) == ("04", "03"):
        assert abs(a - b) > 0.00001 and abs(y - x) > 0.00001
    for group, package in ((left, p), (right, q)):
        info = events(package)[0]
        if group in ("01", "02"):
            assert info["weights"] == pytest.approx([1 / 3] * 3)
        if group in ("05", "06"):
            assert all(-1 <= v <= 1 for v in info["scores"])
            assert info["weights"] != pytest.approx([1 / 7, 2 / 7, 4 / 7])
        else:
            assert "scores" not in info
        if group in ("01", "03", "05"):
            assert info["scale"] == 1.0
        else:
            assert info["scaled_vol"] == pytest.approx(0.08)


@pytest.mark.parametrize(
    "allocation,sign", [("rise", 1), ("fall", -1)], indirect=["allocation"]
)
def test_clipped_scores(allocation, sign):
    _, run = allocation
    info = events(run("05"))[0]
    # A single large AI move saturates momentum, trend and the volatility penalty.
    assert info["scores"][0] == pytest.approx(0.50 if sign == 1 else -1.0)
    assert info["symbols"][0] == A
    assert info["weights"][0] > 0


def test_prefix_and_boundary(allocation):
    root, run = allocation
    full = run("06")
    short = run("06", limit=111)
    for table in ["orders", "positions", "balances"]:
        a, b = [pd.read_parquet(p / f"data/{table}.parquet") for p in (full, short)]
        pd.testing.assert_frame_equal(a.iloc[: len(b)], b)
    # The terminal coverage digest identifies different snapshot lengths.
    prefix = events(short)
    assert prefix[-3].pop("history") != events(full)[-3]["history"]
    assert events(full)[: len(prefix)] == prefix
    assert "evidence_insufficient" in run("06", start_date="2024-04-26", ok=False)
    assert "mismatch" in compare_pools(root, full, run("04", limit=111), ok=False)

def prior_ref(root, path):
    manifest = root / "sources.json"
    files = json.loads(manifest.read_text()) if manifest.exists() else {}
    digest = json.loads((path / "manifest.json").read_text())["package_sha256"]
    start = json.loads((path / "config/scenario.json").read_text())["start_date"]
    moved = root / ("renamed-" + str(len(files)))
    path.rename(moved)
    files[digest] = moved.name
    manifest.write_text(json.dumps(files))
    return {start: digest}


@pytest.mark.parametrize("allocation", ["validation"], indirect=True)
def test_independent(allocation):
    root, run = allocation
    def independent(group):
        old = run(group, limit=130)
        return run(group, offset=15, phase="independent", start_date="2026-01-05",
                   prior_runs={"baseline": prior_ref(root, old)})
    first, second = independent("05"), independent("03")
    compare = compare_pools(root, first, second)
    assert compare["phase"] == "independent"
    values = []
    for p in (first, second):
        v = pd.read_parquet(p / "data/balances.parquet")
        assert len(v) == 238 and v.time.iloc[0].startswith("2026-01-05")
        assert v.total_value.iloc[0] < 1_000_000
        values.append(v.total_value.iloc[-1])
    assert compare["return_points"] == pytest.approx((values[0]-values[1])/10000)
    assert compare["rolling"]["252"]["status"] == "evidence_insufficient"


@pytest.mark.parametrize("allocation", ["validation"], indirect=True)
def test_independent_rejections(allocation):
    root, run = allocation
    past = run("03", limit=130)
    assert "evidence_insufficient" in run("03", ok=False)
    opts = dict(phase="independent", start_date="2026-01-05")
    assert "evidence_insufficient" in run("03", ok=False, **opts)
    opts["prior_runs"] = {"baseline": prior_ref(root, past)}
    for changes in (dict(offset=31), dict(limit=367), dict(commission=0.0009)):
        assert "evidence_insufficient" in run("03", ok=False, **opts, **changes)
    assert "evidence_insufficient" in run("04", ok=False, **opts)
    wrong = run("05", **opts)
    correct = run("03", **opts)
    assert "prior mismatch" in compare_pools(root, wrong, correct, ok=False)
    moved = next(root.glob("renamed-*"))
    assert "mismatch" in compare_pools(root, wrong, moved, ok=False)


@pytest.mark.parametrize("allocation", ["validation"], indirect=True)
@pytest.mark.parametrize("phase", ["independent", "carry"])
def test_window_matrix(allocation, repo_root, phase):
    """Expand synthetic plans only, accounting for all original start dates."""
    from tests.quant_analysis.test_unified_analysis import _standard_plan_document

    root, run = allocation
    run("03", limit=130)
    scene = json.loads((root / "case.json").read_text())
    with (root / "prices.csv").open() as source:
        days = [r["date"] for r in csv.DictReader(source) if r["security"] == G]
    early = pd.bdate_range(end="2014-01-02", periods=101).strftime("%Y-%m-%d").tolist()
    scene.update(calendar=early + days, end_date=days[-1], phase=phase)
    totals = {}
    plan = _standard_plan_document()
    plan.update(strategy_id="strategy-002", baseline_config="baseline.json")
    plan["scenarios"] = json.loads(
        (repo_root / SCRIPTS / "../references/gold-plan.json").read_text()
    )["scenarios"][:4]
    plan["analyses"]["fixed_periods"] = [dict(id="all", start=days[130], end=days[-1])]
    (root / "plan.json").write_text(json.dumps(plan))
    count = original = 0
    for pool, group in [(p, "04") for p in POOLS] + [(POOLS[0], g) for g in ("01", "02", "03", "05", "06")]:
        starts = []
        if pool == POOLS[4]:
            starts.append("2014-01-02")
        if pool in POOLS[:5]:
            starts.append("2021-02-26")
        if group == "04" and pool not in (POOLS[1], POOLS[4]):
            starts.append("2024-01-02")
        refs = {item["scenario_id"]: {start: f"{100*i+j:064x}" for j, start in enumerate(starts)}
                for i, item in enumerate(plan["scenarios"])}
        for start in (starts if phase == "carry" else ["2026-01-05"]):
            mapping = {k: {start: v[start]} for k, v in refs.items()} if phase == "carry" else refs
            scene.update(prior_runs=mapping, allocation_group=group, start_date=start,
                         universe=[dict(security=s, asset_group="etf") for s in pool])
            (root / "baseline.json").write_text(json.dumps(scene))
            for row in cli(root, ANALYZE, "expand", "--repository", root,
                           "--analysis-plan", "plan.json")["scenarios"]:
                count += 1
                totals[start] = totals.get(start, 0) + 1
                original += len(row["params"]["prior_runs"][row["scenario_id"]])
    assert (count, original) == (48 if phase == "independent" else 64, 64)
    if phase == "carry":
        assert totals == {"2014-01-02": 4, "2021-02-26": 40, "2024-01-02": 20}

@pytest.mark.parametrize("allocation", ["validation"], indirect=True)
def test_carry_pair(allocation, monkeypatch, capsys):
    root, run = allocation
    paths, opening, returns = [], [], []
    for group in ("05", "03"):
        past = run(group, limit=130)
        opening.append(pd.read_parquet(past / "data/balances.parquet").total_value.iloc[-1])
        full = run(group, phase="carry", prior_runs={"baseline": prior_ref(root, past)})
        paths.append(full)
        wealth = pd.read_parquet(full / "data/balances.parquet").total_value
        assert wealth.iloc[-238] < opening[-1]
        returns.append(wealth.iloc[-1] / opening[-1] - 1)
    out = compare_pools(root, *paths)
    assert out["return_points"] == pytest.approx(100 * (returns[0] - returns[1]))
    for j, side in enumerate(("active", "reference")):
        assert out[side]["metrics"]["observations"] == 238
        assert out[side]["metrics"]["cumulative_return"] == pytest.approx(returns[j])
        assert out["full_period"][side]["metrics"]["observations"] == 268
        assert out["full_period"][side]["metrics"]["cumulative_return"] == pytest.approx(
            opening[j] * (1 + returns[j]) / 1_000_000 - 1
        )


        values = pd.read_parquet(paths[j] / "data/balances.parquet").total_value.to_numpy()
        for report, start, initial in ((out, -238, opening[j]), (out["full_period"], 0, 1_000_000)):
            equity = np.r_[initial, values[start:]]
            drawdown = (equity / np.maximum.accumulate(equity) - 1).min()
            assert report[side]["metrics"]["max_drawdown"] == pytest.approx(drawdown)

    # Inject a single changed signal at read time, leaving both packages intact.
    from analyze_quant_robustness import main, unified_analysis

    read_events = unified_analysis._package_attribution_events

    def changed_signal(package):
        rows = read_events(package)
        if package.root == paths[0].resolve():
            index = rows.index[rows.date == "2025-12-31"][-1]
            detail = json.loads(rows.at[index, "details_json"])
            detail["asof"] = "2025-12-23"
            rows.at[index, "details_json"] = json.dumps(detail)
        return rows

    destination = root / "failed-pair.json"
    with monkeypatch.context() as patch:
        patch.setattr(unified_analysis, "_package_attribution_events", changed_signal)
        assert main(["compare", "--package", str(paths[0]), "--other", str(paths[1]),
                     "--table", "allocation", "--prior-package", str(root / "sources.json"),
                     "--out", str(destination)]) != 0
    captured = capsys.readouterr()
    assert "events.details_json 2025-12-31" in captured.out + captured.err
    assert not destination.exists()
    assert compare_pools(root, *paths) == out


@pytest.mark.parametrize("allocation", ["stock"], indirect=True)
def test_stock_account(allocation):
    root, run = allocation
    package = run("04", (G, N, STOCK), matrix_pool="H")
    cli(root, LOCAL, "verify", "--source", package)
    cli(root, LOCAL, "read", "--source", package, "--table", "balances")
    balances = pd.read_parquet(package / "data/balances.parquet")
    orders = pd.read_parquet(package / "data/orders.parquet")
    stock = orders[orders.security == STOCK]
    assert not cli(root, SCRIPTS + "research/market_data/cli.py", "coverage", "--root",
                   ".local/market-data", "--config", "run.json")["missing"]
    evidence = [e for e in events(package) if "stock_costs" in e]
    assert sum(x["stock_costs"]["stamp"] for x in evidence) > 0
    assert sum(sum(x["stock_costs"].values()) for x in evidence) == pytest.approx(stock.commission.sum())
    assert set(stock.action) == {"open", "close"}
    for row in stock.itertuples():
        gross = row.price * row.filled
        assert row.commission == pytest.approx(
            max(5, gross * .0001) + gross * (.00051 if row.action == "close" else .00001)
        )
    dividend = stock.iloc[0].filled * .833
    assert balances.aval_cash.iloc[3] - balances.aval_cash.iloc[2] == pytest.approx(dividend)
    assert np.allclose(balances.cash, balances.aval_cash)
    assert balances.total_value.iloc[3] - balances.total_value.iloc[2] == pytest.approx(
        stock.iloc[0].filled * .003
    )


@pytest.mark.parametrize("allocation", ["stock"], indirect=True)
def test_mixed_recovery(allocation):
    root, run = allocation
    source = root / "actions.csv"
    original = source.read_text()
    cmd = (SCRIPTS + "research/market_data/cli.py", "receive-mixed",
           "--source", root, "--root", ".local/market-data", "--security", STOCK,
           "--security", N, "--security", G)
    manifest = root / "manifest.json"
    document = json.loads(manifest.read_text())
    manifest.write_text(json.dumps(dict(document, source={"name": "offline"})))
    assert "origin" in cli(root, *cmd, ok=False)
    manifest.write_text(json.dumps(document))
    prices = root / "prices.csv"
    valid = prices.read_text()
    prices.write_text(valid.replace(STOCK + ",10.0,", STOCK + ",30.0,", 1))
    notice = cli(root, *cmd, ok=False)
    assert STOCK in notice and "price" in notice
    for field, value, reason in (
        ("high", "25.01", "outside limits"), ("low", "0.49", "outside limits"),
        ("high", "9.99", "inconsistent"), ("low", "", "missing"), ("high_limit", "0.1", "invalid price limits"),
        ("high", "25", None), ("low", "0.5", None),
    ):
        rows = list(csv.DictReader(valid.splitlines()))
        changed = next(row for row in rows if row["security"] == STOCK)
        changed[field] = value
        with prices.open("w", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=MARKET_DATA_FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        if reason:
            message = cli(root, *cmd, ok=False)
            assert all(part in message for part in (STOCK, changed["date"], reason))
        else:
            assert cli(root, *cmd[:5], root / field, *cmd[6:])["snapshot"]
    prices.write_text(valid)
    source.write_text(original.replace("issuer", "joinquant.finance.FUND_DIVIDEND"))
    assert "source" in cli(root, *cmd, ok=False)
    source.write_text(original)
    imported = cli(root, *cmd)
    assert imported["securities"] == sorted([STOCK, N, G])
    assert "allocation" in run("04", (G, N, STOCK), matrix_pool="H", ok=False,
                            universe=[dict(security=k, asset_group="etf") for k in (G, N, STOCK)])


@pytest.mark.parametrize("allocation", ["deferred"], indirect=True)
def test_stock_deferred(allocation):
    _, run = allocation
    path = run("04", (G, N, STOCK), matrix_pool="H", execution={"additional_delay_days": 1})
    b = pd.read_parquet(path / "data/balances.parquet")
    trades = pd.read_parquet(path / "data/orders.parquet")
    first = trades[trades.security == STOCK].iloc[0]
    assert first.time[:10] == b.time.iloc[1][:10]
    assert b.cash.iloc[3] - b.aval_cash.iloc[3] == pytest.approx(first.filled * .833)
    assert b.aval_cash.iloc[3] == b.aval_cash.iloc[2]
    assert b.aval_cash.iloc[8] == pytest.approx(b.cash.iloc[8])
    assert b.aval_cash.iloc[8] - b.aval_cash.iloc[7] == pytest.approx(first.filled * .833)


MATRIX = {
    "B": (G, N, R), "F": (G, N, R, L), "G": (G, N, R, L, D),
    "H": (G, N, STOCK), "I": (G, N, R, STOCK), "J": (G, N, STOCK, L),
    "K": (G, N, R, STOCK, L), "L": (G, N, STOCK, L, D),
    "M": (G, N, R, STOCK, L, D), "N": (G, N, R, L, D),
}


@pytest.mark.parametrize("allocation", ["stock"], indirect=True)
def test_six_assets(allocation):
    root, run = allocation
    path = run("01", MATRIX["M"], matrix_pool="M")
    assert cli(root, LOCAL, "verify", "--source", path)["status"] == "complete"
    assert len(pd.read_parquet(path / "data/balances.parquet")) == 723
    assert [v["weight"] for v in events(path)[:6]] == pytest.approx([1 / 6] * 6)
    orders = pd.read_parquet(path / "data/orders.parquet")
    assert set(orders.security) == set(MATRIX["M"])
    assert (orders.filled % 100 == 0).all()
    b = pd.read_parquet(path / "data/balances.parquet").set_index("time")
    positions = pd.read_parquet(path / "data/positions.parquet").pivot(
        index="time", columns="security", values="amount"
    )
    for year in ("2025", "2026"):
        day = next(v for v in b.index if v.startswith(year))
        i = b.index.get_loc(day)
        trades = orders[orders.time.str.startswith(day[:10])]
        net = trades.filled.where(trades.action == "open", -trades.filled)
        change = net.groupby(trades.security).sum().reindex(positions.columns, fill_value=0)
        assert (positions.iloc[i] == positions.iloc[i - 1] + change).all()
        assert b.cash.iloc[i] == pytest.approx(
            b.cash.iloc[i - 1] - (net * trades.price + trades.commission).sum()
        )
    assert "allocation" in run("05", MATRIX["M"], matrix_pool="M", ok=False)


@pytest.mark.parametrize("allocation", ["matrix"], indirect=True)
@pytest.mark.parametrize("group", ["01", "02", "03", "04"])
def test_cash_control(allocation, group):
    _, run = allocation
    reference = run(group, MATRIX["G"], matrix_pool="G")
    cash = run(group, MATRIX["N"], matrix_pool="N")
    for table in ("orders", "positions"):
        actual = pd.read_parquet(cash / f"data/{table}.parquet")
        assert set(actual.security) == set(MATRIX["F"])
    detail = pd.read_parquet(cash / "extensions/allocation/data.parquet")
    meal = detail.security.eq(D).tolist()
    signals = events(cash)
    assert signals[0]["weight"] == 0
    assert signals[0]["cash_target"] > 0
    for pos, (g, n) in enumerate(zip(events(reference), signals, strict=True)):
        if meal[pos]:
            assert n["security_daily_pnl"] == 0
        assert n.get("asof") == g.get("asof")
        if g.get("asof"):
            assert n["scale"] == g["scale"]
            if meal[pos]:
                assert n["meal_target"] == g["weight"]
            assert n["weight"] == (0 if meal[pos] else g["weight"])
            assert n["cash_target"] == pytest.approx(1 - g["scale"] + n["meal_target"])
    if group == "01":
        assert signals[0]["cash_target"] == pytest.approx(.2)
        assert "allocation" in run(group, MATRIX["F"], matrix_pool="N", ok=False)


@pytest.mark.parametrize("allocation", ["matrix"], indirect=True)
def test_matrix_plan(allocation, repo_root):
    from tests.quant_analysis.test_unified_analysis import _standard_plan_document

    root, run = allocation
    run("01", MATRIX["B"], matrix_pool="B")
    scene = json.loads((root / "case.json").read_text())
    plan = _standard_plan_document()
    plan.update(strategy_id="strategy-002", baseline_config="baseline.json")
    plan["scenarios"] = json.loads(
        (repo_root / SCRIPTS / "../references/gold-plan.json").read_text()
    )["scenarios"][:4]
    plan["analyses"]["fixed_periods"] = [
        dict(id="total", start="2024-01-02", end="2026-12-25")
    ]
    (root / "plan.json").write_text(json.dumps(plan))
    command = (ANALYZE, "expand", "--repository", root, "--analysis-plan", "plan.json")
    plan["analyses"]["position_shocks"][0]["asset_group_shocks"]["stock"] = -.10
    (root / "plan.json").write_text(json.dumps(plan))
    ids = set()
    for pool, symbols in MATRIX.items():
        scene.update(matrix_pool=pool, universe=[
            dict(security=k, asset_group="stock" if k == STOCK else "etf") for k in symbols
        ])
        extra = ("07", "08", "09", "10", "11", "12") if pool in ("M", "G") else ()
        for group in ("01", "02", "03", "04") + extra:
            scene["allocation_group"] = group
            (root / "baseline.json").write_text(json.dumps(scene))
            expanded = cli(root, *command)["scenarios"]
            assert len(expanded) == 4
            assert {row["scenario_id"]: (
                row["params"]["commission"], row["params"]["minimum_fee"],
                row["params"]["one_way_slippage"], row["params"]["execution"]["additional_delay_days"]
            ) for row in expanded} == {
                "baseline": (.0001, 5, .0005, 0), "commission": (.0002, 10, .0005, 0),
                "slippage": (.0001, 5, .001, 0), "delay": (.0001, 5, .0005, 1),
            }
            for row in expanded:
                params = row["params"]
                ids.add((params["matrix_pool"], params["allocation_group"], params["scenario_id"]))
    assert len(ids) == 208
    assert sum(pool in ("M", "G") for pool, _, _ in ids) == 80
    scene.update(matrix_pool="B", allocation_group="07",
                 universe=[dict(security=k, asset_group="etf") for k in MATRIX["B"]])
    (root / "baseline.json").write_text(json.dumps(scene))
    assert "invalid allocation" in cli(root, *command, ok=False)
    scene["allocation_group"] = "01"
    scene["calendar"].pop(-2)
    (root / "baseline.json").write_text(json.dumps(scene))
    assert "invalid allocation" in cli(root, *command, ok=False)


@pytest.mark.parametrize("allocation", ["missing_meal"], indirect=True)
def test_cash_missing_day(allocation):
    _, run = allocation
    assert "calendar" in run("04", MATRIX["N"], matrix_pool="N", ok=False)


@pytest.mark.parametrize("allocation", ["curve"], indirect=True)
def test_matrix_compare(allocation, monkeypatch, capsys):
    root, run = allocation
    g = run("01", MATRIX["G"], matrix_pool="G")
    n = run("01", MATRIX["N"], matrix_pool="N")
    result = compare_pools(root, n, g)
    assert result["pools"] == "NG"
    assert result["rolling"]["756"]["status"] == "evidence_insufficient"
    assert result["active"]["pnl"][D] == 0
    balance = pd.read_parquet(g / "data/balances.parquet")
    equity = balance.total_value
    daily = equity / equity.shift(fill_value=1_000_000) - 1
    dates = pd.to_datetime(balance.time)
    active = pd.read_parquet(n / "data/balances.parquet").total_value
    ratios = {"active": active / active.shift(fill_value=1_000_000), "reference": 1 + daily}
    for freq in ("Y", "Q", "M"):
        periods = dates.dt.to_period(freq)
        complete = (1 + daily).groupby(periods).prod().iloc[:-1]
        best = complete.idxmax()
        removed = result["synchronized"][freq]
        assert removed["removed"] == str(best)
        for side, ratio in ratios.items():
            own_best = ratio.groupby(periods).prod().iloc[:-1].idxmax()
            if side == "active":
                assert own_best != best
            own = result[side]["exclusions"][freq]
            assert own["removed"] == str(own_best)
            assert own["active"]["cumulative_return"] == pytest.approx(ratio[periods != own_best].prod() - 1)
            assert removed[side]["cumulative_return"] == pytest.approx(ratio[periods != best].prod() - 1)
    monthly = (1 + daily).groupby(dates.dt.to_period("M")).prod()
    assert result["down"]["count"] == int((monthly < 1).sum())
    assert (monthly < 1).any()
    for side, ratio in ratios.items():
        falling = dates.dt.to_period("M").isin(monthly.index[monthly < 1])
        assert result["down"][side] == pytest.approx(ratio[falling].prod() - 1)
    for package, side in [(n, "active"), (g, "reference")]:
        values = pd.read_parquet(package / "data/balances.parquet").total_value
        first = result["segments"]["through_2025"][side]
        last = result["segments"]["from_2026"][side]
        assert first["metrics"]["observations"] == 485
        assert last["metrics"]["observations"] == 238
        assert last["opening_value"] == pytest.approx(values.iloc[-239])
        assert sum(last["pnl"].values()) == pytest.approx(values.iloc[-1] - values.iloc[-239])
        assert last["metrics"]["cumulative_return"] == pytest.approx(values.iloc[-1] / values.iloc[-239] - 1)
    off = run("03", MATRIX["N"], matrix_pool="N")
    assert compare_pools(root, off, n)["groups"] == ["03", "01"]
    assert "matrix" in compare_pools(root, off, g, ok=False)
    from analyze_quant_robustness import main, unified_analysis

    read_events = unified_analysis._package_attribution_events

    def changed_history(package):
        rows = read_events(package)
        if package.root == n.resolve():
            index = rows.index[rows.date == "2026-12-25"][0]
            detail = json.loads(rows.at[index, "details_json"])
            detail["history"][D] = "0" * 64
            rows.at[index, "details_json"] = json.dumps(detail)
        return rows

    with monkeypatch.context() as patch:
        patch.setattr(unified_analysis, "_package_attribution_events", changed_history)
        assert main(["compare", "--package", str(n), "--other", str(g),
                     "--table", "allocation"]) != 0
    assert "history mismatch" in capsys.readouterr().out
    file = root / "joinquant/strategies/strategy-002/research/allocation.py"
    file.write_bytes(file.read_bytes() + b"\n# unknown version\n")
    unknown = [run("04", MATRIX[k], matrix_pool=k) for k in ("N", "G")]
    assert "matrix version" in compare_pools(root, *unknown, ok=False)
    assert compare_pools(root, n, g)["pools"] == "NG"


@pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)
@pytest.mark.parametrize("group", ["01", "12"])
def test_matrix_report(allocation, repo_root, group):
    check_report(allocation, repo_root, MATRIX["M"], group, "experiment", "M")


@pytest.mark.parametrize("allocation", ["stock"], indirect=True)
@pytest.mark.parametrize("pairs", [
    "HB IB IH FB", "JF JH KF KJ KI", "GF LG LJ MG", "ML MK NG NF",
])
def test_matrix_pool_pairs(allocation, pairs):
    root, run = allocation
    accounts = {key: run("04", MATRIX[key], matrix_pool=key)
                for key in sorted(set(pairs.replace(" ", "")))}
    for pair in pairs.split():
        result = compare_pools(root, accounts[pair[0]], accounts[pair[1]])
        assert result["pools"] == pair
        assert result["groups"] == ["04", "04"]


@pytest.mark.parametrize("allocation", ["matrix"], indirect=True)
def test_matrix_mechanism_pairs(allocation):
    root, run = allocation
    paths = {key: run(key, MATRIX["B"], matrix_pool="B") for key in ("01", "02", "03", "04")}
    for group, ref in (("03", "01"), ("04", "02"), ("02", "01"), ("04", "03")):
        assert compare_pools(root, paths[group], paths[ref])["groups"] == [group, ref]
    assert "mechanism" in compare_pools(root, paths["04"], paths["01"], ok=False)
    wrong = run("01", MATRIX["B"], matrix_pool="B", one_way_slippage=.001)
    assert "mismatch" in compare_pools(root, paths["03"], wrong, ok=False)


@pytest.mark.parametrize("allocation", ["balance"], indirect=True)
@pytest.mark.parametrize("odd,even,expected", [
    ("07", "08", [.35, .225, .15, .15, .125]),
    ("09", "10", np.sqrt([10, 5, 2, 2, 1]) / np.sqrt([10, 5, 2, 2, 1]).sum()),
    ("11", "12", [.30, .30, .16, .16, .08]),
])
def test_balance_targets(allocation, odd, even, expected):
    _, run = allocation
    if odd == "07":
        assert "allocation" in run("07", MATRIX["G"], matrix_pool="G", offset=1, ok=False)
    for group in (odd, even):
        signals = events(run(group, MATRIX["G"], matrix_pool="G"))
        first = signals[0]
        assert first["base_weights"] == pytest.approx([.5, .25, .1, .1, .05])
        assert first["weights"] == pytest.approx(expected)
        assert first["portfolio_vol"] > .08
        assert first["scale"] == pytest.approx(1 if group == odd else .08 / first["portfolio_vol"])
        assert [row["weight"] for row in signals[:5]] == pytest.approx(
            np.array(expected) * first["scale"]
        )
        assert any(row.get("portfolio_vol") == 0 and row["scale"] == 1 for row in signals)
        if group == "11":
            assert any(max(row.get("current", [0])) > .30 for row in signals)


@pytest.mark.parametrize("allocation", ["stock"], indirect=True)
def test_balance_comparisons(allocation):
    root, run = allocation
    m = {g: run(g, MATRIX["M"], matrix_pool="M") for g in ("04", "11", "12")}
    g12 = run("12", MATRIX["G"], matrix_pool="G")
    assert "mechanism" in compare_pools(root, m["11"], m["04"], ok=False)
    assert "matrix pool" in compare_pools(root, m["11"], g12, ok=False)
    for reference, pools, group in ((m["04"], "MM", "04"), (m["11"], "MM", "11"), (g12, "MG", "12")):
        result = compare_pools(root, m["12"], reference)
        assert result["pools"] == pools and result["groups"] == ["12", group]
        assert result["versions"][0] == result["versions"][1]
        assert result["scenario_id"] == "baseline"
        assert result["execution"] == dict(commission=.0001, minimum_fee=5,
                                           one_way_slippage=.0005, additional_delay_days=0)
        for part in (result, *result["segments"].values()):
            active = part["active"]["metrics"]
            ref = part["reference"]["metrics"]
            assert part["return_points"] == pytest.approx(
                100 * (active["cumulative_return"] - ref["cumulative_return"])
            )
            assert part["drawdown_saved_points"] == pytest.approx(
                100 * (active["max_drawdown"] - ref["max_drawdown"])
            )
