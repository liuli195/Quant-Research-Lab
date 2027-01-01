"""Portable M09 rules. Only numpy and the standard library are required."""
from bisect import bisect_right
from copy import deepcopy
from datetime import date, timedelta
from fractions import Fraction
from decimal import Decimal

import numpy as np

from m09_config import Settings

DEFAULT = Settings()
SYMBOLS = DEFAULT.codes


def ex_adjustment(code, ex, cash, known, source_id):
    # 长江电力 2023-036，1217309077.PDF。差异化分红按流通股派现、总股本除息。
    if code == "600900.XSHG" and ex == "2023-07-21":
        if (known != "2023-07-17" or source_id not in ("268802", "STOCK_DIVIDEND:1217309077")
                or abs(cash - .8533) > 1e-9):
            raise ValueError("600900.XSHG 2023-07-21 分红公告不符")
        return .8211
    return cash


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


def extra_rate(j, sell, cfg):
    return cfg.TransferFee + (cfg.Stamp if sell else 0.) if cfg.items[j]["kind"] == "stock" else 0.


def charge(j, value, sell, cfg=DEFAULT):
    extra = extra_rate(j,sell,cfg)
    if isinstance(value,Decimal):
        return max(decimal(cfg.Minimum),value*decimal(cfg.Commission))+value*decimal(extra)
    return max(cfg.Minimum, value * cfg.Commission) + value * extra


def decimal(value):
    return Decimal(str(value))


def cash_change(balance, *flows):
    return float(decimal(balance)+sum(map(decimal,flows)))


def trade_price(quote, signed_slip):
    return float(decimal(quote)*(1+decimal(signed_slip)))


def trade_amount(qty, price):
    return float(decimal(price)*int(abs(qty)))


def ticket(owner, j, qty, price, method, cfg=DEFAULT):
    value = trade_amount(qty,price)
    return dict(owner=owner, j=j, symbol=cfg.codes[j], qty=qty, method=method,
                price=price, amount=value, fee=float(charge(j, decimal(value), qty < 0, cfg)))


def validate_releases(releases):
    from datetime import datetime
    seen = set()
    for entry in releases:
        stamp = entry["known_at"]
        dates = entry["days"]
        if (not entry["source"] or stamp in seen or not dates or
                datetime.strptime(stamp,"%Y-%m-%dT%H:%M").strftime("%Y-%m-%dT%H:%M")!=stamp or
                sorted(set(dates))!=dates or dates[-1]>entry["through"]):
            raise ValueError("invalid calendar evidence")
        for value in dates+[entry["through"]]:
            if date(*map(int,value.split("-"))).isoformat()!=value:
                raise ValueError("invalid session date")
        seen.add(stamp)


