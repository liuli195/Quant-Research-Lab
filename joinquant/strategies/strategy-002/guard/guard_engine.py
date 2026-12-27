"""M09 financing diagnostics on the shared order runtime. All money in yuan."""
from dataclasses import dataclass
import allocation
import numpy as np
import pandas as pd
from numba import njit

from scripts.project_paths import project_root
from scripts.research.market_data.query import open_snapshot
from scripts.research.market_data.allocation_window import MATRIX
from scripts.research.market_data.contracts import ALLOCATION_STOCK
from scripts.research.local_quant_research.contracts import FundLedgerInput, OrderBuffer, OrderProgram
from scripts.research.local_quant_research.fund_actions import fund_prices, lock_rights
from scripts.research.local_quant_research.vectorbt_runtime import run_vectorbt

SYMBOLS = tuple(sorted(MATRIX["M"]))
STOCK = SYMBOLS.index(ALLOCATION_STOCK)
BANK, OWN = 300000, 500000
BANK_RATE, BROKER_RATE = .04, .04


@dataclass
class Market:
    source: str
    dates: pd.DatetimeIndex
    end: pd.Timestamp
    bars: np.ndarray
    units: np.ndarray
    claims: np.ndarray
    targets: np.ndarray


def history(snapshot, start):
    view = open_snapshot(snapshot, root=project_root() / ".local/market-data")
    dates = pd.DatetimeIndex(sorted({str(r["date"]) for r in view.rows}))
    end = pd.Timestamp(start) + pd.DateOffset(years=1)
    if dates[-1] < end or start not in dates.strftime("%Y-%m-%d"):
        raise ValueError("need a trading start and one complete year")
    first = dates.get_loc(pd.Timestamp(start))
    stop = dates.searchsorted(end, side="right")
    days = dates.strftime("%Y-%m-%d").tolist()
    bars, prices, units, claims = fund_prices(view, SYMBOLS, days, first)
    targets, _ = allocation.schedule(days[:stop], first, prices[:stop], bars[:stop, :, 2], "09", SYMBOLS)
    claims = claims[claims[:, 1] < stop - first]
    return Market(snapshot, dates[first:stop], end, bars[first:stop], units[:stop-first], claims, targets)


def costs(mode):
    return (.0002 if mode == "commission" else .0001, 10. if mode == "commission" else 5.,
            .001 if mode == "slippage" else .0005, STOCK, mode == "delay")


@njit
def place(view, inputs, params, state, trace, orders):
    i = view.row
    targets = inputs[2]
    retry = not params[-1] and i > 0 and state[2][0] == 1
    if retry and np.isnan(targets[i, 0]):
        targets[i] = targets[i-1]
    state[2][0] = 0
    allocation.trade(view, inputs, (params[0], params[1], params[2], params[3],
                                   params[4] or retry), state, trace, orders)
    for j in range(6):
        if trace[0][i, j] == 3 and trace[1][i, j] > targets[i, j]:
            state[2][0] = 1


@njit
def fill(event, inputs, params, state, trace, orders):
    allocation.check_fill(event, inputs, params, state, trace, orders)
    if event.column < 6 and event.status != 1 and event.side == -1:
        state[2][0] = 1
    if event.column < 6 and event.status == 1:
        cash = event.size * event.price
        trace[2][event.row, 0 if event.side == -1 else 1] += cash - event.fees if event.side == -1 else cash + event.fees


@njit
def close_day(view, inputs, params, state, trace, orders):
    lock_rights(view, inputs, params, state, trace, orders)
    i = view.row
    flow = trace[2][i]
    limit = state[1][0]
    debt = limit if not i else trace[2][i-1, 2]
    # Sales repay first. A new draw can only fund an executed purchase.
    paid = min(debt, max(0., flow[0]))
    locked = limit - debt + paid
    drawn = max(0., locked - view.cash)
    flow[2] = debt - paid + drawn
    flow[3], flow[4] = paid, drawn
    flow[5:11] = view.positions[:6] * inputs[1][i]
    flow[11] = view.value
    flow[12] = view.cash


