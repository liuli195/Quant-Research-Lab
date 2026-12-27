"""Joint daily blocks of economic returns, rebased to synthetic ex-action-free prices."""
from dataclasses import replace
import hashlib
import numpy as np
import allocation


def shock(returns, gaps, path):
    family = path["family"]
    if family == "normal":
        return
    length = {"slow":120, "fast":20, "locked":3, "repeat":90, "late":60}.get(family, 60)
    start = (5, (len(returns)-length)//2, len(returns)-length-1)[path["period"]]
    if start < 1 or start+length > len(returns):
        raise ValueError("short stress year")
    cols = np.roll(np.arange(6), -path["rotation"])
    rows = slice(start, start+length)
    r = returns[rows]

    def move(section, total, selected=cols):
        section[:, selected] = np.log1p(total)/len(section)

    if family in ("fast", "slow", "two", "three"):
        move(r, -.30, cols[:{"two":2,"three":3}.get(family,1)])
    elif family == "all":
        move(r, -.20)
    elif family == "stocks_bond":
        move(r, -.30, [2,3,5])
        move(r, -.15, [1])
    elif family == "drift":
        move(r, -.12)
    elif family == "locked":
        r[:] = np.log(.9)
        gaps[rows] = np.log(.9)
    elif family in ("rebound", "false"):
        move(r[:10], -.16)
        move(r[10:25], .20 if family == "rebound" else .12)
        if family == "false":
            move(r[25:], -.25)
    elif family == "repeat":
        for offset in (0,30,60):
            move(r[offset:offset+10], -.12)
            move(r[offset+10:offset+30], .14)
    elif family == "late":
        r[:50] = 0
        move(r[50:], -.20)
    else:
        raise ValueError("unknown stress family")


def synthetic(m, path):
    if path["family"] == "history":
        return m
    if len(m.dates) < 180:
        raise ValueError("incomplete annual source")
    # The same indices drive all six assets, including their overnight gaps.
    rng = np.random.default_rng(path["seed"])
    n = len(m.dates)
    ix = (rng.integers(0, n-9, (int(np.ceil(n/10)),1)) + np.arange(10)).ravel()[:n]
    raw = m.bars[ix]
    growth = np.log(m.prices[100:] / m.prices[99:-1])[ix]
    gaps = growth + np.log(raw[:,:,0]/raw[:,:,1])
    shock(growth, gaps, path)
    start = m.prices[99]
    relative = np.clip(np.exp(growth), .90, 1.10)
    previous = np.vstack((start, start*relative.cumprod(axis=0)[:-1]))
    opening = previous*np.clip(np.exp(gaps), .90, 1.10)
    low, high = previous*.90, previous*1.10
    opening[np.exp(gaps) <= .900000001] = low[np.exp(gaps) <= .900000001]
    bars = np.stack((opening, previous*relative, np.zeros_like(opening), high, low), axis=2)
    prices = np.vstack((m.prices[:100]*(start/m.prices[99]), bars[:,:,1]))
    targets, _ = allocation.schedule(m.calendar, 100, prices, np.zeros_like(prices, dtype=bool),
                                     "09", m.symbols)
    return replace(m, bars=bars, targets=targets, units=np.ones_like(m.units),
                   claims=np.empty((0,5)), prices=prices)


def batch(request, market, reference, evaluate):
    results = {}
    for path in request["paths"]:
        m = synthetic(market, path)
        daily_prices = m.bars[:,:,1]
        if not np.isfinite(m.bars).all() or np.min(daily_prices) <= 0:
            raise ValueError("non-finite prices")
        if path["family"] != "history" and (np.any(m.bars[:,:,:2] < m.bars[:,:,4:5]-1e-8)
                or np.any(m.bars[:,:,:2] > m.bars[:,:,3:4]+1e-8)):
            raise ValueError("invalid synthetic limits")
        draw = daily_prices/np.maximum.accumulate(daily_prices, axis=0)-1
        limits = np.sum(np.any(m.bars[:,:,0] <= m.bars[:,:,4], axis=1))
        refs, rows = {}, {}
        for key, (broker, *policy) in request["cases"].items():
            cost = request["cost"]
            if policy[0] and broker not in refs:
                refs[broker] = reference(m, broker, cost)
            result = evaluate(m, broker, cost, tuple(policy), refs.get(broker))
            if request.get("detail"):
                return result
            days = result["daily"]
            nav = np.array([500000.] + [d["equity"] for d in days])
            risk = np.array([800000.+broker] + [d["reference"] for d in days])
            drawdown = 1 - risk/np.maximum.accumulate(risk)
            exits = [i for i,d in enumerate(days) if d["flat_day"] == i]
            def first(predicate):
                return next((i for i,d in enumerate(days) if predicate(d)), None)
            rows[key] = dict(result["summary"], drawdown=float(drawdown.max()),
                             own_loss=float(np.max(1-nav/np.maximum.accumulate(nav))),
                             exits=len(exits), first_exit=exits[0] if exits else None,
                             first_cut=first(lambda d: d["action"] < 0),
                             ready=first(lambda d: d["action"] == 1),
                             cash=first(lambda d: d["flat_day"] >= 0 and d["held"] > 0),
                             done=first(lambda d: d["cash_done"]),
                             finance=first(lambda d: d["cash_done"] and d["drawn"] > 0),
                             restored=first(lambda d: d["flat_day"] >= 0 and d["cap"] == 1 and
                                            d["held"] >= d["reference"]*.98))
        results[str(path["seed"])] = dict(path=path, rows=rows, valid=True, limits=int(limits), worst=float(draw.min()),
                                         prices=hashlib.sha256(m.bars.tobytes()).hexdigest())
    return dict(results=results)
