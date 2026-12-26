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
    statuses = ("none", "filled", "paused", "limit", "lot_or_cash", "rejected", "threshold",
                "incompatible_position")
    for i, day in enumerate(frame.index):
        details = {key: float(values[i]) for key, values in trace.items() if key not in exclude}
        if "signal" in execution.primary.trace:
            details["original_signal"] = float(execution.primary.trace["signal"][i])
        units = float(frame.share_units.iloc[i])
        if units != 1:
            for key in prices:
                if key in details:
                    details[key] /= units
            for key in quantities:
                if key in details:
                    details[key] *= units
        details.update(context[i], open_price=float(frame.open.iloc[i]) / units,
                       split_ratio=float(frame.split_ratio.iloc[i]),
                       history_before=frame.history_before.iloc[i],
                       history_through=frame.history_through.iloc[i])
        rows.append(dict(event_id=str(i), time=day.isoformat()[:10] + "T15:30:00",
                         security=frame.security.iloc[i], event_type="single_asset_day",
                         reason_code=statuses[int(trace["decision"][i])],
                         details_json=json.dumps(details, allow_nan=False)))
    return (ResultExtension(name, "single-asset/1", pa.Table.from_pylist(rows),
                            ("event_id",), {}),)
