"""Continuous M09: dates used for observation never enter order decisions."""
import numpy as np
from numba import njit

import allocation
import funding
from scripts.research.local_quant_research.contracts import SegmentView
from scripts.research.local_quant_research.fund_actions import lock_rights
from scripts.research.local_quant_research.vectorbt_runtime import run_vectorbt
from scripts.research.local_quant_research.contracts import FundLedgerInput, OrderBuffer, OrderProgram

OWN, BANK, RATE = 500000., 300000., .04
(DAYS, BANK_INT, BROKER_INT, BANK_PAID, BROKER_PAID, BANK_DUE, BROKER_DUE,
 PAYMENT, SPECIAL, TARGET, LIMIT, REDUCE, CASH, ASSETS, NET, DEFER, RESUME) = range(17)


@njit
def accrue(i, clock, flows, book):
    if not i:
        return
    row, prev = book[i], book[i-1]
    elapsed, month = clock[i], clock[i-1]
    debt = flows[i-1, 2]
    row[DAYS] = prev[DAYS] + debt*(elapsed[0]-month[0])
    row[BANK_INT] = round(BANK * RATE * elapsed[0]/365, 2)
    row[BROKER_INT] = round(row[DAYS]*RATE/365, 2)
    row[BANK_PAID:BROKER_DUE+1] = prev[BANK_PAID:BROKER_DUE+1]
    if elapsed[1] != month[1]:
        row[BANK_DUE] = round(BANK * RATE * elapsed[1]/365, 2)
        row[BROKER_DUE] = round((prev[DAYS]+debt*(elapsed[1]-month[0]))*RATE/365, 2)


@njit
def sell_for_payment(view, inputs, params, orders, missing):
    bars, units = inputs[0], inputs[1]
    i = view.row
    rate, minimum, slip, stock, _ = params
    enabled, side, size, price, fees, lot, _, priority = orders
    shares = np.rint(view.positions[:6]*units[i])
    total = np.sum(shares*bars[i,:,0])
    if total <= 0:
        return 0.
    for j in range(6):
        opening = bars[i,j,0]
        if bars[i,j,2] or opening <= bars[i,j,4] or not shares[j]:
            continue
        qty = min(shares[j], np.ceil(shares[j]*missing/total/100)*100)
        px = opening*(1-slip)
        charge = allocation.charges(qty*px, rate, minimum, j==stock, True)
        if qty*px <= charge:
            continue
        enabled[j], side[j], size[j] = True, -1, qty/units[i,j]
        price[j], fees[j], lot[j], priority[j] = px*units[i,j], charge, 100/units[i,j], 0
    remaining = funding.cover_tail(view, inputs, params, orders, missing, 1e-8)
    return missing-remaining


@njit
def plan(view, inputs, params, state, trace, orders):
    i = view.row
    bars, units, targets, claims = inputs
    rights, config, clock = state
    flows, book = trace[2], trace[3]
    reserve = config[0]
    debt = flows[i-1,2] if i else 0.
    cash = max(0., view.cash - reserve + debt)
    accrue(i, clock, flows, book)
    row = book[i]
    row[LIMIT] = row[TARGET] = reserve
    due = row[BANK_DUE]-row[BANK_PAID]+row[BROKER_DUE]-row[BROKER_PAID]
    if i and book[i-1,DEFER] and np.isnan(targets[i,0]):
        targets[i] = targets[i-1]
        row[RESUME] = 1.
    due = round(due, 2)
    special = due > np.floor((cash+1e-7)*100)/100
    proceeds = 0.
    if special:
        row[DEFER] = 0. if np.isnan(targets[i,0]) else 1.
        row[SPECIAL] = 1.
        proceeds = sell_for_payment(view, inputs, params, orders, due-cash)
    pay = min(due, np.floor((cash+proceeds+1e-7)*100)/100)
    if pay > .005:
        # A zero-mark column posts a real cash debit after the dedicated sales.
        orders[0][-1], orders[1][-1], orders[2][-1] = True, 1, 1.
        orders[3][-1], orders[5][-1], orders[7][-1] = pay, np.nan, 1
        row[PAYMENT] = pay
    if special:
        allocation.settle(view, claims, rights, 6, orders)
        return
    available = max(0., cash + row[TARGET] - debt - pay)
    adjusted = SegmentView(i, view.group, view.from_col, view.to_col, available,
                           view.value-view.cash+available, view.positions, view.valuation_prices)
    allocation.trade(adjusted, inputs, params, state, trace, orders)


@njit
def close(view, inputs, params, state, trace, orders):
    lock_rights(view, inputs, params, state, trace, orders)
    i = view.row
    flow, row = trace[2][i], trace[3][i]
    reserve = state[1][0]
    debt = trace[2][i-1,2] if i else 0.
    paid = min(debt, max(0., flow[0]))
    if row[SPECIAL]:
        paid = min(paid, max(0., view.cash-reserve+debt))
    drawn = max(0., reserve-debt+paid-view.cash)
    if drawn < 1e-7:
        drawn = 0.
    if drawn > flow[1]+.005:
        raise ValueError("borrowing without purchase")
    flow[2:5] = debt-paid+drawn, paid, drawn
    flow[5:11] = view.positions[:6]*inputs[1][i]
    bank = min(row[PAYMENT], row[BANK_DUE]-row[BANK_PAID])
    row[BANK_PAID] = round(row[BANK_PAID]+bank, 2)
    row[BROKER_PAID] = round(row[BROKER_PAID]+row[PAYMENT]-bank, 2)
    row[CASH] = view.cash-reserve+flow[2]
    row[ASSETS] = view.value-reserve+flow[2]
    # Accrual at this close includes today's actual end-of-day principal.
    row[BANK_INT] = round(BANK*RATE*(state[2][i,0]+1)/365,2)
    row[BROKER_INT] = round((row[DAYS]+flow[2])*RATE/365,2)
    row[NET] = (view.value-reserve-BANK - (row[BANK_INT]-row[BANK_PAID])
                - (row[BROKER_INT]-row[BROKER_PAID]))


