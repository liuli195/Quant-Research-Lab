from builtins import any, all, sum, divmod
'M09 共用配置。金额用元，比例用小数，期限注明单位。'
import re
from copy import deepcopy
FIELDS = {'Own': (500000.0, 1.0, 1000000000000.0, '自有本金'), 'Bank': (300000.0, 0, 1000000000000.0, '银行借款'), 'Ordinary': (0.0, 0, 1000000000000.0, '普通账户现金'), 'FacilityLimit': (1350000.0, 0, 1000000000000.0, '唯一授信上限'), 'Frozen': (0.0, 0, 1000000000000.0, '冻结额度'), 'BankRate': (0.04, 0, 1, '银行年息'), 'BrokerRate': (0.04, 0, 1, '券商年息'), 'BankDays': (365, 1, 366, '银行计息天数'), 'BrokerDays': (360, 1, 366, '券商计息天数'), 'SettlementDay': (20, 1, 28, '月结日'), 'Months': (6, 1, 6, '合约月数'), 'LeadDays': (2, 0, 120, '主动提前还款交易日'), 'Margin': (1.0, 0.01, 10, '融资保证金比例'), 'Warning': (1.5, 1, 10, '警戒线'), 'Danger': (1.3, 1, 10, '平仓风险线'), 'Release': (1.4, 1, 10, '平仓解除线'), 'Transfer': (3.0, 1, 20, '提取线'), 'VolWindow': (60, 2, 2000, '风险收益率窗口'), 'RiskWindow': (40, 2, 2000, '组合波动观察窗口'), 'AnnualDays': (252, 1, 366, '年化天数'), 'Power': (0.5, 0, 4, '逆波动权重指数'), 'RebalanceThreshold': (0.1, 0, 1, '完整调仓偏差'), 'Drawdown': (0.08, 0.0001, 1, '日保护回撤'), 'FastWindow': (40, 1, 2000, '短均线'), 'SlowWindow': (100, 2, 2000, '长均线'), 'Commission': (0.0001, 0, 0.1, '双向佣金'), 'Minimum': (5.0, 0, 10000, '最低佣金'), 'Slippage': (0.0005, 0, 0.1, '单边滑点'), 'Stamp': (0.0005, 0, 0.1, '股票卖出印花税'), 'TransferFee': (1e-05, 0, 0.1, '股票双向过户费')}
ASSETS = {'159985.XSHE': dict(name='豆粕', kind='fund', finance=False, haircut=0.9, lot=100), '511090.XSHG': dict(name='30年国债', kind='fund', finance=True, haircut=0.9, lot=100), '512890.XSHG': dict(name='红利低波', kind='fund', finance=True, haircut=0.9, lot=100), '513100.XSHG': dict(name='纳指', kind='fund', finance=True, haircut=0.9, lot=100), '518880.XSHG': dict(name='黄金', kind='fund', finance=True, haircut=0.9, lot=100), '600900.XSHG': dict(name='长江电力', kind='stock', finance=True, haircut=0.7, lot=100)}
def key(field, code):
    return field + '_' + code.replace('.', '_')
def catalog(assets):
    fields = dict(FIELDS)
    for code, item in assets.items():
        if not re.fullmatch('[0-9]{6}\\.X(SHE|SHG)', code) or not isinstance(item, dict):
            raise ValueError('invalid asset')
        if set(item) != {'name', 'kind', 'finance', 'haircut', 'lot'} or item['kind'] not in ('stock', 'fund') or type(item['finance']) is not bool or (not isinstance(item['name'], str)) or (not item['name'].strip()) or (type(item['lot']) is not int) or (type(item['haircut']) not in (int, float)) or (not 0 <= item['haircut'] <= 1) or (not 1 <= item['lot'] <= 100000):
            raise ValueError('invalid metadata for ' + code)
        fields[key('Haircut', code)] = (float(item['haircut']), 0, 1, '担保折算率')
        fields[key('Lot', code)] = (item['lot'], 1, 100000, '整手单位')
        if item['finance']:
            fields[key('Limit', code)] = (1000000000000.0, 0, 1000000000000.0, '单券限额，仍受总授信约束')
    return fields
def normalize(raw):
    if not isinstance(raw, dict) or raw.get('project_id', 'm09') not in ('m09', 'strategy-004') or set(raw) - {'project_id', 'assets', 'universe', 'parameters', 'scenario_id'}:
        raise ValueError('invalid M09 configuration')
    assets = deepcopy(ASSETS)
    extra = raw.get('assets', {})
    if not isinstance(extra, dict):
        raise ValueError('invalid assets')
    assets.update(extra)
    fields = catalog(assets)
    if assets['159985.XSHE']['finance']:
        raise ValueError('159985.XSHE requires cash')
    pool = raw.get('universe', list(ASSETS))
    if not isinstance(pool, list) or not pool or any((not isinstance(s, str) for s in pool)) or (len(set(pool)) != len(pool)) or set(pool) - set(assets):
        raise ValueError('invalid asset pool')
    values = raw.get('parameters', {})
    if not isinstance(values, dict) or set(values) - set(fields):
        raise ValueError('unknown M09 parameter')
    if 'scenario_id' in raw and (set(values) != set(fields) or 'universe' not in raw or (not set(ASSETS) <= set(extra))):
        raise ValueError('incomplete M09 scenario')
    p = {}
    for name, (default, low, high, _) in fields.items():
        v = values.get(name, default)
        if type(v) not in (int, float) or not low <= v <= high or (type(default) is int and type(v) is not int):
            raise ValueError('invalid M09 ' + name)
        p[name] = type(default)(v)
    if not (p['FastWindow'] < p['SlowWindow'] and p['Danger'] < p['Release'] <= p['Warning'] < p['Transfer'] and (p['Ordinary'] <= p['Own'] + p['Bank']) and (p['Frozen'] <= p['FacilityLimit'])):
        raise ValueError('conflicting M09 parameters')
    result = dict(project_id=raw.get('project_id', 'm09'), universe=sorted(pool), assets=assets, parameters=p)
    if 'scenario_id' in raw:
        result['scenario_id'] = raw['scenario_id']
    return result
class Settings:

    def __init__(self, raw=None):
        self.data = normalize({} if raw is None else raw)
        self.__dict__.update(self.data['parameters'])
        self.codes = tuple(self.data['universe'])
        self.n = len(self.codes)
        self.items = [self.data['assets'][s] for s in self.codes]
        self.haircuts = [getattr(self, key('Haircut', s)) for s in self.codes]
        self.lots = [getattr(self, key('Lot', s)) for s in self.codes]
        self.caps = [getattr(self, key('Limit', s), 0.0) for s in self.codes]
        self.warm = max(self.SlowWindow, self.VolWindow + 1, self.RiskWindow + 1)
        self.cash = self.Own + self.Bank

    def describe(self):
        units = {'Own': '元', 'Bank': '元', 'Ordinary': '元', 'FacilityLimit': '元', 'Frozen': '元', 'Minimum': '元', 'Months': '自然月', 'LeadDays': '交易日', 'SettlementDay': '每月日期', 'BankDays': '自然日', 'BrokerDays': '自然日', 'AnnualDays': '交易日', 'Power': '指数', 'Lot': '股或份', 'Limit': '元'}
        links = {'FastWindow': '短线小于长线', 'SlowWindow': '短线小于长线', 'Ordinary': '不超过本金与银行贷款合计', 'Frozen': '不超过授信'}
        for k in ('Danger', 'Release', 'Warning', 'Transfer'):
            links[k] = '风险线小于解除线，解除线不高于警戒线，警戒线小于提取线'
        return {name: dict(default=d, minimum=lo, maximum=hi, description=desc, expandable=True, unit=units.get(name.split('_')[0], '交易日' if name.endswith('Window') else '比例'), constraint=links.get(name, '按范围及所属证券生效'), type='整数' if type(d) is int else '数值') for name, (d, lo, hi, desc) in catalog(self.data['assets']).items()}
'Portable M09 rules. Only numpy and the standard library are required.'
from bisect import bisect_right
from copy import deepcopy
from datetime import date, timedelta
from fractions import Fraction
from decimal import Decimal
import numpy as np
DEFAULT = Settings()
SYMBOLS = DEFAULT.codes
def ex_adjustment(code, ex, cash, known, source_id):
    if code == '600900.XSHG' and ex == '2023-07-21':
        if known != '2023-07-17' or source_id not in ('268802', 'STOCK_DIVIDEND:1217309077') or abs(cash - 0.8533) > 1e-09:
            raise ValueError('600900.XSHG 2023-07-21 分红公告不符')
        return 0.8211
    return cash
def allocation(prices, cfg=DEFAULT):
    prices = np.asarray(prices, dtype=float)
    if prices.shape != (cfg.warm, cfg.n) or not np.isfinite(prices).all() or prices.min() <= 0:
        raise ValueError('need enough valid common closes')
    vol = np.diff(np.log(prices), axis=0)[-cfg.VolWindow:].std(axis=0, ddof=1) * np.sqrt(cfg.AnnualDays)
    inverse = 1 / (vol + 1e-10)
    weights = (inverse / inverse.sum()) ** cfg.Power
    weights /= weights.sum()
    risk = np.std(np.diff(np.log(prices[-cfg.RiskWindow - 1:]), axis=0) @ weights, ddof=1) * np.sqrt(cfg.AnnualDays)
    return (weights.tolist(), vol.tolist(), float(risk))
def adjust(current, target, cfg=DEFAULT):
    return sum((abs(a - b) for a, b in zip(current, target))) > cfg.RebalanceThreshold + 1e-12
class Index:

    def __init__(self, cfg=DEFAULT):
        self.cfg = cfg
        self.level = 1000.0
        self.weights = None
        self.closes = []

    def move(self, relative):
        moved = np.asarray(self.weights) * relative
        self.level *= float(moved.sum())
        self.weights = (moved / moved.sum()).tolist()

    def step(self, day, previous, opening, close, target):
        values = np.asarray([previous, opening, close])
        if not np.isfinite(values).all() or values.min() <= 0:
            raise ValueError('missing index price')
        if self.weights is not None:
            self.move(values[1] / values[0])
        traded = self.weights is None or (target is not None and adjust(self.weights, target, self.cfg))
        if traded:
            self.weights = target
        self.move(values[2] / values[1])
        self.closes = self.closes[1 - self.cfg.SlowWindow:] + [self.level]
        row = dict(day=day, value=self.level, weights=self.weights, target=target, traded=traded)
        for n in (self.cfg.FastWindow, self.cfg.SlowWindow):
            row['ma%d' % n] = float(np.mean(self.closes[-n:])) if len(self.closes) >= n else None
        return row

    def normalize(self):
        self.closes = [x * (1000.0 / self.level) for x in self.closes]
        self.level = 1000.0
class Protection:
    """Only fills, never order submission, start a fresh cycle."""

    def __init__(self, cfg=DEFAULT, initial=1.0):
        self.cfg = cfg
        self.peak = self.previous = initial
        self.action = 'hold'
        self.below = False

    def check(self, value, held, index):
        if self.action == 'restore' and held:
            self.below = False
            self.peak = self.previous
            self.action = 'hold'
        self.previous = value
        self.peak = max(self.peak, value)
        if held:
            if value <= (1 - self.cfg.Drawdown) * self.peak + 1e-12:
                self.action = 'exit'
        elif self.action in ('exit', 'flat'):
            ready = index['ma%d' % self.cfg.SlowWindow] is not None
            above = ready and index['ma%d' % self.cfg.FastWindow] > index['ma%d' % self.cfg.SlowWindow]
            self.action = 'restore' if self.below and above else 'flat'
            self.below = ready and (not above)
        return self.action
ORDINARY, CREDIT = (0, 1)
def dot(qty, prices):
    return float(np.dot(qty, prices))
def extra_rate(j, sell, cfg):
    return cfg.TransferFee + (cfg.Stamp if sell else 0.0) if cfg.items[j]['kind'] == 'stock' else 0.0
def charge(j, value, sell, cfg=DEFAULT):
    extra = extra_rate(j, sell, cfg)
    if isinstance(value, Decimal):
        return max(decimal(cfg.Minimum), value * decimal(cfg.Commission)) + value * decimal(extra)
    return max(cfg.Minimum, value * cfg.Commission) + value * extra
def decimal(value):
    return Decimal(str(value))
def cash_change(balance, *flows):
    return float(decimal(balance) + sum(map(decimal, flows)))
def trade_price(quote, signed_slip):
    return float(decimal(quote) * (1 + decimal(signed_slip)))
def trade_amount(qty, price):
    return float(decimal(price) * int(abs(qty)))
def ticket(owner, j, qty, price, method, cfg=DEFAULT):
    value = trade_amount(qty, price)
    return dict(owner=owner, j=j, symbol=cfg.codes[j], qty=qty, method=method, price=price, amount=value, fee=float(charge(j, decimal(value), qty < 0, cfg)))
def validate_releases(releases):
    from datetime import datetime
    seen = set()
    for entry in releases:
        stamp = entry['known_at']
        dates = entry['days']
        if not entry['source'] or stamp in seen or (not dates) or (datetime.strptime(stamp, '%Y-%m-%dT%H:%M').strftime('%Y-%m-%dT%H:%M') != stamp) or (sorted(set(dates)) != dates) or (dates[-1] > entry['through']):
            raise ValueError('invalid calendar evidence')
        for value in dates + [entry['through']]:
            if date(*map(int, value.split('-'))).isoformat() != value:
                raise ValueError('invalid session date')
        seen.add(stamp)
def calendar_view(days, releases, day, opening):
    stamp = day + ('T09:30' if opening else 'T15:30')
    past = tuple(days[:bisect_right(days, day)])
    if not past or past[-1] != day:
        raise ValueError('missing observed trading day')
    eligible = [v for v in releases if v['known_at'] <= stamp and v['through'] >= day]
    if not eligible:
        return (past, dict(source='observed', known_at=stamp, through=day))
    version = max(eligible, key=lambda v: v['known_at'])
    dates = version['days']
    if not version['source'] or not dates or dates[-1] > version['through']:
        raise ValueError('invalid calendar release')
    return (past + tuple(dates[bisect_right(dates, day):]), {k: version[k] for k in ('source', 'known_at', 'through')})
