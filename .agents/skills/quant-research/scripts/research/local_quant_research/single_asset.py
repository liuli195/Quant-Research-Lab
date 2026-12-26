"""One instrument, whole lots and explicit trading dates in the shared runtime."""
import json
import hashlib
import re
from dataclasses import replace

import numpy as np
import pandas as pd
import pyarrow as pa
from numba import njit

from scripts.research.market_data.economic_returns import NASDAQ_SPLIT, derive_continuous_prices
from scripts.research.result_contract import ResultExtension
from .contracts import SingleAssetLedgerInput, OrderBuffer, OrderProgram, PreparedStrategy, StrategyEvidenceError


ASSETS = {
    "518880.XSHG": "gold",
    "159819.XSHE": "china_sync_equity",
    "513100.XSHG": "cross_border_tech_equity",
}


def instrument(config):
    universe = config.get("universe")
    if isinstance(universe, list) and len(universe) == 1 and isinstance(universe[0], dict):
        symbol = universe[0].get("security")
        if isinstance(symbol, str) and symbol in ASSETS:
            return symbol, ASSETS[symbol]
    raise StrategyEvidenceError("market_mismatch", "expected a single supported fund")


def _share_units(frame, actions, symbol):
    """Keep the ledger in original units; publish actual lots on each date."""
    units = np.ones(len(frame))
    fund, resumed, ratio = NASDAQ_SPLIT
    effective = "2022-01-13"
    paused = frame.paused.astype(bool)
    if (frame.close[paused] != frame.pre_close[paused]).any():
        raise StrategyEvidenceError("market_mismatch", "paused valuation changed")
    try:
        evidence = derive_continuous_prices(frame.reset_index(drop=True), security=symbol,
                                            corporate_actions=actions)
    except ValueError as exc:
        raise StrategyEvidenceError("market_mismatch", str(exc)) from exc
    if symbol != fund or frame.date.iloc[0] > effective or frame.date.iloc[-1] < effective:
        if actions:
            raise StrategyEvidenceError("market_mismatch", "action outside history")
        return units
    if len(actions) != 1 or len(evidence.applications) != 1:
        raise StrategyEvidenceError("market_mismatch", "expected one verified split")
    event, = evidence.applications
    if (event.source_event_id != "FUND_DIVIDEND:79074" or event.event_type != "split"
            or event.split_ratio != ratio or event.effective_date != effective
            or event.announcement_date != resumed or event.application_date != resumed
            or not event.price_basis_changed or not frame.at[pd.Timestamp(effective), "paused"]
            or abs(frame.at[pd.Timestamp(effective), "close"] / ratio
                   - frame.at[pd.Timestamp(resumed), "pre_close"]) > .000500001):
        raise StrategyEvidenceError("market_mismatch", "unverified split basis")
    # Rounded previous-close quotes are evidence, never a fractional share ratio.
    units[frame.index >= resumed] = event.split_ratio
    return units


