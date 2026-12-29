"""Portable M09 rules. Only numpy and the standard library are required."""
from copy import deepcopy
from datetime import date, timedelta

import numpy as np

from m09_config import Settings

DEFAULT = Settings()
SYMBOLS = DEFAULT.codes


def allocation(prices, cfg=DEFAULT):
    prices = np.asarray(prices, dtype=float)
    if prices.shape != (cfg.warm, cfg.n) or not np.isfinite(prices).all() or prices.min() <= 0:
        raise ValueError("need enough valid common closes")
    vol = np.diff(np.log(prices), axis=0)[-cfg.VolWindow:].std(axis=0, ddof=1) * np.sqrt(cfg.AnnualDays)
    inverse = 1 / (vol + 1e-10)
    weights = (inverse / inverse.sum()) ** cfg.Power
    weights /= weights.sum()
    risk = np.std(np.diff(np.log(prices[-cfg.RiskWindow-1:]), axis=0) @ weights, ddof=1) * np.sqrt(cfg.AnnualDays)
    return weights.tolist(), vol.tolist(), float(risk)


def adjust(current, target, cfg=DEFAULT):
    return sum(abs(a-b) for a, b in zip(current, target)) > cfg.RebalanceThreshold + 1e-12


class Index:
    def __init__(self, cfg=DEFAULT):
        self.cfg = cfg
        self.level = 1000.
        self.weights = None
        self.closes = []

    def move(self, relative):
        moved = np.asarray(self.weights) * relative
        self.level *= float(moved.sum())
        self.weights = (moved / moved.sum()).tolist()

    def step(self, day, previous, opening, close, target):
        values = np.asarray([previous, opening, close])
        if not np.isfinite(values).all() or values.min() <= 0:
            raise ValueError("missing index price")
        if self.weights is not None:
            self.move(values[1] / values[0])
        traded = self.weights is None or (target is not None and adjust(self.weights, target, self.cfg))
        if traded:
            self.weights = target
        self.move(values[2] / values[1])
        self.closes = self.closes[1-self.cfg.SlowWindow:] + [self.level]
        row = dict(day=day, value=self.level, weights=self.weights, target=target, traded=traded)
        for n in (self.cfg.FastWindow, self.cfg.SlowWindow):
            row["ma%d" % n] = float(np.mean(self.closes[-n:])) if len(self.closes) >= n else None
        return row

    def normalize(self):
        self.closes = [x * (1000. / self.level) for x in self.closes]
        self.level = 1000.


class Protection:
    """Only fills, never order submission, start a fresh cycle."""
    def __init__(self, cfg=DEFAULT, initial=1.):
        self.cfg = cfg
        self.peak = self.previous = initial
        self.action = "hold"
        self.below = False

    def check(self, value, held, index):
        if self.action == "restore" and held:
            self.below = False
            self.peak = self.previous
            self.action = "hold"
        self.previous = value
        self.peak = max(self.peak, value)
        if held:
            if value <= (1-self.cfg.Drawdown) * self.peak + 1e-12:
                self.action = "exit"
        elif self.action in ("exit", "flat"):
            ready = index["ma%d" % self.cfg.SlowWindow] is not None
            above = ready and index["ma%d" % self.cfg.FastWindow] > index["ma%d" % self.cfg.SlowWindow]
            self.action = "restore" if self.below and above else "flat"
            self.below = ready and not above
        return self.action

ORDINARY, CREDIT = 0, 1
def dot(qty, prices):
    return float(np.dot(qty, prices))


def charge(j, value, sell, cfg=DEFAULT):
    extra = cfg.TransferFee + (cfg.Stamp if sell else 0.) if cfg.items[j]["kind"] == "stock" else 0.
    return max(cfg.Minimum, value * cfg.Commission) + value * extra


def ticket(owner, j, qty, price, method, cfg=DEFAULT):
    value = abs(qty) * price
    return dict(owner=owner, j=j, symbol=cfg.codes[j], qty=qty, method=method,
                price=price, amount=value, fee=charge(j, value, qty < 0, cfg))