class Accounts:
    """Virtual ownership. Real trades are never an input."""

    def __init__(self, ordinary=None, limits=None, cfg=DEFAULT, calendar=()):
        self.calendar = tuple(calendar)
        self.nav = 1.0
        self.performance = 1.0
        self.previous_interest = 0.0
        self.base = cfg.cash
        self.direct = 0.0
        self.locked = [0.0] * cfg.n
        self.collect = False
        self.cfg = cfg
        ordinary = cfg.Ordinary if ordinary is None else ordinary
        limits = {} if limits is None else limits
        if not isinstance(limits, dict) or set(limits) - {'broker', 'frozen', 'per_symbol'}:
            raise ValueError('invalid credit limits')
        per = limits.get('per_symbol', {})
        if not isinstance(per, dict) or set(per) - set(cfg.codes):
            raise ValueError('invalid security limits')
        self.ceiling = limits.get('broker', cfg.FacilityLimit)
        self.reserved = limits.get('frozen', cfg.Frozen)
        self.caps = [per.get(code, cap) for code, cap in zip(cfg.codes, cfg.caps)]
        if any((type(x) not in (int, float) or not np.isfinite(x) or x < 0 for x in self.caps + [self.ceiling, self.reserved])):
            raise ValueError('negative or missing credit limit')
        self.caps = [min(x, y) for x, y in zip(self.caps, cfg.caps)]
        self.registered = []
        if not 0 <= ordinary <= cfg.cash:
            raise ValueError('invalid ordinary balance')
        self.cash = [float(ordinary), cfg.cash - ordinary]
        self.pos = [[0] * cfg.n, [0] * cfg.n]
        self.loans = []
        self.interest = [0.0, 0.0]
        self.paid = [0.0, 0.0]
        self.due = [0.0, 0.0]
        self.last = self.inception = None
        self.payment_tails = []
        self.rights = []
        self.guard = Protection(cfg)
        self.weights = None
        self.retry = False
        self.deferred = False
        self.frozen = False

    def __deepcopy__(self, memo):
        memo[id(self.calendar)] = self.calendar
        memo[id(self.cfg)] = self.cfg
        result = object.__new__(type(self))
        result.__dict__ = deepcopy(self.__dict__, memo)
        return result

    def snapshot(self, prices):
        return dict(cash=self.cash[:], positions=deepcopy(self.pos), debt=self.debt(), contracts=deepcopy(self.loans), capacity=self.capacity(prices), ratio=self.ratio(prices), due=self.due[:], paid=self.paid[:], frozen=self.reserved, broker_ceiling=self.ceiling, caps=self.caps[:])

    def quantity(self):
        return [x + y for x, y in zip(*self.pos)]

    def debt(self):
        return sum((x[1] for x in self.loans))

    def assets(self, prices):
        return sum(self.cash) + dot(self.quantity(), prices) + sum((x[2] for x in self.rights))

    def ratio(self, prices):
        owed = self.debt() + self.interest[1] - self.paid[1]
        return (self.cash[1] + dot(self.pos[1], prices)) / owed if owed > 0.005 else None

    def capacity(self, prices, margin_only=False):
        collateral = self.cash[1] + dot(self.pos[1], np.asarray(prices) * self.cfg.haircuts)
        for j, principal, quantity, *_ in self.loans:
            value = prices[j] * quantity
            gain = value - principal
            collateral -= value * self.cfg.haircuts[j]
            collateral += gain * (self.cfg.haircuts[j] if gain > 0 else 1.0)
        debt = self.debt() + sum(self.locked)
        margin = collateral - debt * self.cfg.Margin - (self.interest[1] - self.paid[1])
        ratio = self.ratio(prices)
        if self.maturing() > 0.005 or getattr(self, 'pending_dates', None):
            return 0.0
        if self.frozen or (ratio is not None and ratio <= self.cfg.Warning):
            return 0.0
        if margin_only:
            return (margin - self.reserved) / self.cfg.Margin
        return max(0.0, min(self.cfg.FacilityLimit - debt - self.reserved, self.ceiling - debt - self.reserved, (margin - self.reserved) / self.cfg.Margin))

    def available_for(self, j):
        return max(0.0, self.caps[j] - self.locked[j] - sum((x[1] for x in self.loans if x[0] == j)))

    def use_calendar(self, observed, releases, day, opening):
        calendar, evidence = calendar_view(observed, releases, day, opening)
        if self.calendar != calendar:
            self.calendar = calendar
            for loan in self.loans:
                loan[3] = self.maturity(date(*map(int, loan[5].split('-'))))
        self.pending_dates = []
        self.evidence = evidence
        return evidence

    def maturity(self, origin=None):
        import calendar
        from bisect import bisect_left
        origin = origin or self.last
        y, m = divmod(origin.month - 1 + self.cfg.Months, 12)
        y, m = (origin.year + y, m + 1)
        day = date(y, m, min(origin.day, calendar.monthrange(y, m)[1])).isoformat()
        i = bisect_left(self.calendar, day)
        return self.calendar[i] if i < len(self.calendar) else day

    def unknown_dates(self):
        return [x[3] for x in self.loans if not self.calendar or x[3] > self.calendar[-1]]

    def calendar_gap(self):
        return any((not self.calendar or x[3] > self.calendar[-1] for x in self.loans))

    def amount_owed(self, loan):
        tail = next((v for item, v in self.payment_tails if item is loan), 0)
        return decimal(loan[1]) + decimal(loan[4]) + tail

    def maturing(self):
        return float(self.maturity_amount())

    def maturity_amount(self):
        from bisect import bisect_left
        if not self.loans:
            return Decimal(0)
        i = bisect_left(self.calendar, self.last.isoformat())
        if self.calendar_gap() and i + self.cfg.LeadDays >= len(self.calendar):
            if not hasattr(self, 'evidence'):
                raise ValueError('insufficient calendar for early repayment')
            self.pending_dates = self.unknown_dates()
        if not self.calendar:
            raise ValueError('insufficient calendar for early repayment')
        cutoff = self.calendar[min(i + self.cfg.LeadDays, len(self.calendar) - 1)]
        return sum((self.amount_owed(x) for x in self.loans if x[3] <= cutoff), Decimal(0))

    def repayment_order(self, j, proceeds, ordinary=False, partial=False):
        near = (self.last + timedelta(days=30)).isoformat()
        ordered = sorted(self.loans, key=lambda x: x[3])
        if not ordinary and j is not None and (proceeds > 0):
            end = min(near, self.calendar[-1]) if self.calendar else ''
            known = sum((x[3] <= end for x in ordered))
            through = getattr(self, 'evidence', {}).get('through', end)
            possible = known if through >= near else sum((x[3] <= near for x in ordered))

            def priority(k):
                rest = ordered[k:]
                return ordered[:k] + [x for x in rest if x[0] == j] + [x for x in rest if x[0] != j]

            def allocation(seq):
                remaining = decimal(proceeds)
                paid = [] if partial else {}
                for loan in seq:
                    if remaining <= 0:
                        break
                    part = min(remaining, self.amount_owed(loan))
                    if partial:
                        paid.append((id(loan), part))
                    else:
                        paid[id(loan)] = part
                    remaining -= part
                return paid
            choices = [priority(k) for k in range(known, possible + 1) if k == 0 or k == len(ordered) or ordered[k - 1][3] != ordered[k][3]]
            if len(choices) > 1 and any((allocation(seq) != allocation(choices[0]) for seq in choices[1:])):
                return None
            ordered = choices[0]
        return ordered

    def permits_sale(self, order):
        if order['method'] != 'repay' or not self.calendar_gap():
            return True
        net = decimal(order['amount']) - decimal(order['fee']) - self.arrears()
        return self.repayment_order(order['j'], net, partial=True) is not None

    def repay(self, j, proceeds, *, ordinary=False):
        ordered = self.repayment_order(j, proceeds, ordinary)
        if ordered is None:
            raise ValueError('insufficient calendar for repayment priority')
        proceeds = decimal(proceeds)
        for loan in ordered:
            if proceeds <= 0:
                break
            if ordinary and loan[0] != j:
                continue
            total = self.amount_owed(loan)
            remaining = max(Decimal(0), total - proceeds)
            share = remaining / total
            principal = float(decimal(loan[1]) * share) if loan[4] else float(remaining)
            interest = float(remaining - decimal(principal)) if loan[4] else 0.0
            if principal < interest:
                interest = float(decimal(loan[4]) * share)
                principal = float(remaining - decimal(interest))
            paid = cash_change(loan[4], -interest)
            self.due[1] = cash_change(self.due[1], paid)
            self.paid[1] = cash_change(self.paid[1], paid)
            self.locked[loan[0]] = cash_change(self.locked[loan[0]], loan[1], -principal)
            proceeds = max(Decimal(0), proceeds - total)
            loan[1], loan[2], loan[4] = (principal, loan[2] * float(share), interest)
            self.payment_tails = [(item, v) for item, v in self.payment_tails if item is not loan]
            tail = remaining - decimal(principal) - decimal(interest)
            if tail:
                self.payment_tails.append((loan, tail))
        self.loans = [x for x in self.loans if self.amount_owed(x) > 0]
        return float(proceeds)

    def mark(self, prices):
        assets = self.assets(prices)
        if self.base <= 0 or assets <= 0:
            raise ValueError('non-positive investment assets')
        self.nav *= assets / self.base
        self.base = assets

    def fill(self, order):
        owner, j, qty = (order['owner'], order['j'], order['qty'])
        amount, fee = (order['amount'], order['fee'])
        before = self.assets(self.open_prices)
        self.pos[owner][j] += qty
        if qty < 0:
            net = decimal(amount) - decimal(fee)
            if owner == CREDIT and net > 0:
                net = self.repay(j, self.pay_bill_and_return_balance(net), ordinary=order['method'] == 'sell')
            self.cash[owner] = cash_change(self.cash[owner], net)
            remaining = self.pos[CREDIT][j]
            for loan in self.loans:
                if loan[0] == j:
                    loan[2] = min(loan[2], remaining)
                    remaining -= loan[2]
        elif order['method'] == 'finance':
            if not self.cfg.items[j]['finance'] or owner != CREDIT:
                raise ValueError('ineligible loan')
            self.loans.append([j, amount, qty, self.maturity(), 0.0, self.last.isoformat()])
            self.cash[owner] = cash_change(self.cash[owner], -fee)
            before += amount
        else:
            self.cash[owner] = cash_change(self.cash[owner], -amount, -fee)
        if min(self.cash) < -0.005 or self.pos[owner][j] < 0 or self.debt() > self.cfg.FacilityLimit + 0.005:
            raise ValueError('invalid settlement')
        self.pay()
        self.nav *= 1 - (fee + qty * (order['price'] - self.open_prices[j])) / before
        self.base = self.assets(self.open_prices)

    def begin(self, day, splits):
        today = date(*map(int, day.split('-')))
        if self.last and today <= self.last:
            raise ValueError('non-increasing day')
        cursor = self.last or today
        cfg = self.cfg
        while cursor < today:
            cursor += timedelta(days=1)
            self.interest[0] += cfg.Bank * cfg.BankRate / cfg.BankDays
            for loan in self.loans:
                charge = loan[1] * cfg.BrokerRate / cfg.BrokerDays
                loan[4] += charge
                self.interest[1] += charge
            if cursor.day == cfg.SettlementDay:
                self.collect = True
        self.last = today
        self.locked = [0.0] * cfg.n
        self.rights.extend((right for ex, right in self.registered if ex == day))
        self.registered = [(ex, right) for ex, right in self.registered if ex > day]
        for j, factor in enumerate(splits):
            for positions in self.pos:
                positions[j] = int(round(positions[j] * factor))
            for loan in self.loans:
                if loan[0] == j:
                    loan[2] *= factor

    def arrears(self):
        return max(Decimal(0), decimal(self.due[1]) - decimal(self.paid[1]))

    def pay_bill_and_return_balance(self, proceeds):
        amount = min(max(Decimal(0), decimal(proceeds)), self.arrears())
        self.paid[1] = float(decimal(self.paid[1]) + amount)
        return decimal(proceeds) - amount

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
                loan[4] = 0.0
            self.collect = False
        cash = self.pay_bill_and_return_balance(self.cash[CREDIT])
        available = min(self.maturity_amount(), max(Decimal(0), cash))
        self.direct = float(available)
        principal = self.debt()
        if available:
            cash += decimal(self.repay(None, available)) - available
        self.cash[CREDIT] = float(cash)
        self.direct_principal = principal - self.debt()
        self.base = self.assets(prices)

    def settle(self, day):
        settled = [x for x in self.rights if x[0] <= day]
        for _, owner, amount in settled:
            self.cash[owner] = cash_change(self.cash[owner], amount)
        self.rights = [x for x in self.rights if x[0] > day]
        self.pay()
        return settled

    def finish(self, prices, signal, dividends=(), ledger=None):
        for j, ex, pay, per_share in dividends:
            for owner in (0, 1):
                self.registered.append((ex, (pay, owner, self.pos[owner][j] * per_share)))
        self.mark(prices)
        settled = self.settle(signal['day'])
        assets = self.assets(prices)
        if ledger is not None:
            if abs(assets - ledger) > 0.005:
                raise ValueError('portfolio value mismatch')
            assets = ledger
        self.base = assets
        accrued = [self.interest[0] + self.cfg.Bank * self.cfg.BankRate / self.cfg.BankDays, self.interest[1]]
        cost = sum(accrued) - self.previous_interest
        if not 0 <= cost < self.open_assets:
            raise ValueError('invalid performance interest or opening assets')
        self.performance *= self.nav / self.previous_nav * (1 - cost / self.open_assets)
        self.previous_interest = sum(accrued)
        equity = assets - self.cfg.Bank - self.debt() - sum(accrued) + self.paid[1]
        if equity <= 0:
            raise ValueError('own capital exhausted: ' + signal['day'])
        action = self.guard.check(self.nav, any(self.quantity()), signal)
        ratio = self.ratio(prices)
        self.frozen = ratio is not None and ratio <= self.cfg.Warning
        alert = None if not self.frozen else 'risk' if ratio <= self.cfg.Danger else 'warning'
        if self.maturing() > 0.005:
            alert = 'overdue' if any((x[3] <= signal['day'] for x in self.loans)) else 'maturity'
        self.inception = self.inception or self.last
        days = (self.last - self.inception).days + 1
        gross_rate = self.nav ** (365.0 / days) - 1 if days >= 365 else None
        net_rate = self.performance ** (365.0 / days) - 1 if days >= 365 else None
        return dict(performance_value=self.performance, opening_assets=self.open_assets, gross_value=self.nav, gross_annualized=gross_rate, net_annualized=net_rate, annualized_gap_pp=(gross_rate - net_rate) * 100 if days >= 365 else None, dividends=settled, pending=sum((x[2] for x in self.rights)), cash=self.cash[:], positions=deepcopy(self.pos), assets=assets, equity=equity, debt=self.debt(), interest=accrued, paid=self.paid[:], due=self.due[:], contracts=deepcopy(self.loans), calendar_incomplete=self.calendar_gap(), maturity_gap=self.maturing(), direct=self.direct, direct_principal=self.direct_principal, direct_interest=self.direct - self.direct_principal, ratio=ratio, alert=alert, releasable=ratio is None or ratio >= self.cfg.Release, transferable=ratio is None or ratio > self.cfg.Transfer, capacity=self.capacity(prices), action=action, peak=self.guard.peak, protection_value=self.nav, drawdown=1 - self.nav / self.guard.peak, arrears=float(self.arrears()))
def sell(book, j, quantity, price, orders, liquidate=False, blocked=None):
    for owner in (1, 0) if book.debt() else (0, 1):
        lots = min(quantity, book.pos[owner][j])
        if lots:
            method = 'repay' if liquidate and owner and book.debt() else 'sell'
            order = ticket(owner, j, -lots, trade_price(price, -book.cfg.Slippage), method, book.cfg)
            quantity -= lots
            if not book.permits_sale(order):
                blocked.append(j)
                continue
            book.fill(order)
            orders.append(order)
def purchase_order(book):
    return sorted(range(book.cfg.n), key=lambda j: (book.cfg.items[j]['finance'], book.available_for(j) > 0, -book.cfg.haircuts[j], j))
def affordable_lots(value, budget, cash, j, cfg, finance=False, slip=0.0):
    extra = cfg.TransferFee if cfg.items[j]['kind'] == 'stock' else 0.0
    bounds = [(budget - cfg.Minimum) / (value * (1 + extra) + slip), budget / (value * (1 + extra + cfg.Commission) + slip)]
    if finance:
        if cash < cfg.Minimum:
            return 0
        if extra:
            bounds.append((cash - cfg.Minimum) / (value * extra))
        if extra + cfg.Commission:
            bounds.append(cash / (value * (extra + cfg.Commission)))
    return max(0, int(min(bounds) + 1e-08))
def funding_issue(book, prices, leg):
    """Recheck the next planned buy against actual preceding settlements."""
    if leg['method'] == 'finance':
        limit = min(book.capacity(prices), book.available_for(leg['j']))
        if purchase_fits(book, prices, (), dict(leg), limit, 0):
            return None
        return 'finance_fee' if book.cash[leg['owner']] < leg['fee'] else 'credit_limit'
    if book.cash[leg['owner']] < cash_change(leg['amount'], leg['fee']):
        return 'cash'
    return None
def purchase_fits(book, prices, needed, order, limit, reserve):
    j, qty = (order['j'], order['qty'])
    cash = book.cash[order['owner']]
    fee = order['fee']
    financed = order['method'] == 'finance'
    slip = qty * (order['price'] - prices[j]) if financed else 0.0
    residual = limit - order['amount'] - fee - slip
    if abs(residual) > 1e-07 and (not financed or abs(cash - fee) > 1e-07):
        return residual >= 0 and (not financed or cash >= fee)
    cfg = book.cfg

    def costs(i, shares):
        amount = decimal(prices[i]) * int(shares) * (1 + decimal(cfg.Slippage))
        return (amount, charge(i, amount, False, cfg))
    amount, fee = costs(j, qty)
    if financed:
        fits = decimal(cash) >= fee and decimal(limit) >= amount + fee + amount - decimal(prices[j]) * int(qty)
    else:
        reserved = sum((costs(i, q)[1] for i, q in enumerate(needed) if reserve and q and cfg.items[i]['finance']))
        fits = decimal(cash) >= amount + fee + reserved
    if fits:
        order.update(amount=float(amount), fee=float(fee))
    return fits
def purchases(book, prices, needed, orders, diagnostics=None):
    for eligible, owner, method in ((False, 0, 'ordinary'), (False, 1, 'collateral'), (True, 0, 'ordinary'), (True, 1, 'collateral'), (True, 1, 'finance')):
        for j in purchase_order(book):
            if not needed[j] or eligible != book.cfg.items[j]['finance']:
                continue
            lot = book.cfg.lots[j]
            price = trade_price(prices[j], book.cfg.Slippage)
            limit = min(book.capacity(prices), book.available_for(j)) if method == 'finance' else book.cash[owner]
            reserve = 0.0
            if method == 'collateral' and book.capacity(prices) > 0 and book.cfg.items[j]['finance']:
                reserve = sum((charge(k, p * q * (1 + book.cfg.Slippage), False, book.cfg) for k, (p, q) in enumerate(zip(prices, needed)) if q and book.cfg.items[k]['finance']))
                limit = max(0.0, limit - reserve)
            finance = method == 'finance'
            lots = affordable_lots(lot * price, limit, book.cash[owner], j, book.cfg, finance, lot * (price - prices[j]) if finance else 0.0)
            if finance and diagnostics is not None and (lots * lot < needed[j]):
                next_qty = (lots + 1) * lot
                fee = charge(j, next_qty * price, False, book.cfg)
                if book.cash[owner] < fee and limit >= next_qty * (2 * price - prices[j]) + fee:
                    diagnostics['fee_cash_shortage'] = True
            qty = min(needed[j], lots * lot)
            while qty:
                order = ticket(owner, j, qty, price, method, book.cfg)
                if purchase_fits(book, prices, needed, order, limit, reserve):
                    book.fill(order)
                    orders.append(order)
                    needed[j] -= qty
                    break
                qty -= lot
    return not any(needed)
def cash_need(book, prices, needed):
    total = 0.0
    for j, qty in enumerate(needed):
        if qty and (not book.cfg.items[j]['finance']):
            amount = qty * prices[j] * (1 + book.cfg.Slippage)
            total += amount + charge(j, amount, False, book.cfg)
    return total
