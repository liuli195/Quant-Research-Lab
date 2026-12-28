"""Closing decisions for M09. Index 0 in a clock is the actual fill day."""
import numpy as np
from numba import njit

# Only the continuous, first-decline mode selects these policies.
FIRST_CUT = {"A": (2,8), "B": (4,8), "C": (7,8), "D": (8,8), "E": (6,8), "F": (2,5)}

# Closing state, kept in the public daily trace.
(PEAK, CAP, CREDIT, LINE, HIGH, FLAT, DONE, LAST, FLOOR, PREVIOUS,
 REARM, ACTION, READY, RESET, USED, CREDIT_BEFORE) = range(16)


@njit
def allowed(rule, line, loss):
    if loss >= line - 1e-12:
        return 0., line
    if rule in (3, 4) and loss >= line-.01-1e-12:
        return .5, line-.01
    if rule == 7 and loss >= line-.02-1e-12:
        return .5, line-.02
    if rule == 8:
        for step in range(1,5):
            if loss >= line-.005*step-1e-12:
                return step/5., line-.005*step
    if rule == 5:
        for step in range(1, 4):
            if loss >= line-.005*step-1e-12:
                return .25*step, line-.005*step
    if rule == 6 and loss > line-.02:
        return (line-loss)/.02, loss
    return 1., 0.


@njit
def reduce(s, cap, trigger, peak):
    s[CAP], s[LINE], s[HIGH] = cap, trigger, peak
    s[FLAT], s[DONE], s[LAST] = -1, -1, -100
    s[CREDIT], s[FLOOR], s[REARM] = 0., 0., 0.
    s[PREVIOUS], s[CREDIT_BEFORE] = cap, 0.
    s[ACTION], s[USED] = -1, 0


@njit
def ma_close(i, book, flows, index, config, held, pending):
    """Only actual fills change the protection cycle. LINE keeps failed orders live."""
    s = book[i]
    if i:
        s[:] = book[i-1]
    else:
        s[PEAK], s[CAP], s[CREDIT], s[FLAT] = config[5], 1., config[0], -1
    value = flows[i,11]
    s[ACTION] = 0.
    if s[FLAT] >= 0 and flows[i,1] > 0:
        s[PEAK], s[FLAT] = flows[i-1,11], -1
    s[PEAK] = max(s[PEAK], value)
    if s[CAP] == 0.:
        if held or not i:
            return
        if s[FLAT] < 0:
            if not np.any(flows[i-1,5:11] > 0):
                return
            s[FLAT] = i
        if index[i,2] and (config[7] == 2 or
                (i > s[FLAT] and index[i-1,3] and not index[i-1,2])):
            s[CAP], s[CREDIT], s[ACTION] = 1., config[0], 1.
        return
    if s[FLAT] >= 0:
        # A rejected buy is still the same order, not a fresh crossing.
        if not pending:
            s[ACTION] = 1.
        return
    if not pending:
        s[LINE] = 0.
    if held and 1-value/s[PEAK] >= config[2]-1e-12:
        reduce(s, 0., config[2], s[PEAK])


@njit
def decide(i, book, flows, shadow, config, held, exhausted, pending, first_only=False):
    limit, rule, line, wait, defer, initial = config
    s = book[i]
    if i:
        s[:] = book[i-1]
    else:
        s[PEAK], s[CAP], s[CREDIT] = initial, 1., limit
        s[FLAT], s[DONE], s[LAST] = -1, -1, -100
        s[REARM] = 1.
    value = flows[i, 11]
    s[PEAK] = max(s[PEAK], value)
    loss = 1-value/s[PEAK]
    ref, peak, trend = shadow[i]
    s[ACTION], s[READY] = 0., 0.
    s[USED] = s[USED] if pending else 0.
    if not rule:
        return
    cap, trigger = allowed(rule, line, loss)
    if first_only:
        if cap < s[CAP]-1e-10:
            reduce(s, cap, trigger, peak)
        elif s[CAP] == 0 and not held and s[FLAT] < 0 and i and np.any(flows[i-1,5:11]>0):
            s[FLAT] = i
        return
    if cap >= 1.:
        s[REARM] = 1
    # A newly deeper threshold always wins. A prior breach cannot repeatedly
    # stop a cash probe while the actual account is still below its old high.
    if cap < s[CAP]-1e-10 and (s[REARM] or trigger > s[LINE]+1e-10):
        reduce(s, cap, trigger, peak)
        return
    if s[LINE] == 0:
        return
    if s[CAP] == 0 and not held and s[FLAT] < 0:
        s[FLAT] = i
    bought = flows[i, 1] > 0
    if bought and i and book[i-1, USED] > 0:
        s[LAST] = i
    if bought and exhausted and not pending and s[DONE] < 0 and limit > 0 and s[CREDIT] == 0:
        s[DONE], s[RESET] = i, i
    inside = ref >= s[HIGH]*(1-s[LINE])
    if s[FLOOR] and (not inside or value < s[FLOOR]):
        back, credit = s[PREVIOUS], s[CREDIT_BEFORE]
        reduce(s, back, s[LINE], s[HIGH])
        s[CREDIT] = credit
        return
    if loss < s[LINE]-1e-10:
        s[REARM] = 1
    buffer = 0. if rule in (1, 3) else .01
    qualified = trend and ref >= s[HIGH]*(1-s[LINE]+buffer)
    if loss >= s[LINE] or not qualified:
        s[RESET] = i
    if pending or (s[CAP] == 0 and (s[FLAT] < 0 or i-s[FLAT] < wait)):
        return
    if not qualified:
        return
    borrowing = s[DONE] >= 0
    if borrowing:
        if not limit or loss >= s[LINE] or i-s[RESET] < defer:
            return
        if s[CREDIT] > 0 and i-s[LAST] < 20:
            return
    elif i-s[LAST] < 20 or (not held and exhausted):
        return
    if s[CAP] == 1 and (not limit or s[CREDIT] >= limit):
        s[LINE], s[FLOOR], s[REARM] = 0., 0., 1.
        return
    if s[CAP] == 1 and not borrowing:
        return
    s[READY] = 1
    s[PREVIOUS], s[CREDIT_BEFORE] = s[CAP], s[CREDIT]
    s[FLOOR] = value
    s[CAP] = min(1., s[CAP]+.25)
    if borrowing:
        s[CREDIT] = min(limit, s[CREDIT]+limit*.25)
    s[USED] = 1
    s[ACTION] = 2 if borrowing else 1