def calendar_view(days, releases, day, opening):
    # Only observed sessions are facts. Future sessions require a dated publication.
    stamp = day + ("T09:30" if opening else "T15:30")
    past = tuple(days[:bisect_right(days, day)])
    if not past or past[-1] != day:
        raise ValueError("missing observed trading day")
    eligible = [v for v in releases if v["known_at"] <= stamp and v["through"] >= day]
    if not eligible:
        return past, dict(source="observed", known_at=stamp, through=day)
    version = max(eligible, key=lambda v:v["known_at"])
    dates = version["days"]
    if not version["source"] or not dates or dates[-1] > version["through"]:
        raise ValueError("invalid calendar release")
    return past + tuple(dates[bisect_right(dates,day):]), {
        k:version[k] for k in ("source","known_at","through")}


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
        self.last = self.inception = None
        self.payment_tails = []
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
        if self.maturing() > .005 or getattr(self,"pending_dates",None):
            return 0.
        if self.frozen or (ratio is not None and ratio <= self.cfg.Warning):
            return 0.
        if margin_only:
            return (margin-self.reserved)/self.cfg.Margin
        return max(0., min(self.cfg.FacilityLimit-debt-self.reserved,
                           self.ceiling-debt-self.reserved, (margin-self.reserved)/self.cfg.Margin))

    def available_for(self, j):
        return max(0., self.caps[j]-self.locked[j]-sum(x[1] for x in self.loans if x[0] == j))

    def use_calendar(self, observed, releases, day, opening):
        calendar, evidence = calendar_view(observed, releases, day, opening)
        if self.calendar != calendar:
            self.calendar = calendar
            for loan in self.loans:
                loan[3] = self.maturity(date(*map(int,loan[5].split("-"))))
        self.pending_dates = []
        self.evidence = evidence
        return evidence

    def maturity(self, origin=None):
        # Roll calendar months first, then consult only the exchange calendar.
        import calendar
        from bisect import bisect_left
        origin = origin or self.last
        y, m = divmod(origin.month - 1 + self.cfg.Months, 12)
        y, m = origin.year + y, m + 1
        day = date(y, m, min(origin.day, calendar.monthrange(y, m)[1])).isoformat()
        i = bisect_left(self.calendar, day)
        return self.calendar[i] if i < len(self.calendar) else day

    def unknown_dates(self):
        return [x[3] for x in self.loans if not self.calendar or x[3]>self.calendar[-1]]

    def calendar_gap(self):
        # Outside coverage, contractual dates are tentative, not execution dates.
        return any(not self.calendar or x[3] > self.calendar[-1] for x in self.loans)

    def amount_owed(self, loan):
        # Until the contract closes, retain the part of a partial
        # settlement that cannot be represented in the numeric log.
        tail = next((v for item,v in self.payment_tails if item is loan),0)
        return decimal(loan[1])+decimal(loan[4])+tail

    def maturing(self):
        return float(self.maturity_amount())

    def maturity_amount(self):
        from bisect import bisect_left
        if not self.loans:
            return Decimal(0)
        i = bisect_left(self.calendar, self.last.isoformat())
        if self.calendar_gap() and i+self.cfg.LeadDays >= len(self.calendar):
            if not hasattr(self,"evidence"):
                raise ValueError("insufficient calendar for early repayment")
            self.pending_dates = self.unknown_dates()
        if not self.calendar:
            raise ValueError("insufficient calendar for early repayment")
        cutoff = self.calendar[min(i + self.cfg.LeadDays, len(self.calendar)-1)]
        return sum((self.amount_owed(x) for x in self.loans if x[3]<=cutoff),Decimal(0))

    def repayment_order(self, j, proceeds, ordinary=False, partial=False):
        near = (self.last + timedelta(days=30)).isoformat()
        ordered = sorted(self.loans,key=lambda x:x[3])
        if not ordinary and j is not None and proceeds > 0:
            # In date order only a prefix can fall inside the 30-day window.
            end = min(near,self.calendar[-1]) if self.calendar else ""
            known = sum(x[3] <= end for x in ordered)
            through = getattr(self,"evidence",{}).get("through",end)
            possible = known if through >= near else sum(x[3]<=near for x in ordered)
            def priority(k):
                rest = ordered[k:]
                return ordered[:k]+[x for x in rest if x[0]==j]+[x for x in rest if x[0]!=j]
            def allocation(seq):
                remaining = decimal(proceeds)
                paid = [] if partial else {}
                for loan in seq:
                    if remaining <= 0:
                        break
                    part = min(remaining,self.amount_owed(loan))
                    if partial:
                        paid.append((id(loan),part))
                    else:
                        paid[id(loan)] = part
                    remaining -= part
                return paid
            choices = [priority(k) for k in range(known,possible+1)
                       if k==0 or k==len(ordered) or ordered[k-1][3]!=ordered[k][3]]
            if len(choices)>1 and any(allocation(seq)!=allocation(choices[0]) for seq in choices[1:]):
                return None
            ordered = choices[0]
        return ordered

    def permits_sale(self, order):
        if order["method"] != "repay" or not self.calendar_gap():
            return True
        net = decimal(order["amount"])-decimal(order["fee"])-self.arrears()
        return self.repayment_order(order["j"],net,partial=True) is not None

    def repay(self, j, proceeds, *, ordinary=False):
        ordered = self.repayment_order(j,proceeds,ordinary)
        if ordered is None:
            raise ValueError("insufficient calendar for repayment priority")
        proceeds = decimal(proceeds)
        for loan in ordered:
            if proceeds <= 0:
                break
            if ordinary and loan[0] != j:
                continue
            # Simulation assumption: prorate unsettled interest with principal.
            total = self.amount_owed(loan)
            remaining = max(Decimal(0),total-proceeds)
            share = remaining/total
            principal = float(decimal(loan[1])*share) if loan[4] else float(remaining)
            # Split only after fixing the remaining obligation. The
            # smaller leg absorbs conversion of the larger leg to float.
            interest = float(remaining-decimal(principal)) if loan[4] else 0.
            if principal < interest:
                interest = float(decimal(loan[4])*share)
                principal = float(remaining-decimal(interest))
            paid = cash_change(loan[4],-interest)
            self.due[1] = cash_change(self.due[1],paid)
            self.paid[1] = cash_change(self.paid[1],paid)
            self.locked[loan[0]] = cash_change(self.locked[loan[0]],loan[1],-principal)
            proceeds = max(Decimal(0),proceeds-total)
            loan[1],loan[2],loan[4] = principal,loan[2]*float(share),interest
            self.payment_tails = [(item,v) for item,v in self.payment_tails if item is not loan]
            tail = remaining-decimal(principal)-decimal(interest)
            if tail:
                self.payment_tails.append((loan,tail))
        self.loans = [x for x in self.loans if self.amount_owed(x)>0]
        return float(proceeds)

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
            net = decimal(amount)-decimal(fee)
            if owner == CREDIT and net > 0:
                net = self.repay(j,self.pay_bill_and_return_balance(net),ordinary=order["method"]=="sell")
            self.cash[owner] = cash_change(self.cash[owner],net)
            remaining = self.pos[CREDIT][j]
            for loan in self.loans:
                if loan[0] == j:
                    loan[2] = min(loan[2], remaining)
                    remaining -= loan[2]
        elif order["method"] == "finance":
            if not self.cfg.items[j]["finance"] or owner != CREDIT:
                raise ValueError("ineligible loan")
            self.loans.append([j, amount, qty, self.maturity(), 0., self.last.isoformat()])
            self.cash[owner] = cash_change(self.cash[owner],-fee)
            before += amount
        else:
            self.cash[owner] = cash_change(self.cash[owner],-amount,-fee)
        if min(self.cash) < -.005 or self.pos[owner][j] < 0 or self.debt() > self.cfg.FacilityLimit+.005:
            raise ValueError("invalid settlement")
        self.pay()
        self.nav *= 1 - (fee + qty*(order["price"]-self.open_prices[j]))/before
        self.base = self.assets(self.open_prices)

    def begin(self, day, splits):
        today = date(*map(int,day.split("-")))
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

    def arrears(self):
        return max(Decimal(0),decimal(self.due[1])-decimal(self.paid[1]))

    def pay_bill_and_return_balance(self, proceeds):
        amount = min(max(Decimal(0),decimal(proceeds)),self.arrears())
        self.paid[1] = float(decimal(self.paid[1])+amount)
        return decimal(proceeds)-amount

    def pay(self):
        self.cash[CREDIT] = float(self.pay_bill_and_return_balance(self.cash[CREDIT]))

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
        # Bank interest is paid externally. Keep credit cash in decimal
        # through both deductions, including any partial loan repayment.
        cash = self.pay_bill_and_return_balance(self.cash[CREDIT])
        available = min(self.maturity_amount(),max(Decimal(0),cash))
        self.direct = float(available)
        principal = self.debt()
        if available:
            cash += decimal(self.repay(None,available))-available
        self.cash[CREDIT] = float(cash)
        self.direct_principal = principal-self.debt()
        self.base = self.assets(prices)

    def settle(self, day):
        settled = [x for x in self.rights if x[0] <= day]
        for _, owner, amount in settled:
            self.cash[owner] = cash_change(self.cash[owner],amount)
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
        self.inception = self.inception or self.last
        days = (self.last-self.inception).days+1
        gross_rate = self.nav**(365./days)-1 if days>=365 else None
        net_rate = self.performance**(365./days)-1 if days>=365 else None
        return dict(performance_value=self.performance, opening_assets=self.open_assets,
                    gross_value=self.nav, gross_annualized=gross_rate, net_annualized=net_rate,
                    annualized_gap_pp=(gross_rate-net_rate)*100 if days>=365 else None,
                    dividends=settled, pending=sum(x[2] for x in self.rights), cash=self.cash[:],
                    positions=deepcopy(self.pos), assets=assets, equity=equity,
                    debt=self.debt(), interest=accrued, paid=self.paid[:], due=self.due[:],
                    contracts=deepcopy(self.loans), calendar_incomplete=self.calendar_gap(), maturity_gap=self.maturing(), direct=self.direct,
                    direct_principal=self.direct_principal, direct_interest=self.direct-self.direct_principal,
                    ratio=ratio, alert=alert, releasable=ratio is None or ratio >= self.cfg.Release,
                    transferable=ratio is None or ratio > self.cfg.Transfer, capacity=self.capacity(prices),
                    action=action, peak=self.guard.peak, protection_value=self.nav,
                    drawdown=1-self.nav/self.guard.peak, arrears=float(self.arrears()))


