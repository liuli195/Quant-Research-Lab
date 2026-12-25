"""One instrument, whole lots and explicit trading dates in the shared runtime."""
import json
import hashlib
import re
from dataclasses import replace

import numpy as np
import pandas as pd
import pyarrow as pa
from numba import njit

from scripts.research.result_contract import ResultExtension
from .contracts import LedgerInput, OrderBuffer, OrderProgram, PreparedStrategy, StrategyEvidenceError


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
    if (set(frame.security) != {symbol} or snapshot.corporate_actions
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
    digest = hashlib.sha256()
    before, through = [], []
    for row in sorted(snapshot.rows, key=lambda item: item["date"]):
        before.append(digest.hexdigest())
        digest.update(json.dumps(dict(row), sort_keys=True, allow_nan=False).encode("utf8"))
        through.append(digest.hexdigest())
    frame["history_before"], frame["history_through"] = before, through
    return frame, frame.loc[start:end]


@njit
def submit(view, bars, costs, orders, delta):
    """Returns 1 for sent, 2 paused, 3 limit, 4 insufficient lot."""
    rate, floor, slip, delay = costs
    enabled, side, size, price, fees, lot, partial, priority = orders
    px, paused, upper, lower = bars[view.row]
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
    qty = int(qty / 100) * 100
    if qty <= 0:
        return 4
    enabled[0], side[0], size[0] = True, direction, qty
    price[0], fees[0], lot[0] = fill, max(floor, fill * qty * rate), 100.
    return 1


def prepare(frame, config, callback, filled, finish, inputs, params, state, trace_fields, context):
    costs = (config["commission"], config["minimum_fee"], config["one_way_slippage"],
             config["execution"]["additional_delay_days"])
    bars = frame[["open", "paused", "high_limit", "low_limit"]].to_numpy(float)
    ledger = LedgerInput(frame.index.to_numpy(), (frame.security.iloc[0],),
                         frame.close.to_numpy(float)[:, None], config["initial_cash"],
                         np.zeros(1, dtype=int), True, "1D")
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


def events(prepared, execution, name):
    frame, context = prepared.context
    trace = execution.final.trace
    rows = []
    statuses = ("none", "filled", "paused", "limit", "lot_or_cash", "rejected", "threshold",
                "incompatible_position")
    for i, day in enumerate(frame.index):
        details = {key: float(values[i]) for key, values in trace.items()}
        details.update(context[i], open_price=float(frame.open.iloc[i]),
                       history_before=frame.history_before.iloc[i],
                       history_through=frame.history_through.iloc[i])
        rows.append(dict(event_id=str(i), time=day.isoformat()[:10] + "T15:30:00",
                         security=frame.security.iloc[i], event_type="single_asset_day",
                         reason_code=statuses[int(trace["decision"][i])],
                         details_json=json.dumps(details, allow_nan=False)))
    return (ResultExtension(name, "single-asset/1", pa.Table.from_pylist(rows),
                            ("event_id",), {}),)
