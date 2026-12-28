"""Local adapter to the existing M09 market and protected-account replay."""
import numpy as np
import guard_engine
import m09


def observations(market):
    index = m09.Index()
    previous = None
    if market.warm:
        for day, prices, ref, target in zip(market.warm.dates, market.warm.bars,
                                            market.warm.previous, market.warm.targets, strict=True):
            index.step(str(day.date()), ref, prices[:, 0], prices[:, 1],
                       None if np.isnan(target[0]) else target.tolist())
            previous = day
        index.normalize()
    valid = np.concatenate((~market.pauses.any(axis=1), ~market.bars[:, :, 2].any(axis=1)))
    for i, day in enumerate(market.dates):
        target = vol = None
        if i == 0 or not np.isnan(market.targets[i, 0]):
            history = market.prices[:100+i][valid[:100+i]][-100:]
            target, vol = m09.allocation(history)
        new_week = previous is None or previous.to_period("W-FRI") != day.to_period("W-FRI")
        bars = market.bars[i]
        row = index.step(str(day.date()), market.previous[i], bars[:, 0], bars[:, 1],
                         target if new_week else None)
        yield dict(row, scheduled=target, volatility=vol)
        previous = day


def run(request):
    if set(request) != {"m09", "snapshot", "start", "until"} or request["m09"] != "signals":
        raise ValueError("invalid m09 request")
    market = guard_engine.history(request["snapshot"], request["start"], request["until"], True)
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
