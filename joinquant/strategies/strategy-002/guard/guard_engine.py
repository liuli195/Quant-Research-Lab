"""M09 financing diagnostics on the shared order runtime. All money in yuan."""
from dataclasses import dataclass
import allocation
import funding as dynamic
import continuous
import protection as p
from scripts.research.local_quant_research.contracts import SegmentView
from scripts.research.local_quant_research.ma_contracts import INDEX_WINDOWS, recovery_rule
import numpy as np
import pandas as pd
from numba import njit

from scripts.project_paths import project_root
from scripts.research.market_data.query import open_snapshot
from scripts.research.market_data.allocation_window import MATRIX
from scripts.research.market_data.contracts import ALLOCATION_STOCK
from scripts.research.local_quant_research.contracts import FundLedgerInput, OrderBuffer, OrderProgram
from scripts.research.local_quant_research.fund_actions import fund_prices, lock_rights
from scripts.research.local_quant_research.vectorbt_runtime import run_vectorbt

SYMBOLS = tuple(sorted(MATRIX["M"]))
STOCK = SYMBOLS.index(ALLOCATION_STOCK)
BANK, OWN = 300000, 500000
BANK_RATE, BROKER_RATE = .04, .04


@dataclass
class Market:
    source: str
    dates: pd.DatetimeIndex
    end: pd.Timestamp
    bars: np.ndarray
    units: np.ndarray
    claims: np.ndarray
    targets: np.ndarray
    warm: object = None
    prices: object = None
    calendar: object = None
    previous: object = None
    pauses: object = None
    symbols: tuple = SYMBOLS


def history(snapshot, start, until=None, protected=False):
    view = open_snapshot(snapshot, root=project_root() / ".local/market-data")
    return history_from_view(view, start, until, protected)


def history_from_view(view, start, until=None, protected=False):
    snapshot = view.snapshot_id
    dates = pd.DatetimeIndex(sorted({str(r["date"]) for r in view.rows}))
    end = pd.Timestamp(until) if until else pd.Timestamp(start) + pd.DateOffset(years=1)
    if until and (end not in dates or end <= pd.Timestamp(start)):
        raise ValueError("invalid continuous interval")
    if dates[-1] < end or start not in dates.strftime("%Y-%m-%d"):
        raise ValueError("need a trading start and one complete year")
    first = dates.get_loc(pd.Timestamp(start))
    stop = dates.searchsorted(end, side="right")
    days = dates.strftime("%Y-%m-%d").tolist()
    bars, prices, units, claims = fund_prices(view, SYMBOLS, days, first)
    targets, _ = allocation.schedule(days[:stop], first, prices[:stop], bars[:stop, :, 2], "09", SYMBOLS)
    claims = claims[claims[:, 1] < stop - first]
    warm = None
    if (not until or protected) and first > 100:
        _, _, wu, wc = fund_prices(view, SYMBOLS, days, 100)
        wt, _ = allocation.schedule(days[:first], 100, prices[:first], bars[:first, :, 2], "09", SYMBOLS)
        warm = Market(snapshot, dates[100:first], dates[first], bars[100:first], wu[:first-100],
                      wc[wc[:, 1] < first-100], wt)
    raw = pd.DataFrame([dict(r) for r in view.rows]).pivot(index="date", columns="security", values="pre_close")
    if warm is not None:
        warm.previous = raw.loc[:,list(SYMBOLS)].to_numpy(dtype=float)[100:first]
    return Market(snapshot, dates[first:stop], end, bars[first:stop], units[:stop-first], claims, targets, warm, prices[first-100:stop], days[first-100:stop],
                  raw.loc[:,list(SYMBOLS)].to_numpy(dtype=float)[first:stop], bars[first-100:first,:,2])


def index_segment(m, weights, level, prior=None):
    """Carry closing exposures through the gap before trading at the open."""
    rows = []
    for date, bars, previous, target in zip(m.dates, m.bars, m.previous, m.targets, strict=True):
        opening, close = bars[:, 0], bars[:, 1]
        if any(not np.isfinite(a).all() or (a <= 0).any() for a in (opening, close, previous)):
            raise ValueError("invalid index price")
        if weights is not None:
            gap = weights * (opening / previous)
            level *= gap.sum()
            weights = gap / gap.sum()
        # Account opening forces a target. A warmed index continues the same week.
        scheduled = not np.isnan(target[0]) and (
            prior is None or date.to_period("W-FRI") != prior.to_period("W-FRI"))
        before = weights.tolist() if weights is not None else None
        trade = scheduled and (weights is None or np.abs(weights-target).sum() > .10 + 1e-12)
        if trade:
            weights = target
        opened = weights.tolist()
        moves = weights * (close / opening)
        level *= moves.sum()
        weights = moves / moves.sum()
        rows.append(dict(day=str(date.date()), value=float(level), before=before,
                         target=target.tolist() if scheduled else None, traded=bool(trade),
                         opening=opened, weights=weights.tolist()))
        prior = date
    return rows, weights