class Accounts:
    """Virtual ownership. Real trades are never an input."""
    def __init__(self, ordinary=None, limits=None, cfg=DEFAULT, calendar=()):
        self.calendar = tuple(calendar)
        self.nav = 1.
        self.performance = 1.
        self.previous_interest = 0.
        self.base = cfg.cash
        self.direct = 0.
        self.locked = [0.]*cfg.n
        self.collect = False
        self.cfg = cfg
        ordinary = cfg.Ordinary if ordinary is None else ordinary
        limits = {} if limits is None else limits
        if not isinstance(limits, dict) or set(limits)-{"broker", "frozen", "per_symbol"}:
            raise ValueError("invalid credit limits")
        per = limits.get("per_symbol", {})
        if not isinstance(per, dict) or set(per)-set(cfg.codes):
            raise ValueError("invalid security limits")
        self.ceiling = limits.get("broker", cfg.FacilityLimit)
        self.reserved = limits.get("frozen", cfg.Frozen)
        self.caps = [per.get(code, cap) for code, cap in zip(cfg.codes, cfg.caps)]
        if any(type(x) not in (int,float) or not np.isfinite(x) or x < 0
               for x in self.caps+[self.ceiling,self.reserved]):
            raise ValueError("negative or missing credit limit")
        self.caps = [min(x,y) for x,y in zip(self.caps,cfg.caps)]
        self.registered = []
        if not 0 <= ordinary <= cfg.cash:
            raise ValueError("invalid ordinary balance")
        self.cash = [float(ordinary), cfg.cash - ordinary]
        self.pos = [[0]*cfg.n, [0]*cfg.n]
        self.loans = []
        self.interest = [0., 0.]
        self.paid = [0., 0.]
        self.due = [0., 0.]
        self.last = None
        self.rights = []
        self.guard = Protection(cfg)
        self.weights = None
        self.retry = False
        self.deferred = False
        self.frozen = False

    def __deepcopy__(self, memo):
        # Calendar and validated configuration are immutable during a run.
        memo[id(self.calendar)] = self.calendar
        memo[id(self.cfg)] = self.cfg
        result = object.__new__(type(self))
        result.__dict__ = deepcopy(self.__dict__, memo)
        return result

    def snapshot(self, prices):
        return dict(cash=self.cash[:], positions=deepcopy(self.pos), debt=self.debt(),
                    contracts=deepcopy(self.loans), capacity=self.capacity(prices),
                    ratio=self.ratio(prices), due=self.due[:], paid=self.paid[:],
                    frozen=self.reserved, broker_ceiling=self.ceiling, caps=self.caps[:])

    def quantity(self):
        return [x+y for x,y in zip(*self.pos)]

    def debt(self):
        return sum(x[1] for x in self.loans)

    def assets(self, prices):
        return sum(self.cash) + dot(self.quantity(), prices) + sum(x[2] for x in self.rights)

    def ratio(self, prices):
        owed = self.debt() + self.interest[1] - self.paid[1]
        return (self.cash[1] + dot(self.pos[1], prices))/owed if owed > .005 else None

    def capacity(self, prices, margin_only=False):
        collateral = self.cash[1] + dot(self.pos[1], np.asarray(prices)*self.cfg.haircuts)
        for j, principal, quantity, *_ in self.loans:
            value = prices[j] * quantity
            gain = value - principal
            collateral -= value * self.cfg.haircuts[j]
            collateral += gain * (self.cfg.haircuts[j] if gain > 0 else 1.)
        debt = self.debt() + sum(self.locked)
        margin = collateral - debt*self.cfg.Margin - (self.interest[1] - self.paid[1])
        ratio = self.ratio(prices)
        # Monthly arrears already reduce margin. Keep the maturity block.
        if self.maturing() > .005:
            return 0.
        if self.frozen or (ratio is not None and ratio <= self.cfg.Warning):
            return 0.
        if margin_only:
            return (margin-self.reserved)/self.cfg.Margin
        return max(0., min(self.cfg.FacilityLimit-debt-self.reserved,
                           self.ceiling-debt-self.reserved, (margin-self.reserved)/self.cfg.Margin))

    def available_for(self, j):
        return max(0., self.caps[j]-self.locked[j]-sum(x[1] for x in self.loans if x[0] == j))

    def maturity(self):
        # Roll calendar months first, then consult only the exchange calendar.
        import calendar
        from bisect import bisect_left
        y, m = divmod(self.last.month - 1 + self.cfg.Months, 12)
        y, m = self.last.year + y, m + 1
        day = date(y, m, min(self.last.day, calendar.monthrange(y, m)[1])).isoformat()
        i = bisect_left(self.calendar, day)
        return self.calendar[i] if i < len(self.calendar) else day

    def calendar_gap(self):
        # Outside coverage, contractual dates are tentative, not execution dates.
        return any(not self.calendar or x[3] > self.calendar[-1] for x in self.loans)

    def maturing(self):
        from bisect import bisect_left
        if not self.loans:
            return 0.
        i = bisect_left(self.calendar, self.last.isoformat())
        if self.calendar_gap() and i+self.cfg.LeadDays >= len(self.calendar):
            raise ValueError("insufficient calendar for early repayment")
        cutoff = self.calendar[min(i + self.cfg.LeadDays, len(self.calendar)-1)]
        return sum(x[1]+x[4] for x in self.loans if x[3] <= cutoff)

    def repay(self, j, proceeds, *, ordinary=False):
        near = (self.last + timedelta(days=30)).isoformat()
        if not ordinary and any(x[3] <= near and
                                (not self.calendar or x[3] > self.calendar[-1]) for x in self.loans):
            raise ValueError("insufficient calendar for repayment priority")
        def priority(loan):
            return (0 if loan[3] <= near else 1 if loan[0] == j else 2, loan[3])
        for loan in sorted(self.loans, key=priority):
            if proceeds <= 0:
                break
            if ordinary and loan[0] != j:
                continue
            # Simulation assumption: prorate unsettled interest with principal.
            total = loan[1] + loan[4]
            fraction = min(1., proceeds/total)
            self.due[1] += loan[4]*fraction
            self.paid[1] += loan[4]*fraction
            self.locked[loan[0]] += loan[1]*fraction
            proceeds -= total*fraction
            for field in (1, 2, 4):
                loan[field] *= 1-fraction
        self.loans = [x for x in self.loans if x[1] > 1e-7]
        return max(0., proceeds)

    def mark(self, prices):
        assets = self.assets(prices)
        if self.base <= 0 or assets <= 0:
            raise ValueError("non-positive investment assets")
        self.nav *= assets/self.base
        self.base = assets

    def fill(self, order):
        owner, j, qty = order["owner"], order["j"], order["qty"]
        amount, fee = order["amount"], order["fee"]
        # Mark the old portfolio before each flow. Charge actual execution
        # shortfall once, on the capital deployed for this fill.
        before = self.assets(self.open_prices)
        self.pos[owner][j] += qty
        if qty < 0:
            net = amount-fee
            if owner == CREDIT and net > 0:
                amount_due = min(net, self.due[1]-self.paid[1])
                self.paid[1] += amount_due
                net = self.repay(j, net-amount_due, ordinary=order["method"] == "sell")
            self.cash[owner] += net
            remaining = self.pos[CREDIT][j]
            for loan in self.loans:
                if loan[0] == j:
                    loan[2] = min(loan[2], remaining)
                    remaining -= loan[2]
        elif order["method"] == "finance":
            if not self.cfg.items[j]["finance"] or owner != CREDIT:
                raise ValueError("ineligible loan")
            self.loans.append([j, amount, qty, self.maturity(), 0., self.last.isoformat()])
            self.cash[owner] -= fee
            before += amount
        else:
            self.cash[owner] -= amount + fee
        if min(self.cash) < -.005 or self.pos[owner][j] < 0 or self.debt() > self.cfg.FacilityLimit+.005:
            raise ValueError("invalid settlement")
        self.pay()
        self.nav *= 1 - (fee + qty*(order["price"]-self.open_prices[j]))/before
        self.base = self.assets(self.open_prices)

    def begin(self, day, splits):
        today = date.fromisoformat(day)
        if self.last and today <= self.last:
            raise ValueError("non-increasing day")
        cursor = self.last or today
        cfg = self.cfg
        while cursor < today:
            cursor += timedelta(days=1)
            self.interest[0] += cfg.Bank*cfg.BankRate/cfg.BankDays
            for loan in self.loans:
                charge = loan[1]*cfg.BrokerRate/cfg.BrokerDays
                loan[4] += charge
                self.interest[1] += charge
            if cursor.day == cfg.SettlementDay:
                self.collect = True
        self.last = today
        self.locked = [0.]*cfg.n
        self.rights.extend(right for ex, right in self.registered if ex == day)
        self.registered = [(ex, right) for ex, right in self.registered if ex > day]
        for j, factor in enumerate(splits):
            for positions in self.pos:
                positions[j] = int(round(positions[j]*factor))
            for loan in self.loans:
                if loan[0] == j:
                    loan[2] *= factor

    def pay(self):
        amount = min(max(0., self.cash[CREDIT]), max(0., self.due[1]-self.paid[1]))
        self.cash[CREDIT] -= amount
        self.paid[1] += amount

    def open(self, prices):
        self.open_prices = prices
        self.previous_nav = self.nav
        self.mark(prices)
        self.open_assets = self.base
        if self.collect:
            self.due[1] = self.interest[1]
            for loan in self.loans:
                loan[4] = 0.
            self.collect = False
        self.pay()
        # Bank interest is paid externally. Only credit cash can repay loans.
        available = min(self.maturing(), max(0., self.cash[CREDIT]))
        self.direct = available
        principal = self.debt()
        if available:
            self.cash[CREDIT] += self.repay(None, available)-available
        self.direct_principal = principal-self.debt()
        self.base = self.assets(prices)

    def settle(self, day):
        settled = [x for x in self.rights if x[0] <= day]
        for _, owner, amount in settled:
            self.cash[owner] += amount
        self.rights = [x for x in self.rights if x[0] > day]
        self.pay()
        return settled

    def finish(self, prices, signal, dividends=(), ledger=None):
        for j, ex, pay, per_share in dividends:
            for owner in (0,1):
                self.registered.append((ex, (pay, owner, self.pos[owner][j]*per_share)))
        self.mark(prices)
        settled = self.settle(signal["day"])
        assets = self.assets(prices)
        if ledger is not None:
            if abs(assets-ledger) > .005:
                raise ValueError("portfolio value mismatch")
            assets = ledger
        self.base = assets
        accrued = [self.interest[0]+self.cfg.Bank*self.cfg.BankRate/self.cfg.BankDays,
                   self.interest[1]]
        # Charge only new accruals before opening flows. Actual payment is a
        # balance transfer; the protection index already neutralizes it.
        cost = sum(accrued) - self.previous_interest
        if not 0 <= cost < self.open_assets:
            raise ValueError("invalid performance interest or opening assets")
        self.performance *= (self.nav / self.previous_nav) * (1 - cost / self.open_assets)
        self.previous_interest = sum(accrued)
        equity = assets - self.cfg.Bank - self.debt() - sum(accrued) + self.paid[1]
        if equity <= 0:
            raise ValueError("own capital exhausted: "+signal["day"])
        action = self.guard.check(self.nav, any(self.quantity()), signal)
        ratio = self.ratio(prices)
        self.frozen = ratio is not None and ratio <= self.cfg.Warning
        alert = None if not self.frozen else ("risk" if ratio <= self.cfg.Danger else "warning")
        if self.maturing() > .005:
            alert = "overdue" if any(x[3] <= signal["day"] for x in self.loans) else "maturity"
        return dict(performance_value=self.performance, opening_assets=self.open_assets,
                    dividends=settled, pending=sum(x[2] for x in self.rights), cash=self.cash[:],
                    positions=deepcopy(self.pos), assets=assets, equity=equity,
                    debt=self.debt(), interest=accrued, paid=self.paid[:], due=self.due[:],
                    contracts=deepcopy(self.loans), calendar_incomplete=self.calendar_gap(), maturity_gap=self.maturing(), direct=self.direct,
                    direct_principal=self.direct_principal, direct_interest=self.direct-self.direct_principal,
                    ratio=ratio, alert=alert, releasable=ratio is None or ratio >= self.cfg.Release,
                    transferable=ratio is None or ratio > self.cfg.Transfer, capacity=self.capacity(prices),
                    action=action, peak=self.guard.peak, protection_value=self.nav,
                    drawdown=1-self.nav/self.guard.peak, arrears=self.due[1]-self.paid[1])


