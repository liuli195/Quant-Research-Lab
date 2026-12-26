"""Independently callable calculations. Never select a strategy or issue a verdict."""

import math
from pathlib import Path

import pandas as pd

from scripts.research.delivery import read, save, validate
from scripts.research.parity import (
    DIMENSIONS,
    event_schema,
    compare,
    contributions,
    dimension,
    events,
    records,
)
from scripts.research.parameters import condition
from .package_source import analysis_scope, open_package_source, require_coverage
from . import unified_analysis as core
from .unified_analysis import common_intervals


def register(commands):
    p = commands.add_parser("metric")
    p.add_argument(
        "--metric",
        choices=[
            "rounds",
            "contribution",
            "invested",
            "cumulative_return",
            "max_drawdown",
            "annualized_volatility",
            "excess",
            "benchmark_coverage",
        ],
        required=True,
    )
    p.add_argument("--edge-reference", type=Path)
    p.add_argument("--turtle-reference", type=Path)
    p.add_argument("--reference", type=Path)
    p.add_argument("--prior-package", type=Path)
    p.add_argument("--reference-prior", type=Path)
    p.add_argument("--security")
    p.add_argument("--benchmark-manifest", type=Path)
    p.add_argument("--benchmark", choices=core.BENCHMARK_IDS)
    p.add_argument("--intersection",action="store_true")
    p.add_argument("--by-year", action="store_true")
    p.add_argument("--start")
    p.add_argument("--end")
    q = commands.add_parser("compare")
    q.add_argument("--prior-package", type=Path)
    q.add_argument("--other", type=Path, required=True)
    q.add_argument(
        "--table", choices=(*DIMENSIONS, "signals", "performance", "allocation"), required=True
    )
    for command in (p, q):
        command.add_argument("--package", type=Path, required=True)
        command.add_argument("--out", type=Path)
        command.set_defaults(handler=calculate)


def _table(path, name):
    return pd.read_parquet(path / "data" / (name + ".parquet"))


def compare_table(args):
    paths = [args.package, args.other]
    if args.table == "allocation":
        from .allocation import compare_allocation
        return compare_allocation(*(open_package_source(p) for p in paths), prior_path=args.prior_package)
    docs = [validate(p) for p in paths]
    if len({condition(read(p / "config/scenario.json")) for p in paths}) != 1:
        raise ValueError("different experimental conditions")
    periods = set()
    for doc in docs:
        scope = analysis_scope(doc)
        require_coverage(scope, [args.table])
        periods.add((scope["start"], scope["end"]) if scope else None)
    if len(periods) > 1:
        raise ValueError("different closing periods")
    if args.table == "signals":
        schema = event_schema(docs[0])
        if not schema or schema != event_schema(docs[1]):
            raise ValueError("strategy signal comparison not applicable")
        signal = schema["signal"]
        logs = [events(p, doc) for p, doc in zip(paths, docs)]
        if any(log.empty or not log.kind.eq(signal).any() for log in logs):
            raise ValueError("missing signal evidence")
        left, right = [records(log[log.kind == signal]) for log in logs]
        keys, fields = ["time", "ordinal"], schema["fields"][signal]
    elif args.table == "performance":
        series = [core.package_returns(open_package_source(p)) for p in paths]
        if not series[0].index.equals(series[1].index):
            raise ValueError("different return coverage")
        left, right = [
            [dict(series="daily", **core.calculate_return_metrics(s))] for s in series
        ]
        keys, fields = ["series"], list(left[0].keys())[1:]
    else:
        left, right = [records(_table(p, args.table)) for p in paths]
        keys, fields = dimension(args.table)
    pairs = compare(left, right, keys, fields)
    errors = [
        dict(
            key=p["key"],
            fields=p["errors"],
            left=[n for n, _ in p["cloud"]],
            right=[n for n, _ in p["local"]],
        )
        for p in pairs
        if p["errors"]
    ]
    from scripts.research.parity import order_differences
    breakdown = order_differences([pair for pair in pairs if pair["errors"]]) if args.table == "orders" else {}
    return dict(
        **breakdown,
        table=args.table,
        formula="parity/1",
        unit="row",
        inputs=[d["package_sha256"] for d in docs],
        left=len(left),
        right=len(right),
        equal=len(pairs) - len(errors),
        differences=len(errors),
        details=errors,
    )


