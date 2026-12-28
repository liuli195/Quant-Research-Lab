"""Portable M09 rules. Only numpy and the standard library are required."""
from copy import deepcopy
from datetime import date, timedelta

import numpy as np

SYMBOLS = ("159985.XSHE", "511090.XSHG", "512890.XSHG", "513100.XSHG", "518880.XSHG", "600900.XSHG")


def allocation(prices):
    prices = np.asarray(prices, dtype=float)
    if prices.shape != (100, 6) or not np.isfinite(prices).all() or prices.min() <= 0:
        raise ValueError("need 100 valid common closes")
    vol = np.diff(np.log(prices), axis=0)[-60:].std(axis=0, ddof=1) * np.sqrt(252)
    inverse = 1 / (vol + 1e-10)
    weights = np.sqrt(inverse / inverse.sum())
    weights /= weights.sum()
    risk = np.std(np.diff(np.log(prices[-41:]), axis=0) @ weights, ddof=1) * np.sqrt(252)
    return weights.tolist(), vol.tolist(), float(risk)


def adjust(current, target):
    return sum(abs(a-b) for a, b in zip(current, target)) > .10 + 1e-12


class Index:
    def __init__(self):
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
        traded = self.weights is None or (target is not None and adjust(self.weights, target))
        if traded:
            self.weights = target
        self.move(values[2] / values[1])
        self.closes = self.closes[-99:] + [self.level]
        row = dict(day=day, value=self.level, weights=self.weights, target=target, traded=traded)
        for n in (40, 100):
            row["ma%d" % n] = float(np.mean(self.closes[-n:])) if len(self.closes) >= n else None
        return row

    def normalize(self):
        self.closes = [x * (1000. / self.level) for x in self.closes]
        self.level = 1000.


class Protection:
    """Only fills, never order submission, start a fresh cycle."""
    def __init__(self):
        self.peak = self.previous = 1500000.
        self.action = "hold"
        self.below = False

    def check(self, value, held, index):
        if self.action == "restore" and held:
            self.peak = self.previous
            self.action = "hold"
        self.previous = value
        self.peak = max(self.peak, value)
        if held:
            if value <= .92 * self.peak + 1e-7:
                self.action = "exit"
        elif self.action in ("exit", "flat"):
            ready = index["ma100"] is not None
            above = ready and index["ma40"] > index["ma100"]
            self.action = "restore" if self.below and above else "flat"
            self.below = ready and not above
        return self.action

ORDINARY, CREDIT = 0, 1
HAIRCUT = (.9, .9, .9, .9, .9, .7)
CAP, FACILITY = 700000., 1350000.


def dot(qty, prices):
    return float(np.dot(qty, prices))


def charge(j, value, sell):
    return max(5., value * .0001) + (value * (.00051 if sell else .00001) if j == 5 else 0.)


def ticket(owner, j, qty, price, method):
    value = abs(qty) * price
    return dict(owner=owner, j=j, symbol=SYMBOLS[j], qty=qty, method=method,
                price=price, amount=value, fee=charge(j, value, qty < 0))


