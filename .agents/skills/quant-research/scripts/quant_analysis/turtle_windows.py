"""Measure both accounts over the original turtle's actual open-to-open trades."""
import hashlib
import json
import math

from .holdout import provenance
from .rounds import _ledger


def _identity(package):
    snapshot, strategy, files, declared = provenance(package)
    if not snapshot or not files or not strategy:
        raise ValueError("missing turtle source evidence")
    digest = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    return dict(package=package.content_sha256, code=digest, snapshot=snapshot,
                strategy=strategy, inputs=declared, scenario=package.scenario_id)


def _validate(package, reference):
    a, b = package.params, reference.params
    if (package.strategy_id != reference.strategy_id or package.strategy_id != "strategy-003"
            or package.scenario_id != reference.scenario_id or b.get("gold_group") != "G04"
            or a.get("gold_group") not in ("G07", "G08", "G09")
            or a.get("phase") != "experiment" or a["end_date"] > "2025-12-31"
            or a.get("turtle") != dict(entry_days=55, exit_days=20, add_n=.5, stop_n=2.)):
        raise ValueError("expected same scenario and original G04")
    for key in ("project_id", "phase", "start_date", "end_date", "calendar", "next_session",
                "initial_cash", "universe", "commission", "minimum_fee", "one_way_slippage",
                "execution", "frequency", "turtle"):
        if a.get(key) is None or a[key] != b.get(key):
            raise ValueError("turtle reference differs at " + key)
    left, right = _identity(package), _identity(reference)
    for key in ("snapshot", "strategy", "inputs"):
        if left[key] != right[key]:
            raise ValueError("turtle reference differs at " + key)
    return left, right


def _intervention(info, status, cash, params, fee):
    action, raw = info["action"], info.get("raw_order", 0.)
    filled = info.get("actual_fill", 0.)
    if action != -3 and (action <= 0 or raw <= filled):
        return None
    blocked = info["decision"] in (2, 3, 5, 7)
    if blocked:
        reason = status
    elif action == -3:
        reason = "reduce" if filled else "cap_already_met"
    else:
        # Compare with the affordable original order at this open, in real shares.
        price = info["open_price"] * (1 + params["one_way_slippage"])
        affordable = min((cash-params["minimum_fee"])/price, cash/(price*(1+params["commission"])))
        capacity = max(0, int(affordable / 100)) * 100
        if filled >= capacity:
            reason = "cash"
        elif info["order_limited"] == 1:
            reason = "signal_limit"
        else:
            reason = "open_cap"
    return dict(action=action, decision=status, raw=raw, filled=filled, reason=reason,
                limited=info.get("order_limited"), cap=info.get("order_cap"), fee=fee,
                restricted_add=(action == 2 and reason in ("signal_limit", "open_cap"))
                               or (action == -3 and raw > 0 and not blocked))


def _opens(scenario):
    cash = scenario.balances.set_index("date").cash
    shares = scenario.positions.set_index("date").amount.reindex(cash.index, fill_value=0.)
    previous_cash, previous_shares = scenario.params["initial_cash"], 0.
    result, evidence, changes = {}, {}, []
    orders = {row.date: row for row in scenario.orders.itertuples()}
    for event in scenario.events.sort_values("date").itertuples():
        info = json.loads(event.details_json)
        day = str(event.date.date())
        price, ratio = info["open_price"], info["split_ratio"]
        evidence[day] = (price, ratio, info["history_before"], info["history_through"])
        if not all(evidence[day]) or not math.isfinite(price) or price <= 0:
            raise ValueError("missing open or history")
        before = previous_cash + previous_shares * ratio * price
        available = previous_cash
        previous_cash, previous_shares = cash.at[event.date], shares.at[event.date]
        after = previous_cash + previous_shares * price
        order = orders.get(event.date)
        fee = float(order.commission) if order else 0.
        shortfall = abs(order.price-price)*order.filled if order else 0.
        if not math.isclose(before - fee - shortfall, after, abs_tol=.01):
            raise ValueError("open balances do not reconcile")
        result[day] = dict(before=float(before), after=float(after), fee=fee,
                           slippage=float(shortfall), open=price)
        change = _intervention(info, event.reason_code, available, scenario.params, fee)
        if change:
            changes.append(dict(date=day, **change))
    return result, evidence, changes


def _window(opens, start, end):
    before, after = opens[start]["before"], opens[end]["after"]
    if before <= 0:
        raise ValueError("invalid opening capital")
    return {"before": before, "after": after, "return": after / before - 1,
            "entry": opens[start], "exit": opens[end]}


def compare_windows(package, scenario, study, reference, original):
    managed_id, original_id = _validate(package, reference)
    account = _ledger(original)
    if not account or study["status"] != "complete":
        return dict(status="evidence_insufficient", reason="missing_daily_details")
    current, evidence, changes = _opens(scenario)
    baseline, history, _ = _opens(original)
    if history != evidence or not scenario.returns.index.equals(original.returns.index):
        raise ValueError("different turtle price or split evidence")
    windows, flat = [], []
    last = next(iter(baseline))
    prior = current[last]["before"]
    for item in account["rounds"]:
        start, end = item["start"], item["end"]
        if start != last:
            flat.append(dict(start=last, end=start, before=prior, after=current[start]["before"]))
        windows.append(dict(start=start, end=end, original=_window(baseline, start, end),
                            managed=_window(current, start, end)))
        last, prior = end, current[end]["after"]
    unclosed = account["unclosed"]
    if unclosed:
        end = unclosed["start"]
        terminal = current[end]["before"]
    else:
        end = next(reversed(current))
        terminal = float(scenario.balances.set_index("date").total_value.iloc[-1])
    if last != end or terminal != prior:
        flat.append(dict(start=last, end=end, before=prior, after=terminal))

    def ratio(sign):
        selected = [w for w in windows if sign * w["original"]["return"] > 0]
        denominator = sum(w["original"]["return"] for w in selected)
        if not denominator:
            return None
        return sum(w["managed"]["return"] for w in selected) / denominator

    gain, loss = ratio(1), ratio(-1)
    proportional = None if gain is None or loss is None else math.isclose(gain, loss, abs_tol=1e-10)
    reduced = [c for c in changes if c["action"] == -3 and c["filled"]]
    return dict(status="complete" if gain is not None and loss is not None else "evidence_insufficient",
                managed=managed_id, original=original_id, windows=windows, flat=flat,
                ties=[w["start"] for w in windows if not w["original"]["return"]],
                unclosed=unclosed, profit_retention=gain, proportional=proportional,
                loss_reduction=None if loss is None else 1-loss,
                interventions=dict(events=changes, reductions=len(reduced),
                                   reduction_fees=sum(c["fee"] for c in reduced),
                                   restricted_adds=sum(c["restricted_add"] for c in changes)))
