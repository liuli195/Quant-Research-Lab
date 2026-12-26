"""Read-only attribution of a single long position with no external cash flows."""
from collections import Counter
import json
import math

import pandas as pd

from scripts.research.market_data.economic_returns import NASDAQ_SPLIT


def compound(series):
    return float((1 + series).prod() - 1)


def periods(series, frequency, previous, following):
    rows = {}
    for period, values in series.groupby(series.index.to_period(frequency)):
        left = series.index[0] < period.start_time or (
            previous is not None and previous < period.start_time)
        right = series.index[-1] > period.end_time or (
            following is not None and following > period.end_time)
        complete = left and right
        rows[str(period)] = dict(complete=complete, net_return=compound(values),
                                 days=len(values))
    return rows


def exclusions(series, years, months, completed, metrics, hold):
    result = {}

    def remove(name, ids, mask, needed):
        if len(ids) < needed:
            result[name] = dict(status="evidence_insufficient", available=len(ids))
            return
        kept = series.loc[~mask]
        entry = dict(removed=ids, days=len(kept))
        if kept.empty:
            entry.update(status="evidence_insufficient")
        else:
            entry.update(status="complete", metrics=metrics(kept), positive=compound(kept) > 0)
        result[name] = entry

    for kind, table, counts, frequency in (("year", years, [1, 2], "Y"),
                                           ("month", months, [1, 3], "M")):
        ranked = sorted((k for k, v in table.items() if v["complete"]),
                        key=lambda k: (-table[k]["net_return"], k))
        labels = series.index.to_period(frequency).astype(str)
        for count in counts:
            ids = ranked[:count]
            remove(f"{kind}_{count}", ids, labels.isin(ids), count)
    remove("fixed_2025", ["2025"] if years.get("2025", {}).get("complete") else [],
           series.index.year == 2025, 1)
    winners = sorted((r for r in completed if r["net"] > 0), key=lambda r: -r["net"])
    for count in (1, 3):
        name = f"round_{count}"
        if hold:
            result[name] = dict(status="not_applicable")
            continue
        chosen = winners[:count]
        selected = pd.Series(False, index=series.index)
        for row in chosen:
            if selected.loc[row["start"]:row["end"]].any():
                raise ValueError("overlapping rounds")
            selected.loc[row["start"]:row["end"]] = True
        remove(name, chosen, selected, count)
    return result


def _allocate_sale(item, order, day, reduction, remaining):
    lots = item["lots"]
    total = sum(lot["shares"] for lot in lots)
    if total <= 0 or not math.isclose(total - order.filled, remaining, abs_tol=1e-6):
        raise ValueError("sale exceeds recorded lots")
    for lot in lots:
        fraction = lot["shares"] / total
        sold = order.filled * fraction
        fee = order.commission * fraction
        cost = lot.get("remaining_cost", lot["cost"])
        basis = cost * order.filled / total
        lot["shares"] = lot["shares"] - sold if remaining else 0.
        lot["remaining_cost"] = cost - basis if remaining else 0.
        lot["sell_fee"] = lot.get("sell_fee", 0.) + fee
        lot["realized"] = lot.get("realized", 0.) + sold * order.price - fee - basis
        lot.setdefault("sales", []).append(dict(date=str(day.date()), shares=sold, fee=fee))
    if reduction:
        item.setdefault("reductions", []).append(dict(
            date=str(day.date()), shares=order.filled, fee=order.commission,
            cleared=not remaining, price=order.price))


def _mark_lots(item, price):
    for lot in item["lots"]:
        lot.setdefault("sell_fee", 0.)
        lot["net"] = (lot.get("realized", 0.) + lot["shares"] * price
                      - lot.get("remaining_cost", lot["cost"]))
    if abs(sum(lot["net"] for lot in item["lots"]) - item["net"]) > .01:
        raise ValueError("buy contributions do not reconcile")


def _settle_lots(item, price, sell_fee):
    """Attribute a single full exit (or closing mark) to actual buys."""
    lots = item.get("lots", [])
    if not lots:
        return
    total = sum(lot["shares"] for lot in lots)
    for lot in lots:
        lot["sell_fee"] = sell_fee * lot["shares"] / total
        lot["net"] = lot["shares"] * price - lot["sell_fee"] - lot["cost"]
    if abs(sum(lot["net"] for lot in lots) - item["net"]) > .01:
        raise ValueError("buy contributions do not reconcile")