def pure_index(m):
    warm, weights = [], None
    if m.warm is not None:
        warm, weights = index_segment(m.warm, None, 1000.)
        scale = 1000. / warm[-1]["value"]
        for row in warm:
            row["value"] *= scale
    daily, _ = index_segment(m, weights, 1000., m.warm.dates[-1] if warm else None)
    add_means(warm, daily, INDEX_WINDOWS)
    return dict(kind="M09-index/1", daily=daily, warm=warm,
                summary=dict(warm=len(warm), days=len(daily), end=daily[-1]["value"]))


def add_means(warm, daily, windows):
    prices = pd.Series([r["value"] for r in warm + daily])
    for window in windows:
        means = prices.rolling(window).mean().iloc[len(warm):]
        for row, value in zip(daily, means, strict=True):
            row[f"ma{window}"] = None if pd.isna(value) else float(value)


def costs(mode):
    return (.0002 if mode == "commission" else .0001, 10. if mode == "commission" else 5.,
            .001 if mode == "slippage" else .0005, STOCK, mode == "delay")


@njit
def place(view, inputs, params, state, trace, orders):
    i = view.row
    if state[1][6]:
        return dynamic.prepare(view, inputs, params, state, trace, orders)
    targets = inputs[2]
    limit = state[1][0]
    cap, credit, action = 1., limit, 0.
    if params[4]:
        cap, credit, action = p.delayed_order(i, state, trace, targets)
    elif i:
        prev = trace[3][i-1]
        cap, credit, action = prev[p.CAP], prev[p.CREDIT], prev[p.ACTION]
    trace[4][i] = cap, credit, action
    retry = i > 0 and state[2][0] == 1
    if not params[4]:
        if not np.isnan(targets[i, 0]):
            state[5][:] = targets[i]
        if retry or action or not np.isnan(targets[i, 0]):
            targets[i] = state[5] * cap
    elif retry and np.isnan(targets[i, 0]):
        targets[i] = trace[5][i-1]
        cap, credit, action = trace[4][i-1]
        trace[4][i] = cap, credit, action
    # Never turn the repaid portion of the facility into spending cash.
    trace[5][i] = targets[i]
    debt = limit if not i else trace[2][i-1, 2]
    blocked = max(0., limit-max(debt, credit))
    adjusted = view
    if blocked > 0:
        held = np.sum(view.positions[:6]*inputs[1][i]*inputs[0][i, :, 0])
        available = max(0., view.cash-blocked)
        if held+available > 0:
            targets[i] *= (held+view.cash)/(held+available)
        adjusted = SegmentView(i, view.group, view.from_col, view.to_col,
                               available, view.value-blocked, view.positions, view.valuation_prices)
    state[2][0] = 0
    allocation.trade(adjusted, inputs, (params[0], params[1], params[2], params[3],
                                   params[4] or retry or action != 0), state, trace, orders)
    for j in range(6):
        if action > 0 and trace[0][i, j] == 3:
            state[2][0] = 1
        if orders[1][j] == 1 and (action < 0 or (credit == 0 and debt > 0)):
            orders[0][j] = False
        if trace[0][i, j] == 3 and trace[1][i, j] > targets[i, j]:
            state[2][0] = 1


@njit
def fill(event, inputs, params, state, trace, orders):
    allocation.check_fill(event, inputs, params, state, trace, orders)
    if event.column < 6 and event.status != 1 and event.side == -1:
        state[2][0] = 1
    if event.column < 6 and event.status == 1:
        cash = event.size * event.price
        opening = inputs[0][event.row, event.column, 0] * inputs[1][event.row, event.column]
        trace[2][event.row, 13] += event.fees + event.size * abs(event.price - opening)
        trace[2][event.row, 0 if event.side == -1 else 1] += cash - event.fees if event.side == -1 else cash + event.fees