def sell(book, j, quantity, price, orders, liquidate=False):
    for owner in ((1,0) if book.debt() else (0,1)):
        lots = min(quantity, book.pos[owner][j])
        if lots:
            method = "repay" if liquidate and owner and book.debt() else "sell"
            order = ticket(owner, j, -lots, price*(1-book.cfg.Slippage), method, book.cfg)
            book.fill(order)
            orders.append(order)
            quantity -= lots


def purchase_order(book):
    return sorted(range(book.cfg.n), key=lambda j: (book.cfg.items[j]["finance"],
                  book.available_for(j)>0, -book.cfg.haircuts[j], j))


def affordable_lots(value, budget, cash, j, cfg, finance=False, slip=0.):
    # max(minimum, rate * amount) gives two simultaneous inequalities.
    extra = cfg.TransferFee if cfg.items[j]["kind"] == "stock" else 0.
    bounds = [(budget-cfg.Minimum)/(value*(1+extra)+slip),
              budget/(value*(1+extra+cfg.Commission)+slip)]
    if finance:
        if cash < cfg.Minimum:
            return 0
        if extra:
            bounds.append((cash-cfg.Minimum)/(value*extra))
        if extra+cfg.Commission:
            bounds.append(cash/(value*(extra+cfg.Commission)))
    return max(0, int(min(bounds)+1e-8))