class Accounts:
    """Virtual ownership. Real trades are never an input."""
    def __init__(self, ordinary=0, limits=None):
        limits = {} if limits is None else limits
        if not isinstance(limits, dict) or set(limits)-{"broker", "frozen", "per_symbol"}:
            raise ValueError("invalid credit limits")
        per = limits.get("per_symbol", {})
        if not isinstance(per, dict) or set(per)-set(SYMBOLS):
            raise ValueError("invalid security limits")
        self.ceiling = limits.get("broker", FACILITY)
        self.reserved = limits.get("frozen", 0)
        self.caps = [per.get(code, CAP) for code in SYMBOLS]
        if any(type(x) not in (int,float) or not np.isfinite(x) or x < 0
               for x in self.caps+[self.ceiling,self.reserved]):
            raise ValueError("negative or missing credit limit")
        self.caps[0] = 0
        self.registered = []
        if not 0 <= ordinary <= 800000:
            raise ValueError("invalid ordinary balance")
        self.cash = [float(ordinary), 800000. - ordinary]
        self.pos = [[0]*6, [0]*6]
        self.loans = []
        self.interest = [0., 0.]
        self.paid = [0., 0.]
        self.due = [0., 0.]
        self.last = None
        self.rights = []
        self.guard = Protection()
        self.weights = None
        self.retry = False
        self.deferred = False
        self.frozen = False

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

    def ratio(self, prices, closing=False):
        owed = self.debt() * (1 + (.04/365 if closing else 0)) + self.interest[1] - self.paid[1]
        return (self.cash[1] + dot(self.pos[1], prices))/owed if owed > .005 else None

    def capacity(self, prices):
        collateral = self.cash[1] + dot(self.pos[1], np.asarray(prices)*HAIRCUT)
        for j, principal, quantity in self.loans:
            value = prices[j] * quantity
            gain = value - principal
            collateral -= value * HAIRCUT[j]
            collateral += gain * (HAIRCUT[j] if gain > 0 else 1.)
        debt = self.debt()
        margin = collateral - debt - (self.interest[1] - self.paid[1])
        ratio = self.ratio(prices)
        if self.frozen or (ratio is not None and ratio <= 1.5):
            return 0.
        return max(0., min(CAP-debt, FACILITY-debt-self.reserved,
                           self.ceiling-debt-self.reserved, margin-self.reserved))

    def available_for(self, j):
        return max(0., self.caps[j]-sum(x[1] for x in self.loans if x[0] == j))

    def repay(self, j, proceeds):
        # Related contracts first, then older outstanding balances.
        for loan in sorted(self.loans, key=lambda x: x[0] != j):
            amount = min(loan[1], proceeds)
            loan[2] *= 1 - amount/loan[1]
            loan[1] -= amount
            proceeds -= amount
        self.loans = [x for x in self.loans if x[1] > 1e-7]
        return proceeds

    def fill(self, order):
        owner, j, qty = order["owner"], order["j"], order["qty"]
        amount, fee = order["amount"], order["fee"]
        self.pos[owner][j] += qty
        if qty < 0:
            net = amount-fee
            self.cash[owner] += self.repay(j, net) if owner == CREDIT and net > 0 else net
            # Selling below cost may leave an unsecured principal balance.
            remaining = self.pos[CREDIT][j]
            for loan in self.loans:
                if loan[0] == j:
                    loan[2] = min(loan[2], remaining)
                    remaining -= loan[2]
        elif order["method"] == "finance":
            if j == 0 or owner != CREDIT:
                raise ValueError("ineligible loan")
            self.loans.append([j, amount, qty])
            self.cash[owner] -= fee
        else:
            self.cash[owner] -= amount + fee
        if min(self.cash) < -.005 or self.pos[owner][j] < 0 or self.debt() > CAP+.005:
            raise ValueError("invalid settlement")

    def begin(self, day, splits):
        today = date.fromisoformat(day)
        if self.last and today <= self.last:
            raise ValueError("non-increasing day")
        cursor = self.last or today
        while cursor < today:
            self.interest[0] += 300000*.04/365
            self.interest[1] += self.debt()*.04/365
            cursor += timedelta(days=1)
            if cursor.day == 1:
                self.due = [round(v, 2) for v in self.interest]
        self.last = today
        self.rights.extend(right for ex, right in self.registered if ex == day)
        self.registered = [(ex, right) for ex, right in self.registered if ex > day]
        for j, factor in enumerate(splits):
            for positions in self.pos:
                positions[j] = int(round(positions[j]*factor))
            for loan in self.loans:
                if loan[0] == j:
                    loan[2] *= factor
        self.pay()

    def pay(self):
        for lender in (0,1):
            for owner in ((0,1) if lender == 0 else (1,)):
                amount = min(self.cash[owner], self.due[lender]-self.paid[lender])
                self.cash[owner] -= amount
                self.paid[lender] += amount

    def finish(self, prices, signal, dividends=()):
        for j, ex, pay, per_share in dividends:
            for owner in (0,1):
                self.registered.append((ex, (pay, owner, self.pos[owner][j]*per_share)))
        self.pay()
        settled = [x for x in self.rights if x[0] <= signal["day"]]
        for _, owner, amount in settled:
            self.cash[owner] += amount
        self.rights = [x for x in self.rights if x[0] > signal["day"]]
        preview = [self.interest[0]+300000*.04/365, self.interest[1]+self.debt()*.04/365]
        assets = self.assets(prices)
        equity = assets - 300000 - self.debt() - sum(preview) + sum(self.paid)
        value = equity + sum(preview) + 1000000
        action = self.guard.check(value, any(self.quantity()), signal)
        ratio = self.ratio(prices, True)
        self.frozen = ratio is not None and ratio <= 1.5
        alert = None if not self.frozen else ("risk" if ratio <= 1.3 else "warning")
        return dict(dividends=settled, pending=sum(x[2] for x in self.rights), cash=self.cash[:], positions=deepcopy(self.pos), assets=assets, equity=equity,
                    debt=self.debt(), interest=preview, paid=self.paid[:], ratio=ratio, alert=alert,
                    transferable=ratio is None or ratio > 3, capacity=self.capacity(prices),
                    action=action, peak=self.guard.peak, protection_value=value,
                    drawdown=1-value/self.guard.peak, arrears=sum(self.due)-sum(self.paid))


