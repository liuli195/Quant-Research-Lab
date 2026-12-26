"""Matched account evidence from standard packages, without ranking pools."""

import json
import pandas as pd

from .allocation_validation import matrix_segments, matrix_versions
from .edge import _exclude, _months, _recovery, _rolling
from .holdout import provenance
from .rounds import periods
from .unified_analysis import (
    calculate_return_metrics,
    load_package_scenario,
    _valuation_facts,
)


def account(scenario):
    series = scenario.returns
    balance = scenario.balances.set_index("date")
    positions = scenario.positions
    market = (
        positions.assign(value=positions.price * positions.amount)
        .pivot(index="date", columns="security", values="value")
        .reindex(series.index)
        .fillna(0)
    )
    weights = market.div(balance.total_value, axis=0)
    trades = scenario.orders
    facts = _valuation_facts(scenario)
    dates = pd.DatetimeIndex(scenario.params["calendar"])
    prev = dates[dates < series.index[0]][-1]
    following = scenario.params.get("next_session")
    after = (
        pd.Timestamp(following)
        if following
        else series.index[-1] + pd.Timedelta(days=1)
    )
    cuts = {f: periods(series, f, prev, after) for f in "YQM"}
    slip = scenario.params["one_way_slippage"]
    impact = (
        trades.filled
        * trades.price
        * slip
        / (1 + trades.action.map({"open": slip, "close": -slip}))
    ).sum()
    taxes = {}
    if "matrix_pool" in scenario.params:
        charges = [json.loads(row).get("stock_costs", {}) for row in scenario.events.details_json]
        taxes = {key: sum(item.get(key, 0.) for item in charges) for key in ("transfer", "stamp")}
    return dict(
        **taxes,
        start=str(series.index[0].date()),
        end=str(series.index[-1].date()),
        opening_value=scenario.params["initial_cash"],
        metrics=calculate_return_metrics(series),
        average_weights=weights.mean().to_dict(),
        available_cash_ratio=float((balance.aval_cash / balance.total_value).mean()),
        cash_ratio=float((balance.cash / balance.total_value).mean()),
        fees=float(trades.commission.sum()),
        slippage=float(impact),
        pnl=facts.groupby("security").security_daily_pnl.sum().to_dict(),
        recovery=_recovery(series),
        periods=cuts,
        exclusions={
            f: _exclude(series, series, f, v, calculate_return_metrics)
            for f, v in cuts.items()
        },
    )


def history(scenario):
    for row in scenario.events.itertuples():
        values = json.loads(row.details_json)
        if "history" in values:
            return values["history"]
    raise ValueError("missing allocation history")


def pool_id(symbols):
    core = {"513100.XSHG", "518880.XSHG"}
    red = core | {"512890.XSHG"}
    ten = red | {"511260.XSHG"}
    thirty = red | {"511090.XSHG"}
    meal = {"159985.XSHE"}
    pools = (
        core | {"159819.XSHE"},
        red,
        ten,
        ten | meal,
        core | {"511010.XSHG"},
        thirty,
        thirty | meal,
    )
    return next((name for name, pool in zip("ABCDEFG", pools) if symbols == pool), "?")


# New versus reference, with the same portfolio control on both sides.
BALANCE_REFERENCES = {
    (group, reference)
    for odd, even in (("07", "08"), ("09", "10"), ("11", "12"))
    for group, reference in ((odd, "01"), (odd, "03"), (even, "02"), (even, "04"))
}
CONTROL_PAIRS = {("02", "01"), ("04", "03"), ("08", "07"), ("10", "09"), ("12", "11")}


def compare_allocation(left, right, prior_path=None):
    for p in (left, right):
        if p.strategy_id != "strategy-002" or "allocation_group" not in p.params:
            raise ValueError("expected 002 allocation package")
    a, b = left.params, right.params
    pools = [{v["security"] for v in p["universe"]} for p in (a, b)]
    common = pools[0] & pools[1]
    pair = "".join(map(pool_id, pools))
    groups = a["allocation_group"], b["allocation_group"]
    matrix = "matrix_pool" in a or "matrix_pool" in b
    if matrix:
        if "matrix_pool" not in a or "matrix_pool" not in b:
            raise ValueError("cannot mix matrix and legacy accounts")
        pair = a["matrix_pool"] + b["matrix_pool"]
        if a["matrix_pool"] == b["matrix_pool"]:
            if groups not in BALANCE_REFERENCES | CONTROL_PAIRS | {("03", "01"), ("04", "02")}:
                raise ValueError("not an approved matrix mechanism comparison")
        elif groups[0] != groups[1] or pair not in (
            "HB", "IB", "IH", "FB", "JF", "JH", "KF", "KJ", "KI",
            "GF", "LG", "LJ", "MG", "ML", "MK", "NG", "NF",
        ):
            raise ValueError("not an approved matrix pool comparison")
    elif pair == "AA":
        if groups not in (
            ("05", "03"),
            ("06", "04"),
            ("03", "01"),
            ("04", "02"),
            ("02", "01"),
            ("04", "03"),
            ("06", "05"),
        ):
            raise ValueError("not an approved mechanism comparison")
    elif groups != ("04", "04") or pair not in ("BA", "CB", "DC", "FC", "GF", "GD"):
        raise ValueError("not an approved single change in pool")
    if matrix:
        versions = matrix_versions(left, right, historical_reference=groups in BALANCE_REFERENCES)
    elif provenance(left)[1:] != provenance(right)[1:]:
        raise ValueError("allocation code mismatch")
    for field in (set(a) | set(b)) - {"universe", "allocation_group", "prior_runs", "matrix_pool"}:
        if a.get(field) != b.get(field):
            raise ValueError("allocation mismatch at " + field)
    x, y = (load_package_scenario(p, prior_path) for p in (left, right))
    hx, hy = map(history, (x, y))
    if (
        not x.returns.index.equals(y.returns.index)
        or set(hx) != pools[0]
        or set(hy) != pools[1]
        or any(hx[k] != hy[k] for k in common)
    ):
        raise ValueError("allocation history mismatch")
    result = _comparison(x, y)
    if matrix:
        result.update(versions=versions, scenario_id=left.scenario_id,
                      execution=dict(commission=a["commission"], minimum_fee=a["minimum_fee"],
                                     one_way_slippage=a["one_way_slippage"], **a["execution"]))
        xs, ys = matrix_segments(x), matrix_segments(y)
        result["segments"] = {key: _comparison(xs[key], ys[key]) for key in xs}
    if x.full_period is not None:
        result["full_period"] = _comparison(x.full_period, y.full_period)
    return dict(table="allocation", phase=a["phase"], pools=pair, groups=groups,
                inputs=[left.content_sha256, right.content_sha256], **result)


def _comparison(x, y):
    active, reference = map(account, (x, y))
    m, n = active["metrics"], reference["metrics"]
    return dict(
        return_points=100 * (m["cumulative_return"] - n["cumulative_return"]),
        active=active,
        reference=reference,
        annual_points=100 * (m["cagr"] - n["cagr"]),
        drawdown_saved_points=100 * (m["max_drawdown"] - n["max_drawdown"]),
        rolling={str(i): _rolling(x.returns, y.returns, i) for i in (252, 756)},
        down=_months(x.returns, y.returns, -1),
        synchronized={
            f: _exclude(x.returns, y.returns, f, v, calculate_return_metrics)
            for f, v in reference["periods"].items()
        },
    )