def sell(book, j, quantity, price, orders, liquidate=False, blocked=None):
    for owner in ((1,0) if book.debt() else (0,1)):
        lots = min(quantity, book.pos[owner][j])
        if lots:
            method = "repay" if liquidate and owner and book.debt() else "sell"
            order = ticket(owner, j, -lots, trade_price(price,-book.cfg.Slippage), method, book.cfg)
            quantity -= lots
            if not book.permits_sale(order):
                blocked.append(j)
                continue
            book.fill(order)
            orders.append(order)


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


def funding_issue(book, prices, leg):
    """Recheck the next planned buy against actual preceding settlements."""
    if leg["method"] == "finance":
        limit = min(book.capacity(prices), book.available_for(leg["j"]))
        if purchase_fits(book, prices, (), dict(leg), limit, 0):
            return None
        return "finance_fee" if book.cash[leg["owner"]] < leg["fee"] else "credit_limit"
    if book.cash[leg["owner"]] < cash_change(leg["amount"], leg["fee"]):
        return "cash"
    return None


def purchase_fits(book, prices, needed, order, limit, reserve):
    j,qty = order["j"],order["qty"]
    cash = book.cash[order["owner"]]
    fee = order["fee"]
    financed = order["method"] == "finance"
    slip = qty*(order["price"]-prices[j]) if financed else 0.
    residual = limit-order["amount"]-fee-slip
    if abs(residual) > 1e-7 and (not financed or abs(cash-fee)>1e-7):
        return residual >= 0 and (not financed or cash >= fee)
    # The threshold requests an exact comparison, never an allowance.
    cfg = book.cfg
    def costs(i,shares):
        amount = decimal(prices[i])*int(shares)*(1+decimal(cfg.Slippage))
        return amount,charge(i,amount,False,cfg)
    amount,fee = costs(j,qty)
    if financed:
        fits = (decimal(cash)>=fee and
                decimal(limit)>=amount+fee+amount-decimal(prices[j])*int(qty))
    else:
        reserved = sum(costs(i,q)[1] for i,q in enumerate(needed)
                       if reserve and q and cfg.items[i]["finance"])
        fits = decimal(cash)>=amount+fee+reserved
    if fits:
        order.update(amount=float(amount),fee=float(fee))
    return fits


def purchases(book, prices, needed, orders, diagnostics=None):
    # Reserve cash for the non-margin instrument first, finance the stock last.
    for eligible,owner,method in ((False,0,"ordinary"), (False,1,"collateral"),
                                   (True,0,"ordinary"), (True,1,"collateral"), (True,1,"finance")):
        for j in purchase_order(book):
            if not needed[j] or eligible != book.cfg.items[j]["finance"]:
                continue
            lot = book.cfg.lots[j]
            price = trade_price(prices[j],book.cfg.Slippage)
            limit = min(book.capacity(prices), book.available_for(j)) if method == "finance" else book.cash[owner]
            reserve = 0.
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
            qty = min(needed[j], lots*lot)
            while qty:
                order = ticket(owner, j, qty, price, method, book.cfg)
                if purchase_fits(book,prices,needed,order,limit,reserve):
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


class LinearDomain:
    """Necessary inequalities on a Cartesian product of local alternatives.

    Columns are independent decisions. Each option is a list of vertices
    bounding its attainable resource vectors. A row must sum to >= 0.
    """
    # Integer certificates use 1/100000 yuan. Round contributions up
    # and consumption down, including an extra unit for the conversion.
    # Signed row coefficients multiply nonnegative integer lot counts.
    @staticmethod
    def outward(x):
        n,d = (x,1) if type(x)==int else float(x).as_integer_ratio()
        return n*100000//d+1

    def __init__(self, balances):
        self.balances = [None if v==float("inf") else self.outward(v) for v in balances]

    @staticmethod
    def project(rows, columns):
        # Nonnegative combinations eliminating a shared continuous variable.
        result = list(rows)
        for col in columns:
            for a in rows:
                x = dot(a,col)
                if x <= 0:
                    continue
                for b in rows:
                    y = dot(b,col)
                    if y < 0:
                        row = tuple(u*(-y/x)+v for u,v in zip(a,b))
                        if row not in result:
                            result.append(row)
        return result

    @staticmethod
    def tighten(upper, constraints, epsilon, proof=None, cache=None):
        # Integer domain propagation for dot(row, lots) <= limit.
        exact = []
        for row,limit in constraints:
            key = tuple(row)
            if cache is not None and key in cache:
                coef = cache[key]
            else:
                coef = [-LinearDomain.outward(-a) if a else 0 for a in row]
                if cache is not None:
                    cache[key] = coef
            exact.append((coef,LinearDomain.outward(limit+epsilon)))
        lower = [0]*len(upper)
        changed = True
        while changed:
            changed = False
            for k,(row,limit) in enumerate(exact):
                slack = limit-sum(a*(lower[i] if a>0 else upper[i])
                                          for i,a in enumerate(row))
                if slack < 0:
                    if proof is not None:
                        proof.append(("conflict",k,tuple(lower),tuple(upper)))
                    return False
                for i,a in enumerate(row):
                    if not a or lower[i]==upper[i]:
                        continue
                    distance = slack//abs(a)
                    if distance < upper[i]-lower[i]:
                        if a>0:
                            upper[i] = lower[i]+distance
                        else:
                            lower[i] = upper[i]-distance
                        changed = True
                        if proof is not None:
                            proof.append(("bound",k,i,lower[i],upper[i]))
        return True

    def feasible(self, domains, proof=None):
        # Repeated support filtering. A deleted option has no possible
        # completion even if all other variables independently do their best.
        if all(len(group)==1 for group in domains):
            for k,values in enumerate(zip(*(group[0] for group in domains))):
                balance = self.balances[k]
                if balance is not None and balance+sum(values)<0:
                    if proof is not None:
                        proof.append((k,-1,-1,balance+sum(values)))
                    return False
            return True
        live = [list(range(len(options))) for options in domains]
        changed = True
        while changed:
            changed = False
            for k,balance in enumerate(self.balances):
                if balance is None:
                    continue
                maxima = [max(options[i][k] for i in ids)
                          for ids,options in zip(live,domains)]
                total = balance+sum(maxima)
                if total < 0:
                    if proof is not None:
                        proof.append((k,-1,-1,total))
                    return False
                for j,ids in enumerate(live):
                    if len(ids)>1:
                        for i in ids[:]:
                            slack = total-maxima[j]+domains[j][i][k]
                            if slack < 0:
                                ids.remove(i)
                                changed = True
                                if proof is not None:
                                    proof.append((k,j,i,slack))
        return True