def sell(book, j, quantity, price, orders):
    for owner in ((1,0) if book.debt() else (0,1)):
        lots = min(quantity, book.pos[owner][j])
        if lots:
            method = "repay" if owner and book.debt() else "sell"
            order = ticket(owner, j, -lots, price*.9995, method)
            book.fill(order)
            orders.append(order)
            quantity -= lots


def purchases(book, prices, needed, orders):
    # Reserve cash for the non-margin instrument first, finance the stock last.
    for owner, method in ((0,"ordinary"), (1,"collateral"), (1,"finance")):
        for j in sorted(range(6), key=lambda j: book.available_for(j)):
            if not needed[j] or (method == "finance" and j == 0):
                continue
            price = prices[j]*1.0005
            limit = min(book.capacity(prices), book.available_for(j)) if method == "finance" else book.cash[owner]
            if method == "collateral" and book.debt() < CAP:
                # Leave enough cash for commissions on the remaining financed lots.
                limit = max(0., limit - min(110., max(0., dot(needed, prices)-limit)*.00011 + 30))
            qty = min(needed[j], int(limit/(100*price))*100)
            while qty:
                order = ticket(owner, j, qty, price, method)
                if method == "finance":
                    cost = order["fee"]
                    if order["amount"]+cost+qty*(price-prices[j]) > limit:
                        qty -= 100
                        continue
                else:
                    cost = order["fee"]+order["amount"]
                if cost <= book.cash[owner] and (method == "finance" or cost <= limit):
                    book.fill(order)
                    orders.append(order)
                    needed[j] -= qty
                    break
                qty -= 100
    return not any(needed)


def attempt(account, bars, amount, liquidate=False):
    book = deepcopy(account)
    orders, blocked = [], []
    prices = [r[0] for r in bars]
    needed = [0]*6
    for j, held in enumerate(book.quantity()):
        price, _, paused, high, low = bars[j]
        change = -held if liquidate else int((amount*book.weights[j]/price-held)/100)*100
        if change and (paused or (change > 0 and price >= high) or (change < 0 and price <= low)):
            blocked.append(j)
        elif change < 0:
            sell(book, j, -change, price, orders)
        elif change:
            needed[j] = change
    feasible = purchases(book, prices, needed, orders)
    return orders, blocked, feasible


def raise_interest(book, bars, result):
    prices = [r[0] for r in bars]
    for owner in (ORDINARY, CREDIT):
        missing = sum(book.due)-sum(book.paid) if owner else book.due[0]-book.paid[0]
        if missing <= .005:
            continue
        # A credit sale releases spendable cash only after the broker is repaid.
        required = missing + (book.debt() if owner else 0.)
        held = dot(book.pos[owner], prices)
        for j, q in enumerate(book.pos[owner]):
            if not q:
                continue
            if bars[j][2] or prices[j] <= bars[j][4]:
                result["blocked"].append(j)
                continue
            qty = min(q, int(np.ceil(q*required/held/100))*100)
            method = "repay" if owner and book.debt() else "sell"
            leg = ticket(owner, j, -qty, prices[j]*.9995, method)
            if leg["amount"] > leg["fee"]:
                book.fill(leg)
                result["orders"].append(leg)
        book.pay()


