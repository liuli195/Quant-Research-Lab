import numpy as np


def prepare_orders(view, inputs, params, state, trace, orders):
    targets, opens, paused = inputs
    threshold, rate = params
    decisions, current, values = trace
    row = view.row
    if np.isnan(targets[row, 0]):
        return
    cash = view.cash
    equity = cash + np.sum(view.positions * opens[row])
    enabled, side, size, price, fees, lot, partial, priority = orders
    for j in range(len(view.positions)):
        held = view.positions[j]
        px = opens[row, j]
        weight = targets[row, j]
        current[row, j] = held * px / equity
        values[row, j] = equity * weight
        if weight == 0 and held == 0:
            decisions[row, j] = 1
        elif abs(weight - current[row, j]) < threshold:
            decisions[row, j] = 2
        elif paused[row, j]:
            decisions[row, j] = 3
        else:
            # Target shares truncate first, then trade whole lots towards zero.
            delta = int((int(equity * weight / px) - held) / 100) * 100
            if delta > 0:
                delta = min(delta, int(cash / px / 100) * 100)
            if delta == 0:
                decisions[row, j] = 4
                continue
            decisions[row, j] = 5
            enabled[j] = True
            side[j] = 1 if delta > 0 else -1
            size[j] = abs(delta)
            price[j] = px
            fees[j] = size[j] * px * rate
            lot[j] = 100.
            partial[j] = False
            priority[j] = j
            cash -= delta * px + fees[j]
            # A simultaneous sale may settle a commission shortfall. Do not
            # increase the buy budget or change the order of strategy decisions.
            if cash < 0:
                priority[j] = len(view.positions) + j
    if cash < 0:
        raise ValueError("insufficient batch cash")


def check_fill(event, inputs, params, state, trace, orders):
    if event.status != 1:
        raise ValueError("unfilled instruction")