def _ledger(scenario):
    series = scenario.returns
    opening = float(scenario.params["initial_cash"])
    equity = scenario.balances.set_index("date").total_value
    events = scenario.events
    if not series.index.equals(equity.index):
        raise ValueError("equity dates disagree")
    required = {"date", "event_type", "details_json", "reason_code"}
    if (not required.issubset(events) or not events.date.is_unique
            or set(events.date) != set(series.index) or set(events.event_type) != {"single_asset_day"}):
        return None
    details = {row.date: json.loads(row.details_json or "{}") for row in events.itertuples()}
    group = scenario.params["gold_group"]
    controlled = group in ("G10", "G11", "G13")
    managed = controlled or group in ("G07", "G08", "G09")
    restorations = []
    fields = {"decision", "open_price"}
    if managed or group in ("G04", "G05", "G06"):
        fields.add("action")
    if controlled:
        for info in details.values():
            if not isinstance(info, dict) or not {"actual_fill", "limit_reason", "plan_row"} <= info.keys():
                return None
            reason = info["limit_reason"]
            info["action"] = {"stop": -1, "exit": -2, "withdrawal": -2}.get(
                reason, -3 if info["actual_fill"] < 0 else 1)
            if reason == "stop":
                info["protecting"] = details[series.index[int(info["plan_row"])]]["protecting"]
    if managed and not controlled:
        fields.update(("actual_fill", "raw_order", "order_limited", "order_cap"))
    if any(not isinstance(info, dict) or any(info.get(k) is None for k in fields)
           for info in details.values()):
        return None
    orders = scenario.orders
    if not orders.date.is_unique or not orders.date.isin(series.index).all():
        raise ValueError("expected at most one fill per trading day")
    fills = {row.date: row for row in orders.itertuples()}
    positions = scenario.positions.set_index("date")
    if not positions.index.is_unique:
        raise ValueError("multiple holdings in single asset study")
    holdings = positions.amount.reindex(series.index, fill_value=0)
    cash = scenario.balances.set_index("date").cash
    shares = scenario.params.get("carried_shares", 0.)
    fees = slippage = turnover = 0.
    previous = opening
    expected_cash = scenario.params.get("carried_cash", opening)
    cross = None
    active = (dict(start=series.index[0].date().isoformat(), opening=opening, peak=0.,
                   buys=0, sells=0, carried=True) if shares else None)
    completed = []
    stop_events = []
    reasons = Counter()
    events_by_day = events.set_index("date").reason_code
    for day, value in equity.items():
        info = details[day]
        ratio = info.get("split_ratio", 1)
        if ratio != 1:
            if (scenario.params["universe"][0]["security"], str(day.date()), ratio) != NASDAQ_SPLIT:
                raise ValueError("unverified unit change")
            shares *= ratio
            for lot in (active or {}).get("lots", []):
                lot["shares"] *= ratio
        if info["decision"] in (2, 3, 4, 5, 6, 7):
            reasons[events_by_day.at[day]] += 1
        order = fills.get(day)
        if (order is not None) != (info["decision"] == 1):
            raise ValueError("order and decision disagree")
        selling = info.get("action", 0) < 0 or info.get("requested", 1) == 0
        if active and selling and info["decision"] in (2, 3, 4, 5):
            active.setdefault("blocked", []).append(day.date().isoformat())
        if info.get("action") == -1:
            stop = info.get("protecting")
            price = order.price if order else (positions.at[day, "price"] if shares else None)
            if stop and price is not None and shares:
                stop_events.append(dict(day=day.date().isoformat(), stop=stop, price=float(price),
                                        basis="fill" if order else "blocked_close",
                                        loss_below_stop=max(0., (stop-price)*shares)))
            else:
                stop_events.append(dict(day=day.date().isoformat(), status="evidence_insufficient"))
        signed = -1 if controlled and order and order.action == "close" else 1
        if managed and info["actual_fill"] != (signed * order.filled if order else 0):
            raise ValueError("risk execution does not match fill")
        if order:
            if order.action not in ("open", "close") or order.filled <= 0:
                raise ValueError("invalid single asset fill")
            if shares == 0:
                active = dict(start=day.date().isoformat(), opening=float(previous),
                              peak=0., buys=0, sells=0)
            buy = order.action == "open"
            direction = 1 if buy else -1
            expected = info["open_price"] * (1 + direction * scenario.params["one_way_slippage"])
            fee = max(scenario.params["minimum_fee"], order.price * order.filled * scenario.params["commission"])
            if (("action" in fields and buy != (info["action"] > 0))
                    or not math.isclose(order.price, expected) or not math.isclose(fee, order.commission)):
                raise ValueError("inconsistent execution terms")
            if managed and not buy:
                _allocate_sale(active, order, day, info["action"] == -3, shares-order.filled)
            if controlled and buy and info["limit_reason"] == "restore":
                restorations.append(dict(day=str(day.date()), shares=int(order.filled),
                                         fee=float(order.commission),
                                         slippage=float(abs(order.price-info["open_price"]) * order.filled)))
            if buy and not shares:
                active["entry_weight"] = float(order.price * order.filled / previous)
            if buy and (managed or group in ("G04", "G05")) and not active.get("carried"):
                active.setdefault("lots", []).append(dict(
                    date=day.date().isoformat(), filled=int(order.filled), shares=int(order.filled),
                    cost=float(order.price * order.filled + order.commission)))
            active["buys" if buy else "sells"] += 1
            shares += order.filled if buy else -order.filled
            expected_cash -= (1 if buy else -1) * order.price * order.filled + order.commission
            fees += order.commission
            turnover += order.price * order.filled
            slippage += abs(order.price - info["open_price"]) * order.filled
        if abs(cash.at[day] - expected_cash) > .01:
            raise ValueError("cash and filled amounts do not reconcile")
        if shares != holdings.at[day] or shares < 0:
            raise ValueError("unreconciled holding")
        if active:
            profit = float(value - active["opening"])
            peak = max(active["peak"], profit)
            active.update(end=day.date().isoformat(), net=profit, peak=peak,
                          giveback=peak-profit, contribution=profit/opening,
                          days=len(series.loc[active["start"]:day]))
            if managed:
                _mark_lots(active, float(positions.at[day, "price"]) if shares else 0.)
            elif shares and day == equity.index[-1]:
                _settle_lots(active, float(positions.at[day, "price"]), 0.)
            if not shares:
                if not managed:
                    _settle_lots(active, float(order.price), float(order.commission))
                if "action" in fields and info["action"] not in ((-1, -2, -3) if managed else (-1, -2)):
                    raise ValueError("inconsistent exit action")
                if controlled and info["limit_reason"] == "withdrawal":
                    active["exit"] = "withdrawal"
                elif controlled and group == "G13" and info["limit_reason"] == "exit":
                    active["exit"] = "target"
                elif info.get("action") == -3:
                    active["exit"] = "risk_clear"
                elif info.get("action") == -1:
                    active["exit"] = "stop"
                elif group in ("G02", "G03", "G06"):
                    active["exit"] = "average"
                else:
                    active["exit"] = "channel" if "action" in fields else "target"
                if "action" not in fields:
                    active.setdefault("exit_signal", info.get("due"))
                if active.get("carried"):
                    cross = active
                else:
                    completed.append(active)
                active = None
        elif not math.isclose(previous, value, abs_tol=.01):
            raise ValueError("unexpected flat account movement")
        if shares:
            signal = info.get("original_signal", info.get("signal"))
            if ("action" in fields and signal in (-1, -2)) or (
                    (controlled and group == "G13" or "action" not in fields) and signal == 0):
                active.setdefault("exit_signal", day.date().isoformat())
        previous = value
    net = sum(r["net"] for r in completed) + (active["net"] if active else 0)
    if active and active.get("carried"):
        cross, active = active, None
    elif cross:
        net += cross["net"]
    if abs(opening + net - equity.iloc[-1]) > .01:
        raise ValueError("rounds do not reconcile")
    return dict(**({"restorations": restorations} if controlled else {}), cross_boundary=cross, stop_events=stop_events, rounds=completed, unclosed=active, fees=fees, slippage=slippage,
                traded_value=turnover, turnover=turnover/float(equity.mean()),
                held_days=int((holdings > 0).sum()), exposure=float((1 - cash/equity).mean()),
                unfilled=dict(reasons), net=net)