def plan(account, bars, scheduled):
    if scheduled is not None:
        account.weights = scheduled
    action = account.guard.action
    prices = [r[0] for r in bars]
    assets = sum(account.cash) + dot(account.quantity(), prices)
    budget = max(0., assets + account.capacity(prices))
    current = [p*q/budget if budget else 0. for p,q in zip(prices, account.quantity())]
    plan = dict(opening=account.snapshot(prices), action=action, budget=budget, before=current, target=account.weights,
                orders=[], blocked=[], reason="hold")
    # begin() already paid available cash. A full exit covers all funding
    # sales too, so never delay protection or issue two sells for one lot.
    weekly = scheduled is not None or account.deferred
    if action != "exit" and sum(account.due)-sum(account.paid) > .005:
        raise_interest(deepcopy(account), bars, plan)
        plan.update(reason="payment")
    elif action == "exit":
        orders, blocked, _ = attempt(account, bars, 0, True)
        plan.update(orders=orders, blocked=blocked, target=[0.]*6, reason="exit")
    elif action == "flat":
        plan.update(target=[0.]*6, reason="flat")
    elif action == "restore" or account.retry or (weekly and adjust(current, account.weights)):
        # Search down only when the intended lots fail the per-account margin checks.
        low, high, size = 0., budget, budget
        plan.update(reason="rebalance")
        for _ in range(24):
            orders, blocked, ok = attempt(account, bars, size)
            if ok:
                plan.update(orders=orders, blocked=blocked, budget=size)
                if size == budget:
                    break
                low = size
            else:
                high = size
            size = (low+high)/2
        if plan["budget"] and weekly and action == "hold" and not account.retry:
            plan["before"] = [p*q/plan["budget"] for p,q in zip(prices, account.quantity())]
            if not adjust(plan["before"], account.weights):
                plan.update(reason="hold", orders=[], blocked=[])
    account.deferred = weekly and plan["reason"] == "payment"
    if plan["reason"] != "payment":
        account.retry = bool(plan["blocked"] and (action == "restore" or account.retry))
    return plan


METHODS = {"sell":"卖出", "repay":"卖券还款", "ordinary":"现金买入",
           "collateral":"担保品买入（现金）", "finance":"融资买入"}
NAMES = ("豆粕", "30年国债", "红利低波", "纳指", "黄金", "长江电力")


def preview(book, signal, closes, next_day, weekly, splits):
    if not next_day:
        return None
    copy = deepcopy(book)
    copy.begin(next_day, splits)
    prices = [price/ratio for price,ratio in zip(closes, splits)]
    bars = [[price, None, False, float("inf"), 0.] for price in prices]
    result = plan(copy, bars, weekly)
    if not (result["orders"] or result["blocked"] or result["reason"] in ("exit","payment")
            or book.guard.action == "restore" or copy.paid != book.paid):
        return None
    result.update(signal_date=signal["day"], trade_date=next_day,
                  interest_due=sum(copy.due)-sum(book.paid))
    result["notice"] = notice(copy, result, prices)
    return result


def notice(book, result, prices):
    budget = result["budget"]
    before = book.quantity()
    before_debt = book.debt()
    lines = ["M09 模拟计划 %s → %s，按收盘估算，开盘复核" %
             (result["signal_date"], result["trade_date"]), "可部署 %.2f元" % budget]
    accounts = ("普通", "信用")
    cash = [0.,0.]
    borrowed = 0.
    for n, leg in enumerate(result["orders"], 1):
        owner, method = leg["owner"], leg["method"]
        lines.append("%d %s %s %s%s %d股/份 %.2f元" % (
            n, accounts[owner], METHODS[method], leg["symbol"][:6], NAMES[leg["j"]],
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
        holdings.append(dict(code=SYMBOLS[j], current=current, after=after, target=target,
                             weight=result["target"][j], expected=after/budget if budget else None))
        lines.append("%s %s→%s 目标%s" % (NAMES[j],label(current),label(after),label(target)))
    lines.append("普通/信用现金买入 %.2f/%.2f元 付息应付%.2f元 还款%.2f元 新借%.2f元 余额%.2f元" %
                 (cash[0], cash[1], result["interest_due"], max(0., before_debt+borrowed-book.debt()),
                  borrowed, book.debt()))
    return dict(text="\n".join(lines), holdings=holdings, target_weights=result["target"],
                target_values=[h["target"] for h in holdings], pool=list(SYMBOLS),
                portfolio_total_value=budget, orders=result["orders"])
