"""Local adapter to the existing M09 market and protected-account replay."""
import numpy as np
from types import SimpleNamespace
from scripts.project_paths import project_root
from scripts.research.market_data.query import open_snapshot
from scripts.research.local_quant_research.fund_actions import fund_prices

guard_engine = SimpleNamespace(project_root=project_root, open_snapshot=open_snapshot, fund_prices=fund_prices)
import m09


def check_dividend(event, prior, quote):
    deduction = m09.ex_adjustment(event.security, event.effective_date, event.cash_per_share,
                                   event.announcement_date, event.source_event_id)
    if deduction != event.cash_per_share and (
            event.source != "issuer" or event.source_record_sha256 !=
            "61fc608260693f603d4f3507dc47a1e535768958adcacb1b71ac5b4543202a7a"
            or prior != 22.4 or quote.high_limit != 23.74 or quote.low_limit != 19.42):
        raise ValueError("600900.XSHG 2023-07-21 公告或涨跌停价不符")
    return deduction


def selected_market(request, cfg):
    from types import SimpleNamespace
    import pandas as pd

    source = request["snapshot"]
    data = guard_engine.open_snapshot(source, root=guard_engine.project_root()/".local/market-data")
    days = sorted({str(r["date"]) for r in data.rows})
    start, stop = days.index(request["start"]), days.index(request["until"])+1
    releases = request.get("releases", [])
    m09.validate_releases(releases)
    # Delay the first purchase until there is evidence for a prior close plan.
    if start:
        while start < stop:
            known, evidence = m09.calendar_view(days,releases,days[start-1],False)
            if len(known)>start:
                break
            start += 1
        if start == stop:
            raise ValueError("missing published calendar for first plan")
    if stop <= start:
        raise ValueError("empty interval")
    view = SimpleNamespace(rows=[r for r in data.rows if r["security"] in cfg.codes],
                           corporate_actions=data.corporate_actions)
    stocks = {code for code,item in zip(cfg.codes,cfg.items) if item["kind"] == "stock"}
    if not start:
        raise ValueError("insufficient M09 history")
    bars, prices, units, claims = guard_engine.fund_prices(view, cfg.codes, days, start-1, stocks=stocks,
                                                            ex_adjustment=check_dividend)
    announcements = {}
    for event in view.corporate_actions:
        if event["event_type"] == "split" and event["status"] == "active" and event["security"] in cfg.codes:
            effective = str(event["effective_date"])
            announcements.setdefault(effective, {})[event["security"]] = (
                str(event["announcement_date"]), float(event["split_ratio"]))
    units = units[1:]
    claims = claims[claims[:,1]>0]
    claims[:,1:4] -= 1
    raw = pd.DataFrame([dict(r) for r in view.rows])
    raw.date = raw.date.astype(str)
    refs = raw.pivot(index="date",columns="security",values="pre_close").loc[days,list(cfg.codes)]
    history = np.flatnonzero(~bars[:start,:,2].any(axis=1))
    if len(history) < cfg.warm:
        raise ValueError("insufficient M09 history")
    history = history[:cfg.warm]
    dates = pd.DatetimeIndex(days)
    index = m09.Index(cfg)
    rows = []
    amended = {}
    for i in range(int(history[cfg.warm-1])+1, stop):
        if i == start:
            index.normalize()
        weekly = dates[i-1].to_period("W-FRI") != dates[i].to_period("W-FRI")
        target = vol = risk = None
        if weekly or i == start or index.weights is None:
            target,vol,risk = m09.allocation(prices[history[-cfg.warm:]], cfg)
        row = index.step(days[i], refs.iloc[i].to_numpy(), bars[i,:,0], bars[i,:,1],
                         target if weekly or index.weights is None else None)
        if i >= start:
            rows.append(dict(row, scheduled=target, volatility=vol, portfolio_vol=risk))
        if not bars[i,:,2].any():
            history = np.append(history,i)
        if start<=i<stop:
            known,_ = m09.calendar_view(days,releases,days[i],False)
            if len(known)>i+1 and (i+1==stop or known[i+1]!=days[i+1]):
                expected = pd.Timestamp(known[i+1]).to_period("W-FRI")
                amended[days[i]] = (m09.allocation(prices[history[-cfg.warm:]],cfg)[0]
                                    if expected!=dates[i].to_period("W-FRI") else None)
    return SimpleNamespace(dates=dates[start:stop], bars=bars[start:stop], units=units[:stop-start],
                           claims=claims[claims[:,1]<stop-start], calendar=days, releases=releases, amended=amended, start=start,
                           announcements=announcements, prior=bars[start-1,:,1]), rows