class LinearDomain:
    """Necessary inequalities on a Cartesian product of local alternatives.

    Columns are independent decisions. Each option is a list of vertices
    bounding its attainable resource vectors. A row must sum to >= 0.
    """

    @staticmethod
    def outward(x):
        n, d = (x, 1) if type(x) == int else float(x).as_integer_ratio()
        return n * 100000 // d + 1

    def __init__(self, balances):
        self.balances = [None if v == float('inf') else self.outward(v) for v in balances]

    @staticmethod
    def project(rows, columns):
        result = list(rows)
        for col in columns:
            for a in rows:
                x = dot(a, col)
                if x <= 0:
                    continue
                for b in rows:
                    y = dot(b, col)
                    if y < 0:
                        row = tuple((u * (-y / x) + v for u, v in zip(a, b)))
                        if row not in result:
                            result.append(row)
        return result

    @staticmethod
    def tighten(upper, constraints, epsilon, proof=None, cache=None):
        exact = []
        for row, limit in constraints:
            key = tuple(row)
            if cache is not None and key in cache:
                coef = cache[key]
            else:
                coef = [-LinearDomain.outward(-a) if a else 0 for a in row]
                if cache is not None:
                    cache[key] = coef
            exact.append((coef, LinearDomain.outward(limit + epsilon)))
        lower = [0] * len(upper)
        changed = True
        while changed:
            changed = False
            for k, (row, limit) in enumerate(exact):
                slack = limit - sum((a * (lower[i] if a > 0 else upper[i]) for i, a in enumerate(row)))
                if slack < 0:
                    if proof is not None:
                        proof.append(('conflict', k, tuple(lower), tuple(upper)))
                    return False
                for i, a in enumerate(row):
                    if not a or lower[i] == upper[i]:
                        continue
                    distance = slack // abs(a)
                    if distance < upper[i] - lower[i]:
                        if a > 0:
                            upper[i] = lower[i] + distance
                        else:
                            lower[i] = upper[i] - distance
                        changed = True
                        if proof is not None:
                            proof.append(('bound', k, i, lower[i], upper[i]))
        return True

    def feasible(self, domains, proof=None):
        if all((len(group) == 1 for group in domains)):
            for k, values in enumerate(zip(*(group[0] for group in domains))):
                balance = self.balances[k]
                if balance is not None and balance + sum(values) < 0:
                    if proof is not None:
                        proof.append((k, -1, -1, balance + sum(values)))
                    return False
            return True
        live = [list(range(len(options))) for options in domains]
        changed = True
        while changed:
            changed = False
            for k, balance in enumerate(self.balances):
                if balance is None:
                    continue
                maxima = [max((options[i][k] for i in ids)) for ids, options in zip(live, domains)]
                total = balance + sum(maxima)
                if total < 0:
                    if proof is not None:
                        proof.append((k, -1, -1, total))
                    return False
                for j, ids in enumerate(live):
                    if len(ids) > 1:
                        for i in ids[:]:
                            slack = total - maxima[j] + domains[j][i][k]
                            if slack < 0:
                                ids.remove(i)
                                changed = True
                                if proof is not None:
                                    proof.append((k, j, i, slack))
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
        self.units = [p * q for p, q in zip(self.prices, cfg.lots)]
        self.debt = [sum((x[1] + x[4] for x in b.loans if x[0] == i)) for i in range(cfg.n)]
        self.release = [sum((min(x[1], self.prices[i] * x[2]) for x in b.loans if x[0] == i)) for i in range(cfg.n)]
        self.rate = [min([min(x[1], self.prices[i] * x[2]) / (x[1] + x[4]) for x in b.loans if x[0] == i and x[1] + x[4] > 0] or [0.0]) for i in range(cfg.n)]
        self.cash = sum(b.cash)
        self.limit = max(0.0, min(cfg.FacilityLimit, b.ceiling) - b.debt() - sum(b.locked) - b.reserved)
        self.margin = b.capacity(self.prices, margin_only=True) * cfg.Margin
        self.bill = float(b.arrears())
        self.finance = [x['finance'] for x in cfg.items]
        self.columns = [(1.0, -1.0, (1 - h) / (1 + cfg.Slippage) - cfg.Margin) for h in cfg.haircuts]
        rows = [(1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)]
        derived = LinearDomain.project(rows, [v for v, ok in zip(self.columns, self.finance) if ok])
        self.rows = [r for r in derived if r[0] and (r[1] or r[2])]
        self.gains = [[max(0.0, dot(r, v)) if ok else 0.0 for v, ok in zip(self.columns, self.finance)] for r in self.rows]
        prefix = [0.0] * cfg.n
        self.prefixes = []
        for i in purchase_order(b):
            if not self.finance[i]:
                continue
            prefix[i] = 1.0 + cfg.Slippage / (1 + cfg.Slippage) + cfg.Commission + extra_rate(i, False, cfg)
            self.prefixes.append(([x * unit * (1 + cfg.Slippage) for x, unit in zip(prefix, self.units)], self.limit))
            row = LinearDomain.project(rows[:2], [(1.0, -prefix[i], 0.0)])[-1]
            self.rows.append(row)
            self.gains.append([max(0.0, row[0] - a) if ok else 0.0 for a, ok in zip(prefix, self.finance)])
            prefix[i] = 1.0
        ops = 256 * (cfg.n + len(b.loans) + 1)
        error = ops * 2.0 ** (-52)
        gross = 1.0 + abs(self.cash) + sum((p * q for p, q in zip(self.prices, b.quantity()))) + abs(self.margin) + self.limit + sum(self.debt) + sum(map(abs, b.paid)) + sum(map(abs, b.due)) + sum(map(abs, b.interest)) + cfg.n * cfg.Minimum
        self.buffer = 1e-05 + 64.0 * gross * error / (1.0 - error)
        self.max_draw = []
        for i, unit in enumerate(self.units):
            value = unit * (1 + cfg.Slippage)
            allowed = min(self.limit, b.available_for(i))
            self.max_draw.append(affordable_lots(value, allowed + self.buffer, float('inf'), i, cfg, True, unit * cfg.Slippage) * value if self.finance[i] else 0.0)
        self.ordinary = b.cash[0] + sum((p * q * h for p, q, h in zip(self.prices, b.pos[0], cfg.haircuts)))

    def compatible(self, interval, group):
        low, high, memo = interval
        if group not in memo:
            self.pattern_checks += 1
            b = self.b
            sales = []
            for j, unit in enumerate(self.units):
                left = 0 if restriction(self.bars[j], low[j]) else low[j]
                right = 0 if restriction(self.bars[j], high[j]) else high[j]
                required = max(0, -right) * unit
                maximum = max(0, -left) * unit
                ordinary = b.pos[0][j] * self.prices[j]
                for o in (ORDINARY, CREDIT):
                    if (j, o) in group:
                        required += unit
                        maximum += b.pos[o][j] * self.prices[j]
                sales.append([required, maximum, ordinary])
            steps = [] if self.trace is not None else None
            memo[group] = self.possible(low, high, sales, steps)
            if not memo[group] and self.trace is not None:
                self.trace.append(('pattern', low, high, group, steps))
        return memo[group]

    def accepts(self, orders):
        if not self.limits:
            return True
        lots = [0] * self.b.cfg.n
        for order in orders:
            if order['method'] == 'finance':
                j = order['j']
                lots[j] += order['qty'] // self.b.cfg.lots[j]
        return all((sum((a * x for a, x in zip(row, lots))) <= cap for row, cap in self.limits))

    def possible(self, low, high, sales=None, proof=None, single=False):
        b, cfg = (self.b, self.b.cfg)
        slip = cfg.Slippage
        buy, sell = (1 + slip, 1 - slip)
        levels, integral = ([], [])
        upper = []
        minimum = []
        outstanding = maximum_bill = self.bill
        for j, unit in enumerate(self.units):
            p = self.prices[j]
            h = cfg.haircuts[j]
            left = 0 if restriction(self.bars[j], low[j]) else low[j] * unit
            right = 0 if restriction(self.bars[j], high[j]) else high[j] * unit
            if sales is None:
                bottom = max(0.0, -right)
                top = max(0.0, -left)
                if self.finance[j] and (not self.bars[j][2]) and (self.bars[j][4] < p < self.bars[j][3]):
                    top = p * (b.pos[0][j] + b.pos[1][j])
                ordinary = p * b.pos[0][j]
            else:
                bottom, top, ordinary = sales[j]
            debt = self.debt[j] + outstanding
            bill = maximum_bill
            credit = max(0.0, bottom - ordinary) * sell
            maximum_bill = max(0.0, bill - max(0.0, credit - charge(j, credit, True, cfg)))
            outstanding = max(0.0, outstanding - top * sell)
            key = (j, bottom, top, ordinary, left, debt, bill)
            cap = self.max_draw[j]
            minimum.append(max(0, int(round((bottom + left) / unit))))
            upper.append(int((min(cap / buy, max(0.0, top + right)) + self.buffer) / unit))
            if key in self.slices:
                levels.append(self.slices[key][0])
                integral.append(self.slices[key][1])
                continue
            cuts = [bottom, top]
            if bottom < ordinary < top:
                cuts.append(ordinary)
            if bottom < -left < top:
                cuts.append(-left)
            if debt and bottom < ordinary + debt / sell < top:
                cuts.append(ordinary + debt / sell)
            edge = cap / buy - left
            if bottom < edge < top:
                cuts.append(edge)
            cuts.sort()
            options = []
            for a, z in zip(cuts, cuts[1:]):
                if a == z and bottom != top:
                    continue
                fee = charge(j, a * sell, True, cfg) if a else 0.0
                cost = charge(j, (a + left) * buy, False, cfg) if a + left > self.buffer else 0.0
                net = max(0.0, (a - ordinary) * sell - fee)
                principal_paid = min(self.debt[j], max(0.0, net - bill))
                remaining = max(0.0, p * b.pos[1][j] - max(0.0, a - ordinary))
                loss = max(principal_paid * self.rate[j], self.release[j] - min(remaining, self.debt[j] - principal_paid))
                bounds = []
                for x in (a, z):
                    y = max(0.0, left + x)
                    proceeds = max(min(ordinary, x) * sell, x * sell - fee - debt) if debt else x * sell - fee
                    cash = proceeds - y * buy - cost
                    margin = x * sell - fee - y * buy - cost + h * (y - x) - (1 - h) * loss
                    initial = proceeds if self.finance[j] else cash
                    row = [initial, cash, cash + min(cap, y * buy), margin]
                    for (u, v, w), gain in zip(self.rows, self.gains):
                        row.append(u * cash + w * margin + gain[j] * min(cap, y * buy))
                    bounds.append(row)
                options.append(tuple((max(x, y) for x, y in zip(*bounds))))
            integral.append([tuple((LinearDomain.outward(v) for v in option)) for option in options])
            self.slices[key] = (options, integral[-1])
            levels.append(options)
        eps = self.buffer
        free = self.cash + eps
        cash = free + sum((max((row[1] for row in group)) for group in levels))
        if cash >= 0:
            return True
        balances = [free, float('inf'), free, float('inf')]
        for u, v, w in self.rows:
            balances.append(u * free + v * self.limit + w * (self.margin + self.ordinary + eps) if not w or (self.margin and cfg.Margin >= 1.0) else float('inf'))
        if not LinearDomain(balances).feasible(integral, proof):
            return False
        rules = [([-unit * buy for unit in self.units], cash)] + self.prefixes + self.limits
        if self.margin:
            room = self.margin + self.ordinary + sum((max((row[3] for row in group)) for group in levels))
            rules.append(([-col[2] * unit * buy for col, unit in zip(self.columns, self.units)], room))
        if not LinearDomain.tighten(upper, rules, eps, proof, self.integer_rules):
            return False
        if single:
            boxes = [[0] * len(upper)]
            for j, (a, z) in enumerate(zip(minimum, upper)):
                if a and z >= a:
                    boxes += [box[:j] + [z] + box[j + 1:] for box in boxes]
            for box in boxes:
                fixed = [a if z else 0 for a, z in zip(minimum, box)]
                shifted = [(row, limit - sum((x * y for x, y in zip(row, fixed)))) for row, limit in rules]
                if LinearDomain.tighten([z - a for a, z in zip(fixed, box)], shifted, eps, proof, self.integer_rules):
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
    cash_only = [0 if cfg.items[j]['finance'] else q for j, q in enumerate(needed)]
    wallets = list(map(decimal, book.cash))
    for j in purchase_order(book):
        remaining = cash_only[j] // cfg.lots[j]
        cost = decimal(prices[j]) * (1 + decimal(cfg.Slippage)) * int(cfg.lots[j])
        for owner in (ORDINARY, CREDIT):
            take = min(remaining, int(wallets[owner] // cost))
            remaining -= take
            wallets[owner] -= int(take) * cost
        if remaining:
            break
    else:
        return None
    mandatory = {(x['j'], x['owner']): -x['qty'] for x in orders}
    possible = [(j, o) for j, (p, _, paused, high, low) in enumerate(bars) if not paused and low < p < high and cfg.items[j]['finance'] for o in (ORDINARY, CREDIT) if book.pos[o][j] >= cfg.lots[j]]
    resources = model.resources if model is not None else TradeResources(account, bars)
    buys = {j for j, q in enumerate(needed) if q}
    debts = resources.debt
    units = resources.units
    slip = cfg.Slippage
    best = None
    net_lots = [(needed[j] - sum((mandatory.get((j, o), 0) for o in (0, 1)))) / cfg.lots[j] for j in range(cfg.n)]
    base = [[prices[j] * sum((mandatory.get((j, o), 0) for o in (0, 1)))] * 2 + [prices[j] * mandatory.get((j, 0), 0)] for j in range(cfg.n)]

    def settle(group, counts):
        legs = mandatory.copy()
        quantities = needed[:]
        for key, count in zip(group, counts):
            j, o = key
            qty = count * cfg.lots[j]
            quantities[j] += qty
            legs[key] = legs.get(key, 0) + qty
        if model is not None:
            model.audit['settlements'] += 1
        trial = deepcopy(account)
        result = []
        for (j, o), qty in sorted(legs.items()):
            leg = ticket(o, j, -qty, trade_price(prices[j], -slip), 'sell', cfg)
            if leg['fee'] > leg['amount'] + trial.cash[o]:
                return None
            trial.fill(leg)
            result.append(leg)
        if purchases(trial, prices, quantities, result) and resources.accepts(result):
            return result
    exact_units = [decimal(p) * int(q) for p, q in zip(prices, cfg.lots)]
    tolerance = decimal(resources.buffer) * 2 + Decimal('0.01')

    def notional(group, counts):
        return sum((exact_units[j] * int(q) for (j, o), q in zip(group, counts)))

    def search(group, count):
        nonlocal best
        values = [units[j] for j, o in group]
        from heapq import heappop, heappush
        stack = [(sum(values), [1] * len(group), [book.pos[o][j] // cfg.lots[j] for j, o in group])]
        while stack:
            total, lo, hi = heappop(stack)
            worse = best and notional(group, lo) > best[2] + tolerance
            if worse and count == best[0][0]:
                if resources.trace is not None:
                    resources.trace.append(('turnover', net_lots, group, lo, hi, notional(group, lo), best[2]))
                continue
            sales = [row[:] for row in base]
            for (j, o), l, r, v in zip(group, lo, hi, values):
                sales[j][0] += l * v
                sales[j][1] += r * v
                if o == ORDINARY:
                    sales[j][2] += r * v
            single = best and (count == best[0][0] or (count + 1 == best[0][0] and worse))
            proof = [] if resources.trace is not None else None
            if not resources.possible(net_lots, net_lots, sales, proof, single=single):
                if resources.trace is not None:
                    resources.trace.append(('box', net_lots, group, lo, hi, single, proof))
                continue
            if lo != hi:
                i = max(range(len(group)), key=lambda k: (hi[k] - lo[k]) * values[k])
                mid = (lo[i] + hi[i]) // 2
                upper, lower = (lo[:], hi[:])
                upper[i], lower[i] = (mid + 1, mid)
                heappush(stack, (sum((x * v for x, v in zip(upper, values))), upper, hi))
                heappush(stack, (total, lo, lower))
                continue
            result = settle(group, lo)
            if result:
                score = (len(result), round(sum((x['amount'] for x in result)), 2), round(sum((x['fee'] for x in result)), 2), tuple(((x['symbol'], x['owner'], abs(x['qty'])) for x in result)))
                if best is None or score < best[0]:
                    best = (score, result, notional(group, lo))
    patterns = getattr(model, 'active', None)

    def rank(group):
        return (len(set(mandatory).union(group)) + len(buys.union((i for i, _ in group))), sum((debts[j] for j, o in group if o)), group)
    from heapq import heappop, heappush
    interval = patterns if patterns is not None else (net_lots, net_lots, {})
    shape = ('frontier', tuple(possible), tuple(sorted(mandatory)), tuple(sorted(buys)))
    prefix, frontier = interval[2].setdefault(shape, ([], [(rank(()), 0)]))
    index = 0
    while index < len(prefix) or frontier:
        key = prefix[index] if index < len(prefix) else frontier[0][0]
        count, _, group = key
        if best and count > best[0][0]:
            if resources.trace is not None:
                resources.trace.append(('orders', net_lots, group, count, best[0]))
            break
        if index == len(prefix):
            _, start = heappop(frontier)
            prefix.append(key)
            for i in range(start, len(possible)):
                heappush(frontier, (rank(group + (possible[i],)), i + 1))
        index += 1
        if group and resources.compatible(interval, group):
            search(group, count)
    return best[1] if best else None
def restriction(bar, change):
    price, _, paused, high, low = bar
    if change and paused:
        return 'paused'
    if change > 0 and price >= high:
        return 'upper_limit'
    if change < 0 and price <= low:
        return 'lower_limit'
def lot_change(amount, weight, price, held, lot):
    value = (amount * weight / price - held) / lot
    if abs(value - round(value)) < 1e-08:
        value = (Fraction(str(amount)) * Fraction(str(weight)) / Fraction(str(price)) - int(held)) / int(lot)
    return int(value) * lot
class TargetModel:
    """Common budget intervals and integer sales, with one settlement policy."""

    def __init__(self, account, bars, limit, limits=(), evidence=None):
        self.book, self.bars = (account, bars)
        self.prices = [r[0] for r in bars]
        self.cfg = cfg = account.cfg
        self.limit = Fraction(str(limit))
        self.held = account.quantity()
        self.units = [p * l for p, l in zip(self.prices, cfg.lots)]
        self.scale = [Fraction(str(w)) / Fraction(str(p)) for w, p in zip(account.weights, self.prices)]
        self.resources = TradeResources(account, bars)
        self.evidence = evidence
        self.resources.trace = [] if evidence is not None else None
        self.resources.limits = list(limits)
        for row, cap in self.resources.limits:
            if len(row) != cfg.n or any((type(x) != int or x < 0 for x in tuple(row) + (cap,))):
                raise ValueError('expected nonnegative integer exposure rule')
        self.ratios = [(v.numerator, v.denominator, int(h), int(q)) for v, h, q in zip(self.scale, self.held, cfg.lots)]
        self.audit = dict(ranges=0, settlements=0, tiers=0, excluded={})

    def target(self, b, side=0):
        result = []
        for num, den, held, lot in self.ratios:
            raw = num * b.numerator - held * den * b.denominator
            k, rem = divmod(abs(raw), lot * den * b.denominator)
            if raw < 0:
                k = -k
            if num and (not rem) and (k * side < 0):
                k += side
            result.append(k)
        return result

    def edge(self, i, k):
        num, den, h, q = self.ratios[i]
        return Fraction((h + k * q) * den, num)

    def describe(self, lots):
        lo, hi = (Fraction(0), self.limit)
        left = right = True
        for i, k in enumerate(lots):
            if not self.scale[i]:
                continue
            a = self.edge(i, k - int(k <= 0))
            b = self.edge(i, k + int(k >= 0))
            if a >= lo:
                left = k > 0 and (a > lo or left)
                lo = a
            if b <= hi:
                right = k < 0 and (b < hi or right)
                hi = b
        if lo > hi or (lo == hi and (not (left and right))):
            raise ValueError('no common budget for selected targets')
        self.audit.update(net_lots=lots, lower=float(lo), upper=float(hi), exact=[str(lo), str(hi)], closed=[left, right])
        chosen = float(hi)
        if Fraction(str(chosen)) > hi or (not right and Fraction(str(chosen)) == hi):
            chosen = float(np.nextafter(chosen, -np.inf))
        if self.target(Fraction(str(chosen))) != lots:
            self.audit['exact_budget'] = str((lo + hi) / 2)
            chosen = float((lo + hi) / 2)
        return chosen

    def solve(self, plan):
        full = self.target(self.limit)
        warning = {}
        if min(full) >= 0:
            attempt(self.book, self.bars, None, diagnostics=warning, targets=full, direct_only=True)
        stack = [(self.target(Fraction(0)), full, None)]
        while stack:
            low, high, patterns = stack.pop()
            self.audit['ranges'] += 1
            certificate = [] if self.evidence is not None else None
            reason = None if self.resources.possible(low, high, proof=certificate) else 'resources'
            if reason and self.evidence is not None:
                self.evidence.append((low, high, certificate))
            if reason:
                counts = self.audit['excluded']
                counts[reason] = counts.get(reason, 0) + 1
                continue
            if low != high:
                if patterns is None and sum(high) - sum(low) <= max(2, self.cfg.n * 2):
                    patterns = (low, high, {})
                i = max(range(self.cfg.n), key=lambda j: (high[j] - low[j]) * self.units[j])
                first = (low[i] + high[i] + 1) // 2
                jump = self.edge(i, first if first > 0 else first - 1)
                stack.append((low, self.target(jump, -1 if first > 0 else 0), patterns))
                stack.append((self.target(jump, 0 if first > 0 else 1), high, patterns))
                continue
            self.active = patterns
            self.audit['tiers'] += 1
            orders, blocked, ok = attempt(self.book, self.bars, None, diagnostics=plan if high == full else None, model=self, targets=high)
            if ok:
                self.audit['restrictions'] = [[i, restriction(self.bars[i], high[i])] for i in blocked]
                if high != full and warning:
                    capacity = [(0.0, cap, self.book.pos[ORDINARY][i] * self.prices[i]) for i, cap in enumerate(self.resources.max_draw)]
                    if self.resources.possible(full, full, capacity):
                        plan.update(warning)
                plan.update(orders=orders, blocked=blocked, budget=self.describe(high), solution=dict(self.audit))
                return
            counts = self.audit['excluded']
            counts['unfunded_lots'] = counts.get('unfunded_lots', 0) + 1
        raise ValueError('no valid zero-budget settlement')
def attempt(account, bars, amount, liquidate=False, topup=False, diagnostics=None, model=None, targets=None, direct_only=False):
    book = deepcopy(account)
    orders, blocked = ([], [])
    prices = [r[0] for r in bars]
    needed = [0] * book.cfg.n
    for j, held in enumerate(book.quantity()):
        price, _, paused, high, low = bars[j]
        lot = book.cfg.lots[j]
        change = targets[j] * lot if targets is not None else -held if liquidate else lot_change(amount, book.weights[j], price, held, lot)
        if topup and change < 0:
            continue
        if restriction(bars[j], change):
            blocked.append(j)
        elif change < 0:
            sell(book, j, -change, price, orders, liquidate, blocked)
        elif change:
            needed[j] = change
    if not topup and (not liquidate) and (not direct_only):
        converted = plan_sales_for_cash(account, book, bars, needed, orders, model)
        if converted:
            return (converted, blocked, True)
    feasible = purchases(book, prices, needed, orders, diagnostics)
    return (orders, blocked, feasible and (model is None or model.resources.accepts(orders)))
def due_sales(book, bars, result):
    for j, held in enumerate(book.pos[CREDIT]):
        need = book.maturity_amount() + book.arrears()
        if need <= decimal(0.005):
            break
        if not held:
            continue
        price, _, paused, _, low = bars[j]
        if paused or price <= low:
            result['blocked'].append(j)
            continue
        price = trade_price(price, -book.cfg.Slippage)
        lot = book.cfg.lots[j]
        low_lots, high_lots = (1, (held + lot - 1) // lot)
        while low_lots < high_lots:
            mid = (low_lots + high_lots) // 2
            leg = ticket(CREDIT, j, -mid * lot, price, 'repay', book.cfg)
            if decimal(leg['amount']) - decimal(leg['fee']) >= need:
                high_lots = mid
            else:
                low_lots = mid + 1
        order = ticket(CREDIT, j, -min(held, low_lots * lot), price, 'repay', book.cfg)
        if not book.permits_sale(order):
            result['blocked'].append(j)
            continue
        if order['amount'] > order['fee']:
            book.fill(order)
            result['orders'].append(order)
def plan(account, bars, scheduled):
    if scheduled is not None:
        account.weights = scheduled
    action = account.guard.action
    prices = [r[0] for r in bars]
    account.open(prices)
    assets = sum(account.cash) + dot(account.quantity(), prices)
    budget = max(0.0, assets + account.capacity(prices))
    current = [p * q / budget if budget else 0.0 for p, q in zip(prices, account.quantity())]
    plan = dict(opening=account.snapshot(prices), action=action, budget=budget, before=current, target=account.weights, orders=[], blocked=[], reason='hold')
    weekly = scheduled is not None or account.deferred
    if action == 'exit':
        orders, blocked, _ = attempt(account, bars, 0, True)
        plan.update(orders=orders, blocked=blocked, target=[0.0] * account.cfg.n, reason='exit')
    elif account.direct or account.maturing() > 0.005:
        plan.update(reason='maturity', direct=account.direct, gap=account.maturing())
        due_sales(deepcopy(account), bars, plan)
    elif getattr(account, 'pending_dates', None):
        plan.update(reason='calendar', pending_dates=account.pending_dates)
    elif action == 'flat':
        plan.update(target=[0.0] * account.cfg.n, reason='flat')
    elif weekly and any(account.quantity()) and (action == 'hold') and (not account.retry) and (not adjust(current, account.weights, account.cfg)):
        orders, blocked, ok = attempt(account, bars, budget, topup=True, diagnostics=plan)
        plan.update(reason='invest', orders=orders, blocked=blocked, funding_gap=not ok)
    elif action == 'restore' or account.retry or weekly:
        plan.update(reason='rebalance', original_budget=budget)
        TargetModel(account, bars, budget).solve(plan)
        if plan['budget'] < budget:
            plan['reduced_by'] = budget - plan['budget']
    if plan['reason'] in ('invest', 'rebalance'):
        plan['unspent'] = 'blocked' if plan['blocked'] else 'funding' if plan.get('reduced_by') or plan.get('funding_gap') else 'target_or_lot'
    if getattr(account, 'pending_dates', None) or (plan['blocked'] and account.calendar_gap()):
        plan['pending_dates'] = account.unknown_dates()
    account.deferred = weekly and plan['reason'] in ('maturity', 'calendar')
    if plan['reason'] == 'rebalance' and (action == 'restore' or account.retry):
        plan['recovery'] = True
    if plan['reason'] not in ('maturity', 'calendar'):
        account.retry = bool(plan.get('recovery') and plan['blocked'])
    return plan
def independent_sale(book, orders, leg):
    """After shortfall never submit a round-trip sale or spend pending cash."""
    j, owner = (leg['j'], leg['owner'])
    return leg['qty'] < 0 and book.pos[owner][j] >= -leg['qty'] and (leg['amount'] + book.cash[owner] >= leg['fee']) and (not any((x['j'] == j and x['qty'] > 0 for x in orders)))
def reconcile_recovery(book, plan, rejected):
    if plan.get('recovery') and rejected:
        book.retry = True
METHODS = {'sell': '卖出', 'repay': '卖券还款', 'ordinary': '现金买入', 'collateral': '担保品买入（现金）', 'finance': '融资买入'}
def announced_splits(codes, day, signal_day, announcements):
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
    prices = [float(price) / float(ratio) for price, ratio in zip(closes, splits)]
    bars = [[price, None, False, float('inf'), 0.0] for price in prices]
    result = plan(copy, bars, weekly)
    if hold_buys:
        result['orders'] = [leg for leg in result['orders'] if independent_sale(copy, result['orders'], leg)]
    if not hold_buys and book.last is not None and (not (result['orders'] or result['blocked'] or result['reason'] in ('exit', 'maturity', 'calendar') or (book.guard.action == 'restore') or (copy.paid != book.paid))):
        return None
    result.update(direct=copy.direct, maturity_due=copy.direct + copy.maturing(), signal_date=signal['day'], trade_date=next_day, interest_due=sum(copy.due) - sum(book.paid))
    result['notice'] = notice(copy, result, prices)
    if hold_buys:
        result['notice']['text'] = '平台账未核实，暂停买入，目标仅供核对。' + result['notice']['text']
    return result
def notice(book, result, prices):
    budget = result['budget']
    before = book.quantity()
    due_before = book.due[1]
    before_debt = book.debt() + book.direct_principal
    lines = ['M09 模拟计划 %s → %s，按收盘估算，开盘复核' % (result['signal_date'], result['trade_date']), '可部署 %.2f元' % budget]
    if result.get('pending_dates'):
        lines.append('还款日历待确认，暂停相关操作 ' + ','.join(result['pending_dates']))
    if result['maturity_due']:
        lines.append('到期本息 %.2f元 信用户直接还款 %.2f元' % (result['maturity_due'], result['direct']))
    accounts = ('普通', '信用')
    cash = [0.0, 0.0]
    borrowed = 0.0
    for n, leg in enumerate(result['orders'], 1):
        owner, method = (leg['owner'], leg['method'])
        lines.append('%d %s %s %s%s %d股/份 %.2f元' % (n, accounts[owner], METHODS[method], leg['symbol'][:6], book.cfg.items[leg['j']]['name'], abs(leg['qty']), leg['amount']))
        if method == 'finance':
            borrowed += leg['amount']
        elif leg['qty'] > 0:
            cash[owner] += leg['amount']
        book.fill(leg)
    for owner in (0, 1):
        if not any((x['owner'] == owner for x in result['orders'])):
            lines.append(accounts[owner] + '账户无交易')
    holdings = []

    def label(amount):
        percent = '%.2f%%' % (100 * amount / budget) if budget else '占比不适用'
        return '%.2f元(%s)' % (amount, percent)
    for j, quantity in enumerate(book.quantity()):
        current, after = (before[j] * prices[j], quantity * prices[j])
        target = budget * result['target'][j]
        holdings.append(dict(code=book.cfg.codes[j], current=current, after=after, target=target, weight=result['target'][j], expected=after / budget if budget else None))
        lines.append('%s %s→%s 目标%s' % (book.cfg.items[j]['name'], label(current), label(after), label(target)))
    result['interest_due'] += book.due[1] - due_before
    principal = max(0.0, before_debt + borrowed - book.debt())
    lines.append('普通/信用现金买入 %.2f/%.2f元 付息应付%.2f元 还款%.2f元 新借%.2f元 余额%.2f元' % (cash[0], cash[1], result['interest_due'], principal, borrowed, book.debt()))
    return dict(text='\n'.join(lines), principal=principal, interest_due=result['interest_due'], holdings=holdings, target_weights=result['target'], target_values=[h['target'] for h in holdings], pool=list(book.cfg.codes), portfolio_total_value=budget, orders=result['orders'])
_shared_m09_preview = preview
_shared_m09_announced_splits = announced_splits
_shared_m09_Settings = Settings
_shared_m09_validate_releases = validate_releases
_shared_m09_Accounts = Accounts
_shared_m09_Index = Index
_shared_m09_ex_adjustment = ex_adjustment
_shared_m09_allocation = allocation
_shared_m09_plan = plan
_shared_m09_cash_change = cash_change
_shared_m09_funding_issue = funding_issue
_shared_m09_independent_sale = independent_sale
_shared_m09_ticket = ticket
_shared_m09_reconcile_recovery = reconcile_recovery
_shared_m09_METHODS = METHODS
'JoinQuant daily strategy. Assemble from deployment.json before deployment. Offline by default.'
from bisect import bisect_right
from copy import deepcopy
import numpy as np
import pandas as pd
START = '2023-06-13'
SCENARIO = {'project_id': 'strategy-004', 'universe': ['159985.XSHE', '511090.XSHG', '512890.XSHG', '513100.XSHG', '518880.XSHG', '600900.XSHG'], 'assets': {'159985.XSHE': {'name': '豆粕', 'kind': 'fund', 'finance': False, 'haircut': 0.9, 'lot': 100}, '511090.XSHG': {'name': '30年国债', 'kind': 'fund', 'finance': True, 'haircut': 0.9, 'lot': 100}, '512890.XSHG': {'name': '红利低波', 'kind': 'fund', 'finance': True, 'haircut': 0.9, 'lot': 100}, '513100.XSHG': {'name': '纳指', 'kind': 'fund', 'finance': True, 'haircut': 0.9, 'lot': 100}, '518880.XSHG': {'name': '黄金', 'kind': 'fund', 'finance': True, 'haircut': 0.9, 'lot': 100}, '600900.XSHG': {'name': '长江电力', 'kind': 'stock', 'finance': True, 'haircut': 0.7, 'lot': 100}}, 'parameters': {'Own': 450000.0, 'Bank': 300000.0, 'Ordinary': 0.0, 'FacilityLimit': 1350000.0, 'Frozen': 0.0, 'BankRate': 0.04, 'BrokerRate': 0.04, 'BankDays': 365, 'BrokerDays': 360, 'SettlementDay': 20, 'Months': 6, 'LeadDays': 2, 'Margin': 1.0, 'Warning': 1.5, 'Danger': 1.3, 'Release': 1.4, 'Transfer': 3.0, 'VolWindow': 60, 'RiskWindow': 40, 'AnnualDays': 252, 'Power': 0.5, 'RebalanceThreshold': 0.1, 'Drawdown': 0.08, 'FastWindow': 40, 'SlowWindow': 100, 'Commission': 0.0001, 'Minimum': 5.0, 'Slippage': 0.0005, 'Stamp': 0.0005, 'TransferFee': 1e-05, 'Haircut_159985_XSHE': 0.9, 'Lot_159985_XSHE': 100, 'Haircut_511090_XSHG': 0.9, 'Lot_511090_XSHG': 100, 'Limit_511090_XSHG': 1000000000000.0, 'Haircut_512890_XSHG': 0.9, 'Lot_512890_XSHG': 100, 'Limit_512890_XSHG': 1000000000000.0, 'Haircut_513100_XSHG': 0.9, 'Lot_513100_XSHG': 100, 'Limit_513100_XSHG': 1000000000000.0, 'Haircut_518880_XSHG': 0.9, 'Lot_518880_XSHG': 100, 'Limit_518880_XSHG': 1000000000000.0, 'Haircut_600900_XSHG': 0.7, 'Lot_600900_XSHG': 100, 'Limit_600900_XSHG': 1000000000000.0}, 'scenario_id': 'case-1'}
PLATFORM_CAPITAL = 2150000
LIMITS = {}
SESSION_RELEASES = globals().get('SESSION_RELEASES')
PUBLICATIONS = [dict(known_at='2023-12-27T00:00', through='2024-12-31', source='https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20231226_5733941.shtml', days='2023-12-27 2023-12-28 2023-12-29 2024-01-02 2024-01-03 2024-01-04 2024-01-05 2024-01-08 2024-01-09 2024-01-10 2024-01-11 2024-01-12 2024-01-15 2024-01-16 2024-01-17 2024-01-18 2024-01-19 2024-01-22 2024-01-23 2024-01-24 2024-01-25 2024-01-26 2024-01-29 2024-01-30 2024-01-31 2024-02-01 2024-02-02 2024-02-05 2024-02-06 2024-02-07 2024-02-08 2024-02-19 2024-02-20 2024-02-21 2024-02-22 2024-02-23 2024-02-26 2024-02-27 2024-02-28 2024-02-29 2024-03-01 2024-03-04 2024-03-05 2024-03-06 2024-03-07 2024-03-08 2024-03-11 2024-03-12 2024-03-13 2024-03-14 2024-03-15 2024-03-18 2024-03-19 2024-03-20 2024-03-21 2024-03-22 2024-03-25 2024-03-26 2024-03-27 2024-03-28 2024-03-29 2024-04-01 2024-04-02 2024-04-03 2024-04-08 2024-04-09 2024-04-10 2024-04-11 2024-04-12 2024-04-15 2024-04-16 2024-04-17 2024-04-18 2024-04-19 2024-04-22 2024-04-23 2024-04-24 2024-04-25 2024-04-26 2024-04-29 2024-04-30 2024-05-06 2024-05-07 2024-05-08 2024-05-09 2024-05-10 2024-05-13 2024-05-14 2024-05-15 2024-05-16 2024-05-17 2024-05-20 2024-05-21 2024-05-22 2024-05-23 2024-05-24 2024-05-27 2024-05-28 2024-05-29 2024-05-30 2024-05-31 2024-06-03 2024-06-04 2024-06-05 2024-06-06 2024-06-07 2024-06-11 2024-06-12 2024-06-13 2024-06-14 2024-06-17 2024-06-18 2024-06-19 2024-06-20 2024-06-21 2024-06-24 2024-06-25 2024-06-26 2024-06-27 2024-06-28 2024-07-01 2024-07-02 2024-07-03 2024-07-04 2024-07-05 2024-07-08 2024-07-09 2024-07-10 2024-07-11 2024-07-12 2024-07-15 2024-07-16 2024-07-17 2024-07-18 2024-07-19 2024-07-22 2024-07-23 2024-07-24 2024-07-25 2024-07-26 2024-07-29 2024-07-30 2024-07-31 2024-08-01 2024-08-02 2024-08-05 2024-08-06 2024-08-07 2024-08-08 2024-08-09 2024-08-12 2024-08-13 2024-08-14 2024-08-15 2024-08-16 2024-08-19 2024-08-20 2024-08-21 2024-08-22 2024-08-23 2024-08-26 2024-08-27 2024-08-28 2024-08-29 2024-08-30 2024-09-02 2024-09-03 2024-09-04 2024-09-05 2024-09-06 2024-09-09 2024-09-10 2024-09-11 2024-09-12 2024-09-13 2024-09-18 2024-09-19 2024-09-20 2024-09-23 2024-09-24 2024-09-25 2024-09-26 2024-09-27 2024-09-30 2024-10-08 2024-10-09 2024-10-10 2024-10-11 2024-10-14 2024-10-15 2024-10-16 2024-10-17 2024-10-18 2024-10-21 2024-10-22 2024-10-23 2024-10-24 2024-10-25 2024-10-28 2024-10-29 2024-10-30 2024-10-31 2024-11-01 2024-11-04 2024-11-05 2024-11-06 2024-11-07 2024-11-08 2024-11-11 2024-11-12 2024-11-13 2024-11-14 2024-11-15 2024-11-18 2024-11-19 2024-11-20 2024-11-21 2024-11-22 2024-11-25 2024-11-26 2024-11-27 2024-11-28 2024-11-29 2024-12-02 2024-12-03 2024-12-04 2024-12-05 2024-12-06 2024-12-09 2024-12-10 2024-12-11 2024-12-12 2024-12-13 2024-12-16 2024-12-17 2024-12-18 2024-12-19 2024-12-20 2024-12-23 2024-12-24 2024-12-25 2024-12-26 2024-12-27 2024-12-30 2024-12-31 '.split()), dict(known_at='2024-12-24T00:00', through='2025-12-31', source='https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20241223_10767110.shtml', days='2024-12-24 2024-12-25 2024-12-26 2024-12-27 2024-12-30 2024-12-31 2025-01-02 2025-01-03 2025-01-06 2025-01-07 2025-01-08 2025-01-09 2025-01-10 2025-01-13 2025-01-14 2025-01-15 2025-01-16 2025-01-17 2025-01-20 2025-01-21 2025-01-22 2025-01-23 2025-01-24 2025-01-27 2025-02-05 2025-02-06 2025-02-07 2025-02-10 2025-02-11 2025-02-12 2025-02-13 2025-02-14 2025-02-17 2025-02-18 2025-02-19 2025-02-20 2025-02-21 2025-02-24 2025-02-25 2025-02-26 2025-02-27 2025-02-28 2025-03-03 2025-03-04 2025-03-05 2025-03-06 2025-03-07 2025-03-10 2025-03-11 2025-03-12 2025-03-13 2025-03-14 2025-03-17 2025-03-18 2025-03-19 2025-03-20 2025-03-21 2025-03-24 2025-03-25 2025-03-26 2025-03-27 2025-03-28 2025-03-31 2025-04-01 2025-04-02 2025-04-03 2025-04-07 2025-04-08 2025-04-09 2025-04-10 2025-04-11 2025-04-14 2025-04-15 2025-04-16 2025-04-17 2025-04-18 2025-04-21 2025-04-22 2025-04-23 2025-04-24 2025-04-25 2025-04-28 2025-04-29 2025-04-30 2025-05-06 2025-05-07 2025-05-08 2025-05-09 2025-05-12 2025-05-13 2025-05-14 2025-05-15 2025-05-16 2025-05-19 2025-05-20 2025-05-21 2025-05-22 2025-05-23 2025-05-26 2025-05-27 2025-05-28 2025-05-29 2025-05-30 2025-06-03 2025-06-04 2025-06-05 2025-06-06 2025-06-09 2025-06-10 2025-06-11 2025-06-12 2025-06-13 2025-06-16 2025-06-17 2025-06-18 2025-06-19 2025-06-20 2025-06-23 2025-06-24 2025-06-25 2025-06-26 2025-06-27 2025-06-30 2025-07-01 2025-07-02 2025-07-03 2025-07-04 2025-07-07 2025-07-08 2025-07-09 2025-07-10 2025-07-11 2025-07-14 2025-07-15 2025-07-16 2025-07-17 2025-07-18 2025-07-21 2025-07-22 2025-07-23 2025-07-24 2025-07-25 2025-07-28 2025-07-29 2025-07-30 2025-07-31 2025-08-01 2025-08-04 2025-08-05 2025-08-06 2025-08-07 2025-08-08 2025-08-11 2025-08-12 2025-08-13 2025-08-14 2025-08-15 2025-08-18 2025-08-19 2025-08-20 2025-08-21 2025-08-22 2025-08-25 2025-08-26 2025-08-27 2025-08-28 2025-08-29 2025-09-01 2025-09-02 2025-09-03 2025-09-04 2025-09-05 2025-09-08 2025-09-09 2025-09-10 2025-09-11 2025-09-12 2025-09-15 2025-09-16 2025-09-17 2025-09-18 2025-09-19 2025-09-22 2025-09-23 2025-09-24 2025-09-25 2025-09-26 2025-09-29 2025-09-30 2025-10-09 2025-10-10 2025-10-13 2025-10-14 2025-10-15 2025-10-16 2025-10-17 2025-10-20 2025-10-21 2025-10-22 2025-10-23 2025-10-24 2025-10-27 2025-10-28 2025-10-29 2025-10-30 2025-10-31 2025-11-03 2025-11-04 2025-11-05 2025-11-06 2025-11-07 2025-11-10 2025-11-11 2025-11-12 2025-11-13 2025-11-14 2025-11-17 2025-11-18 2025-11-19 2025-11-20 2025-11-21 2025-11-24 2025-11-25 2025-11-26 2025-11-27 2025-11-28 2025-12-01 2025-12-02 2025-12-03 2025-12-04 2025-12-05 2025-12-08 2025-12-09 2025-12-10 2025-12-11 2025-12-12 2025-12-15 2025-12-16 2025-12-17 2025-12-18 2025-12-19 2025-12-22 2025-12-23 2025-12-24 2025-12-25 2025-12-26 2025-12-29 2025-12-30 2025-12-31 '.split()), dict(known_at='2025-12-23T00:00', through='2026-12-31', source='https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20251222_10802510.shtml', days='2025-12-23 2025-12-24 2025-12-25 2025-12-26 2025-12-29 2025-12-30 2025-12-31 2026-01-05 2026-01-06 2026-01-07 2026-01-08 2026-01-09 2026-01-12 2026-01-13 2026-01-14 2026-01-15 2026-01-16 2026-01-19 2026-01-20 2026-01-21 2026-01-22 2026-01-23 2026-01-26 2026-01-27 2026-01-28 2026-01-29 2026-01-30 2026-02-02 2026-02-03 2026-02-04 2026-02-05 2026-02-06 2026-02-09 2026-02-10 2026-02-11 2026-02-12 2026-02-13 2026-02-24 2026-02-25 2026-02-26 2026-02-27 2026-03-02 2026-03-03 2026-03-04 2026-03-05 2026-03-06 2026-03-09 2026-03-10 2026-03-11 2026-03-12 2026-03-13 2026-03-16 2026-03-17 2026-03-18 2026-03-19 2026-03-20 2026-03-23 2026-03-24 2026-03-25 2026-03-26 2026-03-27 2026-03-30 2026-03-31 2026-04-01 2026-04-02 2026-04-03 2026-04-07 2026-04-08 2026-04-09 2026-04-10 2026-04-13 2026-04-14 2026-04-15 2026-04-16 2026-04-17 2026-04-20 2026-04-21 2026-04-22 2026-04-23 2026-04-24 2026-04-27 2026-04-28 2026-04-29 2026-04-30 2026-05-06 2026-05-07 2026-05-08 2026-05-11 2026-05-12 2026-05-13 2026-05-14 2026-05-15 2026-05-18 2026-05-19 2026-05-20 2026-05-21 2026-05-22 2026-05-25 2026-05-26 2026-05-27 2026-05-28 2026-05-29 2026-06-01 2026-06-02 2026-06-03 2026-06-04 2026-06-05 2026-06-08 2026-06-09 2026-06-10 2026-06-11 2026-06-12 2026-06-15 2026-06-16 2026-06-17 2026-06-18 2026-06-22 2026-06-23 2026-06-24 2026-06-25 2026-06-26 2026-06-29 2026-06-30 2026-07-01 2026-07-02 2026-07-03 2026-07-06 2026-07-07 2026-07-08 2026-07-09 2026-07-10 2026-07-13 2026-07-14 2026-07-15 2026-07-16 2026-07-17 2026-07-20 2026-07-21 2026-07-22 2026-07-23 2026-07-24 2026-07-27 2026-07-28 2026-07-29 2026-07-30 2026-07-31 2026-08-03 2026-08-04 2026-08-05 2026-08-06 2026-08-07 2026-08-10 2026-08-11 2026-08-12 2026-08-13 2026-08-14 2026-08-17 2026-08-18 2026-08-19 2026-08-20 2026-08-21 2026-08-24 2026-08-25 2026-08-26 2026-08-27 2026-08-28 2026-08-31 2026-09-01 2026-09-02 2026-09-03 2026-09-04 2026-09-07 2026-09-08 2026-09-09 2026-09-10 2026-09-11 2026-09-14 2026-09-15 2026-09-16 2026-09-17 2026-09-18 2026-09-21 2026-09-22 2026-09-23 2026-09-24 2026-09-28 2026-09-29 2026-09-30 2026-10-08 2026-10-09 2026-10-12 2026-10-13 2026-10-14 2026-10-15 2026-10-16 2026-10-19 2026-10-20 2026-10-21 2026-10-22 2026-10-23 2026-10-26 2026-10-27 2026-10-28 2026-10-29 2026-10-30 2026-11-02 2026-11-03 2026-11-04 2026-11-05 2026-11-06 2026-11-09 2026-11-10 2026-11-11 2026-11-12 2026-11-13 2026-11-16 2026-11-17 2026-11-18 2026-11-19 2026-11-20 2026-11-23 2026-11-24 2026-11-25 2026-11-26 2026-11-27 2026-11-30 2026-12-01 2026-12-02 2026-12-03 2026-12-04 2026-12-07 2026-12-08 2026-12-09 2026-12-10 2026-12-11 2026-12-14 2026-12-15 2026-12-16 2026-12-17 2026-12-18 2026-12-21 2026-12-22 2026-12-23 2026-12-24 2026-12-25 2026-12-28 2026-12-29 2026-12-30 2026-12-31 '.split())]
def wall_time():
    from datetime import datetime, timedelta
    return (datetime.utcnow() + timedelta(hours=8)).strftime('%Y-%m-%dT%H:%M')
def known_sessions(day, opening):
    if SESSION_RELEASES is not None:
        return SESSION_RELEASES
    stamp = day + ('T09:30' if opening else 'T15:30')
    eligible = [v for v in PUBLICATIONS if v['known_at'] <= stamp and v['through'] >= day]
    for current in (g.observed_release, g.pending_release):
        if current and current['known_at'] <= stamp and (current['through'] >= day):
            eligible.append(current)
    return [max(eligible, key=lambda v: v['known_at'])] if eligible else []
DIVIDENDS = []
SPLIT_ANNOUNCEMENTS = {}
SPLITS = {}
def field(row, name):
    value = row.get(name)
    return None if pd.isna(value) else value
OLD_UNITS = {'99335': ('511090.XSHG', '2023-05-29', '2023-05-30', '2023-05-31', 0.01, '2023-06-13'), '76583': ('512890.XSHG', '2021-10-21', '2021-10-22', '2021-10-25', 2.0, '2021-10-25'), '79074': ('513100.XSHG', '2022-01-12', '2022-01-13', '2022-01-14', 5.0, '2022-01-14'), '12195': ('518880.XSHG', '2013-07-24', '2013-07-25', '2013-07-26', 0.377613556, '2013-07-29')}
OLD_TRANSFERS = {'141322': ('2005-08-09', '2005-08-11', None, '2005-08-17', 0.421, 1.74), '141331': ('2010-07-14', '2010-07-19', '2010-07-20', '2010-07-23', 5.0, 3.2199)}
def equity_source(table, stock, codes, pub, day, staging):
    """Read the complete range, subdividing only a saturated response."""
    from jqdata import finance, query
    date_field = getattr(table, pub)
    first = '2000-01-01'
    scope = ('stock' if stock else 'fund', tuple(sorted(codes)))
    names = ['code', pub] + (['bonus_cancel_pub_date', 'a_registration_date', 'a_xr_date', 'a_bonus_date', 'plan_progress', 'transfer_ratio', 'dividend_ratio', 'bonus_ratio_rmb', 'note_of_no_dividend'] if stock else ['dividend_cancel_date', 'record_date', 'ex_date', 'otc_ex_date', 'pay_date', 'fund_paid_date', 'process_id', 'event_id', 'proportion', 'split_ratio'])

    def page(start, stop, lo=None, hi=None):
        criteria = [table.code.in_(list(codes)), date_field < stop, date_field >= start]
        if lo is not None:
            criteria.append(table.id >= lo)
        if hi is not None:
            criteria.append(table.id < hi)
        request = [scope[0], scope[1], start, stop, None, lo, hi]
        g.equity_check['requests'].append(request)
        result = measured('query', finance.run_query, query(table).filter(*criteria).limit(3000))
        g.query_rows += len(result)
        g.empty_queries += int(len(result) == 0)
        request[4] = len(result)
        rows = {}
        for row in result.to_dict('records'):
            key = field(row, 'id')
            published = str(row.get(pub))[:10]
            if str(row.get('code')) not in codes or not start <= published < stop or key is None or (key in rows) or (lo is not None and key < lo) or (hi is not None and key >= hi):
                raise ValueError(str(row.get('code')) + ' 权益查询不完整，越界或重复编号')
            rows[key] = {name: field(row, name) for name in names}
            rows[key]['id'] = key
        if len(rows) < 3000:
            return rows
        mid = sorted(rows)[len(rows) // 2]
        left, right = (page(start, stop, lo, mid), page(start, stop, mid, hi))
        left.update(right)
        if any((left.get(key) != value for key, value in rows.items())):
            raise ValueError('权益查询不完整，分页前后不一致')
        return left
    rows = page(first, day)
    if staging is not None:
        for row in rows.values():
            identity = (scope[0], row['id'])
            if identity in staging:
                raise ValueError(str(row['code']) + ' 权益跨范围重复')
            staging[identity] = row
    return rows.values()
def native_events(day, only=None, staging=None):
    from jqdata import finance
    for stock in (False, True):
        codes = {s if stock else s.split('.')[0]: s for s, a in zip(g.cfg.codes, g.cfg.items) if (a['kind'] == 'stock') == stock and (only is None or only == s)}
        if not codes:
            continue
        table = finance.STK_XR_XD if stock else finance.FUND_DIVIDEND
        pub = 'implementation_pub_date' if stock else 'pub_date'
        for row in equity_source(table, stock, codes, pub, day, staging):
            if str(row['code']) not in codes:
                continue
            code = codes[str(row['code'])]

            def stamp(name):
                x = field(row, name)
                return pd.Timestamp(x).date().isoformat() if x is not None else None
            released = stamp(pub)
            if not released:
                raise ValueError(code + ' 缺少权益公告时间')
            if released >= day:
                continue
            cancelled = stamp('bonus_cancel_pub_date' if stock else 'dividend_cancel_date')
            if cancelled and cancelled < day:
                continue
            if stock:
                rec, ex, pay = map(stamp, ('a_registration_date', 'a_xr_date', 'a_bonus_date'))
                if '取消' in str(field(row, 'plan_progress')) and (not cancelled):
                    raise ValueError(code + ' 撤销日期缺失')
                transfer = field(row, 'transfer_ratio')
                shares = field(row, 'dividend_ratio')
                old = OLD_TRANSFERS.get(str(field(row, 'id')))
                if old or transfer or shares:
                    if code == '600900.XSHG' and (not shares) and (not cancelled) and (field(row, 'plan_progress') == '实施方案') and pay and (pay < START) and (old == (released, rec, ex, pay, transfer, field(row, 'bonus_ratio_rmb'))):
                        continue
                    raise ValueError(code + ' 请核实送转或撤销记录')
                if rec and ex and pay and (released < rec < ex <= pay < START):
                    continue
                if not ex and (not rec) and field(row, 'note_of_no_dividend'):
                    continue
                amount = float(field(row, 'bonus_ratio_rmb') or 0) / 10
                ratio = None
            else:
                rec = stamp('record_date')
                ex = stamp('ex_date') or stamp('otc_ex_date')
                pay = stamp('pay_date') or stamp('fund_paid_date')
                status = field(row, 'process_id')
                old = OLD_UNITS.get(str(field(row, 'id')))
                identity, first_quote = (old[:5], old[5]) if old else (None, None)
                if identity == (code, rec, ex, released, field(row, 'split_ratio')) and first_quote <= START and (not pay) and (not cancelled) and (field(row, 'event_id') in (404002, 404003, 404004, 404005)) and (status is None or int(status) == 405002):
                    if first_quote == START:
                        if field(row, 'event_id') != 404003:
                            raise ValueError(code + ' 折算类型不符')
                        g.check_first_quote = True
                    continue
                if status is None or (int(status) == 405003 and (not cancelled)):
                    raise ValueError(code + ' 缺少权益状态或撤销日期')
                event = field(row, 'event_id')
                if event not in (404001, 404002, 404003, 404004, 404005):
                    raise ValueError(code + ' 未知权益类型')
                if event == 404001 and rec and ex and pay and (released < rec < ex <= pay < START):
                    continue
                amount = float(field(row, 'proportion') or 0)
                ratio = None if event == 404001 else float(field(row, 'split_ratio') or 0)
                if ratio is not None:
                    ex = ex or rec
            if ex and ex < START:
                raise ValueError(code + ' 权益跨越预热边界，请核实')
            value = amount if ratio is None else ratio
            if not ex or not np.isfinite(value) or value <= 0 or (not field(row, 'id')) or (ratio is None and (not rec or not pay or (not released < rec < ex <= pay))):
                raise ValueError(code + ' 权益时间或单位未核实，请核对公告后重试')
            if ratio is not None and released >= ex:
                raise ValueError(code + ' 拆合公告时间无法证明')
            yield dict(source='stock' if stock else 'fund', code=code, record=rec, ex=ex, pay=pay, known=released, cash=amount if ratio is None else 0, ratio=ratio, id=str(row['id']))
EQUITY_DIGEST = '006f8d10e4b7e9f232acc875292e541d9ceed6297921ccad6952896518ccf77f'
def load_equity(context):
    import hashlib, json
    if getattr(g, 'archive_version', None):
        if g.archive_version != EQUITY_DIGEST:
            raise ValueError('权益资料版本改变')
        return
    raw = read_file('equity004.json')
    raw = raw if isinstance(raw, bytes) else raw.encode('utf8')
    raw = raw.replace(b'\r\n', b'\n')
    if hashlib.sha256(raw).hexdigest() != EQUITY_DIGEST:
        raise ValueError('权益资料摘要不符')
    data = json.loads(raw.decode('utf8'))
    if data['schema'] != 1 or data['pool'] != list(g.cfg.codes) or data['start'] != START or (data['end'] != '2026-12-23') or (not isinstance(data['events'], list)) or (str(getattr(context.run_params, 'end_date', data['end']))[:10] > data['end']):
        raise ValueError('权益资料范围不符')
    g.equity_archive = sorted(data['events'], key=lambda r: r['known'])
    g.release_days = [r['known'] for r in g.equity_archive]
    g.visible_cut = None
    g.later_snapshots = data.get('later_snapshots', [])
    g.archive_version, g.archive_end = (EQUITY_DIGEST, data['end'])
    g.equity_check['reads'] += 1
def public_events(day):
    if day > g.archive_end or g.archive_version != EQUITY_DIGEST:
        raise ValueError('未覆盖的权益日期或版本')
    from bisect import bisect_left
    cut = bisect_left(g.release_days, day)
    if g.visible_cut == cut:
        return g.visible_rows
    visible, versions = ({}, {})
    for row in g.equity_archive[:cut]:
        known = row['known']
        source, code = (row['source'], row['code'])
        key = (source, row['id'])
        stock = g.cfg.items[g.cfg.codes.index(code)]['kind'] == 'stock'
        if source != ('stock' if stock else 'fund') or not row['id'] or (not row['ref']) or (key in versions and (versions[key] >= known or row.get('replaces') != versions[key])):
            raise ValueError(code + ' 权益版本不明')
        versions[key] = known
        if row['status'] == 'cancelled':
            if key not in visible or visible[key]['code'] != code:
                raise ValueError(code + ' 撤销缺少原件')
            del visible[key]
            continue
        split = row['unit'] == 'ratio' and (not stock)
        ex, rec, pay = (row['ex'], row['record'], row['pay'])
        amount = float(row['value']) / (10 if stock else 1)
        if row['status'] != 'active' or not np.isfinite(amount) or amount <= 0 or (not split and row['unit'] != ('ten' if stock else 'one')) or (ex < START) or (known >= ex) or (not split and (not known < rec < ex <= pay)):
            raise ValueError(code + ' 公开权益资料错误')
        for stamp in (known, ex) if split else (known, rec, ex, pay):
            if pd.Timestamp(stamp).date().isoformat() != stamp:
                raise ValueError(code + ' 日期错误')
        visible[key] = dict(source=source, code=code, record=rec, ex=ex, pay=pay, known=known, cash=0 if split else amount, ratio=amount if split else None, id=row['id'])
    g.visible_rows = sorted(visible.values(), key=lambda r: (r['source'], r['known'], r['id']))
    g.visible_cut = cut
    return g.visible_rows
def compare_equity(day, rows, only=None):
    native = list(native_events(day, only, {}))
    wanted = [v for v in rows if not only or v['code'] == only]
    actual = {(v['source'], v['id']): v for v in native}
    expected = {(v['source'], v['id']): v for v in wanted}
    if len(actual) != len(native):
        raise ValueError('平台权益编号冲突')
    for key in set(actual) | set(expected):
        old, now = (expected.get(key), actual.get(key))
        snapshot = now
        if old and now and (old['known'] != now['known']):
            original = min((row['known'] for row in g.equity_archive[:g.visible_cut] if row['known'] < day and (row['source'], row['id']) == key))
            if now['known'] == original:
                now = dict(now, known=old['known'])
        if old == now:
            continue
        if not any((p.get('ref') and p['known'] >= day and (p['original'] == old) and (p['snapshot'] == snapshot) for p in g.later_snapshots)):
            raise ValueError((old or now)['code'] + ' 平台权益与当时公告不符 ' + day)
def on_event(context, event):
    if getattr(event, 'name', None) == 'Dividends' and event.security in g.cfg.codes:
        for detail in getattr(event, 'dividends', None) or [{}]:
            g.equity_notices.add((event.security, str(detail.get('date') or context.current_dt)[:10], detail.get('bonus_pre_tax'), detail.get('scale_factor')))
def recheck_conflict(day, code):
    if not g.simulation and code not in g.equity_check['conflicts']:
        g.equity_check['conflicts'].append(code)
        compare_equity(day, public_events(day), code)
def check_clock(context, phase):
    if g.simulation:
        stamp = wall_time()
        expected = str(context.current_dt.date()) + ('T09:30' if phase == 'open' else 'T15:30')
        if stamp != expected or context.current_dt.strftime('%Y-%m-%dT%H:%M') != expected:
            raise ValueError('模拟权益查询已偏离决策时间 ' + expected)
def decision_seal():
    import hashlib, json
    state = (g.equity_owner, g.prepared, g.closed, g.opened, g.cfg.codes, g.equity_ready, g.table_seal, list(g.observed_events.values()), g.event_inputs)
    return hashlib.sha256(json.dumps(state, sort_keys=True, default=str).encode('utf8')).hexdigest()
def save_decision():
    if g.simulation:
        g.completed_equity = decision_seal()
def verify_decision(context):
    if not getattr(g, 'prepared', None):
        if getattr(g, 'completed_equity', None) or g.sessions or (getattr(g, 'event_inputs', None) and g.closed):
            raise ValueError('权益预备状态缺失，请重放')
        return
    if g.simulation and g.audit_path != JQ_LIVE_LOG:
        raise ValueError('模拟权益场次日志不符')
    if g.equity_owner != (JQ_SOURCE_SHA, context.run_params.type, JQ_LIVE_OWNER, JQ_ORIGINAL_START):
        raise ValueError('重启权益来源不符')
    if g.simulation and (not getattr(g, 'completed_equity', None) or g.completed_equity != decision_seal() or g.table_seal != table_version()):
        raise ValueError('前次权益核实状态不完整，请重放 ' + str(g.closed))
def begin_check(context, phase):
    check_clock(context, phase)
    g.equity_check = dict(at=str(context.current_dt), phase=phase, reads=0, requests=[], conflicts=[], source='tables' if g.simulation else 'archive', complete=False)
def check_notices(day, rows):
    errors = {}
    for code, stamp, cash, ratio in sorted(g.equity_notices, key=str):
        if not any((v['code'] == code and stamp in (v['ex'], v['pay'], v['record']) and (cash is None or abs(v['cash'] - float(cash)) < 1e-10) and (ratio is None or (v['ratio'] or 1) == float(ratio)) for v in rows)):
            errors[code] = code + ' 分红通知无对应公告'
            try:
                recheck_conflict(day, code)
            except Exception as failure:
                errors[code] = str(failure) or errors[code]
    g.equity_check['notices'] = sorted(g.equity_notices, key=str)
    if errors:
        g.equity_check['notice_errors'] = errors
        raise ValueError(str(errors))
def decide_events(day):
    if g.simulation:
        rows = update_events(day)
    else:
        rows = public_events(day)
        if not getattr(g, 'prepared', None):
            compare_equity(day, rows)
        apply_events(day, rows, None)
        check_notices(day, rows)
    finish_check(rows)
    return rows
def finish_check(rows):
    import hashlib, json
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True, allow_nan=False).encode('utf8')).hexdigest()
    g.equity_check.update(complete=True, version=digest)
    g.equity_notices.clear()
    if g.simulation:
        g.equity_ready = (g.equity_check['at'], g.equity_check['phase'], digest)
        g.equity_check['table_version'] = g.table_seal
def table_version():
    import hashlib, json
    content = sorted(g.event_history.items())
    return hashlib.sha256(json.dumps(content, default=str, sort_keys=True).encode('utf8')).hexdigest()
def errors_for_missing(day, staging, only=None):
    for key, row in g.event_history.items():
        if only and row['code'] not in (only, only.split('.')[0]):
            continue
        after = staging.get(key)
        if not after or after['code'] != row['code']:
            raise ValueError(str(row['code']) + ' 既有权益记录消失，请核实 ' + day + ' 后重放')
def update_events(day):
    staging = {}
    evidence = set(g.equity_notices)
    rows = list(native_events(day, None, staging))
    if evidence != g.equity_notices:
        raise ValueError('权益查询中出现新提示')
    if g.simulation:
        check_notices(day, rows)
    return apply_events(day, rows, staging)
def validate_rows(rows):
    cash, forecasts, observed = ([], {}, {})
    ids = set()
    for event in rows:
        identity = (event['source'], event['id'])
        if identity in ids:
            raise ValueError(event['code'] + ' 重复权益编号，请核实')
        ids.add(identity)
        code, ex, rec = (event['code'], event['ex'], event['record'])
        key = (code, ex, event['ratio'] is None)
        if key in observed:
            raise ValueError(code + ' 重复权益，请核对 ' + ex)
        observed[key] = event
        if event['ratio'] is None:
            cash.append((code, rec, ex, event['pay'], event['cash']))
        else:
            forecasts.setdefault(ex, {})[code] = (event['known'], event['ratio'])
    return (cash, forecasts, observed)
def recover_registration(day, late):
    if not late:
        return []
    last = g.last_row
    if last['day'] != g.closed or not last['platform']['verified'] or g.next_day != day or (last['account']['positions'] != g.book.pos) or (str(g.book.last) != g.closed):
        raise ValueError(g.closed + ' 登记日分户证据不完整')
    trial = deepcopy(g.book)
    for event in late:
        j = g.cfg.codes.index(event['code'])
        for owner in (0, 1):
            amount = last['account']['positions'][owner][j] * event['cash']
            trial.registered.append((event['ex'], (event['pay'], owner, amount)))
    forecast = _shared_m09_preview(trial, last, g.previous, day, g.weekly, _shared_m09_announced_splits(g.cfg.codes, day, g.closed, SPLIT_ANNOUNCEMENTS), hold_buys=PLATFORM_CAPITAL is not None and g.hold_buys)
    prior = {k: v for k, v in g.forecast.items() if k != 'plan_id'} if g.forecast else None
    if forecast != prior:
        raise ValueError(g.closed + ' 晚到登记会改变历史预案，请重放')
    g.equity_check['recovered'] = [e['id'] for e in late]
    return trial.registered[len(g.book.registered):]
def apply_events(day, rows, staging):
    late = []
    cash, forecasts, observed = validate_rows(rows)
    if getattr(g, 'prepared', None):
        previous = g.observed_events
        if g.simulation:
            by_id = {(v['source'], v['id']): v for v in previous.values()}
            for v in rows:
                prior = by_id.get((v['source'], v['id']))
                if prior and prior != v and (v['known'] <= prior['known']):
                    raise ValueError(v['code'] + ' 已见更正缺少可核对的公告日')
        for key in sorted(set(previous) | set(observed)):
            old, new = (previous.get(key), observed.get(key))
            if g.simulation and old is None and new and key[2] and (new['record'] == g.closed) and (g.equity_check['phase'] == 'open') and (new['ex'] >= day) and getattr(g, 'last_row', None):
                late.append(new)
                continue
            for item in (old, new):
                if item and old != new and ((item['record'] if key[2] else key[1]) <= g.closed):
                    raise ValueError(key[0] + ' ' + key[1] + ' 既有权益发生修订，请核实分户与登记日后重放')
    if staging is not None:
        errors_for_missing(day, staging)
        if late:
            g.equity_check['supplement'] = recover_registration(day, late)
        g.event_history = staging
        if g.simulation:
            g.table_seal = table_version()
    g.observed_events = observed
    g.event_inputs = (cash, forecasts)
    restore_events()
    return rows
def restore_events():
    global DIVIDENDS, SPLIT_ANNOUNCEMENTS, SPLITS
    if hasattr(g, 'event_inputs'):
        DIVIDENDS, SPLIT_ANNOUNCEMENTS = g.event_inputs
        SPLITS = g.effective_splits
def confirm_splits(day, current=None, bars=None, positions=None, only=None):
    for ex, events in SPLIT_ANNOUNCEMENTS.items():
        if day < ex:
            continue
        for code, (released, ratio) in events.items():
            if only and code != only or released >= day or (ex, code) in g.confirmed:
                continue
            j = g.cfg.codes.index(code)
            if current is not None:
                quote = current[code]
                held = g.book.quantity()[j]
                if not held:
                    continue
                position = positions.get(code)
                actual = getattr(position, 'total_amount', None)
                expected = sum((int(round(p[j] * ratio)) for p in g.book.pos))
                ref = getattr(quote, 'pre_close', None)
                if actual == held and quote.paused:
                    continue
                if actual != expected or expected == held:
                    raise ValueError(code + ' 拆合份额未同步')
                if ref is None:
                    g.price_pending.add(code)
                elif not np.isfinite(ref) or abs(g.previous[j] / ratio - ref) > 0.0005001:
                    raise ValueError(code + ' 拆合参考价未同步')
            else:
                if g.previous is None:
                    continue
                ref = bars[j, 0]
                if abs(g.previous[j] - ref) <= 0.0005001:
                    continue
                if abs(g.previous[j] / ratio - ref) > 0.0005001 or (getattr(g, 'prepared', None) and g.open_holdings[j]):
                    recheck_conflict(day, code)
                    raise ValueError(code + ' 拆合换价未核实 ' + day)
            SPLITS.setdefault(day, {})[code] = ratio
            g.confirmed.add((ex, code))
def observed_sessions():
    if PLATFORM_CAPITAL is not None:
        from jqdata import get_all_trade_days as sessions
    else:
        sessions = get_all_trade_days
    dates = [str(d)[:10] for d in sessions() if str(d)[:10] >= START]
    if not dates or dates != sorted(set(dates)):
        raise ValueError('交易日缺失或重复，请核实聚宽日历')
    return dates
def measured(key, function, *args, **kwargs):
    from datetime import datetime, timezone
    start = datetime.now(timezone.utc)
    try:
        return function(*args, **kwargs)
    finally:
        stat = g.timings.setdefault(key, [0, 0.0])
        stat[0] += 1
        stat[1] += (datetime.now(timezone.utc) - start).total_seconds()
def initialize(context):
    from datetime import datetime, timezone
    if getattr(g, 'equity_owner', None):
        if g.equity_owner != (JQ_SOURCE_SHA, context.run_params.type, JQ_LIVE_OWNER, JQ_ORIGINAL_START):
            raise ValueError('重启权益来源不符')
        verify_decision(context)
        restore_events()
        register_sessions()
        return
    g.started_at = datetime.now(timezone.utc)
    g.timings = {'day_write': [0, 0.0]}
    g.batch_lines, g.batch_days, g.batch_bytes = ([], set(), 0)
    g.query_rows = g.empty_queries = 0
    if context.run_params.type == 'full_backtest' and 'enable_profile' in globals():
        pass
    set_option('use_real_price', True)
    set_option('avoid_future_data', True)
    cfg = g.cfg = _shared_m09_Settings(SCENARIO)
    for asset in ('stock', 'fund'):
        set_order_cost(OrderCost(open_tax=0, close_tax=cfg.Stamp if asset == 'stock' else 0, open_commission=cfg.Commission, close_commission=cfg.Commission, min_commission=cfg.Minimum), type=asset)
        set_slippage(PriceRelatedSlippage(2 * cfg.Slippage), type=asset)
    _shared_m09_validate_releases(SESSION_RELEASES or [])
    g.simulation = context.run_params.type == 'sim_trade'
    g.equity_check, g.equity_notices = ({}, set())
    g.observed_release = g.pending_release = None
    g.forecast = None
    g.sequence, g.sent, g.outbox = (0, set(), {})
    g.audit_failed, g.audit_hash = (False, b'')
    g.audit_count, g.pending_bytes, g.pending, g.sessions = (0, 0, [], [])
    g.book = _shared_m09_Accounts(None, LIMITS, cfg)
    g.index = _shared_m09_Index(cfg)
    g.valid = []
    g.previous = g.previous_day = g.next_day = g.weekly = None
    g.opened = g.closed = None
    g.calendar = observed_sessions()
    g.activation = None
    g.platform_cash = getattr(getattr(context, 'portfolio', None), 'cash', None)
    g.first_issue = None
    g.fee_difference = 0.0
    g.platform_rights, g.timing_gap, g.tax_total = ({}, 0.0, 0.0)
    g.hold_buys = False
    g.published = set()
    g.event_history = {}
    g.effective_splits, g.confirmed, g.observed_events = ({}, set(), {})
    g.equity_owner = (JQ_SOURCE_SHA, context.run_params.type, JQ_LIVE_OWNER, JQ_ORIGINAL_START)
    register_sessions()
def register_sessions():
    run_daily(deliver, time='15:40', reference_security='000300.XSHG')
    run_daily(on_open, time='open', reference_security='000300.XSHG')
    run_daily(on_close, time='15:30', reference_security='000300.XSHG')
def same_week(a, b):
    return pd.Timestamp(a).isocalendar()[:2] == pd.Timestamp(b).isocalendar()[:2]
def prices(days):
    columns = ['pre_close', 'open', 'close', 'paused']
    check_ex = '600900.XSHG' in g.cfg.codes and '2023-07-21' in days and (PLATFORM_CAPITAL is not None)
    data = get_price(list(g.cfg.codes), start_date=days[0], end_date=days[-1], frequency='daily', fields=columns + (['high_limit', 'low_limit'] if check_ex else []), skip_paused=False, fq=None, panel=False)
    if len(days) == 1 and list(data['code']) == list(g.cfg.codes):
        if all((str(stamp)[:10] == days[0] for stamp in data['time'])):
            raw = np.asarray(data[['pre_close', 'open', 'close', 'paused']], dtype=float)
            if not np.isfinite(raw).all() or raw[:, :3].min() <= 0:
                raise ValueError('incomplete M09 close')
            return raw[None, :, :]
    data = data.copy()
    data['time'] = pd.to_datetime(data.time).dt.strftime('%Y-%m-%d')
    frame = data.set_index(['time', 'code']).reindex(pd.MultiIndex.from_product([days, g.cfg.codes]))
    if START in days and getattr(g, 'check_first_quote', False):
        first = frame.loc[START, '511090.XSHG']
        if first['paused'] or first['pre_close'] != 100.597:
            raise ValueError('511090.XSHG 折算后首日价格未核实')
    if check_ex:
        stock = frame.xs('600900.XSHG', level=1)
        if stock.loc['2023-07-20', 'close'] != 22.4 or list(stock.loc['2023-07-21', ['pre_close', 'high_limit', 'low_limit']]) != [21.58, 23.74, 19.42]:
            raise ValueError('600900.XSHG 2023-07-21 除息参考价或涨跌停价不符')
    raw = np.asarray(frame[['pre_close', 'open', 'close', 'paused']], dtype=float).reshape(len(days), g.cfg.n, 4)
    if not np.isfinite(raw).all() or raw[:, :, :3].min() <= 0:
        raise ValueError('incomplete M09 close')
    return raw
def adjustment(code, ex, amount):
    event = g.observed_events.get((code, ex, True), {})
    return _shared_m09_ex_adjustment(code, ex, amount, event.get('known'), event.get('id'))
def observe(day, bars):
    offsets = dict(g.cash_offsets)
    ref, opening, close, paused = bars.T
    if g.previous is not None:
        for j, code in enumerate(g.cfg.codes):
            due = sum((adjustment(s, ex, a) for s, _, ex, _, a in DIVIDENDS if s == code and ex == day))
            carried = g.cash_offsets.get(code, 0.0)
            if (due or carried) and paused[j] and (abs(ref[j] - g.previous[j] - carried) < 0.0005):
                offsets[code] = carried + due
                bars[j, :3] -= carried + due
            else:
                offsets.pop(code, None)
    target = None
    if len(g.valid) == g.cfg.warm and (g.index.weights is None or not same_week(day, g.previous_day)):
        target, _, _ = _shared_m09_allocation(g.valid, g.cfg)
    if g.previous is None:
        g.factor = np.ones(g.cfg.n)
    else:
        expected = g.previous.copy()
        for j, _, ex, _, amount in DIVIDENDS:
            if day == ex and j in g.cfg.codes:
                expected[g.cfg.codes.index(j)] -= adjustment(j, ex, amount)
        for j, split in SPLITS.get(day, {}).items():
            if j in g.cfg.codes:
                expected[g.cfg.codes.index(j)] /= split
        for code, item, want, actual in zip(g.cfg.codes, g.cfg.items, expected, ref):
            if abs(want - actual) > (0.005001 if item['kind'] == 'stock' else 0.0005001):
                recheck_conflict(day, code)
                raise ValueError('unverified corporate action %s %s expected %s observed %s' % (day, code, want, actual))
        g.factor *= g.previous / ref
    signal = g.index.step(day, ref, opening, close, target) if len(g.valid) == g.cfg.warm else None
    if not paused.any():
        g.valid = g.valid[1 - g.cfg.warm:] + [(close * g.factor).tolist()]
    g.cash_offsets = offsets
    g.previous, g.previous_day = (close, day)
    return signal
def splits(day):
    return [SPLITS.get(day, {}).get(code, 1) for code in g.cfg.codes]
def refresh_calendar(book, day, opening=False):
    if day >= g.calendar[-1] or (not opening and g.simulation and (SESSION_RELEASES is None)):
        g.calendar = observed_sessions()
    if g.simulation and SESSION_RELEASES is None:
        cutoff = day + ('T09:30' if opening else 'T15:30')
        if g.pending_release and g.pending_release['known_at'] <= cutoff:
            g.observed_release, g.pending_release = (g.pending_release, None)
        stamp = wall_time()
        if not opening and stamp and (stamp >= day + 'T15:30') and (not g.pending_release) and (g.calendar[-1] > day):
            g.pending_release = dict(source='live platform observation', known_at=stamp, through=g.calendar[-1], days=list(g.calendar))
    releases = known_sessions(day, opening)
    if SESSION_RELEASES is not None:
        _shared_m09_validate_releases(releases)
    evidence = book.use_calendar(g.calendar, releases, day, opening)
    if not opening:
        i = bisect_right(book.calendar, day)
        g.next_day = book.calendar[i] if i < len(book.calendar) else None
        if not g.next_day:
            log.warning('缺少已公布的下一交易日，暂缓相关计划')
    stamp = evidence['known_at']
    if evidence['source'] != 'observed' and stamp not in g.published and (opening or g.next_day):
        evidence['sessions'] = list(book.calendar[bisect_right(book.calendar, day):])
    return evidence
def prepare(context, day):
    if PLATFORM_CAPITAL is not None:
        portfolio = context.portfolio
        if not np.isfinite([portfolio.cash, portfolio.total_value]).all() or abs(portfolio.cash - PLATFORM_CAPITAL) > 0.005 or abs(portfolio.total_value - PLATFORM_CAPITAL) > 0.005 or any((p.total_amount for p in portfolio.positions.values())):
            raise ValueError('预备日平台垫资或持仓不符')
    evidence = refresh_calendar(g.book, day)
    days = g.calendar[:g.calendar.index(day) + 1]
    if len(days) < g.cfg.warm:
        raise ValueError('insufficient M09 history: 请补齐共同交易日后重试')
    if not g.next_day:
        audit_event('calendar_wait', context, dict(calendar=evidence))
        flush(context)
        g.closed = day
        return
    g.previous_day = g.previous = None
    g.valid = []
    g.cash_offsets = {}
    g.index = _shared_m09_Index(g.cfg)
    begin_check(context, 'prepare')
    if not g.simulation:
        load_equity(context)
    g.confirmed, g.effective_splits = (set(), {})
    events = decide_events(day)
    check_clock(context, 'prepare')
    if getattr(g, 'check_first_quote', False) and START not in days:
        raise ValueError('511090.XSHG 缺少首日行情')
    for d, bars in zip(days, measured('prices', prices, days)):
        if not g.simulation:
            apply_events(d, public_events(d), None)
        confirm_splits(d, bars=bars)
        observe(d, bars)
    if len(g.valid) < g.cfg.warm:
        raise ValueError('共同有效历史不足，请补齐停牌前历史并重新准备')
    g.index.normalize()
    g.weekly, g.vol, g.risk = _shared_m09_allocation(g.valid, g.cfg)
    if not g.audit_count:
        _start(context)
    g.forecast = measured('preview', _shared_m09_preview, g.book, dict(day=day), g.previous, g.next_day, g.weekly, _shared_m09_announced_splits(g.cfg.codes, g.next_day, day, SPLIT_ANNOUNCEMENTS))
    if g.forecast:
        message = dict(g.forecast['notice'], action=g.forecast['reason'])
        g.forecast['plan_id'] = queue('plan', day, g.next_day, message)
    g.platform_cash = getattr(getattr(context, 'portfolio', None), 'cash', g.platform_cash)
    if PLATFORM_CAPITAL is not None and context.run_params.type == 'full_backtest':
        g.platform_rights = {(e['code'], e['ex']): 0.0 for e in events if e['ratio'] is None and e['record'] <= day < e['ex']}
    g.prepared = g.closed = day
    save_decision()
    audit_event('prepare', context, dict(config=g.cfg.data, platform_capital=PLATFORM_CAPITAL, equity_events=events, preview=g.forecast, calendar=evidence, warning='请核对分红拆分资料覆盖及平台可用资金'))
    deliver(context)
    flush(context)
def retry_tables(day, failure):
    errors, staging, rows = ({}, {}, [])
    g.equity_check['retry'] = str(failure) or type(failure).__name__
    evidence = set(g.equity_notices)
    for code in g.cfg.codes:
        try:
            group = list(native_events(day, code, staging))
            validate_rows(group)
            errors_for_missing(day, staging, code)
            rows.extend(group)
        except Exception as error:
            errors[code] = str(error) or type(error).__name__
    if errors and g.simulation:
        for code in g.cfg.codes:
            before = [v for v in g.observed_events.values() if v['code'] == code]
            if before != [v for v in rows if v['code'] == code]:
                errors.setdefault(code, '权益回包发生变化，本轮未完成')
    if not errors:
        try:
            if evidence != g.equity_notices:
                raise ValueError('重试期间收到新提示')
            check_notices(day, rows)
            apply_events(day, rows, staging)
            finish_check(rows)
        except Exception as error:
            errors = {s: str(error) for s in g.cfg.codes}
    return errors
def retry_events(day, failure):
    if g.equity_check.get('notice_errors'):
        return g.equity_check['notice_errors']
    if g.simulation:
        return retry_tables(day, failure)
    return {code: str(failure) or type(failure).__name__ for code in g.cfg.codes}
def check_open_units(day, code, quote, positions):
    j = g.cfg.codes.index(code)
    actual = getattr(positions.get(code), 'total_amount', 0)
    ratio = SPLITS.get(day, {}).get(code, 1.0)
    if actual != sum((int(round(p[j] * ratio)) for p in g.book.pos)):
        raise ValueError(code + ' 开盘份额无法核对')
    ref = getattr(quote, 'pre_close', None)
    if ref is None or quote.paused or code in g.cash_offsets:
        return
    due = sum((adjustment(s, ex, a) for s, _, ex, _, a in DIVIDENDS if s == code and ex == day))
    expected = (g.previous[j] - due) / ratio
    if not actual and any((code in forecasts and ex <= day and ((ex, code) not in g.confirmed) for ex, forecasts in SPLIT_ANNOUNCEMENTS.items())):
        return
    tolerance = 0.005001 if g.cfg.items[j]['kind'] == 'stock' else 0.0005001
    if not np.isfinite(ref) or abs(ref - expected) > tolerance:
        raise ValueError(code + ' 开盘参考价无法核对')
def on_open(context):
    verify_decision(context)
    day = str(context.current_dt.date())
    if getattr(g, 'placing', None):
        raise ValueError(g.placing + ' 下单中断，核对原委托后重放')
    if g.opened == day or (g.closed and day <= g.closed):
        return
    if not getattr(g, 'prepared', None):
        g.activation = g.activation or day
        g.opened = day
        log.warning('未有建仓前预案，延后至下一交易日，今日收盘准备')
        return
    if g.closed and (day != g.next_day or g.calendar[bisect_right(g.calendar, g.closed):bisect_right(g.calendar, day)] != [day]):
        observed = observed_sessions()
        if observed[bisect_right(observed, g.closed):bisect_right(observed, day)] != [day]:
            raise ValueError('missing close or expired plan')
        g.calendar = observed
        if g.closed == g.prepared or not same_week(g.closed, day):
            g.weekly, g.vol, g.risk = _shared_m09_allocation(g.valid, g.cfg)
        else:
            g.weekly = None
    begin_check(context, 'open')
    current = get_current_data()
    g.open_holdings = g.book.quantity()
    restore_events()
    errors = {}
    g.price_pending = set()
    try:
        events = decide_events(day)
    except Exception as failure:
        errors = retry_events(day, failure)
        events = list(g.observed_events.values())
    check_clock(context, 'open')
    if g.simulation and PLATFORM_CAPITAL is not None:
        due = sum((x[2] for x in g.book.rights if x[0] <= day))
        due += sum((x[2] for ex, x in g.book.registered + g.equity_check.get('supplement', []) if ex == day and x[0] <= day))
        actual = context.portfolio.cash
        if not np.isfinite(actual) or abs(actual - g.platform_cash - due) >= 0.005:
            errors['cash'] = '模拟现金与应收不符 ' + day
    positions = getattr(getattr(context, 'portfolio', None), 'positions', {})
    for code in g.cfg.codes:
        if code not in errors:
            try:
                confirm_splits(day, current=current, positions=positions, only=code)
                if PLATFORM_CAPITAL is not None:
                    check_open_units(day, code, current[code], positions)
            except Exception as error:
                errors[code] = str(error) or type(error).__name__
                try:
                    recheck_conflict(day, code)
                except Exception as conflict:
                    errors[code] += ' ' + str(conflict)
    for code in g.price_pending:
        errors[code] = '等待日线参考价核对'
    g.open_events = dict(g.observed_events)
    g.blocked_codes = set(errors)
    g.equity_block = str(errors) if errors else None
    if errors:
        log.warning('权益待核实，保留独立还款及减险 ' + g.equity_block)
    bars = []
    for symbol in g.cfg.codes:
        quote = current[symbol]
        px = float(quote.day_open)
        if quote.paused and (symbol in g.cash_offsets or any((s == symbol and ex == day for s, _, ex, _, _ in DIVIDENDS))):
            px = g.previous[g.cfg.codes.index(symbol)] - sum((adjustment(s, ex, a) for s, _, ex, _, a in DIVIDENDS if s == symbol and ex == day))
        if not np.isfinite(px) or px <= 0:
            raise ValueError('missing opening quote')
        blocked = symbol in errors
        bars.append([px, None, int(bool(quote.paused or blocked)), quote.high_limit, quote.low_limit])
    book = deepcopy(g.book)
    if g.closed:
        refresh_calendar(book, day, True)
    book.registered.extend(g.equity_check.get('supplement', []))
    book.begin(day, splits(day))
    if g.equity_block and book.guard.action != 'exit':
        pending = (book.retry, book.guard.action, book.deferred or g.weekly is not None)
        book.retry = book.deferred = False
        book.guard.action = 'hold'
        if g.weekly is not None:
            book.weights = g.weekly
        plan = measured('open', _shared_m09_plan, book, bars, None)
        book.retry, book.guard.action, book.deferred = pending
    else:
        plan = measured('open', _shared_m09_plan, book, bars, g.weekly)
    g.placing = day
    g.book, g.opened, g.plan, g.requests = (book, day, plan, [])
    available = deepcopy(book) if plan['orders'] else None
    prices_now = [bar[0] for bar in bars]
    strict = g.cfg.data['project_id'] == 'strategy-004'
    shortfall = bool(g.equity_block or (strict and g.hold_buys))
    platform_cash = getattr(getattr(context, 'portfolio', None), 'available_cash', None)
    g.shortage = False
    g.no_order_reason = {}
    audit_event('open', context, dict(day=day, equity_block=g.equity_block, equity_events=events, splits=splits(day), opening=bars, plan=plan, calendar=getattr(book, 'evidence', None)))
    for leg in plan['orders']:
        if shortfall and (not _shared_m09_independent_sale(available, plan['orders'], leg)):
            g.no_order_reason[len(g.requests)] = 'risk_block' if g.equity_block or (strict and g.hold_buys) else 'prior_shortfall'
            g.requests.append((leg, None))
            continue
        if leg['qty'] > 0:
            required = _shared_m09_cash_change(leg['amount'], leg['fee'])
            issue = _shared_m09_funding_issue(available, prices_now, leg)
            if strict:
                actual = getattr(context.portfolio, 'available_cash', None)
                if actual is None or platform_cash is None or (not np.isfinite([actual, platform_cash]).all()):
                    shortfall = True
                else:
                    platform_cash = min(actual, platform_cash)
            if platform_cash is not None and required > platform_cash:
                g.shortage = True
                shortfall = True
            if shortfall or issue:
                g.no_order_reason[len(g.requests)] = issue or 'platform_cash'
                shortfall = True
                g.requests.append((leg, None))
                continue
        result = order(leg['symbol'], leg['qty'])
        if result is None:
            g.no_order_reason[len(g.requests)] = 'order_returned_none'
        g.requests.append((leg, result.order_id if result is not None else None))
        if result is not None and 'get_trades' in globals():
            try:
                reported_fill(result, leg, result.order_id, get_trades(), day, context.current_dt)
                fee = getattr(result, 'commission', None)
                if fee is None or not np.isfinite(fee) or fee < 0:
                    shortfall = True
                    continue
            except Exception:
                shortfall = True
                continue
        elif strict:
            shortfall = True
            continue
        if leg['qty'] < 0:
            if result is None or abs(result.filled) != -leg['qty']:
                shortfall = True
            else:
                sale = _shared_m09_ticket(leg['owner'], leg['j'], leg['qty'], float(result.price), leg['method'], g.cfg)
                available.fill(sale)
                if platform_cash is not None:
                    platform_cash = _shared_m09_cash_change(platform_cash, sale['amount'], -max(sale['fee'], getattr(result, 'commission', 0.0) or 0.0))
        elif result is not None and abs(result.filled) == leg['qty']:
            bought = _shared_m09_ticket(leg['owner'], leg['j'], leg['qty'], float(result.price), leg['method'], g.cfg)
            available.fill(bought)
            if platform_cash is not None:
                platform_cash = _shared_m09_cash_change(platform_cash, -bought['amount'], -max(bought['fee'], getattr(result, 'commission', 0.0) or 0.0))
        else:
            shortfall = True
    g.placing = None
    save_decision()
def reported_fill(result, leg, identifier, trades, day, cutoff):
    if result.add_time > cutoff or str(result.add_time)[11:16] < '09:30' or str(result.add_time)[:10] != day or (result.order_id != identifier) or (result.security != leg['symbol']) or (result.is_buy != (leg['qty'] > 0)) or (result.amount != abs(leg['qty'])) or (int(result.filled) != result.filled) or (not 0 <= result.filled <= result.amount):
        raise ValueError('委托方向或数量不符 ' + str(identifier))
    matches = []
    for key, trade in trades.items():
        if trade.order_id != identifier:
            continue
        if trade.trade_id != key or trade.security != leg['symbol'] or str(trade.time)[:10] != day or (str(trade.time)[11:16] > '15:30') or (str(trade.time)[11:16] < '09:30') or (trade.time < result.add_time) or (trade.time > cutoff) or (getattr(trade, 'is_buy', result.is_buy) != result.is_buy) or (not np.isfinite(trade.price)) or (trade.price <= 0) or (int(trade.amount) != trade.amount) or (trade.amount <= 0):
            raise ValueError('成交明细不符 ' + str(key))
        matches.append(dict(id=key, order=identifier, security=trade.security, time=str(trade.time), price=float(trade.price), quantity=int(trade.amount) * (1 if result.is_buy else -1)))
    shares = sum((abs(v['quantity']) for v in matches))
    value = sum((abs(v['quantity']) * v['price'] for v in matches))
    if shares != result.filled or (shares and (not np.isfinite(result.price) or abs(value / shares - result.price) > 1e-05)):
        raise ValueError('成交数量或均价不符 ' + str(identifier))
    return matches
def dividend_changes(day, events, codes, quantities, registered, timing, tax, paid):
    pending = registered.copy()
    gross = withheld = 0.0
    for event in events:
        if event['ratio'] is not None:
            continue
        key = (event['code'], event['ex'])
        if event['record'] == day:
            pending[key] = quantities[codes.index(event['code'])] * event['cash']
        if event['ex'] == day:
            if key not in pending:
                raise ValueError(event['code'] + ' 缺少分红登记记录 ' + day)
            amount = pending.pop(key)
            gross += amount
            if event['source'] == 'stock':
                withheld += amount * 0.2
    timing += gross - paid
    tax += withheld
    return (pending, dict(platform_dividend=gross - withheld, dividend_tax=withheld, tax_total=tax, timing_gap=timing, dividend_gap=timing - tax))
def platform_ledger(context, day, orders, fills, bars, account, dividends, paid):
    portfolio = getattr(context, 'portfolio', None)
    if 'get_trades' not in globals() or portfolio is None:
        return dict(verified=False, day=day, cash=getattr(portfolio, 'cash', None), total_value=getattr(portfolio, 'total_value', None), issues=['缺少平台成交或账户证据'])
    trades = get_trades()
    ids = [identifier for _, identifier in g.requests if identifier is not None]
    if len(set(ids)) != len(ids) or set(ids) != set(orders) or any((t.order_id not in ids for t in trades.values())):
        raise ValueError('委托或成交无法归属 ' + day)
    issues, records, fees = ([], [], {})
    for leg, identifier in g.requests:
        if identifier is None:
            continue
        result = orders[identifier]
        records.extend(reported_fill(result, leg, identifier, trades, day, context.current_dt))
        fee = getattr(result, 'commission', None)
        if fee is None or not np.isfinite(fee) or fee < 0:
            issues.append('缺少平台费用 ' + str(identifier))
        else:
            fees[str(identifier)] = float(fee)
    quantities = []
    extra = [s for s, p in portfolio.positions.items() if s not in g.cfg.codes and p.total_amount]
    if extra:
        issues.append('多余持仓 ' + str(extra))
    for j, code in enumerate(g.cfg.codes):
        position = portfolio.positions.get(code)
        qty = position.total_amount if position else 0
        expected = sum((owner[j] for owner in account['positions']))
        if qty != expected:
            issues.append('%s 份额 %s/%s' % (code, qty, expected))
        quantities.append(int(qty))
    cash, assets = (float(portfolio.cash), float(portfolio.total_value))
    if not np.isfinite([cash, assets]).all():
        raise ValueError('平台资金缺失')
    value = sum((q * r[2] for q, r in zip(quantities, bars)))
    if g.platform_cash is None:
        issues.append('未取得前日现金')
    expected_cash = (g.platform_cash or 0.0) - sum((t['quantity'] * t['price'] for t in records)) - sum(fees.values()) + dividends['platform_dividend']
    if abs(cash - expected_cash) >= 0.005:
        issues.append('现金差异，核对到账日及税费 %s/%s' % (cash, expected_cash))
    strategy_value = sum((q * r[2] for q, r in zip(quantities, g.strategy_quotes)))
    if abs(assets - cash - value) >= 0.005:
        issues.append('平台总值不符 %s/%s' % (assets, cash + value))
    fee_gap = g.fee_difference + sum((t['fee'] for t in fills)) - sum(fees.values())
    bridge = dict(extra_capital=(PLATFORM_CAPITAL or 0) - g.cfg.Own - g.cfg.Bank, debt=account['debt'], paid_interest=account['paid'][1], fee_difference=fee_gap, strategy_cash=sum(account['cash']))
    bridge.update(dividends)
    explained = bridge['dividend_gap'] + bridge['extra_capital'] - bridge['debt'] + bridge['paid_interest'] + bridge['fee_difference'] + bridge['strategy_cash']
    if PLATFORM_CAPITAL is not None and abs(cash - explained) >= 0.005:
        issues.append('分户现金差异 %s/%s' % (cash, explained))
    return dict(day=day, verified=not issues, bridge=bridge, issues=issues, cash=cash, expected_cash=expected_cash, total_value=assets, mark_difference=value - strategy_value, quantities=quantities, trades=records, fees=fees, strategy_fees=sum((t['fee'] for t in fills)), dividend_before_tax=paid)
def reconcile():
    fills, rejected = ([], [])
    orders = get_orders() if 'get_trades' in globals() or any((i is not None for _, i in g.requests)) else {}
    for leg, identifier in g.requests:
        result = orders.get(identifier)
        if identifier is not None and result is None:
            raise ValueError('missing order status')
        size = int(abs(result.filled)) if result else 0
        if size != abs(leg['qty']):
            rejected.append(leg['symbol'])
        if size:
            fills.append(_shared_m09_ticket(leg['owner'], leg['j'], size if leg['qty'] > 0 else -size, float(result.price), leg['method'], g.cfg))
    return (fills, rejected, orders)
def on_close(context):
    verify_decision(context)
    day = str(context.current_dt.date())
    if g.closed and day < g.closed:
        return
    if g.closed == day:
        deliver(context)
        flush(context)
        return
    if not getattr(g, 'prepared', None):
        prepare(context, day)
        return
    if getattr(g, 'placing', None):
        raise ValueError(g.placing + ' 下单中断，核对原委托后重放')
    if g.opened != day:
        raise ValueError('opening not processed')
    restore_events()
    begin_check(context, 'close')
    fills = []
    prior = dict(calendar=g.calendar, next_day=g.next_day, pending_release=g.pending_release, observed_release=g.observed_release, observed_events=g.observed_events, event_inputs=g.event_inputs, event_history=g.event_history, confirmed=set(g.confirmed), effective_splits=deepcopy(g.effective_splits), equity_notices=set(g.equity_notices))
    if g.simulation:
        prior.update(table_seal=g.table_seal, equity_ready=g.equity_ready)
    snapshot = (g.previous_day, g.previous, g.valid, g.cash_offsets, deepcopy(g.index), g.factor.copy())
    try:
        fills, rejected, statuses = reconcile()
        decide_events(day)
        check_clock(context, 'close')
        if g.equity_block or g.simulation:
            changed = sorted((key for key in set(g.open_events) | set(g.observed_events) if key[1] <= day and g.open_events.get(key) != g.observed_events.get(key)))
            if changed:
                raise ValueError(str(changed) + ' 开盘已用权益发生变化，请核对重放')
            if any((ex <= day and (ex, s) not in g.confirmed and g.open_holdings[g.cfg.codes.index(s)] and (s in g.blocked_codes) for ex, row in SPLIT_ANNOUNCEMENTS.items() for s in row)):
                raise ValueError((g.equity_block or day) + ' 请复核开盘份额并重放')
        bars = measured('prices', prices, [day])[0]
        book = deepcopy(g.book)
        for leg in fills:
            book.fill(leg)
        _shared_m09_reconcile_recovery(book, g.plan, rejected)
        raw_quotes = bars.tolist()
        confirm_splits(day, bars=bars)
        signal = observe(day, bars)
        claims = [(g.cfg.codes.index(j), ex, pay, amount) for j, rec, ex, pay, amount in DIVIDENDS if rec == day and j in g.cfg.codes]
        evidence = refresh_calendar(book, day)
        account = book.finish(bars[:, 2].tolist(), signal, claims)
        g.strategy_quotes = bars.tolist()
        paid = sum((v[-1] for v in account['dividends']))
        rights = g.platform_rights
        dividends = dict(platform_dividend=paid, dividend_gap=0.0)
        if PLATFORM_CAPITAL is not None and context.run_params.type == 'full_backtest':
            rights, dividends = dividend_changes(day, g.observed_events.values(), g.cfg.codes, book.quantity(), rights, g.timing_gap, g.tax_total, paid)
        platform = platform_ledger(context, day, statuses, fills, raw_quotes, account, dividends, paid)
        if g.simulation and PLATFORM_CAPITAL is not None and (not platform['verified']) and (paid or 'cash' in g.blocked_codes):
            raise ValueError(day + ' 模拟到账未核实，保留原账 ' + str(platform['issues']))
    except Exception as error:
        prior['equity_notices'].update(g.equity_notices)
        for key, value in prior.items():
            setattr(g, key, value)
        restore_events()
        g.previous_day, g.previous, g.valid, g.cash_offsets, g.index, g.factor = snapshot
        audit_event('pending_equity', context, dict(day=day, reason=str(error) or type(error).__name__, orders=fills, requests=g.requests, direct=g.book.direct))
        flush(context)
        raise
    if not platform['verified']:
        g.first_issue = g.first_issue or platform
        log.warning(day + ' ' + str(platform['issues']))
    g.platform_rights = rights
    g.timing_gap = dividends.get('timing_gap', 0.0)
    g.tax_total = dividends.get('tax_total', 0.0)
    g.platform_cash = platform.get('cash')
    g.fee_difference = platform.get('bridge', {}).get('fee_difference', g.fee_difference)
    g.hold_buys = not platform['verified']
    applied = g.weekly
    vol, risk = (g.vol, g.risk) if applied is not None else (None, None)
    g.weekly = None
    if g.next_day and (not same_week(day, g.next_day)):
        g.weekly, g.vol, g.risk = _shared_m09_allocation(g.valid, g.cfg)
    g.last_row = dict(signal, platform=platform, platform_shortage=g.shortage, account=account, orders=fills, rejected=rejected, plan=g.plan)
    g.book, g.closed = (book, day)
    forecast = measured('preview', _shared_m09_preview, book, signal, bars[:, 2].tolist(), g.next_day, g.weekly, _shared_m09_announced_splits(g.cfg.codes, g.next_day, day, SPLIT_ANNOUNCEMENTS), hold_buys=PLATFORM_CAPITAL is not None and g.hold_buys)
    g.last_row.update(tax_basis='分红按公告税前额，平台实收差异另核', raw_quotes=raw_quotes, equity_block=g.equity_block, equity_events=list(g.observed_events.values()), splits=splits(day), preview=forecast, calendar=evidence, volatility=vol, portfolio_vol=risk, scheduled=applied, quotes=bars.tolist(), requests=g.requests)
    outcomes = []
    for leg, identifier in g.requests:
        result = statuses.get(identifier)
        size = int(abs(result.filled)) if result else 0
        outcomes.append(dict(order_id=identifier, requested=abs(leg['qty']), filled=size, status=str(getattr(result, 'status', 'unconfirmed')), reason=str(getattr(result, 'message', '')) if result else getattr(g, 'no_order_reason', {}).get(len(outcomes), 'no order id')))
    g.last_row['outcomes'] = outcomes
    g.sessions.append(day)
    save_decision()
    publish(context, g.last_row, statuses)
    flush(context)
NOTIFY = False
BACKTEST_NOTIFY = 'off'
FeishuRelayTools = None
JQ_AUTO_AUDIT_PATH = 'jq930d0a62443c1bb0071a623f5627bf9e08.jsonl'
JQ_COMPILE_LOG = 'jq931f830898a9e3b62b69718d095306888a.jsonl'
JQ_SOURCE_SHA = '0f8ace27785d7d0eabfffc7acf8ac53f441cc1a1310cf8f8ef62d3e65234cef7'
JQ_LIVE_LOG = 'jq93LIVEUNSET.jsonl'
JQ_LOG_RELEASE = '2.0.0'
JQ_LIBRARY_SHA = 'eab83c6e652ca5dc47a26afd91fdd4c64078d36663fa5b4ef1e89fbbebdf3dd2'
JQ_NATIVE_AUDIT = 'M09/5'
JQ_LIVE_OWNER = ''
JQ_ORIGINAL_START = ''
import JQAuditLog as jq_logger
AUDIT_BYTES = 256 * 1024
def write_audit(key, path, text):
    stride = AUDIT_BYTES // 4 if len(text.encode('utf8')) > AUDIT_BYTES else len(text)
    for i in range(0, len(text), stride):
        measured(key, write_file, path, text[i:i + stride], append=True)
def drain_batch():
    if not g.batch_lines:
        return
    failed = g.audit_failed
    g.audit_failed = True
    text = ''.join(g.batch_lines)
    write_audit('batch_write', g.audit_path, text)
    g.batch_lines, g.batch_days, g.batch_bytes = ([], set(), 0)
    g.audit_failed = failed
def _append(context, event, **fields):
    path = g.audit_path
    fields.update(current_dt=str(context.current_dt), log_release=JQ_LOG_RELEASE, library_sha256=JQ_LIBRARY_SHA)
    if g.audit_failed:
        raise ValueError('audit append uncertain')
    g.audit_failed = True
    combine = context.run_params.type == 'full_backtest' and event == 'day' and (g.timings['day_write'][1] > 3.0)
    captured = []

    def physical_read(name):
        drain_batch()
        return read_file(name)

    def capture(name, line, append):
        import hashlib
        g.audit_hash = hashlib.sha256(g.audit_hash + line.encode('utf8')).digest()
        if combine:
            captured.append(line)
        else:
            key = 'day_write' if event == 'day' else 'boundary_write'
            write_audit(key, name, line)
    g.audit_count = jq_logger.append_event(physical_read, capture, path, path[:-6], g.audit_count, event, fields, g.live or event == 'run_end')
    for line in captured:
        size = len(line.encode('utf8'))
        if g.batch_bytes + size > AUDIT_BYTES:
            drain_batch()
        g.batch_lines.append(line)
        g.batch_days.add(str(context.current_dt.date()))
        g.batch_bytes += size
        if len(g.batch_days) >= 10 or g.batch_bytes >= AUDIT_BYTES:
            drain_batch()
    g.audit_failed = False
def _start(context):
    import json
    paths = {'simple_backtest': JQ_COMPILE_LOG, 'full_backtest': JQ_AUTO_AUDIT_PATH, 'sim_trade': JQ_LIVE_LOG}
    mode = context.run_params.type
    if mode not in paths:
        raise ValueError('unknown run type')
    g.live = mode == 'sim_trade'
    g.audit_path = paths[mode]
    if not g.audit_path or 'UNSET' in g.audit_path or len(set(paths.values())) != len(paths) or (jq_logger.VERSION != JQ_LOG_RELEASE):
        raise ValueError('missing isolated audit file or incompatible library')
    if g.live and (not JQ_LIVE_OWNER or JQ_ORIGINAL_START != (g.activation or str(context.current_dt.date()))):
        raise ValueError('missing simulation ownership')
    _append(context, 'run_start', log_activation=True, schema=JQ_NATIVE_AUDIT, run_type=mode, source_sha256=JQ_SOURCE_SHA, owner=JQ_LIVE_OWNER if g.live else '', config_json=json.dumps(g.cfg.data, allow_nan=False))
def flush(context):
    if g.pending:
        _append(context, 'day', data=''.join(g.pending))
        g.pending = []
        g.pending_bytes = 0
def _json_number(value):
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError('invalid audit value')
def audit_event(event, context, payload):
    import json
    if not g.audit_count:
        _start(context)
    record = dict(event=event, simulated=str(context.current_dt), version=JQ_NATIVE_AUDIT, sequence=g.sequence, payload=payload)
    if event in ('prepare', 'open', 'close', 'pending_equity'):
        record['equity_check'] = g.equity_check
    text = json.dumps(record, ensure_ascii=False, allow_nan=False, default=_json_number)
    line = text + '\n'
    size = len(line.encode('utf8'))
    if g.pending_bytes + size > AUDIT_BYTES:
        flush(context)
    g.pending.append(line)
    g.pending_bytes += size
    if g.live:
        flush(context)
    if g.live:
        log.info(text)
    if (payload.get('calendar') or {}).get('sessions'):
        g.published.add(payload['calendar']['known_at'])
    g.sequence += 1
def on_strategy_end(context):
    if g.audit_failed or not g.audit_count or g.closed != str(context.current_dt.date()):
        raise ValueError('missing final close')
    flush(context)
    drain_batch()
    observed = observed_sessions()
    start = bisect_right(observed, getattr(g, 'prepared', None) or g.closed)
    if g.sessions != observed[start:bisect_right(observed, g.closed)]:
        raise ValueError('missing trading day')
    import hashlib
    raw = read_file(g.audit_path)
    head = jq_logger.inspect_log(raw, g.audit_path[:-6])
    digest = b''
    for line in (raw if isinstance(raw, bytes) else raw.encode('utf8')).splitlines(True):
        digest = hashlib.sha256(digest + line).digest()
    if head != (g.audit_count, g.closed, False) or digest != g.audit_hash:
        raise ValueError('audit readback mismatch')
    if g.first_issue and g.cfg.data['project_id'] == 'strategy-004':
        raise ValueError('平台未核实 ' + g.first_issue['day'] + str(g.first_issue['issues']))
    if PLATFORM_CAPITAL is not None:
        if not g.sessions:
            raise ValueError('预备日后缺少交易日')
        last = g.last_row['platform']
        if not np.isfinite([context.portfolio.cash, context.portfolio.total_value]).all() or abs(context.portfolio.cash - last['cash']) > 0.005 or abs(context.portfolio.total_value - last['total_value']) > 0.005:
            raise ValueError('平台终值与最后收盘不符')
    extra = {}
    if not g.simulation:
        begin_check(context, 'end')
        compare_equity(g.closed, list(g.observed_events.values()))
        check_notices(g.closed, list(g.observed_events.values()))
        g.equity_check['complete'] = True
        extra['equity_check'] = g.equity_check
    if context.run_params.type == 'simple_backtest':
        from datetime import datetime, timezone
        params = context.run_params
        actual = dict(start_date=str(params.start_date), end_date=str(params.end_date), frequency=params.frequency, capital=str(int(context.portfolio.starting_cash)))
        extra['performance'] = dict(settings=actual, seconds=(datetime.now(timezone.utc) - g.started_at).total_seconds(), timings=g.timings, query_rows=g.query_rows, empty_queries=g.empty_queries)
    _append(context, 'run_end', run_type=context.run_params.type, total_value=float(context.portfolio.total_value), cash=float(context.portfolio.cash), event_count=g.sequence, days=g.sessions, **extra)
    if context.run_params.type == 'simple_backtest':
        log.info('compile-complete ' + g.audit_path)
    if context.run_params.type == 'full_backtest':
        log.info(str((g.timings, g.query_rows, g.empty_queries)))
def queue(phase, signal, trade, payload):
    key = 'M09/v2/%s/%s/%s/%s' % (signal, trade, payload['action'], phase)
    prefix = '【004 多资产长期配置】'
    key = g.audit_path + '/' + key
    if not g.live:
        prefix = '历史回测，勿执行 ' + prefix + g.audit_path + '\n'
    payload = dict(payload, strategy_name='004 多资产长期配置', text=prefix + payload['text'])
    if key not in g.sent:
        g.outbox[key] = dict(payload, phase=phase, batch_id=key, signal_date=signal, trade_date=trade, asof_date=signal)
    return key
def history_enabled(day):
    from datetime import datetime
    scope = BACKTEST_NOTIFY
    if scope == 'all':
        return True
    if scope == 'off':
        return False
    if isinstance(scope, (list, tuple)) and len(scope) == 2:
        try:
            if all((datetime.strptime(x, '%Y-%m-%d').date().isoformat() == x for x in scope)) and scope[0] <= scope[1]:
                return scope[0] <= day <= scope[1]
        except (ValueError, TypeError):
            pass
    log.warning('历史通知范围无效，禁止外发')
    return False
def deliver(context):
    day = str(context.current_dt.date())
    for key, payload in list(g.outbox.items()):
        actual = wall_time() if g.live else None
        if g.live and (not actual):
            log.warning('缺少实际时间，禁止发送可执行计划，请核实时钟再重试')
        if payload['phase'] == 'plan' and (payload['trade_date'] <= day or (g.live and (not actual or actual < day + 'T15:30' or actual >= payload['trade_date'] + 'T09:30'))):
            payload = dict(phase='expired', text='过期计划勿执行 ' + key, batch_id=key + '/expired')
            if not g.live:
                payload['text'] = '历史回测，勿执行 ' + payload['text']
        enabled = NOTIFY is True and payload['phase'] != 'expired' and (payload['phase'] == 'plan' or payload.get('trade_date') == day) if g.live else context.run_params.type in ('simple_backtest', 'full_backtest') and history_enabled(day) and (day == (payload.get('signal_date') if payload['phase'] == 'plan' else payload.get('trade_date')))
        if not enabled:
            status = 'offline'
        else:
            try:
                status = 'sent' if FeishuRelayTools.report_signal_plan(deepcopy(payload)) else 'failed'
            except Exception:
                status = 'unknown'
        if status != 'failed':
            g.sent.add(key)
            del g.outbox[key]
        audit_event('notice', context, dict(batch=key, status=status, content=payload, attempted_at=actual))
    flush(context)
def publish(context, row, statuses):
    day = row['day']
    prior = g.forecast
    g.forecast = row['preview']
    if g.forecast:
        message = dict(g.forecast['notice'], action=g.forecast['reason'])
        g.forecast['plan_id'] = queue('plan', day, g.next_day, message)
    account = row['account']
    if PLATFORM_CAPITAL is not None and g.hold_buys or prior or row['orders'] or row['rejected'] or row['plan']['blocked'] or account['alert'] or (account['arrears'] > 0.005):
        lines = ['M09 %s 模拟成交/风险，勿重复操作' % day]
        if PLATFORM_CAPITAL is not None and g.hold_buys:
            lines.append('平台账未核实，暂停买入，请核对 ' + str(row['platform']['issues']))
        lines.append('信用直接还本 %.2f元 直接还款利息 %.2f元 融资余额 %.2f元' % (account['direct_principal'], account['direct_interest'], account['debt']))
        if g.shortage:
            lines.append('平台资金不足，已拒绝未覆盖的买单')
        expected = prior['orders'] if prior else row['plan']['orders']
        if prior and (not row['orders']) and expected:
            lines.append('原计划取消或未成交，勿补单')
        remaining = {}
        for sign, legs in ((1, expected), (-1, row['orders'])):
            for leg in legs:
                key = (leg['owner'], leg['method'], leg['symbol'])
                remaining[key] = remaining.get(key, 0) + sign * abs(leg['qty'])
                if sign < 0:
                    lines.append('%s %s %s %d股/份 %.2f元' % (('普通', '信用')[leg['owner']], _shared_m09_METHODS[leg['method']], leg['symbol'], abs(leg['qty']), leg['amount']))
        for (owner, method, code), qty in remaining.items():
            if qty:
                lines.append('%s %s %s %s%d股/份' % (('普通', '信用')[owner], _shared_m09_METHODS[method], code, '预案剩余' if qty > 0 else '较预案多', abs(qty)))
        for j in row['plan']['blocked']:
            lines.append('未完成 ' + g.cfg.codes[j])
        for leg, identifier in row['requests']:
            if leg['symbol'] in row['rejected']:
                result = statuses.get(identifier)
                left = abs(leg['qty']) - (int(abs(result.filled)) if result else 0)
                if left:
                    lines.append('未完成 %s %s %s 剩余%d股/份' % (('普通', '信用')[leg['owner']], _shared_m09_METHODS[leg['method']], leg['symbol'], left))
        if account['calendar_incomplete']:
            lines.append('到期日期暂定，须补齐交易日历')
        if account['alert'] in ('maturity', 'overdue'):
            lines.append('待还本息缺口 %.2f元，停止新增融资' % account['maturity_gap'])
        elif account['alert']:
            lines.append('风险线' if account['alert'] == 'risk' else '警戒线')
            lines.append('维持担保比例 %.2f%%，停止新增融资' % (100 * account['ratio']))
        if account['arrears'] > 0.005:
            lines.append('未付息 %.2f元' % account['arrears'])
        if row['plan']['target'] is not None:
            for code, weight in zip(g.cfg.codes, row['plan']['target']):
                lines.append('%s 目标%.2f元(%.2f%%)' % (code, row['plan']['budget'] * weight, 100 * weight))
        queue('receipt', prior['signal_date'] if prior else day, day, dict(text='\n'.join(lines), orders=row['orders'], action=row['plan']['reason'], plan_id=prior['plan_id'] if prior else None))
    audit_event('close', context, row)
    deliver(context)