def execute(m, config, params, fill):
    bars, units, claims = m.bars, m.units, m.claims
    columns = m.symbols + tuple(f"claim{k}" for k in range(len(claims))) + ("interest",)
    n = len(columns)
    prices = np.column_stack((bars[:,:,1]*units, np.ones((len(bars),len(claims))), np.zeros(len(bars))))
    for j, claim in enumerate(claims,6):
        if claim[2] == claim[3]:
            prices[:,j] = 0.
    ledger = FundLedgerInput(m.dates.to_numpy(), columns, prices, OWN+BANK+config[0],
                             np.zeros(n,dtype=int), True, "1D", units)
    orders = OrderBuffer(*(np.zeros(n,dtype=t) for t in
                           (bool,int,float,float,float,float,bool,int)))
    days = (m.dates-m.dates[0]).days.to_numpy()
    clock = np.column_stack((days, days-m.dates.day.to_numpy()+1))
    targets = m.targets.copy()
    if params[4]:
        base = execute(m, config, (*params[:4],False), fill)
        active = base["decision"][:-1,0] > 1
        targets[:] = np.nan
        targets[1:][active] = base["targets"][:-1][active]
    program = OrderProgram("guard", plan, fill, close, (bars,units,targets,claims), params,
                           (np.zeros(len(claims)),config,clock),
                           dict(decision=np.zeros_like(targets,dtype=int), current=np.zeros_like(targets),
                                flows=np.zeros((len(days),14)), book=np.zeros((len(days),17)), targets=targets), orders)
    return run_vectorbt(ledger, program).trace

def liquidation(m, params, last):
    rate, minimum, slip, stock, _ = params
    available = last["cash"]
    blocked = last["pending"] > .005
    for j, qty in enumerate(last["shares"]):
        _, px, paused, _, low = m.bars[-1,j,:5]
        if qty <= 0:
            continue
        if paused or px <= low:
            blocked = True
            continue
        value = qty*px*(1-slip)
        available += value-allocation.charges(value,rate,minimum,j==stock,True)
    broker = last["broker"]+last["broker_unpaid"]
    bank = BANK+last["bank_unpaid"]
    return dict(liquid=available, blocked=bool(blocked), broker_gap=max(0.,broker-available),
                bank_gap=max(0.,bank-max(0.,available-broker)), net=available-broker-bank)


def account(m, key, facility, params, fill):
    if facility != "fixed" or key not in ("A","B","C"):
        raise ValueError("invalid continuous policy")
    config = np.array(["ABC".index(key)*350000.])
    trace = execute(m, config, params, fill)
    daily = []
    for i, (day, flow, row) in enumerate(zip(m.dates,trace["flows"],trace["book"])):
        held = np.sum(flow[5:11]*m.bars[i,:,1])
        pending = row[ASSETS]-held-row[CASH]
        left = round(row[BROKER_INT]-row[BROKER_PAID],2)
        owed = flow[2]+left
        if min(pending,row[CASH],flow[2],left) < -.005 or not np.isfinite(row).all():
            raise ValueError("continuous balance mismatch")
        prior = trace["book"][i-1] if i else np.zeros_like(row)
        daily.append(dict(day=str(day.date()), skipped=bool(trace["decision"][i,0]==1),
                          deferred=bool(row[DEFER]), resumed=bool(row[RESUME]), bank=BANK, broker=flow[2], assets=row[ASSETS],
                          held=held, shares=flow[5:11].tolist(), cash=row[CASH], pending=max(0.,pending),
                          bank_interest=row[BANK_INT], broker_interest=row[BROKER_INT],
                          bank_paid=round(row[BANK_PAID]-prior[BANK_PAID],2),
                          broker_paid=round(row[BROKER_PAID]-prior[BROKER_PAID],2),
                          bank_unpaid=round(row[BANK_INT]-row[BANK_PAID],2), broker_unpaid=left,
                          overdue=round(row[BANK_DUE]+row[BROKER_DUE]-row[BANK_PAID]-row[BROKER_PAID],2),
                          interest_sale=bool(row[SPECIAL]), equity=row[NET], sold=flow[0], bought=flow[1],
                          repaid=flow[3], drawn=flow[4], fee=flow[13], target=row[TARGET], limit=row[LIMIT],
                          ratio=(row[ASSETS]-pending)/owed if owed>.005 else None))
    return dict(kind="M09-continuous/1", daily=daily, symbols=m.symbols,
                summary=dict(net=daily[-1]["equity"], liquidation=liquidation(m,params,daily[-1])))