def contribution(package, security):
    params = package.params
    doc = read(package.root / "manifest.json")

    if (
        not doc.get("opening_verified", True)
        or not {"initial_cash", "commission"} <= params.keys()
        or doc.get("cash_flow", {"status": "recorded", "events": []})
        != {"status": "recorded", "events": []}
    ):
        raise ValueError(
            "need verified opening, fixed commission and no cash adjustments"
        )
    frames = {k: _table(package.root, k) for k in ("orders", "positions", "balances")}
    orders, balances = frames["orders"], frames["balances"]
    first = _table(package.root, "results").iloc[0]
    if (
        abs(
            balances.total_value.iloc[0] / params["initial_cash"]
            - 1
            - first.returns
        )
        > 1e-6
    ):
        raise ValueError("opening mismatch")
    symbols = [v["security"] for v in params["universe"]]
    if security and security not in symbols:
        raise ValueError("unknown security")
    if not set(orders.action) <= {"open", "close"} or not set(orders.side) <= {"long"}:
        raise ValueError("unsupported trade direction")
    fees = orders.price * orders.filled * params["commission"]
    if not fees.round(2).eq(orders.commission.round(2)).all():
        raise ValueError("fee model mismatch")
    rows = []
    for item in contributions(frames, symbols):
        trades = orders.security == item["security"]
        fee = round(float(fees[trades].sum()), 8)
        rows.append(
            dict(
                security=item["security"],
                gross=item["gross"],
                fees=fee,
                net=round(item["gross"] - fee, 8),
                orders=int(trades.sum()),
            )
        )
    change = balances.total_value.iloc[-1] - params["initial_cash"]
    if not math.isclose(sum(r["net"] for r in rows), change, abs_tol=0.01, rel_tol=0):
        raise ValueError("unexplained change in account value")
    return dict(
        unit="CNY",
        formula="long-trade-net/1",
        coverage=len(balances),
        start=str(balances.time.iloc[0]),
        end=str(balances.time.iloc[-1]),
        rows=[r for r in rows if not security or r["security"] == security],
    )


