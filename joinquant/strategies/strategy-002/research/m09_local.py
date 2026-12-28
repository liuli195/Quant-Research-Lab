"""Local adapter to the existing M09 market and protected-account replay."""
import numpy as np
import guard_engine
import m09


def observations(market):
    index = m09.Index()
    previous = None
    # The original market object keeps only 100 calendar rows before entry.
    view = guard_engine.open_snapshot(market.source, root=guard_engine.project_root() / ".local/market-data")
    days = sorted({str(r["date"]) for r in view.rows})
    start = days.index(str(market.dates[0].date()))
    full, prices, _, _ = guard_engine.fund_prices(view, m09.SYMBOLS, days, start)
    valid = ~full[:, :, 2].any(axis=1)
    warm_start = int(np.flatnonzero(valid[:start])[99]) + 1
    if warm_start < start:
        warm = guard_engine.history(market.source, days[warm_start], days[start])
        for i, day in enumerate(warm.dates[:-1]):
            target = warm.targets[i]
            index.step(str(day.date()), warm.previous[i], warm.bars[i, :, 0], warm.bars[i, :, 1],
                       None if np.isnan(target[0]) else target.tolist())
            previous = day
        index.normalize()
    for i, day in enumerate(market.dates):
        target = vol = risk = None
        if i == 0 or not np.isnan(market.targets[i, 0]):
            history = prices[:start+i][valid[:start+i]][-100:]
            target, vol, risk = m09.allocation(history)
        new_week = previous is None or previous.to_period("W-FRI") != day.to_period("W-FRI")
        bars = market.bars[i]
        row = index.step(str(day.date()), market.previous[i], bars[:, 0], bars[:, 1],
                         target if new_week else None)
        yield dict(row, scheduled=target, volatility=vol, portfolio_vol=risk)
        previous = day


def run(request):
    if set(request) != {"m09", "snapshot", "start", "until"} or request["m09"] != "signals":
        raise ValueError("invalid m09 request")
    market = guard_engine.history(request["snapshot"], request["start"], request["until"])
    rows = list(observations(market))
    # Cross-check the portable state machine against the original continuous ledger.
    signals = np.zeros((len(rows), 4))
    for i, row in enumerate(rows):
        signals[i, 0] = row["value"]
        if row["ma100"] is not None:
            signals[i, 2:] = (row["ma40"] > row["ma100"], 1.)
    reference = guard_engine.MODULE.protected(market, signals, (2, 8, 0, 0, 0, True))
    protection = m09.Protection()
    for row, day in zip(rows, reference["daily"], strict=True):
        guard = day["guard"]
        action = protection.check(guard["value"], any(day["shares"]), row)
        if not np.isclose(guard["peak"], protection.peak, atol=.0001, rtol=0):
            raise ValueError("protection peak mismatch")
        if guard["action"] and action != ("exit" if guard["action"] < 0 else "restore"):
            raise ValueError("protection action mismatch")
        row.update(action=action, peak=protection.peak, protection_value=guard["value"])
    return dict(kind="M09-signals/1", daily=rows, summary=dict(days=len(rows)))