def execute(m, limit, mode, frozen=None):
    bars, units, claims = m.bars, m.units, m.claims
    columns = SYMBOLS + tuple(f"claim{k}" for k in range(len(claims)))
    n = len(columns)
    close = np.column_stack((bars[:, :, 1] * units, np.ones((len(bars), len(claims)))))
    for j, claim in enumerate(claims, 6):
        if claim[2] == claim[3]:
            close[:, j] = 0.
    ledger = FundLedgerInput(m.dates.to_numpy(), columns, close, OWN+BANK+limit,
                             np.zeros(n, dtype=int), True, "1D", units)
    buffer = OrderBuffer(*(np.zeros(n, dtype=t) for t in
                           (bool, int, float, float, float, float, bool, int)))
    targets = m.targets.copy() if frozen is None else frozen
    program = OrderProgram(
        "guard", place, fill, close_day, (bars, units, targets, claims),
        costs(mode if frozen is not None else ("normal" if mode == "delay" else mode)),
        (np.zeros(len(claims)), np.array([float(limit)]), np.zeros(1)),
        dict(decision=np.zeros_like(targets, dtype=int), current=np.zeros_like(targets),
             flows=np.zeros((len(targets), 13))), buffer)
    run = run_vectorbt(ledger, program)
    if mode == "delay" and frozen is None:
        shifted = np.full_like(targets, np.nan)
        active = run.trace["decision"][:-1, 0] > 1
        shifted[1:][active] = targets[:-1][active]
        return execute(m, limit, mode, shifted)
    return run.trace


def evaluate(m, limit, mode):
    trace = execute(m, limit, mode)
    daily = []
    debt_days = 0.
    rate, minimum, slip, _, _ = costs(mode)
    for i, day in enumerate(m.dates):
        row = trace["flows"][i]
        debt, paid, drawn = row[2:5]
        locked = limit - debt
        cash = row[12] - locked
        assets = row[11] - locked
        shares = row[5:11]
        held = shares * m.bars[i, :, 1]
        claim = assets - cash - held.sum()
        if min(cash, debt, locked, claim) < -1e-5 or not np.isfinite(row).all():
            raise ValueError("invalid financing balance")
        until = m.dates[i+1] if i+1 < len(m.dates) else m.end
        bank_interest = round(BANK * BANK_RATE * (until-m.dates[0]).days / 365, 2)
        debt_days += debt * (until-day).days
        broker_interest = round(debt_days * BROKER_RATE / 365, 2)
        equity = assets - BANK - debt - bank_interest - broker_interest
        ratio = (assets-claim) / (debt+broker_interest) if debt+broker_interest else None
        daily.append(dict(day=str(day.date()), through=str(until.date()), assets=assets,
                          cash=max(0., cash), pending=claim, held=held.sum(), shares=shares.tolist(),
                          bank=BANK, broker=debt, repaid=paid, drawn=drawn,
                          bank_interest=bank_interest, broker_interest=broker_interest,
                          equity=equity, ratio=ratio, reference=row[11]))
    exit_cost = sum(value*slip + allocation.charges(value*(1-slip), rate, minimum, j == STOCK, True)
                    for j, value in enumerate(held) if value > .00001)
    blocked = (m.bars[-1, :, 2] > 0) | (m.bars[-1, :, 1] <= m.bars[-1, :, 4])
    failed = bool((blocked & (shares > 0)).any() or claim > .005)
    first = lambda level: next((d["day"] for d in daily if d["ratio"] is not None and d["ratio"] <= level), None)
    risk = first(1.3)
    available = max(0., cash + sum(
        value*(1-slip) - allocation.charges(value*(1-slip), rate, minimum, j == STOCK, True)
        for j, value in enumerate(held) if value > .00001 and not blocked[j]))
    broker_due, bank_due = debt + broker_interest, BANK + bank_interest
    broker_paid = min(available, broker_due)
    bank_paid = min(available - broker_paid, bank_due)
    unpaid = round(float(bank_due + broker_due - bank_paid - broker_paid), 2)
    settlement = dict(broker_due=broker_due, bank_due=bank_due, broker_paid=broker_paid,
                      bank_paid=bank_paid, unpaid=unpaid, liquid=available)
    net = round(float(equity - exit_cost), 2)
    summary = dict(equity=equity, net=net, exit_cost=exit_cost, blocked=failed,
                   bank_interest=bank_interest, broker_interest=broker_interest,
                   warning=first(1.5), risk=risk, settlement=settlement,
                   success=bool(net >= OWN and not failed and not unpaid))
    return dict(kind="M09-year/1", snapshot=m.source, start=daily[0]["day"], broker=limit,
                cost=mode, symbols=SYMBOLS, daily=daily, summary=summary)

class Financing(allocation.Allocation):
    descriptor = allocation.StrategyDescriptor("strategy-002", "guard/1", ("guard",), {"frequency": "1d"})

    def diagnostic(self, request):
        return evaluate(history(request["snapshot"], request["start"]), request["broker"], request["cost"])


MODULE = Financing()
