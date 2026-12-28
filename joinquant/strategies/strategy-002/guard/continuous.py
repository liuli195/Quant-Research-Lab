"""Continuous M09: dates used for observation never enter order decisions."""
import numpy as np
from numba import njit

import allocation
import funding
import protection as p
from scripts.research.local_quant_research.contracts import SegmentView
from scripts.research.local_quant_research.fund_actions import lock_rights
from scripts.research.local_quant_research.vectorbt_runtime import run_vectorbt
from scripts.research.local_quant_research.contracts import FundLedgerInput, OrderBuffer, OrderProgram

EXIT_INDEX, STREAK = 16, 17
FIRST_ONLY = 7
OWN, BANK, RATE = 500000., 300000., .04
(DAYS, BANK_INT, BROKER_INT, BANK_PAID, BROKER_PAID, BANK_DUE, BROKER_DUE,
 PAYMENT, SPECIAL, TARGET, LIMIT, REDUCE, CASH, ASSETS, NET, DEFER, RESUME,
 RESET, BUY_CAP, PENDING, FORCE, EFFECTIVE, LIMITED, CUT_ORDER) = range(24)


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
def periodic(code, net, funds):
    amount = 2.3*net-funds if code == 8 else (.4375*(net+BANK) if code == 10 else .7*net)
    return max(0., np.floor(amount+1e-8))


def calendar(m, code):
    import pandas as pd
    dates = m.dates
    days = (dates-dates[0]).days.to_numpy()
    reset = ~np.isnan(m.targets[:,0])
    if 8 <= code <= 11:
        scheduled = np.flatnonzero(reset)
        reset[:] = False
        step = 6 if code == 11 else 12
        for months in range(step, 12*(dates[-1].year-dates[0].year+2), step):
            pos = np.searchsorted(scheduled, dates.searchsorted(dates[0]+pd.DateOffset(months=months)))
            if pos < len(scheduled):
                reset[scheduled[pos]] = True
    horizon = (dates + pd.DateOffset(years=1) - dates).days.to_numpy()
    return np.column_stack((days, days-dates.day.to_numpy()+1, reset, horizon))


@njit
def decide(view, inputs, params, state, trace, debt, cash, due):
    i = view.row
    _, config, _, clock, frozen = state[:5]
    row = trace[3][i]
    reserve, code, initial = config[:3]
    prev = trace[3][i-1]
    row[TARGET] = prev[TARGET] if i else initial
    if params[4]:
        if i:
            row[TARGET], row[RESET] = frozen[i-1]
    elif i and clock[i,2]:
        net, funds = prev[NET], prev[ASSETS]-debt
        row[RESET] = 1.
        if 8 <= code <= 11:
            row[TARGET] = periodic(code, net, funds)
        elif 4 <= code <= 7:
            row[TARGET] = funding.target(config, net, funds, prev[PENDING], clock[i,3],
                                         inputs[2][i], params, 1350000 if code == 7 else 1e15)
    held = np.sum(np.rint(view.positions[:6]*inputs[1][i])*inputs[0][i,:,0])
    accrued = row[BANK_INT]+row[BROKER_INT]-row[BANK_PAID]-row[BROKER_PAID]
    basis = max(0., held+cash-debt-accrued)
    liquid = min(basis,max(0.,cash-accrued))
    row[LIMIT] = reserve if reserve == 700000 else min(reserve,np.floor(.9*basis+.1*liquid))
    row[BUY_CAP] = reserve if reserve == 700000 else min(reserve,np.floor(.9*basis))
    row[EFFECTIVE] = row[TARGET]
    if i and prev[REDUCE] > .005:
        row[EFFECTIVE] = min(row[TARGET], prev[EFFECTIVE])
    row[REDUCE] = max(0., debt-row[EFFECTIVE])
    return held, basis