class TradeResources:
    """Shared relaxation for budget and sale intervals. Amounts at raw prices."""
    def __init__(self, b, bars):
        self.b = b
        self.slices = {}
        self.integer_rules = {}
        self.pattern_checks = 0
        self.trace = None
        self.limits = []
        cfg = b.cfg
        self.bars = bars
        self.prices = [row[0] for row in bars]
        self.units = [p*q for p,q in zip(self.prices,cfg.lots)]
        self.debt = [sum(x[1]+x[4] for x in b.loans if x[0]==i) for i in range(cfg.n)]
        self.release = [sum(min(x[1],self.prices[i]*x[2]) for x in b.loans if x[0]==i)
                        for i in range(cfg.n)]
        self.rate = [min([min(x[1],self.prices[i]*x[2])/(x[1]+x[4])
                         for x in b.loans if x[0]==i and x[1]+x[4]>0] or [0.])
                     for i in range(cfg.n)]
        self.cash = sum(b.cash)
        self.limit = max(0.,min(cfg.FacilityLimit,b.ceiling)-b.debt()-sum(b.locked)-b.reserved)
        self.margin = b.capacity(self.prices,margin_only=True)*cfg.Margin
        self.bill = float(b.arrears())
        self.finance = [x["finance"] for x in cfg.items]
        # Financing one yuan changes wallet, facility, and remaining margin.
        self.columns = [(1.,-1.,(1-h)/(1+cfg.Slippage)-cfg.Margin)
                        for h in cfg.haircuts]
        rows = [(1.,0.,0.),(0.,1.,0.),(0.,0.,1.)]
        derived = LinearDomain.project(rows,[v for v,ok in zip(self.columns,self.finance) if ok])
        self.rows = [r for r in derived if r[0] and (r[1] or r[2])]
        self.gains = [[max(0.,dot(r,v)) if ok else 0.
                       for v,ok in zip(self.columns,self.finance)] for r in self.rows]
        # Every purchase prefix consumes principal and the current leg's
        # slippage and proportional fees. Project its row against cash.
        prefix = [0.]*cfg.n
        self.prefixes = []
        for i in purchase_order(b):
            if not self.finance[i]:
                continue
            prefix[i] = 1.+cfg.Slippage/(1+cfg.Slippage)+cfg.Commission+extra_rate(i,False,cfg)
            self.prefixes.append(([x*unit*(1+cfg.Slippage) for x,unit in zip(prefix,self.units)],self.limit))
            row = LinearDomain.project(rows[:2], [(1.,-prefix[i],0.)])[-1]
            self.rows.append(row)
            self.gains.append([max(0.,row[0]-a) if ok else 0.
                               for a,ok in zip(prefix,self.finance)])
            prefix[i] = 1.
        # Bound roundoff before quantization, including cancellation.
        # Charge 256 elementary binary64 operations per instrument/loan,
        # with 64x allowance for projected coefficients (margin <=10).
        # Scale by gross flows, not the much smaller net cash result.
        ops = 256*(cfg.n+len(b.loans)+1)
        error = ops*2.**-52
        gross = (1.+abs(self.cash)+sum(p*q for p,q in zip(self.prices,b.quantity()))
                 +abs(self.margin)+self.limit+sum(self.debt)+sum(map(abs,b.paid))
                 +sum(map(abs,b.due))+sum(map(abs,b.interest))+cfg.n*cfg.Minimum)
        self.buffer = .00001+64.*gross*error/(1.-error)
        self.max_draw = []
        for i,unit in enumerate(self.units):
            value = unit*(1+cfg.Slippage)
            allowed = min(self.limit,b.available_for(i))
            self.max_draw.append(affordable_lots(value,allowed+self.buffer,float("inf"),
                                                  i,cfg,True,unit*cfg.Slippage)*value
                                 if self.finance[i] else 0.)
        self.ordinary = b.cash[0]+sum(p*q*h for p,q,h in zip(self.prices,b.pos[0],cfg.haircuts))

    def compatible(self, interval, group):
        low,high,memo = interval
        if group not in memo:
            self.pattern_checks += 1
            b = self.b
            sales = []
            for j,unit in enumerate(self.units):
                left = 0 if restriction(self.bars[j],low[j]) else low[j]
                right = 0 if restriction(self.bars[j],high[j]) else high[j]
                required = max(0,-right)*unit
                maximum = max(0,-left)*unit
                ordinary = b.pos[0][j]*self.prices[j]
                for o in (ORDINARY,CREDIT):
                    if (j,o) in group:
                        required += unit
                        maximum += b.pos[o][j]*self.prices[j]
                sales.append([required,maximum,ordinary])
            steps = [] if self.trace is not None else None
            memo[group] = self.possible(low,high,sales,steps)
            if not memo[group] and self.trace is not None:
                self.trace.append(("pattern",low,high,group,steps))
        return memo[group]

    def accepts(self, orders):
        if not self.limits:
            return True
        lots = [0]*self.b.cfg.n
        for order in orders:
            if order["method"]=="finance":
                j = order["j"]
                lots[j] += order["qty"]//self.b.cfg.lots[j]
        return all(sum(a*x for a,x in zip(row,lots))<=cap for row,cap in self.limits)

    def possible(self, low, high, sales=None, proof=None, single=False):
        # Amount variables per security: sale x, purchase y, financing f.
        # y - x = net target, 0 <= f <= (1+slip)y. A lower purchase
        # dominates larger purchases in the projected funding rows.
        b,cfg = self.b,self.b.cfg
        slip = cfg.Slippage
        buy,sell = 1+slip,1-slip
        levels,integral = [],[]
        upper = []
        minimum = []
        outstanding = maximum_bill = self.bill
        for j,unit in enumerate(self.units):
            p = self.prices[j]
            h = cfg.haircuts[j]
            left = 0 if restriction(self.bars[j],low[j]) else low[j]*unit
            right = 0 if restriction(self.bars[j],high[j]) else high[j]*unit
            if sales is None:
                bottom = max(0.,-right)
                top = max(0.,-left)
                if self.finance[j] and not self.bars[j][2] and self.bars[j][4]<p<self.bars[j][3]:
                    top = p*(b.pos[0][j]+b.pos[1][j])
                ordinary = p*b.pos[0][j]
            else:
                bottom,top,ordinary = sales[j]
            debt = self.debt[j]+outstanding
            bill = maximum_bill
            credit = max(0.,bottom-ordinary)*sell
            maximum_bill = max(0.,bill-max(0.,credit-charge(j,credit,True,cfg)))
            outstanding = max(0.,outstanding-top*sell)
            # A local resource envelope depends only on this security
            # and the incoming bill range, not the other branching choices.
            key = j,bottom,top,ordinary,left,debt,bill
            cap = self.max_draw[j]
            minimum.append(max(0,int(round((bottom+left)/unit))))
            upper.append(int((min(cap/buy, max(0.,top+right))+self.buffer)/unit))
            if key in self.slices:
                levels.append(self.slices[key][0])
                integral.append(self.slices[key][1])
                continue
            # Split at the two ledger kinks: buy starts and credit
            # proceeds exceed outstanding principal plus interest.
            cuts = [bottom,top]
            if bottom < ordinary < top:
                cuts.append(ordinary)
            if bottom < -left < top:
                cuts.append(-left)
            if debt and bottom < ordinary+debt/sell < top:
                cuts.append(ordinary+debt/sell)
            edge = cap/buy-left
            if bottom < edge < top:
                cuts.append(edge)
            cuts.sort()
            options = []
            for a,z in zip(cuts,cuts[1:]):
                if a==z and bottom!=top:
                    continue
                # Fees and repayments are nondecreasing within a leg.
                fee = charge(j,a*sell,True,cfg) if a else 0.
                cost = charge(j,(a+left)*buy,False,cfg) if a+left>self.buffer else 0.
                net = max(0.,(a-ordinary)*sell-fee)
                principal_paid = min(self.debt[j],max(0.,net-bill))
                remaining = max(0.,p*b.pos[1][j]-max(0.,a-ordinary))
                loss = max(principal_paid*self.rate[j],self.release[j]-
                           min(remaining,self.debt[j]-principal_paid))
                bounds = []
                for x in (a,z):
                    y = max(0.,left+x)
                    # Upper envelope of proceeds after servicing this debt.
                    proceeds = max(min(ordinary,x)*sell,x*sell-fee-debt) if debt else x*sell-fee
                    cash = proceeds-y*buy-cost
                    margin = x*sell-fee-y*buy-cost+h*(y-x)-(1-h)*loss
                    initial = proceeds if self.finance[j] else cash
                    row = [initial,cash,cash+min(cap,y*buy),margin]
                    for (u,v,w),gain in zip(self.rows,self.gains):
                        row.append(u*cash+w*margin+gain[j]*min(cap,y*buy))
                    bounds.append(row)
                options.append(tuple(max(x,y) for x,y in zip(*bounds)))
            integral.append([tuple(LinearDomain.outward(v) for v in option) for option in options])
            self.slices[key] = options,integral[-1]
            levels.append(options)
        # No financing requires only the two wallet checks. A positive
        # financing leg must also satisfy both borrowing limits.
        eps = self.buffer
        free = self.cash+eps
        cash = free+sum(max(row[1] for row in group) for group in levels)
        if cash>=0:
            return True
        balances = [free,float('inf'),free,float('inf')]
        for u,v,w in self.rows:
            balances.append(u*free+v*self.limit+w*(self.margin+self.ordinary+eps)
                            if not w or (self.margin and cfg.Margin>=1.) else float('inf'))
        if not LinearDomain(balances).feasible(integral,proof):
            return False
        rules = [([-unit*buy for unit in self.units],cash)]+self.prefixes+self.limits
        if self.margin:
            room = self.margin+self.ordinary+sum(max(row[3] for row in group) for group in levels)
            rules.append(([-col[2]*unit*buy for col,unit in zip(self.columns,self.units)],room))
        if not LinearDomain.tighten(upper,rules,eps,proof,self.integer_rules):
            return False
        if single:
            # One order per purchase allows either zero or the whole
            # quantity on credit. Keep both alternatives until disproved.
            boxes = [[0]*len(upper)]
            for j,(a,z) in enumerate(zip(minimum,upper)):
                if a and z>=a:
                    boxes += [box[:j]+[z]+box[j+1:] for box in boxes]
            for box in boxes:
                fixed = [a if z else 0 for a,z in zip(minimum,box)]
                shifted = [(row,limit-sum(x*y for x,y in zip(row,fixed))) for row,limit in rules]
                if LinearDomain.tighten([z-a for a,z in zip(fixed,box)],shifted,eps,proof,self.integer_rules):
                    return True
            return False
        return True



