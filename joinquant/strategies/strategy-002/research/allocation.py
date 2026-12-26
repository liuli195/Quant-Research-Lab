"""Weekly 002 research using only closed bars and actual tradable shares."""

from dataclasses import replace
import hashlib
import json

import numpy as np
import pandas as pd
import pyarrow as pa
from numba import njit

from scripts.research.market_data.contracts import ALLOCATION_STOCK
from scripts.research.market_data.allocation_window import BALANCE_GROUPS, MEAL, check_window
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
from scripts.research.result_contract import ResultExtension


ORIGINAL = ("159819.XSHE", "513100.XSHG", "518880.XSHG")


def standardized(values, floor=-1.0):
    sigma = np.std(values, ddof=1)
    if sigma < 1e-10:
        return 0.0
    return float(np.clip((values[-1] - np.mean(values)) / sigma, floor, 1.0))


def volatility_shift(prices):
    changes = np.diff(np.log(prices))
    windows = np.lib.stride_tricks.sliding_window_view(changes, 60)
    short = windows[:, -20:].std(axis=1, ddof=1)
    return standardized(short / np.maximum(windows.std(axis=1, ddof=1), 1e-10))


def original_scores(history):
    """002 #12: local continuous closes replace the hosted BIAS and ROC queries."""
    ai, nas, gold = history.T

    def trend(p):
        mean = np.convolve(p, np.ones(20) / 20, mode="valid")
        return standardized((p[19:] - mean) / mean)

    def change(p, days):
        return p[days:] / p[:-days] - 1.0

    n20, g20 = change(nas, 20), change(gold, 20)
    peaks = np.lib.stride_tricks.sliding_window_view(ai, 60).max(axis=1)
    drawdown = standardized(1 - ai[59:] / peaks, 0.0)
    risk_on = n20[-1] > 0 and n20[-1] > g20[-1]
    return np.clip(
        [
            0.45 * standardized(change(ai, 20))
            + 0.25 * trend(ai)
            - 0.20 * volatility_shift(ai)
            - 0.10 * drawdown,
            0.40 * standardized(change(nas, 60))
            + 0.20 * trend(nas)
            + 0.20 * risk_on
            - 0.20 * volatility_shift(nas),
            0.50 * trend(gold) + 0.30 * standardized(g20 - n20) + 0.20 * (n20[-1] < 0),
        ],
        -1.0,
        1.0,
    )


def capped_weights(base):
    weights = base.copy()
    free = np.ones(len(base), dtype=bool)
    while np.any(free & (weights > .30)):
        free &= weights <= .30
        weights[~free] = .30
        remaining = 1 - .30 * (~free).sum()
        weights[free] = remaining * base[free] / base[free].sum()
    return weights


def plan(history, group, symbols):
    returns = np.diff(np.log(history), axis=0)
    vol = returns[-60:].std(axis=0, ddof=1) * np.sqrt(252)
    weights = np.ones_like(vol) if group in ("01", "02") else 1 / (vol + 1e-10)
    weights /= weights.sum()
    evidence = dict(base_weights=weights.tolist())
    if group in ("05", "06"):
        scores = original_scores(history)
        evidence["scores"] = scores.tolist()
        weights *= 1 + 0.3 * scores
        weights /= weights.sum()
    elif group in ("07", "08"):
        weights = (weights + 1 / len(weights)) / 2
    elif group in ("09", "10"):
        weights = np.sqrt(weights)
        weights /= weights.sum()
    elif group in ("11", "12"):
        weights = capped_weights(weights)
    risk = float(np.std(returns[-40:] @ weights, ddof=1) * np.sqrt(252))
    controlled = group in ("02", "04", "06", "08", "10", "12")
    scale = min(1.0, 0.08 / risk) if controlled and risk > 0 else 1.0
    return weights * scale, dict(
        **evidence,
        vol=vol.tolist(),
        weights=weights.tolist(),
        portfolio_vol=risk,
        scale=scale,
        scaled_vol=risk * scale,
    )


def schedule(days, start, prices, paused, group, symbols):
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
        row = i - start
        if row < len(targets):
            targets[row] = target
            context[row] = dict(details, asof=days[past[-1]])
    return targets, context


@njit
def stock_levies(value, sell):
    # Shanghai A shares, 2024-01-02 through 2026-12-25, outside commission.
    return value * 0.00001, value * 0.0005 if sell else 0.0