def purchases(book, prices, needed, orders, diagnostics=None):
    # Reserve cash for the non-margin instrument first, finance the stock last.
    for eligible,owner,method in ((False,0,"ordinary"), (False,1,"collateral"),
                                   (True,0,"ordinary"), (True,1,"collateral"), (True,1,"finance")):
        for j in purchase_order(book):
            if not needed[j] or eligible != book.cfg.items[j]["finance"]:
                continue
            lot = book.cfg.lots[j]
            price = prices[j]*(1+book.cfg.Slippage)
            limit = min(book.capacity(prices), book.available_for(j)) if method == "finance" else book.cash[owner]
            if method == "collateral" and book.capacity(prices) > 0 and book.cfg.items[j]["finance"]:
                # Leave enough cash for commissions on the remaining financed lots.
                reserve = sum(charge(k,p*q*(1+book.cfg.Slippage),False,book.cfg)
                              for k,(p,q) in enumerate(zip(prices,needed)) if q and book.cfg.items[k]["finance"])
                limit = max(0., limit - reserve)
            finance = method == "finance"
            lots = affordable_lots(lot*price, limit, book.cash[owner], j, book.cfg,
                                   finance, lot*(price-prices[j]) if finance else 0.)
            if finance and diagnostics is not None and lots*lot < needed[j]:
                next_qty = (lots+1)*lot
                fee = charge(j, next_qty*price, False, book.cfg)
                if book.cash[owner] < fee and limit >= next_qty*(2*price-prices[j])+fee:
                    diagnostics["fee_cash_shortage"] = True
            qty = min(needed[j], lots*lot, int(limit/(lot*price))*lot)
            while qty:
                order = ticket(owner, j, qty, price, method, book.cfg)
                if method == "finance":
                    cost = order["fee"]
                    if book.cash[owner] < book.cfg.Minimum:
                        break
                    if order["amount"]+cost+qty*(price-prices[j]) > limit:
                        qty -= lot
                        continue
                else:
                    cost = order["fee"]+order["amount"]
                if cost <= book.cash[owner] and (method == "finance" or cost <= limit):
                    book.fill(order)
                    orders.append(order)
                    needed[j] -= qty
                    break
                qty -= lot
    return not any(needed)


def cash_need(book, prices, needed):
    total = 0.
    for j, qty in enumerate(needed):
        if qty and not book.cfg.items[j]["finance"]:
            amount = qty*prices[j]*(1+book.cfg.Slippage)
            total += amount + charge(j, amount, False, book.cfg)
    return total


def margin_bounds(book, prices, needed, group, margin, offset, owed):
    """Necessary conditions only. Never estimate cross-account transfers."""
    cfg = book.cfg
    if book.cash[ORDINARY] or cfg.Margin != 1 or any(o != CREDIT for _,o,_,_ in group):
        return {}
    # N = original buys, X = extra sales repurchased, K = 2*slippage*X + fees.
    # Final margin <= A - (1+s-h)*N - offset - K - sum(a_j * new_loan_j).
    # New loans total at least (1+s)*N - cash + owed + K. Bound their
    # cheaper-than-b financing by the largest possible buy of each symbol.
    s = cfg.Slippage
    need = [p*q for p,q in zip(prices,needed)]
    free = margin-offset-sum((1+s-h)*v for h,v in zip(cfg.haircuts,need))
    base = (1+s)*sum(need)-book.cash[CREDIT]+owed
    rates = [1-(1-h)/(1+s) for h in cfg.haircuts]
    eligible = [j for j,x in enumerate(cfg.items) if x["finance"]]
    max_sale = {j:prices[j]*q for j,_,q,_ in group}
    min_sale = {j:prices[j]*cfg.lots[j] for j in max_sale}
    bounds = {}
    for b in set(rates[j] for j in eligible):
        room = free-b*base-(1+b)*cfg.Commission*(1+s)*sum(need)
        room += sum(max(0., b-rates[j])*(1+s)*need[j] for j in eligible)
        coeff = {j:max(0.,b-rates[j])*(1+s)-(1+b)*(2*s+cfg.Commission*(1+s))
                 for j in max_sale}
        best = {j:c*(max_sale[j] if c>0 else min_sale[j]) for j,c in coeff.items()}
        slack = room+sum(best.values())+.02
        if slack < 0:
            return None
        for j,c in coeff.items():
            lo,hi = bounds.get(j,(1, max_sale[j]/min_sale[j]))
            if c>1e-10:
                lo = max(lo, (best[j]-slack)/(c*min_sale[j]))
            elif c < -1e-10:
                hi = min(hi, (best[j]-slack)/(c*min_sale[j]))
            bounds[j] = lo,hi
    return bounds