def market(snapshot, config, symbol, group, cutoff, allowed_costs):
    for key in ("calendar", "phase", "execution", "universe", "start_date", "end_date",
                "commission", "minimum_fee", "one_way_slippage", "initial_cash", "frequency"):
        if config.get(key) is None:
            raise StrategyEvidenceError("missing_" + key, key)
    if not snapshot.rows:
        raise StrategyEvidenceError("empty_snapshot", "missing prices")
    costs = (config["commission"], config["minimum_fee"], config["one_way_slippage"])
    delay = config["execution"].get("additional_delay_days")
    if (costs not in allowed_costs or type(delay) is not int or delay not in (0, 1)
            or "delay_days" in config):
        raise StrategyEvidenceError("unsupported_execution", "costs or delay")
    frame = pd.DataFrame([dict(row) for row in snapshot.rows])
    frame.index = pd.to_datetime(frame.date)
    frame.sort_index(inplace=True)
    dates = frame.index.strftime("%Y-%m-%d").tolist()
    phase = config["phase"]
    start, end = config["start_date"], config["end_date"]
    calendar = config["calendar"]
    if (set(frame.security) != {symbol}
            or not dates or dates != sorted(set(dates)) or dates != calendar
            or end != dates[-1] or not dates[0] <= start <= end
            or config["initial_cash"] <= 0 or config["frequency"] != "day"
            or config["universe"] != [{"security": symbol, "asset_group": group}]
            or phase not in ("experiment", "carry", "independent")
            or (phase == "experiment" and end > cutoff)
            or not np.isfinite(frame[["open", "high", "low", "close", "money"]].to_numpy(float)).all()
            or (frame[["open", "high", "low", "close"]] <= 0).any().any()):
        raise StrategyEvidenceError("market_mismatch", "single asset evidence mismatch")
    if phase != "experiment":
        boundary = config.get("validation_start", "")
        if (not re.fullmatch(r"[0-9]{4}-01-01", boundary)
                or not re.fullmatch("[a-f0-9]{64}", config.get("prior_sha256", ""))
                or not dates[0] < boundary <= end
                or end[:4] != boundary[:4]
                or (phase == "carry" and start >= boundary)
                or (phase == "independent" and start != boundary)):
            raise StrategyEvidenceError("invalid_validation_boundary", phase)
    units = _share_units(frame, snapshot.corporate_actions, symbol)
    frame["share_units"] = units
    frame["split_ratio"] = frame.share_units.div(frame.share_units.shift(fill_value=1.))
    for field in ("open", "high", "low", "close", "pre_close", "high_limit", "low_limit"):
        frame[field] = frame[field] * units
    digest = hashlib.sha256()
    before, through = [], []
    for step, row in zip(frame.split_ratio, sorted(snapshot.rows, key=lambda item: item["date"])):
        before.append(digest.hexdigest())
        if step != 1:
            event, = snapshot.corporate_actions
            digest.update(event["source_record_sha256"].encode("ascii"))
        digest.update(json.dumps(dict(row), sort_keys=True, allow_nan=False).encode("utf8"))
        through.append(digest.hexdigest())
    frame["history_before"], frame["history_through"] = before, through
    return frame, frame.loc[start:end]


@njit
def submit(view, bars, costs, orders, delta):
    """Returns 1 for sent, 2 paused, 3 limit, 4 insufficient lot."""
    rate, floor, slip, delay = costs
    enabled, side, size, price, fees, lot, partial, priority = orders
    px, paused, upper, lower, units = bars[view.row]
    if paused:
        return 2
    if (delta > 0 and px >= upper) or (delta < 0 and px <= lower):
        return 3
    direction = 1 if delta > 0 else -1
    fill = px * (1 + direction * slip)
    qty = abs(delta)
    if direction > 0:
        affordable = min((view.cash - floor) / fill, view.cash / (fill * (1 + rate)))
        qty = min(qty, affordable)
    step = 100. / units
    qty = int(qty / step) * step
    if qty <= 0:
        return 4
    enabled[0], side[0], size[0] = True, direction, qty
    price[0], fees[0], lot[0] = fill, max(floor, fill * qty * rate), step
    return 1


def prepare(frame, config, callback, filled, finish, inputs, params, state, trace_fields, context):
    costs = (config["commission"], config["minimum_fee"], config["one_way_slippage"],
             config["execution"]["additional_delay_days"])
    bars = frame[["open", "paused", "high_limit", "low_limit", "share_units"]].to_numpy(float)
    ledger = SingleAssetLedgerInput(
        frame.index.to_numpy(), (frame.security.iloc[0],),
        frame.close.to_numpy(float)[:, None], config["initial_cash"],
        np.zeros(1, dtype=int), True, "1D", frame.share_units.to_numpy(float),
    )
    orders = order_buffer()
    trace = {name: np.zeros(len(frame)) for name in trace_fields}
    program = OrderProgram("single_asset", callback, filled, finish, (bars, *inputs),
                           (costs, *params), state, trace, orders)
    return PreparedStrategy(ledger, program, (frame, context))


def order_buffer():
    return OrderBuffer(*(np.zeros(1, dtype=d) for d in
                         (bool, int, float, float, float, float, bool, int)))


def replay(program, inputs, state):
    return replace(program, inputs=inputs, state=state,
                   trace={k: np.zeros_like(v) for k, v in program.trace.items()},
                   orders=order_buffer())