@njit
def delayed_order(i, state, trace, targets):
    # Freeze the primary intent, but hold back its release until real fills
    # allow it. Weekly orders cannot override a held recovery instruction.
    frozen, queue = state[4], state[7]
    incoming = frozen[i]
    if incoming[2] < 0:
        queue[0] = -1
        limited = incoming.copy()
        if i:
            last = trace[4][i-1]
            limited[0] = min(last[0], incoming[0])
            limited[1] = min(last[1], incoming[1])
            if incoming[0] > 0:
                targets[i] *= limited[0]/incoming[0]
            if limited[0] == last[0] and limited[1] == last[1]:
                limited[2] = 0.
        return limited
    if not i:
        return incoming
    prev = trace[3][i-1]
    last = trace[4][i-1]
    if incoming[2] > 0 and queue[0] < 0:
        queue[0] = i
    if queue[0] < 0:
        if incoming[0] > last[0] or incoming[1] > last[1]:
            targets[i] = np.nan
            return np.array([last[0], last[1], 0.])
        return incoming
    idx = int(queue[0])
    desired = frozen[idx]
    finance = desired[2] == 2
    blocked = state[2][0] > 0 or (last[0] == 0 and (prev[FLAT] < 0 or i-1-prev[FLAT] < state[1][3]))
    if finance:
        blocked = blocked or prev[DONE] < 0 or i-1-prev[RESET] < state[1][4] or prev[READY] == 0
    if not finance or last[1] > 0:
        blocked = blocked or i-1-prev[LAST] < 20
    if blocked:
        targets[i] = np.nan
        return np.array([last[0], last[1], 0.])
    targets[i] = state[8][idx]
    queue[0] = -1
    for k in range(idx+1, i+1):
        if frozen[k, 2] > 0:
            queue[0] = k
            break
    return desired


@njit
def delayed_clock(i, state, trace, exhausted, held):
    s = trace[3][i]
    cap, credit, action = trace[4][i]
    flow = trace[2][i]
    if not i:
        s[FLAT], s[DONE], s[LAST], s[PEAK] = -1, -1, -100, state[1][5]
    else:
        s[:] = trace[3][i-1]
    s[PEAK] = max(s[PEAK], flow[11])
    s[CAP], s[CREDIT], s[ACTION] = cap, credit, action
    if action < 0:
        s[FLAT], s[DONE], s[LAST] = -1, -1, -100
        s[LINE], s[HIGH] = state[6][i-2, LINE], state[6][i-2, HIGH]
    if cap == 0 and not held and s[FLAT] < 0:
        s[FLAT] = i
    restoring = action > 0 or (s[USED] > 0 and action == 0)
    s[USED] = 1 if restoring and state[2][0] else 0
    if flow[1] > 0 and restoring:
        s[LAST] = i
        if exhausted and credit == 0 and state[1][0] and s[DONE] < 0 and not state[2][0]:
            s[DONE], s[RESET] = i, i
    ref, _, trend = state[3][i]
    buffer = 0. if state[1][1] in (1, 3) else .01
    s[READY] = 1. if (trend > 0 and ref >= s[HIGH]*(1-s[LINE]+buffer)
                     and 1-flow[11]/s[PEAK] < s[LINE]) else 0.
    if not s[READY]:
        s[RESET] = i
