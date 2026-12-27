"""Closing decisions for M09. Index 0 in a clock is the actual fill day."""
import numpy as np
from numba import njit

# Closing state, kept in the public daily trace.
(PEAK, CAP, CREDIT, LINE, HIGH, FLAT, DONE, LAST, FLOOR, PREVIOUS,
 REARM, ACTION, READY, RESET, USED, CREDIT_BEFORE) = range(16)


@njit
def allowed(rule, line, loss):
    if loss >= line - 1e-12:
        return 0., line
    if rule in (3, 4) and loss >= line-.01-1e-12:
        return .5, line-.01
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
    s[ACTION] = -1


@njit
def decide(i, book, flows, shadow, config, held, exhausted, pending):
    limit, rule, line, wait, defer = config
    s = book[i]
    if i:
        s[:] = book[i-1]
    else:
        s[PEAK], s[CAP], s[CREDIT] = 800000+limit, 1., limit
        s[FLAT], s[DONE], s[LAST] = -1, -1, -100
        s[REARM] = 1.
    value = flows[i, 11]
    s[PEAK] = max(s[PEAK], value)
    loss = 1-value/s[PEAK]
    ref, peak, trend = shadow[i]
    s[ACTION], s[READY], s[USED] = 0., 0., 0.
    if not rule:
        return
    cap, trigger = allowed(rule, line, loss)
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
    if bought and i and book[i-1, ACTION] > 0:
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
    if pending or (s[CAP] == 0 and (s[FLAT] < 0 or i-s[FLAT] < wait)):
        return
    buffer = 0. if rule in (1, 3) else .01
    if not trend or ref < s[HIGH]*(1-s[LINE]+buffer):
        s[RESET] = i
        return
    borrowing = s[DONE] >= 0
    if borrowing:
        if not limit or loss >= line or i-s[RESET] < defer:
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
    s[ACTION] = 2 if borrowing else 1