def events(prepared, execution, name, *, prices=(), quantities=(), exclude=()):
    frame, context = prepared.context
    trace = execution.final.trace
    rows = []
    entered = False
    statuses = ("none", "filled", "paused", "limit", "lot_or_cash", "rejected", "threshold",
                "incompatible_position")
    for i, day in enumerate(frame.index):
        details = {key: float(values[i]) for key, values in trace.items() if key not in exclude}
        if "signal" in execution.primary.trace:
            details["original_signal"] = float(execution.primary.trace["signal"][i])
        if "plan_row" in details:
            source = context[int(details["plan_row"])]
            delta = details["actual_fill"]
            reason = source.get("plan_reason", "none")
            if not details["decision"]:
                reason = "none"
            elif delta < 0 and reason == "review":
                reason = "risk_cut"
            elif delta > 0 and reason == "review":
                reason = "restore"
            if delta > 0 and not entered:
                reason = "entry"
            if delta > 0:
                entered = True
            elif delta < 0 and not details["original_target"]:
                entered = False
            details.update(limit_reason=reason, limited=details["requested"] < details["original_target"])
        details.update(context[i])
        units = float(frame.share_units.iloc[i])
        if units != 1:
            for key in prices:
                if key in details:
                    details[key] /= units
            for key in quantities:
                if key in details:
                    details[key] *= units
        details.update(open_price=float(frame.open.iloc[i]) / units,
                       split_ratio=float(frame.split_ratio.iloc[i]),
                       history_before=frame.history_before.iloc[i],
                       history_through=frame.history_through.iloc[i])
        rows.append(dict(event_id=str(i), time=day.isoformat()[:10] + "T15:30:00",
                         security=frame.security.iloc[i], event_type="single_asset_day",
                         reason_code=statuses[int(trace["decision"][i])],
                         details_json=json.dumps(details, allow_nan=False)))
    return (ResultExtension(name, "single-asset/1", pa.Table.from_pylist(rows),
                            ("event_id",), {}),)


@njit
def scale(vol):
    return 1. if vol == 0 else min(1., .08 / vol)


@njit
def capped_delta(price, lot, cash, shares, costs, cap, buying, maximum):
    """Largest feasible post-trade holding, including slippage and commission."""
    equity = cash + shares * price
    if not buying and shares * price <= cap * equity:
        return 0.
    rate, floor, slip, _ = costs
    low = 0
    high = int((maximum if buying else shares) / lot)
    while low < high:
        mid = (low + high + 1) // 2
        delta = mid * lot if buying else mid * lot - shares
        fill = price * (1 + slip if buying else 1 - slip)
        fee = max(floor, abs(delta) * fill * rate)
        after = equity - abs(delta) * price * slip - fee
        if (shares + delta) * price <= cap * after:
            low = mid
        else:
            high = mid - 1
    return low * lot if buying else low * lot - shares



def weekly_limits(full, frame, config, context):
    """Use only completed weeks, including the last available pre-start review."""
    following = pd.Timestamp(config.get("next_session"))
    if (config["phase"] != "experiment" or config["initial_cash"] != 1000000
            or pd.isna(following) or following <= full.index[-1]
            or (config["execution"]["additional_delay_days"] and
                (config["commission"], config["one_way_slippage"]) != (.0001, .0005))):
        raise StrategyEvidenceError("invalid_weekly_conditions", config["gold_group"])
    weeks = full.index.append(pd.DatetimeIndex([following])).to_period("W-FRI")
    vol = full.loc[~full.paused.astype(bool), "close"].pct_change().rolling(40).std()
    values = (vol * np.sqrt(252.)).reindex(full.index)
    last = None
    start = len(full) - len(frame)
    for i, value in enumerate(values):
        review = weeks[i] != weeks[i+1] and pd.notna(value)
        if i >= start:
            context[i-start].update(weekly_vol=last, review=bool(review),
                                    cap=0. if last is None else float(scale(last)))
        if review:
            last = float(value)


CANCEL_BUY = -2.


