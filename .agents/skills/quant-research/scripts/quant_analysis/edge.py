"""Paired evidence for the eight single-asset accounts. No selection or trading."""
import json

from .rounds import study, compound
from .cvar import rolling_compound_returns
from .turtle_windows import _identity

PAIRS = {
    "G10": ("G00",), "G04": ("G00",), "G12": ("G00",),
    "G11": ("G10", "G13", "G04"), "G13": ("G10", "G12"),
    "G01": ("G13",), "G08": ("G11",),
}


def validate(left, right):
    a, b = left.params, right.params
    groups = a["gold_group"], b["gold_group"]
    if groups[1] not in PAIRS.get(groups[0], ()):
        raise ValueError("unsupported edge pair")
    for key in ("phase", "initial_cash", "start_date", "end_date", "universe", "frequency",
                "calendar", "next_session", "commission", "minimum_fee", "one_way_slippage", "execution"):
        if a.get(key) is None or a[key] != b.get(key):
            raise ValueError("edge mismatch at " + key)
    if (a["phase"] != "experiment" or a["end_date"] > "2025-12-31" or a["initial_cash"] != 1000000
            or left.scenario_id != right.scenario_id):
        raise ValueError("edge scenario mismatch")
    cases = {"baseline": (.0001, 5, .0005, 0), "delay": (.0001, 5, .0005, 1),
             "commission": (.0002, 10, .0005, 0), "slippage": (.0001, 5, .001, 0)}
    if cases.get(left.scenario_id) != (a["commission"], a["minimum_fee"], a["one_way_slippage"],
                                       a["execution"]["additional_delay_days"]):
        raise ValueError("edge condition mismatch")
    for package in (left, right):
        params = package.params
        turtle = params["gold_group"] in ("G04", "G08", "G11")
        if package.strategy_id != ("strategy-003" if turtle else "strategy-001"):
            raise ValueError("edge strategy mismatch")
        if turtle and params.get("turtle") != dict(entry_days=55, exit_days=20, add_n=.5, stop_n=2):
            raise ValueError("edge turtle parameters mismatch")
    if left.strategy_id == right.strategy_id and a.get("parameters") != b.get("parameters"):
        raise ValueError("edge rotation parameters mismatch")
    sources = [_identity(left), _identity(right)]
    if sources[0]["snapshot"] != sources[1]["snapshot"]:
        raise ValueError("edge snapshot mismatch")
    return groups, sources


def _exclude(active, reference, frequency, table, metrics):
    labels = [k for k, v in table.items() if v["complete"]]
    if not labels:
        return {"status": "evidence_insufficient"}
    best = min(labels, key=lambda k: (-table[k]["net_return"], k))
    keep = active.index.to_period(frequency).astype(str) != best
    if not keep.any():
        return dict(status="evidence_insufficient", removed=best)
    return dict(status="complete", removed=best, active=metrics(active[keep]),
                reference=metrics(reference[keep]))


def _recovery(series):
    wealth = (1 + series).cumprod()
    peaks = wealth.cummax().clip(lower=1.)
    if (wealth >= peaks).all():
        return dict(status="no_drawdown")
    bottom = (wealth / peaks).idxmin()
    peak = peaks.loc[bottom]
    later = wealth.loc[bottom:]
    recovered = later[later >= peak]
    return dict(bottom=str(bottom.date()), status="recovered" if len(recovered) else "unrecovered",
                recovery=str(recovered.index[0].date()) if len(recovered) else None,
                days_from_bottom=len(later.loc[:recovered.index[0]]) - 1 if len(recovered) else None)


def _rolling(left, right, size):
    if len(left) < size:
        return dict(status="evidence_insufficient")
    x, y = (rolling_compound_returns(s.to_numpy(), window=size) for s in (left, right))
    return dict(status="complete", windows=len(x), positive=float((x > 0).mean()),
                reference_positive=float((y > 0).mean()), ahead=float((x > y).mean()))


def _months(active, reference, sign):
    labels = reference.index.to_period("M")
    monthly = reference.groupby(labels).apply(compound)
    chosen = monthly[monthly * sign > 0]
    if chosen.empty:
        return dict(count=0, capture=None)
    mask = labels.isin(chosen.index)
    x, y = compound(active[mask]), compound(reference[mask])
    return dict(count=len(chosen), active=x, reference=y, capture=x / y if y else None)


def paired(package, scenario, result, other, baseline, metrics):
    groups, sources = validate(package, other)
    active, reference = scenario.returns, baseline.returns
    if not active.index.equals(reference.index):
        raise ValueError("edge dates mismatch")
    def evidence(account):
        return {r.date: (d["open_price"], d["split_ratio"], d["history_through"])
                for r in account.events.itertuples() for d in [json.loads(r.details_json)]}
    if evidence(scenario) != evidence(baseline):
        raise ValueError("edge price or split mismatch")
    base = study(baseline, metrics)
    if result["status"] != "complete" or base["status"] != "complete":
        raise ValueError("edge requires reconciled accounts")
    x, y = result["performance"], base["performance"]
    synced = {freq: _exclude(active, reference, freq, base[name], metrics)
              for freq, name in (("M", "months"), ("Q", "quarters"), ("Y", "years"))}
    return dict(groups=groups, sources=sources, active=x, reference=y, synchronized=synced,
                months=dict(up=_months(active, reference, 1), down=_months(active, reference, -1)),
                recovery=dict(active=_recovery(active), reference=_recovery(reference)),
                rolling={str(n): _rolling(active, reference, n) for n in (252, 756)},
                annual_points=100 * (x["cagr"] - y["cagr"]),
                drawdown_saved_points=100 * (x["max_drawdown"] - y["max_drawdown"]),
                net_difference=result["net"] - base["net"],
                exposure_difference=result["exposure"] - base["exposure"],
                cost_difference=result["fees"] + result["slippage"] - base["fees"] - base["slippage"])