def credit_lots_possible(cfg, prices, needed, sequence, group, orders, minimum, funding, credit):
    """Relax the repayment search to a necessary whole-lot credit interval.

    With a single paying account, fix the cash lots of one unchanged buy.
    All other new loans are multiples of their common lot value. Only use
    this shortcut on an exact price grid and a narrow funding interval.
    """
    from math import gcd, floor
    s, c = cfg.Slippage, cfg.Commission
    rate = 2*(s+c)
    sold = {j for j,_,_,_ in group}
    buys = [j for j in sequence if cfg.items[j]["finance"] and (needed[j] or j in sold)]
    if not s or len(buys) < 2 or buys[0] in sold or funding <= 0 or minimum <= 0:
        return True
    first = buys[0]
    unit = [p*l for p,l in zip(prices,cfg.lots)]
    step = 0
    for j in buys[1:]:
        ticks = round(unit[j]*100)
        if ticks <= 0 or ticks/100 != unit[j]:
            return True
        step = gcd(step, ticks)
    step = step/100*(1+s)
    rebate = {j:0. for j in sold}
    for x in orders:
        if x["owner"]==CREDIT and x["j"] in sold:
            rebate[x["j"]] = max(0.,cfg.Minimum-c*x["amount"])
    # Sells may reuse part of an existing minimum fee. Both sides of
    # every extra round trip must pay at least the proportional fees.
    lower = funding + rate*minimum + c*(1+s)*dot(prices,needed) - sum(rebate.values())
    ceiling = credit - cfg.Minimum + .01
    if lower > ceiling:
        return False
    if step <= ceiling-lower or (ceiling-lower) > rate*unit[first]*64:
        return True
    count = needed[first]//cfg.lots[first]
    for cash in range(min(count, int((ceiling-lower)/(rate*unit[first])))+1):
        anchor = (count-cash)*unit[first]*(1+s)
        amount = anchor + floor((ceiling-anchor)/step)*step
        # A split cash buy has its own minimum commission.
        base = lower + cash*unit[first]*rate
        if cash:
            base += max(0.,cfg.Minimum-cash*unit[first]*(1+s)*c)
        if amount+.01 < base:
            continue
        # Any later buy must be paid in cash or fit the last loan's
        # slippage reserve. Bound its size and the unused minimum fees.
        spare = max(0.,amount+.01-base)/rate
        last = (ceiling-amount)/s
        for j in reversed(buys[1:]):
            financed = floor(last/unit[j])*unit[j]
            if j in sold:
                size = spare+financed
                if size < unit[j]:
                    break
                base += max(0.,rebate[j]-size*(1-s)*c)
                base += max(0.,cfg.Minimum-(size+needed[j]*prices[j])*(1+s)*c)
                if base > amount+.01:
                    break
            if financed:
                return True
        else:
            return True
    return False