@njit
def charges(value, rate, minimum, stock, sell):
    commission = max(minimum, value * rate)
    if not stock:
        return commission
    transfer, stamp = stock_levies(value, sell)
    return commission + transfer + stamp


@njit
def cost(qty, price, rate, minimum, stock):
    return qty * price + charges(qty * price, rate, minimum, stock, False) if qty else 0.0


@njit
def check_fill(event, inputs, params, state, trace, orders):
    if event.status != 1:
        if event.column >= inputs[2].shape[1]:
            raise ValueError("failed dividend posting")
        trace[0][event.row, event.column] = 6


@njit
def trade(view, inputs, params, state, trace, orders):
    bars, units, targets, claims = inputs
    rate, minimum, slip, stock_col, delayed = params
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
    trace[1][i, :] = current
    if not delayed and (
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
            needed += cost(change, px, rate, minimum, j == stock_col)
        else:
            cash += -change * px - charges(-change * px, rate, minimum, j == stock_col, True)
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
            while qty and cost(qty, px, rate, minimum, j == stock_col) > cash:
                qty -= 100
            cash -= cost(qty, px, rate, minimum, j == stock_col)
            size[j] = qty
    for j in range(n):
        if side[j] == 0:
            continue
        px = price[j] / units[i, j]
        qty = size[j]
        if side[j] == 1:
            extra = cost(qty + 100, px, rate, minimum, j == stock_col) - cost(qty, px, rate, minimum, j == stock_col)
            if qty < requested[j] and extra <= cash:
                qty += 100
                cash -= extra
        trace[0][i, j] = 4 if qty == requested[j] else 5
        enabled[j] = qty > 0
        size[j] = qty / units[i, j]
        fees[j] = charges(qty * px, rate, minimum, j == stock_col, side[j] == -1)
        lot[j] = 100 / units[i, j]


def settings(config):
    try:
        check_window(config)
    except ValueError as exc:
        raise StrategyEvidenceError("allocation", str(exc)) from exc
    group = config["allocation_group"]
    days = config["calendar"]
    symbols = tuple(sorted(v["security"] for v in config["universe"]))
    matrix = "matrix_pool" in config
    fees = (config["commission"], config["minimum_fee"], config["one_way_slippage"])
    delay = config["execution"]["additional_delay_days"]
    if (
        group not in ("01", "02", "03", "04", "05", "06") + BALANCE_GROUPS
        or (not matrix and group not in ("03", "04") and symbols != ORIGINAL)
        or not 3 <= len(set(symbols)) == len(symbols) <= (6 if matrix else 5)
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


def history_through(snapshot, symbols, end):
    # Cross-pool comparison requires identical histories for common funds,
    # including warm-up and corporate actions, not identical snapshot IDs.
    return {
        s: hashlib.sha256(
            json.dumps(
                [
                    sorted(
                        [
                            dict(r) for r in source
                            if r["security"] == s and str(r.get("date", r.get("effective_date"))) <= end
                        ],
                        key=lambda r: str(r.get("date", r.get("source_event_id"))),
                    )
                    for source in (snapshot.rows, snapshot.corporate_actions)
                ],
                sort_keys=True,
                default=str,
            ).encode()
        ).hexdigest()
        for s in symbols
    }


class Allocation:
    descriptor = StrategyDescriptor(
        "strategy-002", "2", ("allocation",), {"frequency": "1d"}
    )

    def prepare(self, snapshot, config):
        group, days, symbols, fees, delay = settings(config)
        start = days.index(config["start_date"])
        bars, prices, units, claims = fund_prices(snapshot, symbols, days, start)
        targets, context = schedule(days, start, prices, bars[:, :, 2], group, symbols)
        if config.get("matrix_pool") == "N":
            meal = symbols.index(MEAL)
            for row, signal in enumerate(context):
                if signal:
                    signal["meal_target"] = float(targets[row, meal])
                    targets[row, meal] = 0.0
                    signal["cash_target"] = float(1 - targets[row].sum())
        history = {days[-1]: history_through(snapshot, symbols, days[-1])}
        if config["phase"] == "carry":
            # Reproduce the previous terminal evidence at the original boundary.
            history["2025-12-31"] = history_through(snapshot, symbols, "2025-12-31")
        bars = bars[start:]
        columns = symbols + tuple(f"claim{k}" for k in range(len(claims)))
        n = len(columns)
        close = np.column_stack(
            (bars[:, :, 1] * units, np.ones((len(bars), len(claims))))
        )
        for col, claim in enumerate(claims, len(symbols)):
            if claim[2] == claim[3]:
                close[:, col] = 0.0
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
            (*fees, symbols.index(ALLOCATION_STOCK) if ALLOCATION_STOCK in symbols else -1, False),
            (np.zeros(len(claims)),),
            {
                "decision": np.zeros_like(targets, dtype=int),
                "current": np.zeros_like(targets),
            },
            buffer,
        )
        return PreparedStrategy(ledger, program, (symbols, context, delay, history))

    def followup_program(self, prepared, primary_run):
        if not prepared.context[2]:
            return None
        program = prepared.primary_program
        bars, units, targets, claims = program.inputs
        frozen = np.full_like(targets, np.nan)
        active = primary_run.trace["decision"][:-1, 0] > 1
        frozen[1:][active] = targets[:-1][active]
        return replace(
            program,
            inputs=(bars, units, frozen, claims),
            params=(*program.params[:-1], True),
            state=(np.zeros(len(claims)),),
            trace={key: np.zeros_like(value) for key, value in program.trace.items()},
        )

    def build_extensions(self, prepared, execution):
        ledger = execution.final.ledger
        symbols, context, delay, history = prepared.context
        bars, units, targets, claims = prepared.primary_program.inputs
        columns = ledger.column_pnl
        pnl = columns[:, : len(symbols)].copy()
        for j, owner in enumerate(claims[:, 0].astype(int), len(symbols)):
            pnl[:, owner] += columns[:, j]
        changes = np.diff(
            ledger.value["total_value"], prepend=prepared.ledger_input.initial_cash
        )
        if not np.allclose(pnl.sum(axis=1), changes, rtol=0, atol=0.02):
            raise ValueError("allocation daily attribution mismatch")
        registered = {
            (x["time"][:10], x["security"]): x["amount"] for x in ledger.assets
        }
        stock_costs = {}
        for order in ledger.orders:
            if order["security"] == ALLOCATION_STOCK:
                value = order["filled"] * order["price"]
                transfer, stamp = stock_levies(value, order["action"] == "close")
                stock_costs[order["time"][:10]] = dict(
                    commission=order["commission"] - transfer - stamp, transfer=transfer, stamp=stamp
                )
        rights = {}
        for claim in claims:
            j, rec, ex, pay = map(int, claim[:4])
            amount = (
                registered.get(
                    (str(prepared.ledger_input.dates[rec])[:10], symbols[j]), 0.0
                )
                * claim[4]
            )
            for day, action in ((rec, "record"), (ex, "receivable"), (pay, "paid")):
                rights.setdefault((day, j), []).append(
                    dict(action=action, amount=float(amount))
                )
        rows = []
        reasons = (
            "hold",
            "threshold",
            "lot",
            "blocked",
            "filled",
            "budget",
            "rejected",
        )
        for i, day in enumerate(prepared.ledger_input.dates):
            source = i - delay
            signal = {}
            skipped = False
            if source >= 0 and context[source]:
                current = execution.primary.trace["current"][source]
                skipped = execution.primary.trace["decision"][source, 0] == 1
                signal = dict(
                    context[source],
                    current=current.tolist(),
                    deviation=float(np.abs(targets[source] - current).sum()),
                    triggered=not bool(skipped),
                )
            for j, symbol in enumerate(symbols):
                details = dict(
                    signal,
                    symbols=list(symbols),
                    dividends=rights.get((i, j), []),
                    security_daily_pnl=pnl[i, j],
                    share_units=units[i, j],
                    weight=targets[source, j] if signal else None,
                )
                if symbol == ALLOCATION_STOCK and str(day)[:10] in stock_costs:
                    details["stock_costs"] = stock_costs[str(day)[:10]]
                if j == 0 and str(day)[:10] in history:
                    details["history"] = history[str(day)[:10]]
                rows.append(
                    dict(
                        event_id=f"{i}-{j}",
                        time=str(day)[:10] + "T16:00:00",
                        security=symbol,
                        event_type="valuation",
                        reason_code="threshold"
                        if skipped
                        else reasons[execution.final.trace["decision"][i, j]],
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