@njit
def close_day(view, inputs, params, state, trace, orders):
    lock_rights(view, inputs, params, state, trace, orders)
    i = view.row
    flow = trace[2][i]
    limit = state[1][0]
    debt = state[1][7] if not i else trace[2][i-1, 2]
    # Sales repay first. A new draw can only fund an executed purchase.
    paid = min(debt, max(0., flow[0]))
    if state[1][6]:
        due = max(0., debt - trace[4][i, 1])
        paid = max(paid, min(due, max(0., view.cash - limit + debt)))
    locked = limit - debt + paid
    drawn = max(0., locked - view.cash)
    flow[2] = debt - paid + drawn
    flow[3], flow[4] = paid, drawn
    flow[5:11] = view.positions[:6] * inputs[1][i]
    flow[11] = view.value
    flow[12] = view.cash
    cash = view.cash - limit + flow[2]
    if state[1][6]:
        dynamic.close(i, inputs, params, state, trace)
        return
    exhausted = cash < 100*np.min(inputs[0][i, :, 0]) + params[1]
    if not params[4]:
        p.decide(i, trace[3], trace[2], state[3], state[1][:6], np.any(view.positions[:6] > 0),
                 exhausted, state[2][0] > 0)
    else:
        p.delayed_clock(i, state, trace, exhausted, np.any(view.positions[:6] > 0))


def financing_terms(funding, initial):
    schemes = ("D", "E", "F", "G")
    return (schemes.index(funding)+1, dynamic.CEILING) if funding in schemes else (0, initial)


def execute(m, limit, mode, protection=(0,0,0,0), shadow=None, frozen=None, funding=None):
    initial = limit
    code, limit = financing_terms(funding, initial)
    bars, units, claims = m.bars, m.units, m.claims
    columns = SYMBOLS + tuple(f"claim{k}" for k in range(len(claims)))
    n = len(columns)
    close = np.column_stack((bars[:, :, 1] * units, np.ones((len(bars), len(claims)))))
    for j, claim in enumerate(claims, 6):
        if claim[2] == claim[3]:
            close[:, j] = 0.
    ledger = FundLedgerInput(m.dates.to_numpy(), columns, close, OWN+BANK+limit,
                             np.zeros(n, dtype=int), True, "1D", units)
    buffer = OrderBuffer(*(np.zeros(n, dtype=t) for t in
                           (bool, int, float, float, float, float, bool, int)))
    targets = m.targets.copy() if frozen is None else frozen[0].copy()
    if shadow is None:
        shadow = np.zeros((len(targets), 3))
    rule, line, wait, defer = protection
    decisions = np.zeros((len(targets), 16))
    limits = np.zeros((len(targets), 3))
    frozen_limits, frozen_states = (limits.copy(), decisions.copy()) if frozen is None else frozen[1:]
    program = OrderProgram(
        "guard", place, fill, close_day, (bars, units, targets, claims),
        costs(mode if frozen is not None else ("normal" if mode == "delay" else mode)),
        (np.zeros(len(claims)), np.array([limit, rule, line/100, wait, defer, OWN+BANK+(0 if code else limit),
                                            code, initial, OWN, BANK, BANK_RATE, BROKER_RATE], dtype=float),
         np.zeros(1), shadow, frozen_limits, np.zeros(6), frozen_states, np.array([-1]), targets.copy(),
         np.append((m.dates-m.dates[0]).days.to_numpy(), (m.end-m.dates[0]).days)),
        dict(decision=np.zeros_like(targets, dtype=int), current=np.zeros_like(targets),
             flows=np.zeros((len(targets), 14)), book=decisions, caps=limits, frozen=np.zeros_like(targets)), buffer)
    run = run_vectorbt(ledger, program)
    if mode == "delay" and frozen is None:
        shifted = np.full_like(targets, np.nan)
        active = run.trace["decision"][:-1, 0] > 1
        if code:
            active = (limits[:-1, 2] > 0) & (run.trace["decision"][:-1, 0] != 1)
        shifted[1:][active] = run.trace["frozen"][:-1][active]
        shifted_limits = np.vstack(([1., initial, 0.], limits[:-1]))
        return execute(m, initial, mode, protection, shadow, (shifted, shifted_limits, decisions), funding)
    return run.trace


def reference(m, limit, mode):
    values = execute(m, limit, mode)["flows"][:, 11]
    warm = np.array([])
    if m.warm is not None:
        prev = execute(m.warm, limit, mode)["flows"][:, 11]
        warm = prev * ((OWN + BANK + limit) / prev[-1])
    return trend_reference(warm, values, OWN+BANK+limit)


