"""Weekly 002 research using only closed bars and actual tradable shares."""

import json

import numpy as np
import pandas as pd
import pyarrow as pa
from numba import njit

from scripts.research.local_quant_research.contracts import (
    FundLedgerInput,
    OrderBuffer,
    OrderProgram,
    PreparedStrategy,
    StrategyDescriptor,
    StrategyEvidenceError,
)
from scripts.research.local_quant_research.fund_actions import (
    fund_prices,
    lock_rights,
    settle,
)
from scripts.research.local_quant_research.target_orders import check_fill
from scripts.research.result_contract import ResultExtension


def plan(history, group, symbols):
    returns = np.diff(np.log(history), axis=0)
    vol = returns[-60:].std(axis=0, ddof=1) * np.sqrt(252)
    weights = 1 / (vol + 1e-10)
    weights /= weights.sum()
    return weights, dict(vol=vol.tolist(), weights=weights.tolist())


def schedule(days, start, prices, paused, group, symbols, delay):
    dates = pd.to_datetime(days)
    weeks = dates.to_period("W-FRI")
    targets = np.full((len(days) - start, len(symbols)), np.nan)
    valid = ~paused.any(axis=1)
    context = [{} for _ in targets]
    for i in range(start, len(days)):
        if i != start and weeks[i] == weeks[i - 1]:
            continue
        past = np.flatnonzero(valid[:i])[-100:]
        if len(past) < 100:
            raise StrategyEvidenceError("warmup", f"{days[i]} needs 100 common closes")
        target, details = plan(prices[past], group, symbols)
        row = i - start + delay
        if row < len(targets):
            targets[row] = target
            context[row] = dict(details, asof=days[past[-1]])
    return targets, context


@njit
def cost(qty, price, rate, minimum):
    return qty * price + max(minimum, qty * price * rate) if qty else 0.0


@njit
def trade(view, inputs, params, state, trace, orders):
    bars, units, targets, claims = inputs
    rate, minimum, slip = params
    i = view.row
    n = targets.shape[1]
    pending = settle(view, claims, state[0], n, orders)
    if np.isnan(targets[i, 0]):
        return
    prices = bars[i, :, 0]
    held = np.rint(view.positions[:n] * units[i])
    equity = view.cash + pending + np.sum(held * prices)
    current = held * prices / equity
    desired = targets[i]
    if (
        np.sum(np.abs(current - desired)) <= 0.10
        and current.sum() <= desired.sum() + 1e-10
    ):
        trace[0][i, :] = 1
        return
    enabled, side, size, price, fees, lot, partial, priority = orders
    cash = view.cash
    needed = 0.0
    for j in range(n):
        change = int((desired[j] * equity / prices[j] - held[j]) / 100) * 100
        buy = change > 0
        if not change:
            trace[0][i, j] = 2
            continue
        if (
            bars[i, j, 2]
            or (buy and prices[j] >= bars[i, j, 3])
            or (not buy and prices[j] <= bars[i, j, 4])
        ):
            trace[0][i, j] = 3
            continue
        px = prices[j] * (1 + slip if buy else 1 - slip)
        price[j] = px * units[i, j]
        side[j] = 1 if buy else -1
        size[j] = abs(change)
        priority[j] = 1 if buy else 0
        if buy:
            needed += cost(change, px, rate, minimum)
        else:
            cash += -change * px - max(minimum, -change * px * rate)
    # Leave one cent for zero-net corporate action postings in the engine.
    cash = max(0.0, cash - 0.01)
    scale = min(1.0, cash / needed) if needed > 0 else 1.0
    # Allocate whole lots proportionally, then use affordable rounding
    # remainders in canonical security order.
    requested = size[:n].copy()
    for j in range(n):
        if side[j] == 1:
            px = price[j] / units[i, j]
            qty = np.floor(requested[j] * scale / 100) * 100
            while qty and cost(qty, px, rate, minimum) > cash:
                qty -= 100
            cash -= cost(qty, px, rate, minimum)
            size[j] = qty
    for j in range(n):
        if side[j] == 0:
            continue
        px = price[j] / units[i, j]
        qty = size[j]
        if side[j] == 1:
            extra = cost(qty + 100, px, rate, minimum) - cost(qty, px, rate, minimum)
            if qty < requested[j] and extra <= cash:
                qty += 100
                cash -= extra
        trace[0][i, j] = 4 if qty == requested[j] else 5
        enabled[j] = qty > 0
        size[j] = qty / units[i, j]
        fees[j] = max(minimum, qty * px * rate)
        lot[j] = 100 / units[i, j]