def observations(market, view):
    import guard_engine
    index = m09.Index()
    previous = None
    # The original market object keeps only 100 calendar rows before entry.
    days = sorted({str(r["date"]) for r in view.rows})
    start = days.index(str(market.dates[0].date()))
    full, prices, _, _ = guard_engine.fund_prices(view, m09.SYMBOLS, days, start)
    valid = ~full[:, :, 2].any(axis=1)
    warm_start = int(np.flatnonzero(valid[:start])[99]) + 1
    if warm_start < start:
        warm = guard_engine.history_from_view(view, days[warm_start], days[start])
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
    if accounts and "releases" in request:
        fields.add("releases")
    if accounts and request.get("jq_fill_precision") is True:
        fields.add("jq_fill_precision")
    if accounts and "scenario" in request:
        fields.add("scenario")
    if set(request) != fields or request["m09"] not in ("signals", "accounts"):
        raise ValueError("invalid m09 request")
    if accounts:
        cfg = m09.Settings(request.get("scenario"))
        market, rows = selected_market(request, cfg)
        market.jq_fill_precision = request.get("jq_fill_precision", False)
        return execute(market, rows, request["ordinary"], request["limits"], cfg)
    import guard_engine
    view = guard_engine.open_snapshot(request["snapshot"], root=guard_engine.project_root() / ".local/market-data")
    market = guard_engine.history_from_view(view, request["start"], request["until"])
    rows = list(observations(market, view))
    # Cross-check the portable state machine against the original continuous ledger.
    signals = np.zeros((len(rows), 4))
    for i, row in enumerate(rows):
        signals[i, 0] = row["value"]
        if row["ma100"] is not None:
            signals[i, 2:] = (row["ma40"] > row["ma100"], 1.)
    reference = guard_engine.MODULE.protected(market, signals, (2, 8, 0, 0, 0, True))
    protection = m09.Protection(initial=1500000.)
    for row, day in zip(rows, reference["daily"], strict=True):
        guard = day["guard"]
        action = protection.check(guard["value"], any(day["shares"]), row)
        if not np.isclose(guard["peak"], protection.peak, atol=.0001, rtol=0):
            raise ValueError("protection peak mismatch")
        if guard["action"] and action != ("exit" if guard["action"] < 0 else "restore"):
            raise ValueError("protection action mismatch")
        row.update(action=action, peak=protection.peak, protection_value=guard["value"])
    return dict(kind="M09-signals/1", daily=rows, summary=dict(days=len(rows)))