@njit
def plan(view, inputs, params, state, trace, orders):
    i = view.row
    bars, units, targets, claims = inputs
    rights, config, _, clock, _ = state[:5]
    flows, book = trace[2], trace[3]
    reserve = config[0]
    debt = flows[i-1,2] if i else 0.
    cash = max(0., view.cash - reserve + debt)
    accrue(i, clock, flows, book)
    row = book[i]
    due = row[BANK_DUE]-row[BANK_PAID]+row[BROKER_DUE]-row[BROKER_PAID]
    held, basis = decide(view, inputs, params, state, trace, debt, cash, due)
    if i and book[i-1,DEFER] and np.isnan(targets[i,0]):
        targets[i] = targets[i-1]
        row[RESUME] = 1.
    due = round(due, 2)
    row[FORCE] = 1. if (i > 0 and (row[TARGET] != book[i-1,TARGET] or
                       (row[RESUME] and book[i-1,FORCE]))) else 0.
    # Use the last scheduled weights on non-weekly protection and retry days.
    guard, weights = trace[5], state[5]
    active = state[6][1] > 0
    action = 0.
    cap = 1.
    if active:
        if not np.isnan(targets[i,0]):
            weights[:] = targets[i]
        if i:
            prior = guard[i-1]
            cap, action = prior[p.CAP], prior[p.ACTION]
            if prior[p.LINE] and state[2][0] and not action:
                action = state[2][0]
            if action:
                targets[i] = weights
                row[FORCE] = 1.
            state[2][0] = action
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
    if row[REDUCE] > .005:
        if row[REDUCE] > cash-pay:
            sell_for_payment(view, inputs, params, orders, row[REDUCE]-cash+pay)
        row[DEFER] = 0. if np.isnan(targets[i,0]) else 1.
        allocation.settle(view, claims, rights, 6, orders)
        return
    row[CUT_ORDER] = 1. if action < 0 else 0.
    ceiling = min(row[TARGET], row[BUY_CAP])
    full = max(0.,cash-pay+max(0.,ceiling-debt))
    if active and i:
        ceiling = min(ceiling,guard[i-1,p.CREDIT])
    available = max(0.,cash-pay+max(0.,ceiling-debt))
    original = targets[i].copy()
    if config[1] == 7 and not ceiling and held+available > OWN+BANK:
        targets[i] *= (OWN+BANK)/(held+available)
    if held+available <= 0:
        allocation.settle(view, claims, rights, 6, orders)
        return
    protecting = active and i > 0 and guard[i-1,p.LINE] != 0.
    if protecting:
        # Scale against full M09 buying power, not the already reduced portfolio.
        targets[i] *= cap * (held+full)/(held+available)
    adjusted = SegmentView(i, view.group, view.from_col, view.to_col, available,
                           view.value-view.cash+available, view.positions, view.valuation_prices)
    execution = (params[0],params[1],params[2],params[3],params[4] or bool(row[FORCE]))
    intended = np.zeros(6)
    compare = not protecting and row[TARGET] > ceiling and not np.isnan(original[0])
    if compare:
        # Size the same order without the ceiling, never post it to the ledger.
        extra = row[TARGET]-max(debt,ceiling)
        preview = SegmentView(i,view.group,view.from_col,view.to_col,available+extra,
                              adjusted.value+extra,view.positions,view.valuation_prices)
        allocation.trade(preview, inputs, execution, state, trace, orders)
        for j in range(6):
            if orders[0][j] and orders[1][j]==1:
                intended[j] = orders[2][j]
            orders[0][j], orders[1][j], orders[2][j] = False, 0, 0.
        trace[0][i] = 0
    allocation.trade(adjusted, inputs, execution, state, trace, orders)
    if protecting:
        state[2][0] = 0.
        for j in range(6):
            if trace[0][i,j] == 3:
                if trace[1][i,j] > targets[i,j]:
                    state[2][0] = -1.
                elif action > 0 and not state[2][0]:
                    state[2][0] = action
            if action < 0 or (ceiling == 0 and debt > 0):
                if orders[1][j] == 1:
                    orders[0][j] = False
    targets[i] = original
    if reserve > 700000:
        # Recheck collateral after slippage and fees, before submitting buys.
        enabled, side, size, price, fees, lot, _, _ = orders
        cost = 0.
        for j in range(6):
            if enabled[j]:
                cost += fees[j]+size[j]*abs(price[j]-bars[i,j,0]*units[i,j])
        row[BUY_CAP] = min(reserve,max(0.,np.floor(.9*(basis-cost))))
        sales = 0.
        for j in range(6):
            if enabled[j] and side[j] == -1:
                sales += size[j]*price[j]-fees[j]
        budget = cash-pay+max(0.,sales-debt)
        after_sales = max(0.,debt-sales)
        budget += max(0.,min(ceiling,row[BUY_CAP])-after_sales)
        for j in range(6):
            if enabled[j] and side[j] == 1:
                while size[j] > 0 and size[j]*price[j]+fees[j] > budget:
                    row[LIMITED] = 1.
                    size[j] = max(0.,size[j]-lot[j])
                    if size[j] < lot[j]/2:
                        enabled[j] = False
                        break
                    fees[j] = allocation.charges(size[j]*price[j],params[0],params[1],j==params[3],False)
                if enabled[j]:
                    budget -= size[j]*price[j]+fees[j]
    if compare:
        for j in range(6):
            if intended[j] > 0 and (not orders[0][j] or orders[1][j]!=1 or orders[2][j]<intended[j]):
                row[LIMITED] = 1.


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
    paid = max(paid,min(row[REDUCE],max(0.,view.cash-reserve+debt)))
    row[REDUCE] = max(0.,row[REDUCE]-paid)
    drawn = max(0., reserve-debt+paid-view.cash)
    if drawn < 1e-7:
        drawn = 0.
    if drawn > flow[1]+.005:
        raise ValueError("borrowing without purchase")
    if drawn and debt-paid+drawn > min(row[TARGET],row[BUY_CAP])+.005:
        raise ValueError("draw exceeds limit")
    flow[2:5] = debt-paid+drawn, paid, drawn
    flow[5:11] = view.positions[:6]*inputs[1][i]
    bank = min(row[PAYMENT], row[BANK_DUE]-row[BANK_PAID])
    row[BANK_PAID] = round(row[BANK_PAID]+bank, 2)
    row[BROKER_PAID] = round(row[BROKER_PAID]+row[PAYMENT]-bank, 2)
    row[CASH] = view.cash-reserve+flow[2]
    row[ASSETS] = view.value-reserve+flow[2]
    row[PENDING] = max(0.,row[ASSETS]-row[CASH]-np.sum(flow[5:11]*inputs[0][i,:,1]))
    # Accrual at this close includes today's actual end-of-day principal.
    row[BANK_INT] = round(BANK*RATE*(state[3][i,0]+1)/365,2)
    row[BROKER_INT] = round((row[DAYS]+flow[2])*RATE/365,2)
    row[NET] = (view.value-reserve-BANK - (row[BANK_INT]-row[BANK_PAID])
                - (row[BROKER_INT]-row[BROKER_PAID]))
    if state[6][1]:
        if not i or not trace[5][i-1,p.LINE]:
            state[2][0] = 0.
        flow[11] = row[NET]+row[BANK_INT]+row[BROKER_INT]+1000000.
        exhausted = row[CASH] < 100*np.min(inputs[0][i,:,0]) + params[1]
        held = np.any(view.positions[:6]>0)
        clock = trace[5]
        shadow = state[7]
        if state[6][FIRST_ONLY] >= 2:
            p.ma_close(i, clock, trace[2], shadow, state[6], held, bool(state[2][0]))
            return
        if state[6][6]:
            # Keep the real exit clock independent of cap rollbacks on rejected buys.
            start = clock[i-1,EXIT_INDEX] if i else -1.
            streak = clock[i-1,STREAK] if i else 0.
            if flow[1] > 0:
                start, streak = -1., 0.
            elif i and not held and clock[i-1,p.CAP] == 0 and np.any(trace[2][i-1,5:11]>0):
                start, streak = i, 0.
            elif start >= 0:
                streak = streak+1 if shadow[i,3] else 0.
            if start >= 0 and streak < state[6][6]:
                shadow[i,2] = 0.
        p.decide(i,clock,trace[2],shadow[:,:3],state[6][:6],held,
                 exhausted, bool(state[2][0]) or bool(row[DEFER]), state[6][FIRST_ONLY])
        if state[6][6]:
            clock[i,EXIT_INDEX], clock[i,STREAK] = start, streak