def metric(args):
    if args.intersection and args.metric!="excess":
        raise ValueError("intersection requires excess")
    package = open_package_source(args.package)
    tables = {"invested": ("balances",), "contribution": ("balances", "positions")}
    scope = package.capabilities.get("coverage")
    if args.metric in tables:
        require_coverage(scope, tables[args.metric], args.start, args.end)
    if (getattr(args, "edge_reference", None) or getattr(args, "reference", None) or getattr(args, "turtle_reference", None)) and args.metric != "rounds":
        raise ValueError("reference requires rounds")
    validated = None
    if "matrix_pool" in package.params or (
        (package.params.get("gold_group") or package.params.get("allocation_group"))
        and package.params.get("phase") in ("carry", "independent")
    ):
        validated = core.load_package_scenario(package, args.prior_package)
        require_coverage({"start": validated.params["start_date"], "end": validated.params["end_date"]},
                         start=args.start, end=args.end)
    if args.metric == "rounds":
        if args.by_year or args.start or args.end or args.security:
            raise ValueError("rounds require the complete account history")
        from .rounds import study
        scenario = validated or core.load_package_scenario(package, args.prior_package)
        result = study(scenario, core.calculate_return_metrics)
        if args.reference:
            result["reference"] = core.hold_comparison(
                package, scenario, open_package_source(args.reference), args.reference_prior)
        if getattr(args, "turtle_reference", None):
            from .turtle_windows import compare_windows
            original = open_package_source(args.turtle_reference)
            result["turtle_reference"] = compare_windows(
                package, scenario, result, original, core.load_package_scenario(original))
        if getattr(args, "edge_reference", None):
            from .edge import paired
            other = open_package_source(args.edge_reference)
            result["edge"] = paired(package, scenario, result, other,
                                    core.load_package_scenario(other), core.calculate_return_metrics)
        return dict(study=result)
    if args.metric == "contribution":
        if args.by_year or args.start or args.end:
            raise ValueError("contribution requires the full period")
        if validated and package.params.get("allocation_group"):
            from .allocation import account
            pnl = account(validated)["pnl"]
            if args.security and args.security not in pnl:
                raise ValueError("unknown security")
            return dict(unit="CNY", rows=[dict(security=s, net=v) for s, v in pnl.items()
                                          if not args.security or s == args.security])
        if validated:
            symbol = package.params["universe"][0]["security"]
            if args.security and args.security != symbol:
                raise ValueError("unknown security")
            balances = validated.balances
            net = float(balances.total_value.iloc[-1] - validated.params["initial_cash"])
            fees = float(validated.orders.commission.sum())
            return dict(unit="CNY", formula="single-asset-period-net/1", coverage=len(balances),
                        start=str(balances.time.iloc[0]), end=str(balances.time.iloc[-1]),
                        rows=[dict(security=symbol, gross=net+fees, fees=fees, net=net,
                                   orders=len(validated.orders))])
        return contribution(package, args.security)
    if args.security:
        raise ValueError("security filter only for contribution")
    if args.metric == "invested":
        balances = validated.balances.copy() if validated else _table(package.root, "balances").sort_values("time")
        balances.index = pd.to_datetime(balances.time).dt.normalize()
        series = core.invested_ratio(balances)
    else:
        series = validated.returns if validated else core.package_returns(package)
        require_coverage(scope, start=args.start, end=args.end, first_return=series.index.min())
    series = series.loc[args.start : args.end]
    if series.empty:
        raise ValueError("empty period")
    benchmark = None
    excluded=[]
    if args.metric in ("benchmark_coverage","excess"):
        if not args.benchmark_manifest or not args.benchmark:
            raise ValueError("need --benchmark-manifest and --benchmark")
        source, path = core._validated_benchmark(args.benchmark_manifest)
        raw = core._benchmark_series(path)[args.benchmark].dropna()
        benchmark = raw.reindex(series.index)
        excluded = [d.date().isoformat() for d in benchmark.index[benchmark.isna()]]
        if args.metric=="benchmark_coverage":
            if args.by_year:
                raise ValueError("select an explicit window for coverage")
            from scripts.research.market_data import benchmark_sets as sets
            levels={}
            if excluded:
                parsers={"nasdaq100_total_return":sets.parse_nasdaq100_levels,"usd_cny":sets.parse_usd_cny_levels} if args.benchmark.startswith("NASDAQ") else {"csi300_total_return":sets.parse_csi300_levels}
                for item in source.manifest["sources"]:
                    key=item["name"]
                    if key in parsers:
                        levels[key]={x.trading_date.isoformat() for x in parsers[key]((source.root/item["path"]).read_bytes())}
            return dict(benchmark=args.benchmark,benchmark_set=source.benchmark_set_id,days=len(series),covered=len(series)-len(excluded),
                missing=[dict(date=day,missing_sources=[k for k,v in levels.items() if day not in v],calendar_reason="unconfirmed") for day in excluded])
        if args.intersection:
            if args.by_year:
                raise ValueError("select explicit windows for shared intervals")
            anchor = benchmark.first_valid_index()
            series, benchmark = common_intervals(series, raw)
        elif not raw.loc[series.index.min():series.index.max()].index.equals(series.index):
            raise ValueError("benchmark coverage incomplete")
        if benchmark.isna().any():
            raise ValueError("benchmark coverage incomplete")
    rows = []
    for _, part in (
        series.groupby(series.index.year) if args.by_year else [(None, series)]
    ):
        if args.metric == "invested":
            value = float(part.mean())
        elif args.metric == "excess":
            value = (
                core.calculate_return_metrics(part)["cumulative_return"]
                - core.calculate_return_metrics(benchmark.loc[part.index])[
                    "cumulative_return"
                ]
            )
        else:
            value = core.calculate_return_metrics(part)[args.metric]
        rows.append(
            dict(
                start=str(part.index[0].date()),
                end=str(part.index[-1].date()),
                days=len(part),
                value=value,
            )
        )
    return dict(
        unit="ratio",
        formula=core._FORMULA_VERSION,
        coverage=len(series),
        benchmark=args.benchmark,
        excluded_dates=excluded,
        interval_anchor=str(anchor.date()) if args.intersection else None,
        rows=rows,
    )


def calculate(args):
    if args.command == "metric":
        result = dict(metric=args.metric, **metric(args))
        result["input"] = read(args.package / "manifest.json")["package_sha256"]
    else:
        result = compare_table(args)
    result["package"] = str(args.package.resolve())
    if args.out:
        sources = [args.package] + ([args.other] if args.command == "compare" else [])
        if getattr(args, "reference", None):
            sources.append(args.reference)
        for name in ("prior_package", "reference_prior", "turtle_reference", "edge_reference"):
            if getattr(args, name, None):
                sources.append(getattr(args, name))
        if getattr(args, "prior_package", None) and args.prior_package.is_file():
            from .allocation_validation import prior_paths
            sources.extend(prior_paths(args.prior_package).values())
        if any(args.out.resolve().is_relative_to(p.resolve()) for p in sources):
            raise ValueError("output cannot modify input package")
        save(args.out, result)
        result["output"] = str(args.out)
    return result