class _Execution:
    """Fixed handlers for the shared cash engine, with state private to a single run."""

    def __init__(self, market, rows, book, events, cfg):
        self.market = market
        self.rows = rows
        self.book = book
        self.events = events
        self.cfg = cfg
        self.submitted = None

    def order(self, i, call_idx):
        from scripts.research.local_quant_research.contracts import CashOrder, CashAdjustment
        book, cfg, market = self.book, self.cfg, self.market
        units = market.units
        row = self.rows[i]
        if not call_idx:
            split = units[i]/units[i-1] if i else np.ones(cfg.n)
            row["previous_paid"] = book.paid[1]
            if hasattr(market,"releases"):
                row["open_calendar"] = book.use_calendar(market.calendar,market.releases,row["day"],True)
            book.begin(row["day"], split)
            row["plan"] = m09.plan(book, market.bars[i].tolist(), row["scheduled"])
            row["orders"] = []
            row["rejected"] = []
        orders = row["plan"]["orders"]
        index = call_idx+len(row.get("skipped",[]))
        while index < len(orders):
            leg = orders[index]
            if row["rejected"] and not m09.independent_sale(book, orders, leg):
                issue = "prior_shortfall"
            elif leg["qty"] > 0 and cfg.data["project_id"] == "strategy-004":
                issue = m09.funding_issue(book, market.bars[i,:,0], leg)
            else:
                issue = None
            if not issue:
                break
            row.setdefault("unsubmitted", []).append(dict(index=index, reason=issue,
                cash=book.cash[leg["owner"]], fee=leg["fee"]))
            row.setdefault("skipped",[]).append(index)
            row["rejected"].append(orders[index]["symbol"])
            index += 1
        if index == len(orders):
            # This column only settles distributions and interest.
            copy = m09.deepcopy(book)
            delta = sum(x[2] for x in copy.settle(row["day"])) - (copy.paid[1]-row["previous_paid"])
            if abs(delta) > 1e-9:
                return CashAdjustment(delta)
        if index >= len(orders):
            return None
        self.submitted = leg = orders[index]
        j = leg["j"]
        col = j + cfg.n*leg["owner"]
        extra = m09.extra_rate(j,leg["qty"]<0,cfg)
        price = leg["price"]
        if getattr(market, "jq_fill_precision", False):
            # Experimental. No half-tick observations in the 294 historical fills.
            from decimal import Decimal, ROUND_HALF_EVEN
            tick = Decimal(".01" if cfg.items[j]["kind"] == "stock" else ".001")
            price = float(Decimal(str(price)).quantize(tick, rounding=ROUND_HALF_EVEN))
        return CashOrder(col,leg["qty"]/units[i,j],price*units[i,j],
                                     cfg.Commission,cfg.Minimum,extra)

    def fill(self, i, size, price, fees, rejection):
        row = self.rows[i]
        leg = self.submitted.copy()
        if rejection is not None:
            row["rejected"].append(leg["symbol"])
            row["rejection"] = rejection
            return
        unit = self.market.units[i,leg["j"]]
        qty = int(round(size*unit)) * (1 if leg["qty"] > 0 else -1)
        if qty != leg["qty"]:
            row["rejected"].append(leg["symbol"])
            row["partial"] = True
        leg.update(qty=qty,amount=m09.trade_amount(qty,price/unit),price=price/unit,fee=fees)
        self.book.fill(leg)
        row["orders"].append(leg)

    def close(self, i, positions, cash, value):
        book, cfg, market = self.book, self.cfg, self.market
        units, rows = market.units, self.rows
        if not np.allclose(positions.reshape(2,cfg.n)*units[i], book.pos, atol=.0001, rtol=0):
            raise ValueError("position mismatch")
        reserve = cfg.FacilityLimit-book.debt()
        pending = sum(x[2] for x in book.rights if x[0] > rows[i]["day"])
        ledger = value-reserve+pending
        m09.reconcile_recovery(book,rows[i]["plan"],rows[i]["rejected"])
        if hasattr(market,"releases"):
            rows[i]["calendar"] = book.use_calendar(market.calendar,market.releases,rows[i]["day"],False)
        rows[i]["account"] = book.finish(market.bars[i,:,1].tolist(), rows[i], self.events.get(i, []), ledger)
        if abs(sum(book.cash)-(cash-reserve)) > .005:
            raise ValueError("cash mismatch")

        next_row = rows[i+1] if i+1 < len(rows) else None
        if hasattr(market,"releases"):
            day = rows[i]["day"]
            tomorrow = market.start+i+1
            if len(book.calendar)<=tomorrow:
                rows[i]["calendar_warning"] = "missing next session"
                next_row = None
            elif not next_row or book.calendar[tomorrow]!=next_row["day"]:
                next_row = dict(day=book.calendar[tomorrow], scheduled=market.amended[day])
        rows[i]["quotes"] = market.bars[i].tolist()
        rows[i]["preview"] = (m09.preview(book, rows[i], market.bars[i,:,1].tolist(),
                                          next_row["day"], next_row["scheduled"], preview_splits(market,cfg,rows[i]["day"],next_row["day"]))
                              if next_row else None)


def preview_splits(market, cfg, day, target):
    return m09.announced_splits(cfg.codes, target, day, getattr(market,"announcements",{}))