def trend_reference(warm, values, initial, continuous_clock=False):
    prices = pd.Series(np.concatenate((warm, values)))
    mean = prices.rolling(120).mean()
    trend = ((prices > mean).rolling(10).sum() == 10) & (mean > mean.shift(20))
    columns = [values, np.maximum.accumulate(np.maximum(values, initial)), trend.to_numpy()[-len(values):]]
    if continuous_clock:
        columns.append((prices > mean).to_numpy()[-len(values):])
    return np.column_stack(columns)


def evaluate(m, limit, mode, protection=(0,0,0,0), shadow=None, funding=None):
    if protection[0] and shadow is None:
        shadow = reference(m, limit, mode)
    trace = execute(m, limit, mode, protection, shadow, funding=funding)
    initial = limit
    code, limit = financing_terms(funding, initial)
    daily = []
    debt_days = 0.
    rate, minimum, slip, _, _ = costs(mode)
    for i, day in enumerate(m.dates):
        row = trace["flows"][i]
        debt, paid, drawn = row[2:5]
        locked = limit - debt
        cash = row[12] - locked
        assets = row[11] - locked
        shares = row[5:11]
        held = shares * m.bars[i, :, 1]
        claim = assets - cash - held.sum()
        if min(cash, debt, locked, claim) < -1e-5 or not np.isfinite(row).all():
            raise ValueError("invalid financing balance")
        until = m.dates[i+1] if i+1 < len(m.dates) else m.end
        bank_interest = round(BANK * BANK_RATE * (until-m.dates[0]).days / 365, 2)
        debt_days += debt * (until-day).days
        broker_interest = round(debt_days * BROKER_RATE / 365, 2)
        equity = assets - BANK - debt - bank_interest - broker_interest
        ratio = (assets-claim) / (debt+broker_interest) if debt+broker_interest else None
        s = trace["book"][i]
        daily.append(dict(bought=row[1], action=int(s[p.ACTION]), cap=float(trace["caps"][i, 0]),
                          cash_done=bool(s[p.DONE] >= 0), flat_day=int(s[p.FLAT]),
                          day=str(day.date()), through=str(until.date()), assets=assets,
                          cash=max(0., cash), pending=claim, held=held.sum(), shares=shares.tolist(),
                          bank=BANK, broker=debt, repaid=paid, drawn=drawn,
                          bank_interest=bank_interest, broker_interest=broker_interest,
                          equity=equity, ratio=ratio, reference=row[11]))
    exit_cost = sum(value*slip + allocation.charges(value*(1-slip), rate, minimum, j == STOCK, True)
                    for j, value in enumerate(held) if value > .00001)
    blocked = (m.bars[-1, :, 2] > 0) | (m.bars[-1, :, 1] <= m.bars[-1, :, 4])
    failed = bool((blocked & (shares > 0)).any() or claim > .005)
    first = lambda level: next((d["day"] for d in daily if d["ratio"] is not None and d["ratio"] <= level), None)
    risk = first(1.3)
    available = max(0., cash + sum(
        value*(1-slip) - allocation.charges(value*(1-slip), rate, minimum, j == STOCK, True)
        for j, value in enumerate(held) if value > .00001 and not blocked[j]))
    broker_due, bank_due = debt + broker_interest, BANK + bank_interest
    broker_paid = min(available, broker_due)
    bank_paid = min(available - broker_paid, bank_due)
    unpaid = round(float(bank_due + broker_due - bank_paid - broker_paid), 2)
    settlement = dict(broker_due=broker_due, bank_due=bank_due, broker_paid=broker_paid,
                      bank_paid=bank_paid, unpaid=unpaid, liquid=available)
    net = round(float(equity - exit_cost), 2)
    summary = dict(equity=equity, net=net, exit_cost=exit_cost, blocked=failed,
                   bank_interest=bank_interest, broker_interest=broker_interest,
                   warning=first(1.5), risk=risk, settlement=settlement,
                   success=bool(net >= OWN and not failed and not unpaid))
    if funding:
        settled_cost = sum(value*slip + allocation.charges(value*(1-slip), rate, minimum, j == STOCK, True)
                           for j, value in enumerate(held) if value > .00001 and not blocked[j])
        summary["trading_cost"] = float(trace["flows"][:, 13].sum() + settled_cost)
        summary["blocked_exit_estimate"] = float(exit_cost - settled_cost)
        summary.update(blocked_sale=bool((blocked & (shares > 0)).any()), pending_claim=bool(claim > .005))
        settlement.update(bank_unpaid=round(bank_due-bank_paid, 2),
                          broker_unpaid=round(broker_due-broker_paid, 2))
        for i, d in enumerate(daily):
            if code:
                d.update(flat_day=-1, cash_done=False)
            d.update(target=float(trace["caps"][i, 1]), sold=float(trace["flows"][i, 0]),
                     excess=float(max(0., d["broker"] - trace["caps"][i, 1])),
                     scheduled=bool(trace["caps"][i, 2]))
            d["reference"] -= limit - initial
            d["excess_reason"] = dynamic.REASONS[int(trace["book"][i, 2])] if code else None
    return dict(kind="M09-year/1", snapshot=m.source, start=daily[0]["day"], broker=initial,
                cost=mode, symbols=SYMBOLS, daily=daily, summary=summary,
                **(dict(funding=funding, limit=limit) if funding else {}))