@njit
def limit_order(view, inputs, params, state, trace, orders):
    bars, plans = inputs
    costs, preserve_order = params
    pending = state[0]
    decision, raw, ceiling, requested, source, actual = trace
    i = view.row
    if i:
        raw[i], ceiling[i], requested[i], source[i] = raw[i-1], ceiling[i-1], requested[i-1], source[i-1]
    if plans[i, 0] == CANCEL_BUY:
        if pending[0] > 0 and pending[4] > 0:
            pending[0] = -1.
        raw[i], ceiling[i], source[i] = plans[i, 1:4]
        requested[i] = min(raw[i], ceiling[i])
        # Delayed execution may have bought before the withdrawal became due.
        # Preserve that fill, then reconcile to a newly flat original position.
        if not raw[i] and view.positions[0] > 0 and pending[0] != 0:
            pending[0], pending[1], pending[2] = raw[i], ceiling[i], source[i]
            pending[3], pending[4] = 0., 0.
    # A full exit blocked at the open remains first in line.
    if plans[i, 0] >= 0 and pending[0] != 0:
        if plans[i, 3] and plans[i, 0] > 0 and pending[0] > 0 and pending[4] > 0:
            # A weekly hold may tighten the ceiling but cannot discard a live order.
            pending[1] = min(pending[1], plans[i, 1])
        else:
            pending[:] = plans[i]
    if pending[0] < 0:
        return
    raw[i], ceiling[i], source[i] = pending[:3]
    target = min(raw[i], ceiling[i])
    requested[i] = target
    price = bars[i, 0]
    shares = view.positions[0]
    cash = view.cash
    if not preserve_order:
        buying = shares * price < target * (cash + shares * price)
        delta = capped_delta(price, 100. / bars[i, 4], cash, shares, costs, target,
                             buying, cash / price)
    else:
        # Keep the original integer target when feasible. Only the risk ceiling
        # must include post-trade costs. A frozen hold cannot create a new trade.
        equity = cash + shares * price
        change = int(equity * raw[i] / price) - shares
        if pending[4] >= 0:
            lot = 100. / bars[i, 4]
            change = int(equity * raw[i] / price / lot + 1e-9) * lot - shares
            if not state[1][0] and pending[4] > 0:
                change = pending[4]
        if pending[3] and not state[1][0]:
            change = 0.
        if shares * price > ceiling[i] * equity:
            change = min(change, capped_delta(price, 100. / bars[i, 4], cash, shares,
                                               costs, ceiling[i], False, shares))
        elif change > 0:
            change = min(change, capped_delta(price, 100. / bars[i, 4], cash, shares,
                                               costs, ceiling[i], True, cash / price))
        delta = change
    if not delta:
        state[1][0] = float(raw[i] > ceiling[i])
        decision[i] = 6
        pending[0] = -1.
        return
    decision[i] = submit(view, bars, costs, orders, delta)


@njit
def limit_fill(event, inputs, params, state, trace, orders):
    if event.status == 1:
        state[1][0] = float(state[0][0] > state[0][1])
        trace[5][event.row] = event.size * event.side
        state[0][0] = -1.
    else:
        trace[0][event.row] = 5


def limited_program(prepared, targets, preserve_order=False):
    """Keep pending orders on -1. CANCEL_BUY retracts an unfilled buy only."""
    program = prepared.primary_program
    frame, context = prepared.context
    costs = program.params[0]
    plans = np.full((len(frame), 5), -1.)
    for i, (target, info) in enumerate(zip(targets, context)):
        due = i + costs[3]
        if "cancel_buy" in info and due < len(frame):
            info.setdefault("plan_reason", "withdrawal")
            plans[due, :4] = CANCEL_BUY, info["cancel_buy"], info["cap"], i
        if target >= 0 and due < len(frame):
            info.setdefault("plan_reason", "review" if i else "entry")
            freeze = info.get("threshold_hold", info.get("action") == 0)
            plans[due] = target, info["cap"], i, freeze, info.get("quantity", -1.)
    fields = ("decision", "original_target", "frozen_cap", "requested", "plan_row", "actual_fill")
    return OrderProgram("single_asset", limit_order, limit_fill, None,
                        (program.inputs[0], plans), (costs, preserve_order), (np.full(5, -1.), np.zeros(1)),
                        {key: np.zeros(len(frame)) for key in fields}, order_buffer())