def settings(config):
    group = config["allocation_group"]
    days = config["calendar"]
    symbols = tuple(sorted(v["security"] for v in config["universe"]))
    fees = (config["commission"], config["minimum_fee"], config["one_way_slippage"])
    delay = config["execution"]["additional_delay_days"]
    if (
        group not in ("03",)
        or not 3 <= len(set(symbols)) == len(symbols) <= 5
        or days != sorted(set(days))
        or days[-1] != config["end_date"]
        or days[-1] > "2025-12-31"
        or config["phase"] != "experiment"
        or config["frequency"] != "day"
        or config["initial_cash"] != 1000000
        or type(delay) is not int
        or delay not in (0, 1)
        or (*fees, delay)
        not in (
            (0.0001, 5, 0.0005, 0),
            (0.0002, 10, 0.0005, 0),
            (0.0001, 5, 0.001, 0),
            (0.0001, 5, 0.0005, 1),
        )
    ):
        raise StrategyEvidenceError("allocation", "unsupported allocation scenario")
    return group, days, symbols, fees, delay


class Allocation:
    descriptor = StrategyDescriptor(
        "strategy-002", "2", ("allocation",), {"frequency": "1d"}
    )

    def prepare(self, snapshot, config):
        group, days, symbols, fees, delay = settings(config)
        start = days.index(config["start_date"])
        bars, prices, units, claims = fund_prices(snapshot, symbols, days, start)
        targets, context = schedule(
            days, start, prices, bars[:, :, 2], group, symbols, delay
        )
        bars = bars[start:]
        columns = symbols + tuple(f"claim{k}" for k in range(len(claims)))
        n = len(columns)
        close = np.column_stack(
            (bars[:, :, 1] * units, np.ones((len(bars), len(claims))))
        )
        ledger = FundLedgerInput(
            pd.to_datetime(days[start:]).to_numpy(),
            columns,
            close,
            config["initial_cash"],
            np.zeros(n, dtype=int),
            True,
            "1D",
            units,
        )
        buffer = OrderBuffer(
            *(
                np.zeros(n, dtype=t)
                for t in (bool, int, float, float, float, float, bool, int)
            )
        )
        program = OrderProgram(
            "allocation",
            trade,
            check_fill,
            lock_rights,
            (bars, units, targets, claims),
            fees,
            (np.zeros(len(claims)),),
            {"decision": np.zeros_like(targets, dtype=int)},
            buffer,
        )
        return PreparedStrategy(ledger, program, (symbols, context))

    def followup_program(self, prepared, primary_run):
        return None

    def build_extensions(self, prepared, execution):
        ledger = execution.final.ledger
        symbols, context = prepared.context
        bars, units, targets, claims = prepared.primary_program.inputs
        pnl = ledger.fund_pnl(claims[:, 0].astype(int))
        changes = np.diff(
            ledger.value["total_value"], prepend=prepared.ledger_input.initial_cash
        )
        if not np.allclose(pnl.sum(axis=1), changes, rtol=0, atol=0.02):
            raise ValueError("allocation daily attribution mismatch")
        rights = {}
        for claim, amount in zip(claims, prepared.primary_program.state[0]):
            j, rec, ex, pay = map(int, claim[:4])
            for day, action in ((rec, "record"), (ex, "receivable"), (pay, "paid")):
                rights.setdefault((day, j), []).append(
                    dict(action=action, amount=float(amount))
                )
        rows = []
        reasons = ("hold", "threshold", "lot", "blocked", "filled", "budget")
        for i, day in enumerate(prepared.ledger_input.dates):
            for j, symbol in enumerate(symbols):
                details = dict(
                    context[i],
                    dividends=rights.get((i, j), []),
                    security_daily_pnl=pnl[i, j],
                    share_units=units[i, j],
                    weight=targets[i, j] if context[i] else None,
                )
                rows.append(
                    dict(
                        event_id=f"{i}-{j}",
                        time=str(day)[:10] + "T16:00:00",
                        security=symbol,
                        event_type="valuation",
                        reason_code=reasons[execution.final.trace["decision"][i, j]],
                        details_json=json.dumps(details, allow_nan=False),
                    )
                )
        return (
            ResultExtension(
                "allocation",
                "allocation/1",
                pa.Table.from_pylist(rows),
                ("event_id",),
                {},
            ),
        )


MODULE = Allocation()
