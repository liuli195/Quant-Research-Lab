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
    accounts = request["m09"] == "accounts"
    fields = {"m09", "snapshot", "start", "until"}
    if accounts:
        fields.update(("ordinary", "limits"))
    if set(request) != fields or request["m09"] not in ("signals", "accounts"):
        raise ValueError("invalid m09 request")
    market = guard_engine.history(request["snapshot"], request["start"], request["until"])
    rows = list(observations(market))
    if accounts:
        return execute(market, rows, request["ordinary"], request["limits"])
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


def execute(market, rows, ordinary, limits):
    """Use vectorbt's flexible order callback for multiple funding legs per symbol."""
    from scripts.research.local_quant_research.vectorbt_runtime import vbt, nb, OrderStatus
    book = m09.Accounts(ordinary, limits)
    events = {}
    for j, rec, ex, pay, amount in market.claims:
        payment = str(market.dates[int(pay)].date()) if pay < len(rows) else "9999-12-31"
        events.setdefault(int(rec), []).append((int(j), str(market.dates[int(ex)].date()),
                                                   payment, float(amount)))
    units = market.units

    def order(c):
        i = c.i
        row = rows[i]
        if not c.call_idx:
            split = units[i]/units[i-1] if i else np.ones(6)
            book.begin(row["day"], split)
            row["plan"] = m09.plan(book, market.bars[i].tolist(), row["scheduled"])
            row["orders"] = []
        orders = row["plan"]["orders"]
        if c.call_idx >= len(orders):
            return -1, nb.NoOrder
        leg = orders[c.call_idx]
        j = leg["j"]
        return j + 6*leg["owner"], nb.order_nb(
            size=leg["qty"]/units[i,j], price=leg["price"]*units[i,j],
            fixed_fees=leg["fee"], allow_partial=False, raise_reject=True)

    def fill(c):
        row = rows[c.i]
        leg = row["plan"]["orders"][len(row["orders"])]
        if c.order_result.status != OrderStatus.Filled:
            raise ValueError("unfilled simulated order")
        book.fill(leg)
        row["orders"].append(leg)

    def close(c):
        i = c.i
        if not np.allclose(c.last_position.reshape(2,6)*units[i], book.pos, atol=.0001, rtol=0):
            raise ValueError("position mismatch")
        rows[i]["account"] = book.finish(market.bars[i,:,1].tolist(), rows[i], events.get(i, []))

        next_row = rows[i+1] if i+1 < len(rows) else None
        rows[i]["quotes"] = market.bars[i].tolist()
        rows[i]["preview"] = (m09.preview(book, rows[i], market.bars[i,:,1].tolist(),
                                          next_row["day"], next_row["scheduled"], units[i+1]/units[i])
                              if next_row else None)

    # Cash and credit are constrained by the virtual subaccounts before order submission.
    vbt.Portfolio.from_order_func(
        np.tile(market.bars[:,:,1]*units, (1,2)), order, flexible=True,
        post_order_func_nb=fill, post_segment_func_nb=close, call_post_segment=True,
        group_by=True, cash_sharing=True, init_cash=np.inf, use_numba=False,
        max_orders=len(rows)*24)
    return dict(kind="M09-accounts/1", daily=rows,
                summary=dict(days=len(rows), equity=rows[-1]["account"]["equity"]))