def plan_sales_for_cash(account, book, bars, needed, orders):
    """Try sales from actual holdings, including an extension of mandatory sells."""
    from itertools import combinations
    prices = [r[0] for r in bars]
    cfg = book.cfg
    required_cash = cash_need(book, prices, needed)
    if not required_cash:
        return None
    if not book.capacity(prices):
        return None
    cash_only = [q if not cfg.items[j]["finance"] else 0 for j,q in enumerate(needed)]
    probe = deepcopy(book)
    if purchases(probe,prices,cash_only,[]):
        return None
    # A single lot cannot be paid for from two separate accounts.
    outstanding = cash_need(book,prices,cash_only)
    gap = max(0.,outstanding-sum(probe.cash))
    # Even a frictionless conversion cannot exceed the remaining facility.
    funding = dot(needed,prices)*(1+cfg.Slippage)-sum(book.cash)
    credit = min(book.ceiling,cfg.FacilityLimit)-book.debt()-sum(book.locked)-book.reserved
    if funding > credit:
        return None
    candidates = []
    partial_sales = set()
    # Additional sales merge into the original order by security. A new
    # earlier sale can absorb a bill previously paid by a later one.
    unpaid = max(0., account.due[1]-account.paid[1])
    for j,(price,_,paused,high,low) in enumerate(bars):
        if paused or not low < price < high or not cfg.items[j]["finance"]:
            continue
        lot = cfg.lots[j]
        for owner in (ORDINARY, CREDIT):
            replacement = int(book.available_for(j)/(price*(1+cfg.Slippage)*lot))*lot
            qty = min(book.pos[owner][j]//lot*lot, replacement)
            if not qty:
                continue
            owed = sum(x[1]+x[4] for x in book.loans if x[0]==j) if owner else 0.
            net = qty*price*(1-cfg.Slippage)
            earlier = sum(x["amount"]-x["fee"] for x in orders
                          if x["owner"] == CREDIT and x["j"] <= j) if unpaid else 0.
            if owed and unpaid > earlier:
                # One sale may just clear the bill and part of this loan,
                # freeing the *next* security's proceeds. Include lot sizes
                # through the first that covers the bill; any larger sale
                # yielding cash is handled by the ordinary candidate below.
                low_lot, high_lot = 1, qty//lot
                while low_lot < high_lot:
                    mid = (low_lot+high_lot)//2
                    amount = mid*lot*price*(1-cfg.Slippage)
                    if amount-charge(j,amount,True,cfg) >= unpaid-earlier:
                        high_lot = mid
                    else:
                        low_lot = mid+1
                partial = (j,owner,low_lot*lot,0.)
                partial_sales.add(partial)
                candidates.append(partial)
            if net-charge(j,net,True,cfg) > owed:
                candidates.append((j,owner,qty,owed))
    # Cash newly invested as collateral loses at least this much buying power.
    loss = sum(prices[j]*q*(1-cfg.haircuts[j]) for j,q in enumerate(needed) if not cfg.items[j]["finance"])
    margin_room = book.capacity(prices, margin_only=True)
    cash_discount = max(1-cfg.haircuts[j] for j,q in enumerate(needed) if q and not cfg.items[j]["finance"])
    # Enumerate whole-lot splits, bounding each branch by what the other
    # sales can still raise. Across accounts allow one extra indivisible lot per cash-only symbol.
    def splits(group,left,buffer,allowed):
        j,owner,maximum,owed = group[0]
        price = prices[j]*(1-cfg.Slippage)
        lot = cfg.lots[j]
        remaining = sum(prices[k]*q-debt for k,_,q,debt in group[1:])
        start = max(1,int(np.ceil((left+owed-remaining)/(price*lot))))*lot
        first = start
        lo,hi = bounds.get(j,(1, maximum//lot))
        start = max(start, int(np.ceil(lo-1e-8))*lot)
        maximum = min(maximum,int(hi+1e-8)*lot)
        if len(group)==1:
            # Invert the sell commission, including the minimum charge.
            e = cfg.TransferFee+cfg.Stamp if cfg.items[j]["kind"]=="stock" else 0.
            if e+cfg.Commission < 1:
                amount = max((left+owed+cfg.Minimum)/(1-e), (left+owed)/(1-e-cfg.Commission))
                start = max(start,int(np.ceil(amount/(price*lot)-1e-8))*lot)
        if start > first:
            prior = (start-lot)*price
            if prior-charge(j,prior,True,cfg)-owed >= left+buffer:
                return
        for qty in range(start,maximum+1,lot):
            net = qty*price-charge(j,qty*price,True,cfg)-owed
            if net <= 0:
                continue
            rest = allowed-qty*price*(discount-(cash_discount if owner==ORDINARY else 1-cfg.haircuts[j]))
            if rest < -1e-7:
                break
            if len(group)==1:
                if net >= left:
                    yield [(j,owner,qty)]
            else:
                for tail in splits(group[1:],left-net,buffer,rest):
                    yield [(j,owner,qty)]+tail
            if net >= left+buffer:
                break

    reserve = sum(charge(k,p*q,False,cfg) for k,(p,q) in enumerate(zip(prices,needed)) if q)
    reserve += max(cfg.Minimum, gap*(cfg.Commission+cfg.TransferFee))+cfg.Minimum*cfg.n
    sequence = purchase_order(book)
    best = None
    nominal = dot(needed,prices)
    financed = nominal-dot(cash_only,prices)
    for n in range(1,len(candidates)+1):
        for group in combinations(candidates,n):
            if partial_sales and len({(j,o) for j,o,_,_ in group}) != n:
                continue
            if partial_sales:
                # Through the last partial repayment no credit sale releases
                # cash. Later mandatory sales can recover at most the bill
                # redirected to that prefix. Productive lots have a separate
                # full-debt candidate, so never count their proceeds twice.
                last_partial = max((x[0] for x in group if x in partial_sales), default=-1)
                if last_partial >= 0:
                    later = sum(prices[j]*qty for j,o,qty,_ in group
                                if o == ORDINARY or j > last_partial)
                    if later + unpaid + .01 < gap:
                        continue
            if (not book.cash[CREDIT] and cfg.Minimum and all(o==ORDINARY for _,o,_,_ in group)):
                continue
            if funding+sum(x[3] for x in group) > credit:
                continue
            if sum(prices[j]*qty-owed for j,_,qty,owed in group) < gap:
                continue
            sale_count = len({(j,o) for j,o,_,_ in group} | {(x["j"],x["owner"]) for x in orders})
            buy_count = len({j for j,_,_,_ in group} | {j for j,q in enumerate(needed) if q})
            if best and sale_count+buy_count > best[0][0]:
                continue
            owners = {x[1] for x in group}
            minimum = outstanding-probe.cash[group[0][1]] if len(owners)==1 else gap
            # A bill can displace repayment of a particular loan. With
            # existing loans, let fill() settle in actual order rather than
            # requiring both the entire bill and every loan up front.
            bill = max(0.,book.due[1]-book.paid[1]) if CREDIT in owners else 0.
            sweep = bill if not book.loans else 0.
            if owners == {CREDIT}:
                minimum += sweep
                if not book.cash[ORDINARY] and not book.loans and not credit_lots_possible(
                        cfg, prices, needed, sequence, group, orders,
                        required_cash-book.cash[CREDIT], funding, credit):
                    continue
            # For partial sales the lower bound optimistically counts the
            # proceeds. Keep the search open until other sales cover them.
            partial_value = sum(prices[x[0]]*x[2] for x in group if x in partial_sales)
            buffer = reserve + bill - sweep + partial_value
            if len(owners)>1:
                buffer += sweep + sum(prices[j]*cfg.lots[j]*(1+cfg.Slippage)+cfg.Minimum
                              for j,q in enumerate(cash_only) if q)
            # Bound new collateral by the maximum conversion proceeds. Ordinary
            # sales cannot supply credit cash. Locked principal stays unavailable.
            owed = sum(x[3] for x in group)
            discount = max(cash_discount if o==ORDINARY else 1-cfg.haircuts[j] for j,o,_,_ in group)
            if CREDIT in owners:
                # Replacing a lower-rated cash holding with a higher-rated
                # one can unlock the final financed lot after covering cash.
                source = min(cfg.haircuts[j] for j,o,_,_ in group if o==CREDIT)
                extra = sum(prices[j]*q for j,q in enumerate(needed)
                            if cfg.items[j]["finance"] and cfg.haircuts[j]>source)
                if extra:
                    buffer += min(extra, sum(prices[j]*q for j,o,q,_ in group
                                             if o==CREDIT and cfg.haircuts[j]==source))
            gross = minimum+buffer+owed+max(prices[j]*cfg.lots[j] for j,_,_,_ in group)
            # Each distinct sell costs at least one lot. Only the remainder
            # can attain the group's best collateral improvement.
            penalty = sum(prices[j]*cfg.lots[j]*(discount-(cash_discount if o==ORDINARY else 1-cfg.haircuts[j]))
                          for j,o,_,_ in group)
            gross = (gross+n*cfg.Minimum)/(1-cfg.Slippage-cfg.Commission-cfg.TransferFee-cfg.Stamp)
            # Pledged financed shares already excluded from collateral must
            # not generate a second haircut release when their loan is repaid.
            offset = sum((1-cfg.haircuts[j])*min(x[1],prices[j]*x[2])
                         for j,o,_,debt in group if o==CREDIT and debt
                         for x in book.loans if x[0]==j)
            bounds = margin_bounds(book, prices, needed, group, margin_room, offset, owed)
            if bounds is None:
                continue
            gain = discount*gross-loss+cash_discount*book.cash[0]-penalty-offset
            # Minimum round-trip costs. Financing also consumes margin for
            # mark-to-open loss and the cash paid in fees.
            notional = minimum+owed
            costs = 2*notional*cfg.Slippage + (notional+dot(needed,prices))*cfg.Commission
            credit_sale = max(0.,notional-sum(prices[j]*q for j,o,q,_ in group if o==ORDINARY))
            gain -= credit_sale*cfg.Slippage + max(0.,funding+owed)*(cfg.Slippage/(1+cfg.Slippage)+cfg.Commission)
            if funding+owed+costs > margin_room+gain/cfg.Margin:
                continue
            # Put the largest discount last so an unachievable margin can be
            # rejected before enumerating the smaller sales.
            group = sorted(group,key=lambda x:cash_discount if x[1]==ORDINARY else 1-cfg.haircuts[x[0]])
            allowed = gain+penalty+(margin_room-funding-owed-costs)*cfg.Margin
            for selection in splits(group,minimum,buffer,allowed):
                released = sum(prices[j]*q*(cash_discount if o==ORDINARY else 1-cfg.haircuts[j])
                               for j,o,q in selection)
                turnover = sum(prices[j]*q for j,_,q in selection)
                # Incremental round trip must fit even if every commission
                # is charged at its percentage rate and sales merge for free.
                if (funding+owed+2*cfg.Slippage*turnover+
                        cfg.Commission*(1+cfg.Slippage)*(turnover+nominal) > credit+.01):
                    continue
                sell_credit = sum(prices[j]*q for j,o,q in selection if o==CREDIT)
                available_gain = released-offset-loss+cash_discount*book.cash[0]
                available_gain -= sell_credit*cfg.Slippage
                available_gain -= max(0.,funding+owed)*(cfg.Slippage/(1+cfg.Slippage)+cfg.Commission)
                if funding+owed+costs > margin_room+available_gain/cfg.Margin:
                    continue
                if best and sale_count+buy_count == best[0][0] and turnover > best[2]+.005:
                    continue
                # Ordinary cash cannot pay credit fees or fractional lots.
                if ORDINARY in owners:
                    free = book.cash[ORDINARY]
                    quantities = needed[:]
                    for j,o,q in selection:
                        quantities[j] += q
                        if o==ORDINARY:
                            value = prices[j]*q*(1-cfg.Slippage)
                            free += value-charge(j,value,True,cfg)
                    for j in sequence:
                        if quantities[j]:
                            price = prices[j]*(1+cfg.Slippage)
                            lot = cfg.lots[j]
                            qty = min(quantities[j],int(free/(price*lot))*lot)
                            while qty and qty*price+charge(j,qty*price,False,cfg)>free:
                                qty -= lot
                            if qty:
                                free -= qty*price+charge(j,qty*price,False,cfg)
                    if funding+owed+costs+free > margin_room+available_gain/cfg.Margin:
                        continue
                if owners == {CREDIT} and not book.cash[ORDINARY]:
                    # Final credit cash must cover actual sell fees, the cash
                    # purchases and at least proportional commissions on buys.
                    cash = book.cash[CREDIT]-outstanding-owed-sweep
                    for j,owner,q in selection:
                        prev = next((x for x in orders if x["j"]==j and x["owner"]==owner), None)
                        value = prices[j]*(1-cfg.Slippage)*q
                        prior = prev["amount"] if prev else 0.
                        cash += value-charge(j,prior+value,True,cfg)+(prev["fee"] if prev else 0.)
                    if cash+.01 < cfg.Commission*(1+cfg.Slippage)*(turnover+financed):
                        continue
                trial = deepcopy(account)
                legs = {(x["j"],x["owner"]): -x["qty"] for x in orders}
                buys = needed[:]
                for j,owner,qty in selection:
                    legs[j,owner] = legs.get((j,owner),0)+qty
                    buys[j] += qty
                result = []
                for (j,owner),qty in sorted(legs.items()):
                    leg = ticket(owner,j,-qty,prices[j]*(1-cfg.Slippage),"sell",cfg)
                    trial.fill(leg)
                    result.append(leg)
                if not purchases(trial,prices,buys,result):
                    continue
                score = (len(result),round(sum(x["amount"] for x in result),2),
                         round(sum(x["fee"] for x in result),2),
                         tuple((x["symbol"],x["owner"],abs(x["qty"])) for x in result))
                if best is None or score < best[0]:
                    best = score,result,turnover
    return best[1] if best else None


def attempt(account, bars, amount, liquidate=False, topup=False, cache=None, diagnostics=None):
    book = deepcopy(account)
    orders, blocked = [], []
    prices = [r[0] for r in bars]
    needed = [0]*book.cfg.n
    for j, held in enumerate(book.quantity()):
        price, _, paused, high, low = bars[j]
        lot = book.cfg.lots[j]
        change = -held if liquidate else int((amount*book.weights[j]/price-held)/lot)*lot
        if topup and change < 0:
            continue
        if change and (paused or (change > 0 and price >= high) or (change < 0 and price <= low)):
            blocked.append(j)
        elif change < 0:
            sell(book, j, -change, price, orders, liquidate)
        elif change:
            needed[j] = change
    if not topup and not liquidate:
        key = tuple(needed), tuple((x["j"],x["qty"],x["owner"]) for x in orders)
        if cache is not None and key in cache:
            converted = cache[key]
        else:
            converted = plan_sales_for_cash(account,book,bars,needed,orders)
            if cache is not None:
                cache[key] = converted
        if converted:
            return converted, blocked, True
    feasible = purchases(book, prices, needed, orders, diagnostics)
    return orders, blocked, feasible


def due_sales(book, bars, result):
    for j, held in enumerate(book.pos[CREDIT]):
        need = book.maturing() + book.due[1]-book.paid[1]
        if need <= .005:
            break
        if not held:
            continue
        price, _, paused, _, low = bars[j]
        if paused or price <= low:
            result["blocked"].append(j)
            continue
        price *= 1-book.cfg.Slippage
        lot = book.cfg.lots[j]
        qty = min(held, int(np.ceil(need/(price*lot)))*lot)
        while qty < held and qty*price-charge(j, qty*price, True, book.cfg) < need:
            qty = min(held, qty+lot)
        order = ticket(CREDIT, j, -qty, price, "repay", book.cfg)
        if order["amount"] > order["fee"]:
            book.fill(order)
            result["orders"].append(order)


def plan(account, bars, scheduled):
    if scheduled is not None:
        account.weights = scheduled
    action = account.guard.action
    prices = [r[0] for r in bars]
    account.open(prices)
    assets = sum(account.cash) + dot(account.quantity(), prices)
    budget = max(0., assets + account.capacity(prices))
    current = [p*q/budget if budget else 0. for p,q in zip(prices, account.quantity())]
    plan = dict(opening=account.snapshot(prices), action=action, budget=budget, before=current, target=account.weights,
                orders=[], blocked=[], reason="hold")
    weekly = scheduled is not None or account.deferred
    if action == "exit":
        orders, blocked, _ = attempt(account, bars, 0, True)
        plan.update(orders=orders, blocked=blocked, target=[0.]*account.cfg.n, reason="exit")
    elif account.direct or account.maturing() > .005:
        plan.update(reason="maturity", direct=account.direct, gap=account.maturing())
        due_sales(deepcopy(account), bars, plan)
    elif action == "flat":
        plan.update(target=[0.]*account.cfg.n, reason="flat")
    elif weekly and any(account.quantity()) and action == "hold" and not account.retry and not adjust(current,account.weights,account.cfg):
        orders, blocked, ok = attempt(account,bars,budget,topup=True,diagnostics=plan)
        plan.update(reason="invest",orders=orders,blocked=blocked, funding_gap=not ok)
    elif action == "restore" or account.retry or weekly:
        # Search down only when the intended lots fail the per-account margin checks.
        low, high, size = 0., budget, budget
        plan.update(reason="rebalance")
        cache = {}
        for _ in range(24):
            orders, blocked, ok = attempt(account, bars, size, cache=cache, diagnostics=plan if size==budget else None)
            if ok:
                plan.update(orders=orders, blocked=blocked, budget=size)
                if size == budget:
                    break
                low = size
            else:
                high = size
            size = (low+high)/2
        if plan["budget"] < budget:
            plan["reduced_by"] = budget-plan["budget"]
    if plan["reason"] in ("invest","rebalance"):
        plan["unspent"] = ("blocked" if plan["blocked"] else "funding" if plan.get("reduced_by") or plan.get("funding_gap")
                           else "target_or_lot")
    account.deferred = weekly and plan["reason"] == "maturity"
    if plan["reason"] != "maturity":
        account.retry = bool(plan["blocked"] and (action == "restore" or account.retry))
    return plan


METHODS = {"sell":"卖出", "repay":"卖券还款", "ordinary":"现金买入",
           "collateral":"担保品买入（现金）", "finance":"融资买入"}


def preview(book, signal, closes, next_day, weekly, splits):
    if not next_day:
        return None
    copy = deepcopy(book)
    copy.begin(next_day, splits)
    prices = [float(price)/float(ratio) for price,ratio in zip(closes, splits)]
    bars = [[price, None, False, float("inf"), 0.] for price in prices]
    result = plan(copy, bars, weekly)
    if book.last is not None and not (result["orders"] or result["blocked"] or result["reason"] in ("exit","maturity")
            or book.guard.action == "restore" or copy.paid != book.paid):
        return None
    result.update(direct=copy.direct, maturity_due=copy.direct+copy.maturing(), signal_date=signal["day"], trade_date=next_day,
                  interest_due=sum(copy.due)-sum(book.paid))
    result["notice"] = notice(copy, result, prices)
    return result


def notice(book, result, prices):
    budget = result["budget"]
    before = book.quantity()
    due_before = book.due[1]
    before_debt = book.debt()+book.direct_principal
    lines = ["M09 模拟计划 %s → %s，按收盘估算，开盘复核" %
             (result["signal_date"], result["trade_date"]), "可部署 %.2f元" % budget]
    if result["maturity_due"]:
        lines.append("到期本息 %.2f元 信用户直接还款 %.2f元" % (result["maturity_due"], result["direct"]))
    accounts = ("普通", "信用")
    cash = [0.,0.]
    borrowed = 0.
    for n, leg in enumerate(result["orders"], 1):
        owner, method = leg["owner"], leg["method"]
        lines.append("%d %s %s %s%s %d股/份 %.2f元" % (
            n, accounts[owner], METHODS[method], leg["symbol"][:6], book.cfg.items[leg["j"]]["name"],
            abs(leg["qty"]), leg["amount"]))
        if method == "finance":
            borrowed += leg["amount"]
        elif leg["qty"] > 0:
            cash[owner] += leg["amount"]
        book.fill(leg)
    for owner in (0,1):
        if not any(x["owner"]==owner for x in result["orders"]):
            lines.append(accounts[owner]+"账户无交易")
    holdings = []
    def label(amount):
        percent = "%.2f%%" % (100*amount/budget) if budget else "占比不适用"
        return "%.2f元(%s)" % (amount,percent)
    for j, quantity in enumerate(book.quantity()):
        current, after = before[j]*prices[j], quantity*prices[j]
        target = budget*result["target"][j]
        holdings.append(dict(code=book.cfg.codes[j], current=current, after=after, target=target,
                             weight=result["target"][j], expected=after/budget if budget else None))
        lines.append("%s %s→%s 目标%s" % (book.cfg.items[j]["name"],label(current),label(after),label(target)))
    result["interest_due"] += book.due[1]-due_before
    principal = max(0.,before_debt+borrowed-book.debt())
    lines.append("普通/信用现金买入 %.2f/%.2f元 付息应付%.2f元 还款%.2f元 新借%.2f元 余额%.2f元" %
                 (cash[0], cash[1], result["interest_due"], principal,
                  borrowed, book.debt()))
    return dict(text="\n".join(lines), principal=principal, interest_due=result["interest_due"], holdings=holdings, target_weights=result["target"],
                target_values=[h["target"] for h in holdings], pool=list(book.cfg.codes),
                portfolio_total_value=budget, orders=result["orders"])