class Financing(allocation.Allocation):
    descriptor = allocation.StrategyDescriptor("strategy-002", "guard/1", ("guard",), {"frequency": "1d"})

    market = staticmethod(history)
    reference = staticmethod(reference)
    account = staticmethod(evaluate)

    def continuous(self, market, key, facility, mode):
        return continuous.account(market,key,facility,costs(mode),fill)

    def weekly(self, days, prices, paused):
        return allocation.schedule(days, 100, prices, paused, "09", SYMBOLS)[0]

    def shadow(self, market, base):
        def values(result):
            return np.array([continuous.reference_value(d) for d in result["daily"]])
        warm = np.array([])
        if market.warm is not None:
            previous = values(self.continuous(market.warm, "C", "capacity", "normal"))
            warm = previous * (1500000 / previous[-1])
        return trend_reference(warm, values(base), 1500000, continuous_clock=True)

    def protected(self, market, shadow, policy):
        return continuous.account(market,"C","capacity",costs("normal"),fill,shadow,policy)

    def index(self, market):
        return pure_index(market)

    def restore(self, market, index, case):
        short, long, cross = recovery_rule(case)
        extra = sorted({short,long}-{0,*INDEX_WINDOWS})
        if extra:
            index = dict(index,daily=[r.copy() for r in index["daily"]])
            add_means(index["warm"],index["daily"],extra)
        signal = np.zeros((len(index["daily"]),4))
        for i, row in enumerate(index["daily"]):
            left = row[f"ma{short}" if short else "value"]
            right = row[f"ma{long}"]
            signal[i,0] = row["value"]
            if left is not None and right is not None:
                signal[i,2:] = (left > right, 1.)
        result = self.protected(market, signal, (2,8,0,0,0,cross))
        for day, row in zip(result["daily"], index["daily"], strict=True):
            day["index"] = row
        return result

    def diagnostic(self, request):
        if request.get("pure_index"):
            if set(request) != {"pure_index","snapshot","start","until"} or not request["until"]:
                raise ValueError("invalid index request")
            return pure_index(history(request["snapshot"], request["start"], request["until"], True))
        if request.get("examples"):
            return dict(examples={str(n):{k:continuous.periodic(continuous.scheme(k),n,n+BANK)
                                         for k in "HIJ"} for n in (500000,800000)})
        if request.get("until"):
            ma = request.get("ma")
            if "ma" in request and (not ma or
                    set(request)-{"start","until","snapshot","cost","funding","facility","ma","seed"} or
                    (request["funding"],request["facility"],request["cost"]) != ("C","capacity","normal")):
                raise ValueError("invalid ma protection")
            if "guard" in request and (
                (request["funding"],request["facility"],request["cost"]) != ("C","capacity","normal")
                or len(request["guard"]) not in (1, 2, 4, 5)
            ):
                raise ValueError("continuous protection requires capacity:C normal and valid waits")
            m = history(request["snapshot"], request["start"], request["until"], "guard" in request or bool(ma))
            if "guard" in request or ma:
                if "seed" in request:
                    from scripts.research.continuous_paths import END, generate, scenario
                    if request["start"]!="2024-01-02" or request["until"]!=END:
                        raise ValueError("seed needs complete continuous source interval")
                    m = generate(m,scenario(10,request["seed"]),self)
                if ma:
                    return self.restore(m, self.index(m), ma)
                base = self.continuous(m, "C", "capacity", "normal")
                return self.protected(m, self.shadow(m, base), request["guard"])
            return self.continuous(m,request["funding"],request["facility"],request["cost"])
        policy = tuple(request[k] for k in ("rule", "line", "wait", "defer"))
        return evaluate(history(request["snapshot"], request["start"]), request["broker"],
                        request["cost"], policy, funding=request.get("funding"))


MODULE = Financing()
