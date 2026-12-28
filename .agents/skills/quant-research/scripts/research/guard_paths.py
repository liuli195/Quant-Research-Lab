"""Joint daily blocks of economic returns, rebased to synthetic ex-action-free prices."""
from dataclasses import replace
import hashlib
import numpy as np


def onset(n,length,period):
    return (5,(n-length)//2,n-length-1)[period]


def shock(returns, gaps, path):
    family = path["family"]
    if family == "normal":
        return
    length = {"slow":120, "fast":20, "locked":3, "repeat":90, "late":60}.get(family, 60)
    length = path.get("duration",length)
    start = onset(len(returns),length,path["period"])
    if start < 1 or start+length > len(returns):
        raise ValueError("short stress year")
    cols = np.roll(np.arange(6), -path["rotation"])
    rows = slice(start, start+length)
    r = returns[rows]

    def move(section, total, selected=cols):
        section[:, selected] = np.log1p(total)/len(section)

    def bounce(section,total):
        if "rhythm" not in path:
            move(section,total)
            return
        mid = len(section)//2
        section[:mid] = np.log1p(total)*path["rhythm"]/mid
        section[mid:] = np.log1p(total)*(1-path["rhythm"])/(len(section)-mid)

    if family in ("fast", "slow", "two", "three"):
        move(r, -.30, cols[:{"two":2,"three":3}.get(family,1)])
    elif family == "all":
        move(r,path.get("loss",-.20))
    elif family == "stocks_bond":
        move(r, -.30, [2,3,5])
        move(r, -.15, [1])
    elif family == "drift":
        move(r,path.get("loss",-.12))
    elif family == "locked":
        r[:] = np.log(.9)
        gaps[rows] = np.log(.9)
    elif family in ("rebound", "false"):
        move(r[:10], -.16)
        bounce(r[10:25], .20 if family == "rebound" else .12)
        if family == "false":
            move(r[25:], -.25)
    elif family == "repeat":
        for offset in (0,30,60):
            move(r[offset:offset+10], -.12)
            bounce(r[offset+10:offset+30], .14)
    elif family == "late":
        r[:50] = 0
        move(r[50:],path.get("loss",-.20))
    else:
        raise ValueError("unknown stress family")


def synthetic(m, path, strategy):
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
    # Keep the destination calendar for entitlements. Sample market moves and
    # their quote limits jointly, then reapply splits and ex-dividend bases.
    bounds = raw[:,:,3:5] / m.previous[ix,:,None]
    if not np.isfinite(bounds).all() or (bounds[:,:,1] <= 0).any():
        raise ValueError("bad price limits")
    pause = raw[:,:,2].astype(bool) | m.bars[:,:,2].astype(bool)
    ratios = np.vstack((np.ones(6), m.units[1:] / m.units[:-1]))
    dividends = np.zeros_like(growth)
    for j, _, ex, _, amount in m.claims:
        if 0 <= ex < n:
            dividends[int(ex), int(j)] += amount
    bars = np.empty_like(m.bars)
    prices = m.prices.copy()
    for i in range(n):
        base = m.previous[0] if i == 0 else bars[i-1,:,1]/ratios[i] - dividends[i]
        lo, hi = base*bounds[i,:,1], base*bounds[i,:,0]
        opening = np.clip(base*np.exp(gaps[i]), lo, hi)
        closing = np.clip(base*np.exp(growth[i]), lo, hi)
        opening[raw[i,:,0] == raw[i,:,4]] = lo[raw[i,:,0] == raw[i,:,4]]
        opening[raw[i,:,0] == raw[i,:,3]] = hi[raw[i,:,0] == raw[i,:,3]]
        if path["family"] == "locked":
            locked = onset(n,3,path["period"])
            if locked <= i < locked+3:
                opening = closing = lo
        opening = np.where(pause[i], base, opening)
        closing = np.where(pause[i], base, closing)
        bars[i] = np.stack((opening, closing, pause[i], hi, lo), axis=1)
        prices[100+i] = prices[99+i] * closing/base
    targets = strategy.weekly(m.calendar, prices, np.vstack((m.pauses, pause)).astype(bool))
    return replace(m, bars=bars, targets=targets, prices=prices)


def batch(request, strategy):
    if request.get("multiyear"):
        from .continuous_batch import worker
        return worker(request,strategy)
    market = strategy.market(request["snapshot"], request["start"])
    results = {}
    for path in request["paths"]:
        m = synthetic(market, path, strategy)
        daily_prices = m.bars[:,:,1]
        if not np.isfinite(m.bars).all() or np.min(daily_prices) <= 0:
            raise ValueError("non-finite prices")
        if path["family"] != "history" and (np.any(m.bars[:,:,:2] < m.bars[:,:,4:5]-1e-8)
                or np.any(m.bars[:,:,:2] > m.bars[:,:,3:4]+1e-8)):
            raise ValueError("invalid synthetic limits")
        draw = daily_prices/np.maximum.accumulate(daily_prices, axis=0)-1
        limits = np.sum(np.any(m.bars[:,:,0] <= m.bars[:,:,4], axis=1))
        refs, rows = {}, {}
        cases = request["cases"]
        if path == request["paths"][0]:
            cases = {**cases, **request.get("preflight", {})}
        for key, (broker, *policy) in cases.items():
            cost = request["cost"]
            if policy[0] and broker not in refs:
                refs[broker] = strategy.reference(m, broker, cost)
            scheme = key if request.get("funding") and key in ("D", "E", "F", "G") else None
            funding = key if key.startswith("fixed-") else scheme
            if request.get("funding") and key in ("A", "B", "C") and "baseline" not in request:
                funding = f"fixed-{broker}"
            result = strategy.account(m, broker, cost, tuple(policy), refs.get(broker), funding=funding)
            days = result["daily"]
            nav = np.array([500000.] + [d["equity"] for d in days])
            risk = np.array([800000.+broker] + [d["reference"] for d in days])
            drawdown = 1 - risk/np.maximum.accumulate(risk)
            exits = [i for i,d in enumerate(days) if d["flat_day"] == i]
            def first(predicate):
                return next((i for i,d in enumerate(days) if predicate(d)), None)
            # Difference in trading P&L while fully out, including a missed rebound.
            missed = 0.
            if exits:
                baseline = refs[broker][:,0]
                for i in exits:
                    end = next((j for j in range(i+1,len(days)) if days[j]["held"] > 0), len(days))
                    missed += max(0., baseline[end-1] - baseline[i])
            episodes = []
            for begin, end in zip(exits, exits[1:]+[len(days)]):
                def event(test):
                    return next((t for t in range(begin,end) if test(days[t])), None)
                complete = event(lambda d: d["cap"] == 1 and d["held"] >= d["reference"]*.98)
                dates = dict(exit=begin, ready=event(lambda d: d["action"] == 1),
                             cash=event(lambda d: d["bought"] > 0),
                             done=event(lambda d: d["cash_done"]),
                             loan_ready=event(lambda d: d["action"] == 2),
                             loan=event(lambda d: d["cash_done"] and d["drawn"] > 0),
                             restored=complete)
                episodes.append(dict(dates={k:days[t]["day"] if t is not None else None
                                            for k,t in dates.items() if broker or k not in ("done","loan_ready","loan")},
                                     sessions=complete-begin if complete is not None else None,
                                     until=days[end-1]["day"], next_exit=end < len(days)))
            rows[key] = dict(result["summary"], episodes=episodes, cutoff=str(m.end.date()),
                             missed=missed, drawdown=float(drawdown.max()),
                             own_loss=float(np.max(1-nav/np.maximum.accumulate(nav))),
                             exits=len(exits), first_exit=exits[0] if exits else None,
                             first_cut=first(lambda d: d["action"] < 0),
                             ready=first(lambda d: d["action"] == 1),
                             cash=first(lambda d: d["flat_day"] >= 0 and d["held"] > 0),
                             done=first(lambda d: d["cash_done"]),
                             finance=first(lambda d: d["cash_done"] and d["drawn"] > 0),
                             restored=first(lambda d: d["flat_day"] >= 0 and d["cap"] == 1 and
                                            d["held"] >= d["reference"]*.98))
            if funding:
                from datetime import date
                durations = [(date.fromisoformat(d["through"]) - date.fromisoformat(d["day"])).days
                             for d in days]
                if request["start"] == "2024-01-02" and path["family"] == "history" and cost == "normal":
                    # Stop at the end of the calibration year, even across a holiday.
                    stop = date(2025, 1, 1)
                    prefix = []
                    for d in days:
                        day = date.fromisoformat(d["day"])
                        if day >= stop:
                            break
                        end = min(stop, date.fromisoformat(d["through"]))
                        prefix.append([day.isoformat(), (end-day).days, d["broker"]])
                    rows[key]["calibration"] = prefix
                rows[key].update(
                    debt_days=sum(d["broker"]*n for d,n in zip(days, durations)),
                    peak_broker=max(d["broker"] for d in days),
                    average_held=float(np.mean([d["held"] for d in days])),
                    borrowed=broker + sum(d["drawn"] for d in days),
                    repaid=sum(d["repaid"] for d in days),
                    draws=int(broker > 0) + sum(1 for d in days if d["drawn"] > .005),
                    repayments=sum(1 for d in days if d["repaid"] > .005))
        results[str(path["seed"])] = dict(path=path, rows=rows, valid=True, limits=int(limits), worst=float(draw.min()),
                                         prices=hashlib.sha256(b"".join(a.tobytes() for a in (m.bars,m.units,m.claims,m.targets))).hexdigest())
        if request.get("detail"):
            return dict(result, evidence=results[str(path["seed"])])
    return dict(results=results)