def execute(m, config, params, fill, shadow=None, guard_policy=None):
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
    days = m.dates
    clock = calendar(m, config[1])
    frozen = np.zeros((len(days),2))
    targets = m.targets.copy()
    if params[4]:
        base = execute(m, config, (*params[:4],False), fill)
        frozen[:] = base["book"][:,[TARGET,RESET]]
        active = base["decision"][:-1,0] > 1
        targets[:] = np.nan
        targets[1:][active] = base["targets"][:-1][active]
    policy = np.zeros(8)
    if shadow is None:
        shadow = np.zeros((len(days),3))
    else:
        if len(guard_policy) == 6:
            policy[FIRST_ONLY] = 3. if guard_policy[5] else 2.
        if len(guard_policy) == 1:
            rule, line = p.FIRST_CUT[guard_policy[0]]
            policy[FIRST_ONLY] = 1.
            guard_policy = (rule, line, 0, 0)
        # Two values are the original five-case request format.
        rule, line, wait, defer = (6, 8, *guard_policy) if len(guard_policy) == 2 else guard_policy[:4]
        if len(guard_policy)==5:
            if (rule not in (2,6) or line!=8 or wait or defer or guard_policy[4] not in (10,20)):
                raise ValueError("invalid confirmation")
            policy[6] = guard_policy[4]
            shadow = shadow.copy()
        if (not policy[FIRST_ONLY] and rule not in range(1, 7) or line not in range(5, 9)
                or wait not in (0, 20) or defer not in (0, 20)):
            raise ValueError("invalid continuous protection policy")
        policy[:6] = (700000,rule,line/100,wait,defer,1500000)
    program = OrderProgram("guard", plan, fill, close, (bars,units,targets,claims), params,
                           (np.zeros(len(claims)),config,np.zeros(1),clock,frozen,np.zeros(6),policy,shadow),
                           dict(decision=np.zeros_like(targets,dtype=int), current=np.zeros_like(targets),
                                flows=np.zeros((len(days),14)), book=np.zeros((len(days),24)), targets=targets,
                                protection=np.zeros((len(days),18))), orders)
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