def plan_sales_for_cash(account, book, bars, needed, orders, model):
    """Search integer boxes of additional sales. Only a settled plan can win."""
    cfg = book.cfg
    prices = [row[0] for row in bars]
    required = cash_need(book, prices, needed)
    if not required:
        return None
    cash_only = [0 if cfg.items[j]["finance"] else q for j,q in enumerate(needed)]
    # Do not churn to finance a fee. Respect indivisible lots per wallet
    # and the same cash-first order as the actual purchase pass.
    wallets = list(map(decimal,book.cash))
    for j in purchase_order(book):
        remaining = cash_only[j]//cfg.lots[j]
        cost = decimal(prices[j])*(1+decimal(cfg.Slippage))*int(cfg.lots[j])
        for owner in (ORDINARY,CREDIT):
            take = min(remaining,int(wallets[owner]//cost))
            remaining -= take
            wallets[owner] -= int(take)*cost
        if remaining:
            break
    else:
        return None

    mandatory = {(x["j"],x["owner"]): -x["qty"] for x in orders}
    possible = [(j,o) for j,(p,_,paused,high,low) in enumerate(bars)
                if not paused and low < p < high and cfg.items[j]["finance"]
                for o in (ORDINARY,CREDIT) if book.pos[o][j] >= cfg.lots[j]]
    resources = model.resources if model is not None else TradeResources(account,bars)
    buys = {j for j,q in enumerate(needed) if q}
    debts = resources.debt
    units = resources.units
    slip = cfg.Slippage
    best = None
    net_lots = [(needed[j]-sum(mandatory.get((j,o),0) for o in (0,1)))/cfg.lots[j]
                for j in range(cfg.n)]
    base = [[prices[j]*sum(mandatory.get((j,o),0) for o in (0,1))]*2+
            [prices[j]*mandatory.get((j,0),0)] for j in range(cfg.n)]
    def settle(group, counts):
        legs = mandatory.copy()
        quantities = needed[:]
        for key,count in zip(group,counts):
            j,o = key
            qty = count*cfg.lots[j]
            quantities[j] += qty
            legs[key] = legs.get(key,0)+qty
        if model is not None:
            model.audit["settlements"] += 1
        trial = deepcopy(account)
        result = []
        for (j,o),qty in sorted(legs.items()):
            leg = ticket(o,j,-qty,trade_price(prices[j],-slip),"sell",cfg)
            if leg["fee"] > leg["amount"] + trial.cash[o]:
                return None
            trial.fill(leg)
            result.append(leg)
        if purchases(trial,prices,quantities,result) and resources.accepts(result):
            return result

    # For a fixed target each additional sale also adds the same
    # replacement notional. Opposite slippage cancels in the sum.
    exact_units = [decimal(p)*int(q) for p,q in zip(prices,cfg.lots)]
    tolerance = decimal(resources.buffer)*2+Decimal("0.01")
    def notional(group,counts):
        return sum(exact_units[j]*int(q) for (j,o),q in zip(group,counts))

    def search(group,count):
        nonlocal best
        values = [units[j] for j,o in group]
        from heapq import heappop, heappush
        stack = [(sum(values),[1]*len(group),[book.pos[o][j]//cfg.lots[j] for j,o in group])]
        while stack:
            total,lo,hi = heappop(stack)
            worse = best and notional(group,lo)>best[2]+tolerance
            if worse and count==best[0][0]:
                if resources.trace is not None:
                    resources.trace.append(("turnover",net_lots,group,lo,hi,notional(group,lo),best[2]))
                continue
            sales = [row[:] for row in base]
            for (j,o),l,r,v in zip(group,lo,hi,values):
                sales[j][0] += l*v
                sales[j][1] += r*v
                if o==ORDINARY:
                    sales[j][2] += r*v
            single = best and (count==best[0][0] or
                                (count+1==best[0][0] and worse))
            proof = [] if resources.trace is not None else None
            if not resources.possible(net_lots,net_lots,sales,proof,single=single):
                if resources.trace is not None:
                    resources.trace.append(("box",net_lots,group,lo,hi,single,proof))
                continue
            if lo!=hi:
                i = max(range(len(group)),key=lambda k:(hi[k]-lo[k])*values[k])
                mid = (lo[i]+hi[i])//2
                upper,lower = lo[:],hi[:]
                upper[i],lower[i] = mid+1,mid
                heappush(stack,(sum(x*v for x,v in zip(upper,values)),upper,hi))
                heappush(stack,(total,lo,lower))
                continue
            result = settle(group,lo)
            if result:
                score = (len(result),round(sum(x["amount"] for x in result),2),
                         round(sum(x["fee"] for x in result),2),
                         tuple((x["symbol"],x["owner"],abs(x["qty"])) for x in result))
                if best is None or score < best[0]:
                    best = score,result,notional(group,lo)
    # Use only patterns inherited from surviving joint intervals.
    patterns = getattr(model,"active",None)
    def rank(group):
        return (len(set(mandatory).union(group))+len(buys.union(i for i,_ in group)),
                sum(debts[j] for j,o in group if o),group)
    from heapq import heappop, heappush
    interval = patterns if patterns is not None else (net_lots,net_lots,{})
    # Adding a leg can only increase or preserve the number of orders.
    # Generate children from this account's tradable residuals only.
    # Adjacent tiers with identical order incidence share both the open
    # frontier and its ordered prefix. A cutoff leaves later groups pending
    # for siblings that may have a different incumbent.
    shape = ("frontier",tuple(possible),tuple(sorted(mandatory)),tuple(sorted(buys)))
    prefix,frontier = interval[2].setdefault(shape,([],[(rank(()),0)]))
    index = 0
    while index<len(prefix) or frontier:
        key = prefix[index] if index<len(prefix) else frontier[0][0]
        count,_,group = key
        if best and count>best[0][0]:
            if resources.trace is not None:
                resources.trace.append(("orders",net_lots,group,count,best[0]))
            break
        if index==len(prefix):
            _,start = heappop(frontier)
            prefix.append(key)
            for i in range(start,len(possible)):
                heappush(frontier,(rank(group+(possible[i],)),i+1))
        index += 1
        if group and resources.compatible(interval,group):
            search(group,count)
    return best[1] if best else None


def restriction(bar, change):
    price,_,paused,high,low = bar
    if change and paused:
        return "paused"
    if change > 0 and price >= high:
        return "upper_limit"
    if change < 0 and price <= low:
        return "lower_limit"


def lot_change(amount, weight, price, held, lot):
    value = (amount*weight/price-held)/lot
    if abs(value-round(value)) < 1e-8:
        value = (Fraction(str(amount))*Fraction(str(weight))/Fraction(str(price))-int(held))/int(lot)
    return int(value)*lot


class TargetModel:
    """Common budget intervals and integer sales, with one settlement policy."""

    def __init__(self, account, bars, limit, limits=(), evidence=None):
        self.book, self.bars = account, bars
        self.prices = [r[0] for r in bars]
        self.cfg = cfg = account.cfg
        self.limit = Fraction(str(limit))
        self.held = account.quantity()
        self.units = [p*l for p,l in zip(self.prices,cfg.lots)]
        self.scale = [Fraction(str(w))/Fraction(str(p)) for w,p in zip(account.weights,self.prices)]
        self.resources = TradeResources(account,bars)
        self.evidence = evidence
        self.resources.trace = [] if evidence is not None else None
        self.resources.limits = list(limits)
        for row,cap in self.resources.limits:
            if len(row)!=cfg.n or any(type(x)!=int or x<0 for x in tuple(row)+(cap,)):
                raise ValueError("expected nonnegative integer exposure rule")
        self.ratios = [(v.numerator,v.denominator,int(h),int(q))
                       for v,h,q in zip(self.scale,self.held,cfg.lots)]
        self.audit = dict(ranges=0, settlements=0, tiers=0, excluded={})

    def target(self, b, side=0):
        # Exact one-sided limits, even if a jump lies between adjacent floats.
        result = []
        for num,den,held,lot in self.ratios:
            raw = num*b.numerator-held*den*b.denominator
            k,rem = divmod(abs(raw),lot*den*b.denominator)
            if raw < 0:
                k = -k
            if num and not rem and k*side < 0:
                k += side
            result.append(k)
        return result

    def edge(self, i, k):
        num,den,h,q = self.ratios[i]
        return Fraction((h+k*q)*den,num)

    def describe(self, lots):
        lo, hi = Fraction(0), self.limit
        left = right = True
        for i,k in enumerate(lots):
            if not self.scale[i]:
                continue
            a = self.edge(i,k-int(k<=0))
            b = self.edge(i,k+int(k>=0))
            if a >= lo:
                left = k>0 and (a>lo or left)
                lo = a
            if b <= hi:
                right = k<0 and (b<hi or right)
                hi = b
        if lo>hi or (lo==hi and not (left and right)):
            raise ValueError("no common budget for selected targets")
        self.audit.update(net_lots=lots,lower=float(lo),upper=float(hi),
                          exact=[str(lo),str(hi)],closed=[left,right])
        chosen = float(hi)
        if Fraction(str(chosen))>hi or (not right and Fraction(str(chosen))==hi):
            chosen = float(np.nextafter(chosen,-np.inf))
        if self.target(Fraction(str(chosen)))!=lots:
            # A scalar may not encode a singleton; the exact interval is authoritative.
            self.audit["exact_budget"] = str((lo+hi)/2)
            chosen = float((lo+hi)/2)
        return chosen

    def solve(self, plan):
        # Partition on an actual target jump. Higher subtrees have strictly
        # greater sum(net_lots); both sides survive unless proven dominated.
        full = self.target(self.limit)
        # Test the unrestricted plan once for the user-facing fee warning,
        # even when the resource proof can already reject the entire range.
        warning = {}
        if min(full)>=0:
            # A buy-only shortfall can be diagnosed on the opening wallet.
            # With sales, only the actual settlement path establishes cash.
            attempt(self.book,self.bars,None,diagnostics=warning,targets=full,direct_only=True)
        stack = [(self.target(Fraction(0)),full,None)]
        while stack:
            low,high,patterns = stack.pop()
            self.audit["ranges"] += 1
            certificate = [] if self.evidence is not None else None
            reason = None if self.resources.possible(low,high,proof=certificate) else "resources"
            if reason and self.evidence is not None:
                self.evidence.append((low,high,certificate))
            if reason:
                counts = self.audit["excluded"]
                counts[reason] = counts.get(reason,0)+1
                continue
            if low!=high:
                # Branch patterns before the individual tiers. The empty
                # pattern represents the direct settlement, without churn.
                if patterns is None and sum(high)-sum(low)<=max(2,self.cfg.n*2):
                    patterns = (low,high,{})
                i = max(range(self.cfg.n),key=lambda j:(high[j]-low[j])*self.units[j])
                first = (low[i]+high[i]+1)//2
                jump = self.edge(i,first if first>0 else first-1)
                stack.append((low,self.target(jump,-1 if first>0 else 0),patterns))
                stack.append((self.target(jump,0 if first>0 else 1),high,patterns))
                continue
            self.active = patterns
            self.audit["tiers"] += 1
            orders,blocked,ok = attempt(self.book,self.bars,None,diagnostics=plan if high==full else None,
                                        model=self,targets=high)
            if ok:
                self.audit["restrictions"] = [[i,restriction(self.bars[i],high[i])] for i in blocked]
                if high!=full and warning:
                    # Legacy buy-only notice concerns credit capacity before
                    # inventory limits. Test that relaxation after settlement,
                    # never use it to reject or rank an executable trade.
                    capacity = [(0.,cap,self.book.pos[ORDINARY][i]*self.prices[i])
                                for i,cap in enumerate(self.resources.max_draw)]
                    if self.resources.possible(full,full,capacity):
                        plan.update(warning)
                plan.update(orders=orders,blocked=blocked,budget=self.describe(high),solution=dict(self.audit))
                return
            counts = self.audit["excluded"]
            counts["unfunded_lots"] = counts.get("unfunded_lots",0)+1
        raise ValueError("no valid zero-budget settlement")


def attempt(account, bars, amount, liquidate=False, topup=False, diagnostics=None, model=None, targets=None, direct_only=False):
    book = deepcopy(account)
    orders, blocked = [], []
    prices = [r[0] for r in bars]
    needed = [0]*book.cfg.n
    for j, held in enumerate(book.quantity()):
        price, _, paused, high, low = bars[j]
        lot = book.cfg.lots[j]
        change = (targets[j]*lot if targets is not None else
                  -held if liquidate else lot_change(amount,book.weights[j],price,held,lot))
        if topup and change < 0:
            continue
        if restriction(bars[j],change):
            blocked.append(j)
        elif change < 0:
            sell(book, j, -change, price, orders, liquidate, blocked)
        elif change:
            needed[j] = change
    if not topup and not liquidate and not direct_only:
        converted = plan_sales_for_cash(account,book,bars,needed,orders,model)
        if converted:
            return converted, blocked, True
    feasible = purchases(book, prices, needed, orders, diagnostics)
    return orders, blocked, feasible and (model is None or model.resources.accepts(orders))


def due_sales(book, bars, result):
    for j, held in enumerate(book.pos[CREDIT]):
        need = book.maturity_amount()+book.arrears()
        if need <= decimal(.005):
            break
        if not held:
            continue
        price, _, paused, _, low = bars[j]
        if paused or price <= low:
            result["blocked"].append(j)
            continue
        price = trade_price(price,-book.cfg.Slippage)
        lot = book.cfg.lots[j]
        # Net proceeds are monotone. Check the same executed price,
        # fee and cash calculation as settlement, including odd tails.
        low_lots,high_lots = 1,(held+lot-1)//lot
        while low_lots < high_lots:
            mid = (low_lots+high_lots)//2
            leg = ticket(CREDIT,j,-mid*lot,price,"repay",book.cfg)
            if decimal(leg["amount"])-decimal(leg["fee"]) >= need:
                high_lots = mid
            else:
                low_lots = mid+1
        order = ticket(CREDIT,j,-min(held,low_lots*lot),price,"repay",book.cfg)
        if not book.permits_sale(order):
            result["blocked"].append(j)
            continue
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
    elif getattr(account,"pending_dates",None):
        plan.update(reason="calendar", pending_dates=account.pending_dates)
    elif action == "flat":
        plan.update(target=[0.]*account.cfg.n, reason="flat")
    elif weekly and any(account.quantity()) and action == "hold" and not account.retry and not adjust(current,account.weights,account.cfg):
        orders, blocked, ok = attempt(account,bars,budget,topup=True,diagnostics=plan)
        plan.update(reason="invest",orders=orders,blocked=blocked, funding_gap=not ok)
    elif action == "restore" or account.retry or weekly:
        plan.update(reason="rebalance",original_budget=budget)
        TargetModel(account,bars,budget).solve(plan)
        if plan["budget"] < budget:
            plan["reduced_by"] = budget-plan["budget"]
    if plan["reason"] in ("invest","rebalance"):
        plan["unspent"] = ("blocked" if plan["blocked"] else "funding" if plan.get("reduced_by") or plan.get("funding_gap")
                           else "target_or_lot")
    if getattr(account,"pending_dates",None) or (plan["blocked"] and account.calendar_gap()):
        plan["pending_dates"] = account.unknown_dates()
    account.deferred = weekly and plan["reason"] in ("maturity","calendar")
    if plan["reason"] == "rebalance" and (action == "restore" or account.retry):
        plan["recovery"] = True
    if plan["reason"] not in ("maturity","calendar"):
        account.retry = bool(plan.get("recovery") and plan["blocked"])
    return plan


def independent_sale(book, orders, leg):
    """After shortfall never submit a round-trip sale or spend pending cash."""
    j,owner = leg["j"],leg["owner"]
    return (leg["qty"] < 0 and book.pos[owner][j] >= -leg["qty"]
            and leg["amount"]+book.cash[owner] >= leg["fee"]
            and not any(x["j"]==j and x["qty"]>0 for x in orders))


def reconcile_recovery(book, plan, rejected):
    if plan.get("recovery") and rejected:
        book.retry = True


METHODS = {"sell":"卖出", "repay":"卖券还款", "ordinary":"现金买入",
           "collateral":"担保品买入（现金）", "finance":"融资买入"}


def announced_splits(codes, day, signal_day, announcements):
    # Only the published schedule can inform an estimate. A later resumption
    # changes the execution date, never the schedule known at an earlier close.
    schedule = announcements.get(day, {})
    ratios = []
    for code in codes:
        released, ratio = schedule.get(code, (None, 1))
        ratios.append(ratio if released and released < signal_day else 1)
    return ratios


def preview(book, signal, closes, next_day, weekly, splits, hold_buys=False):
    if not next_day:
        return None
    copy = deepcopy(book)
    copy.begin(next_day, splits)
    prices = [float(price)/float(ratio) for price,ratio in zip(closes, splits)]
    bars = [[price, None, False, float("inf"), 0.] for price in prices]
    result = plan(copy, bars, weekly)
    if hold_buys:
        result["orders"] = [leg for leg in result["orders"] if independent_sale(copy,result["orders"],leg)]
    if not hold_buys and book.last is not None and not (result["orders"] or result["blocked"] or result["reason"] in ("exit","maturity","calendar")
            or book.guard.action == "restore" or copy.paid != book.paid):
        return None
    result.update(direct=copy.direct, maturity_due=copy.direct+copy.maturing(), signal_date=signal["day"], trade_date=next_day,
                  interest_due=sum(copy.due)-sum(book.paid))
    result["notice"] = notice(copy, result, prices)
    if hold_buys:
        result["notice"]["text"] = "平台账未核实，暂停买入，目标仅供核对。"+result["notice"]["text"]
    return result


def notice(book, result, prices):
    budget = result["budget"]
    before = book.quantity()
    due_before = book.due[1]
    before_debt = book.debt()+book.direct_principal
    lines = ["M09 模拟计划 %s → %s，按收盘估算，开盘复核" %
             (result["signal_date"], result["trade_date"]), "可部署 %.2f元" % budget]
    if result.get("pending_dates"):
        lines.append("还款日历待确认，暂停相关操作 "+",".join(result["pending_dates"]))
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
