"""Weekly financing caps. The shared ledger remains the only source of fills."""
import numpy as np
from numba import njit
import allocation
from scripts.research.local_quant_research.contracts import SegmentView


LIMIT, INITIAL, OWN, BANK, BANK_RATE, BROKER_RATE = 0, 7, 8, 9, 10, 11
CODE = 6
CEILING = 700000
BLOCKED, ROUNDING = 1, 2
REASONS = {0: None, BLOCKED: "blocked", ROUNDING: "rounding"}


@njit
def target(config, net, funds, pending, remaining, weights, params, ceiling=CEILING):
    code, own = config[CODE], config[OWN]
    profit = net - own
    if code == 1:
        amount = 2.3 * net - funds
    elif code == 2:
        amount = 5 * profit
    elif code == 3:
        amount = 350000. + 5 * profit
    else:
        # A joint shock includes the current holdings, not just the loan.
        low, high = 0, ceiling
        rate, minimum, slip, stock, _ = params
        while low < high:
            b = (low + high + 1) // 2
            exposure = max(0., funds - pending) + b
            exit_cost = exposure * slip
            for j in range(6):
                value = exposure * weights[j] * (1-slip)
                if value > 0:
                    exit_cost += allocation.charges(value, rate, minimum, j == stock, True)
            if profit >= exit_cost + .08 * exposure + (config[BANK]*config[BANK_RATE] + b*config[BROKER_RATE]) * remaining / 365:
                low = b
            else:
                high = b-1
        amount = float(low)
    return min(float(ceiling), max(0., np.floor(amount+1e-8)))


@njit
def prepare(view, inputs, params, state, trace, orders):
    i = view.row
    bars, units, targets, claims = inputs
    limit, initial = state[1][LIMIT], state[1][INITIAL]
    debt = initial if not i else trace[2][i-1, 2]
    retry = state[2][0] > 0
    if params[4]:
        desired = state[4][i, 1]
    else:
        desired = initial if not i else trace[3][i-1, 0]
    scheduled = not np.isnan(targets[i, 0])
    if retry:
        desired = min(desired, trace[4][i-1, 1])
    if scheduled:
        state[5][:] = targets[i]
    elif retry:
        targets[i] = state[5]
    trace[4][i] = 1., desired, 1. if scheduled else 0.
    trace[5][i] = targets[i]
    state[2][0] = 0
    # Exclude unused credit and cash earmarked for repayment from buying power.
    available = max(0., view.cash - limit + desired)
    held = np.sum(view.positions[:6] * units[i] * bars[i, :, 0])
    total = max(0., held + view.cash - limit + desired)
    if state[1][CODE] == 4 and desired == 0:
        total = min(total, state[1][5])
    if held + available > 0:
        targets[i] *= total / (held + available)
    adjusted = SegmentView(i, view.group, view.from_col, view.to_col, available,
                           view.value - view.cash + available, view.positions, view.valuation_prices)
    force = retry or debt > desired or (scheduled and i > 0 and desired != trace[4][i-1, 1])
    # Post entitlements once, but do not size trades against unsettled claims.
    allocation.settle(view, claims, state[0], 6, orders)
    trade_inputs = (bars, units, targets, claims[:0])
    allocation.trade(adjusted, trade_inputs, (params[0], params[1], params[2], params[3], params[4] or force),
                     state, trace, orders)
    for j in range(6):
        if orders[1][j] == 1 and (debt > desired or retry):
            orders[0][j] = False
        if trace[0][i, j] == 3 and trace[1][i, j] > targets[i, j]:
            state[2][0] = 1

    if debt > desired and (scheduled or retry) and not state[2][0]:
        if cover_tail(view, inputs, params, orders, limit - desired - view.cash) > .005:
            state[2][0] = 1


@njit
def cover_tail(view, inputs, params, orders, due, tolerance=.005):
    # Rounding all six sales down can leave a repayable balance indefinitely.
    bars, units, _, _ = inputs
    rate, minimum, slip, stock, _ = params
    enabled, side, size, price, fees, lot, partial, priority = orders
    i = view.row
    for j in range(6):
        if enabled[j] and side[j] == -1:
            due -= size[j] * price[j] - fees[j]
    for j in np.argsort(bars[i, :, 0]):
        if due <= tolerance:
            break
        opening = bars[i, j, 0]
        if bars[i, j, 2] or opening <= bars[i, j, 4]:
            continue
        px = opening * (1-slip)
        held = round(view.positions[j] * units[i, j])
        qty = round(size[j] * units[i, j]) if enabled[j] and side[j] == -1 else 0
        previous = qty * px - (fees[j] if qty else 0.)
        while qty + 100 <= held and due > tolerance:
            qty += 100
            fee = allocation.charges(qty * px, rate, minimum, stock == j, True)
            due -= qty*px - fee - previous
            previous = qty*px - fee
            enabled[j], side[j], size[j] = True, -1, qty / units[i, j]
            price[j], fees[j], lot[j], priority[j] = px * units[i, j], fee, 100/units[i, j], 0
    return due


@njit
def close(i, inputs, params, state, trace):
    clock = state[9]
    config = state[1]
    flow = trace[2][i]
    book = trace[3][i]
    book[0] = trace[4][i, 1]
    if flow[2] <= book[0]+.005:
        state[2][0] = 0
    else:
        book[2] = BLOCKED if state[2][0] else ROUNDING
        state[2][0] = 1
    book[1] = 0. if not i else trace[3][i-1, 1] + trace[2][i-1, 2] * (clock[i]-clock[i-1])
    if not params[4] and i+1 < len(clock)-1 and not np.isnan(state[8][i+1, 0]):
        funds = flow[11] - config[LIMIT]
        held = np.sum(flow[5:11] * inputs[0][i, :, 1])
        pending = max(0., flow[11] - flow[12] - held)
        net = (funds - config[BANK] - round(config[BANK]*config[BANK_RATE]*clock[i]/365, 2)
               - round(book[1]*config[BROKER_RATE]/365, 2))
        book[0] = target(config, net, funds, pending, clock[-1]-clock[i], state[8][i+1], params)