def scheme(key):
    return ord(key)-64


def reference_value(day):
    return day["equity"] + day["bank_interest"] + day["broker_interest"] + 1000000


def account(m, key, facility, params, fill, shadow=None, guard_policy=None):
    if facility not in ("fixed","capacity"):
        raise ValueError("invalid facility")
    reserve = 700000 if facility=="fixed" else 1350000
    if key.startswith("fixed-") and key[6:].isdigit() and int(key[6:]) <= reserve:
        code, initial = 0, int(key[6:])
    elif len(key)==1 and key in "ABCDEFGHIJKL":
        code = scheme(key)
        initial = {"A":0,"C":700000,"E":0,"G":0,"L":reserve}.get(key,350000)
    else:
        raise ValueError("invalid continuous policy")
    config = np.array([reserve,code,initial,0,0,0,code-3,initial,OWN,BANK,RATE,RATE])
    trace = execute(m, config, params, fill, shadow, guard_policy)
    exited = False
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
                          reset=bool(row[RESET]), purchase_limit=row[BUY_CAP],
                          remaining=max(0.,row[BUY_CAP]-flow[2]), frozen=bool(flow[2]>row[BUY_CAP]),
                          scheduled=bool(not np.isnan(trace["targets"][i,0])), effective=row[EFFECTIVE],
                          constrained=bool(row[LIMITED]), reduction_due=row[REDUCE],
                          reason="blocked" if row[REDUCE]>.005 or row[SPECIAL] else
                          "cap" if row[LIMITED] else "lot_or_skip" if row[TARGET]>flow[2] else None,
                          rejected=int(np.sum(trace["decision"][i]==3)),
                          ratio=(row[ASSETS]-pending)/owed if owed>.005 else None))
        if shadow is not None:
            if len(guard_policy)==1:
                daily[-1]["cut_order"] = bool(row[CUT_ORDER])
            signal = trace["protection"][i]
            daily[-1]["guard"] = dict(cap=signal[p.CAP], credit=signal[p.CREDIT],
                action=int(signal[p.ACTION]), peak=signal[p.PEAK], value=flow[11],
                flat=int(signal[p.FLAT]), cash_done=int(signal[p.DONE]), trend=bool(shadow[i,2]),
                reference=shadow[i,0], waiting=bool(signal[p.LINE]))
            exited = exited or signal[EXIT_INDEX] >= 0
            if len(guard_policy)==5 and exited:
                daily[-1]["guard"].update(exit_index=int(signal[EXIT_INDEX]), streak=int(signal[STREAK]),
                                          above=bool(shadow[i,3]), confirmation=guard_policy[4])
    ratios = [d["ratio"] for d in daily if d["ratio"] is not None]
    def touch(level):
        return next((d["day"] for d in daily if d["ratio"] is not None and d["ratio"]<=level),None)
    return dict(kind="M09-continuous/1", daily=daily, symbols=m.symbols,
                summary=dict(min_ratio=min(ratios,default=None), warning=touch(1.5), risk=touch(1.3),
                             constrained=sum(d["constrained"] for d in daily), net=daily[-1]["equity"], liquidation=liquidation(m,params,daily[-1])))