def study(scenario, metrics):
    params = scenario.params
    series = scenario.returns
    if "gold_group" not in params or series.empty:
        raise ValueError("single asset plan required")
    calendar = pd.DatetimeIndex(params["calendar"])
    before = calendar[calendar < series.index[0]]
    previous = before[-1] if len(before) else None
    following = pd.Timestamp(params["next_session"]) if params.get("next_session") else None
    years = periods(series, "Y", previous, following)
    months = periods(series, "M", previous, following)
    identity = dict(security=params["universe"][0]["security"], group=params["gold_group"],
                    start=params.get("start_date", series.index[0].date().isoformat()),
                    end=params.get("end_date", series.index[-1].date().isoformat()))
    result = _ledger(scenario)
    if result is None:
        return dict(**identity, status="evidence_insufficient", reason="missing_daily_details",
                    performance=metrics(series), years=years, months=months,
                    exclusions=exclusions(series, years, months, [], metrics,
                                          params["gold_group"] in ("G00", "G10")))
    result.update(identity, status="complete")
    quarters = periods(series, "Q", previous, following)
    result["quarters"] = quarters
    ranked = sorted((k for k in quarters if quarters[k]["complete"]),
                    key=lambda k: (-quarters[k]["net_return"], k))
    result["best_quarter_removed"] = dict(status="evidence_insufficient")
    if ranked:
        kept = series[series.index.to_period("Q").astype(str) != ranked[0]]
        if len(kept):
            result["best_quarter_removed"] = dict(status="complete", removed=ranked[0],
                                                  days=len(kept), metrics=metrics(kept))
    completed = result["rounds"]
    wins = [r["net"] for r in completed if r["net"] > 0]
    losses = [-r["net"] for r in completed if r["net"] < 0]
    streak = worst = 0
    for row in completed:
        streak = streak + 1 if row["net"] < 0 else 0
        worst = max(worst, streak)
    count = len(completed)
    missing = []
    if not count:
        missing.append("no_closed_round")
    if not losses:
        missing.append("no_loss_denominator")
    if not wins:
        missing.append("no_winning_round")
    result.update(unavailable_reasons=missing, performance=metrics(series), complete=count,
                  win_rate=len(wins)/count if count else None,
                  losing_entry_fraction=len(losses)/count if count else None,
                  profit_factor=sum(wins)/sum(losses) if losses else None,
                  payoff=(sum(wins)/len(wins))/(sum(losses)/len(losses)) if wins and losses else None,
                  worst_round=min((r["net"] for r in completed), default=None),
                  longest_loss_streak=worst, years=years, months=months,
                  exclusions=exclusions(series, years, months, completed, metrics,
                                        params["gold_group"] in ("G00", "G10")))
    if params["gold_group"] in ("G00", "G10"):
        result.update(win_rate=None, losing_entry_fraction=None, win_rate_status="not_applicable")
    return result