def execute(market, rows, ordinary, limits, cfg):
    """Use vectorbt's flexible order callback for multiple funding legs per symbol."""
    from scripts.research.local_quant_research.contracts import execute_shared_cash
    book = m09.Accounts(ordinary, limits, cfg, market.calendar)
    events = {}
    for j, rec, ex, pay, amount in market.claims:
        payment = market.calendar[market.start+int(pay)] if market.start+pay < len(market.calendar) else "9999-12-31"
        events.setdefault(int(rec), []).append((int(j), market.calendar[market.start+int(ex)],
                                                   payment, float(amount)))
    units = market.units
    prior = market.calendar[market.start-1]
    if hasattr(market,"releases"):
        rows[0]["initial_calendar"] = book.use_calendar(market.calendar,market.releases,prior,False)
    first = book.calendar[market.start]
    rows[0]["initial"] = m09.preview(book, dict(day=prior), market.prior, first,
                                     rows[0]["scheduled"], preview_splits(market,cfg,prior,first))

    handlers = _Execution(market, rows, book, events, cfg)
    # Cash and credit are constrained by the virtual subaccounts before order submission.
    execute_shared_cash(np.tile(market.bars[:,:,1]*units,(1,2)),cfg.cash+cfg.FacilityLimit,
                        len(rows)*(cfg.n*5+1),handlers.order,handlers.fill,handlers.close)
    return dict(kind="M09-accounts/4", config=cfg.data, parameters=cfg.describe(), daily=rows,
                summary=summary(rows,cfg,market.calendar))


def summary(rows, cfg, calendar):
    from collections import Counter
    from datetime import date

    from scripts.quant_analysis.unified_analysis import calculate_return_metrics

    daily = [r["account"] for r in rows]
    values = np.array([1.] + [d["performance_value"] for d in daily])
    metrics = calculate_return_metrics(values[1:] / values[:-1] - 1)
    drawdown = -metrics["max_drawdown"]
    equity = np.array([cfg.Own]+[d["equity"] for d in daily])
    nav = np.array([1.]+[d["protection_value"] for d in daily])
    debt = [d["debt"] for d in daily]
    span = (date.fromisoformat(rows[-1]["day"])-date.fromisoformat(rows[0]["day"])).days+1
    def performance_fields(account):
        return {key:account[key] for key in ("gross_value","performance_value","gross_annualized","net_annualized","annualized_gap_pp")}

    annualized = daily[-1]["net_annualized"]
    annual = {}
    start = calendar.index(rows[0]["day"])
    after = start + len(rows)
    partial = {calendar[start-1][:4]} if start else {rows[0]["day"][:4]}
    partial.add(calendar[after][:4] if after < len(calendar) else rows[-1]["day"][:4])
    for i, (row,d) in enumerate(zip(rows,daily)):
        year = row["day"][:4]
        if year not in annual:
            year_base, gross_base = values[i], nav[i]
        annual[year] = dict(day=row["day"], equity=d["equity"], preserved=bool(d["equity"]>=cfg.Own),
                            net_return=d["performance_value"]/year_base-1,
                            gross_return=d["gross_value"]/gross_base-1,
                            partial=year in partial,**performance_fields(d))
    return dict(days=len(rows),start=rows[0]["day"],end=rows[-1]["day"],equity=float(equity[-1]),
                gross_return=float(nav[-1]-1), **performance_fields(daily[-1]),
                net_profit=float(equity[-1]-cfg.Own), net_return=float(values[-1]-1), annualized=annualized,
                max_drawdown=drawdown, volatility_days=252, risk_free_rate=0.,
                annualized_volatility=metrics["annualized_volatility"] if len(rows)>1 else None,
                sharpe=metrics["sharpe"], sortino=metrics["sortino"] if len(rows)>1 else None,
                calmar=annualized/drawdown if annualized is not None and drawdown else None,
                own_net_return=float(equity[-1]/cfg.Own-1),
                own_annualized=float((equity[-1]/cfg.Own)**(365/span)-1) if span>=365 else None,
                equity_drawdown=float(max(1-equity/np.maximum.accumulate(equity))),
                nav_drawdown=float(max(1-nav/np.maximum.accumulate(nav))),annual=annual,
                financing_peak=max(debt),financing_average=sum(debt)/len(debt),
                above_700000=sum(d>700000 for d in debt),interest=daily[-1]["interest"],
                fees=sum(o["fee"] for r in rows for o in r["orders"]),
                alerts=dict(Counter(d["alert"] for d in daily if d["alert"])),
                unused=dict(Counter(r["plan"]["unspent"] for r in rows if "unspent" in r["plan"])),
                exit_signals=sum(d["action"]=="exit" and (not i or daily[i-1]["action"]!="exit")
                          for i,d in enumerate(daily)))