def compare_reference(scenario, reference, metrics):
    for key in ("phase", "calendar", "original_start", "start_date", "end_date", "commission",
                "minimum_fee", "one_way_slippage", "execution", "universe", "next_session"):
        if scenario.params.get(key) != reference.params.get(key):
            raise ValueError("reference differs at " + key)
    if reference.params["gold_group"] != "G00" or not scenario.returns.index.equals(reference.returns.index):
        raise ValueError("matching buy and hold dates required")
    if scenario.params["phase"] != "carry" and scenario.params["initial_cash"] != reference.params["initial_cash"]:
        raise ValueError("reference initial capital differs")
    current, held = scenario.returns, reference.returns
    invested = 1 - scenario.balances.set_index("date").cash / scenario.balances.set_index("date").total_value
    result = dict(reference=metrics(held), difference=compound(current)-compound(held))
    for key, direction in (("up", 1), ("down", -1)):
        monthly = held.groupby(held.index.to_period("M")).apply(compound)
        months = monthly[monthly * direction > 0].index
        mask = held.index.to_period("M").isin(months)
        result[key + "_month_count"] = len(months)
        result[key] = (dict(months=months.astype(str).tolist(), strategy=compound(current[mask]),
                            held=compound(held[mask]), exposure=float(invested[mask].mean()))
                       if mask.any() else None)
    return result
