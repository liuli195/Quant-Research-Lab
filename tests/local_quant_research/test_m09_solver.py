"""Independent integer checks and offline M09 opening examples."""
import pandas as pd
import pytest

from test_m09_platform import Host

pytestmark = pytest.mark.real


def opening(repo_root, monkeypatch, prices, weights, cash, cap, **settings):
    host = Host(repo_root, monkeypatch)
    m = host.app["m09"]
    cfg = m.Settings({"parameters": dict(Commission=0, Slippage=0, Minimum=0,
                                         Bank=0, **settings)})
    day = "2025-12-31"
    host.g.prepared = "prior"
    host.g.previous_day, host.g.next_day = "prior", day
    host.g.weekly, host.g.cfg = weights, cfg
    host.g.book = m.Accounts(cfg=cfg, limits={"broker": cap},
                             calendar=tuple(pd.bdate_range(day, periods=280).strftime("%Y-%m-%d")))
    host.g.book.cash = [0., cash]
    host.frame = pd.DataFrame([dict(time=pd.Timestamp(day), code=s, open=p,
                                    paused=0, high_limit=p*1.1, low_limit=p*.9)
                               for s, p in zip(host.codes, prices)])
    return host, day


def conversion_example(repo_root, monkeypatch, cap):
    # A 50 cash-only lot, a 140 eligible lot and three existing 100 lots.
    host, day = opening(repo_root, monkeypatch, [.5,1.4,1.,1.,1.,1.],
                        [51/510,141/510,318/510,0,0,0], 0, cap)
    host.g.book.pos[1][2] = 300
    return host, day


def test_cash_first(repo_root, monkeypatch):
    host, day = conversion_example(repo_root, monkeypatch, 210)
    host.call(day, "open")
    assert [(o["j"],o["qty"]) for o in host.g.plan["orders"]] == [
        (2,-200),(0,100),(1,100),(2,200)]


def independent_lots(cap):
    """Independent integer model: sales, 140 cash buys, 100 cash buys."""
    from scipy.optimize import Bounds, LinearConstraint, milp
    # First spend 50. Pay 140 in cash iff affordable, then use remaining
    # cash for whole 100 lots. Residual financing cannot exceed cap.
    result = milp([1,0,0], integrality=1, bounds=Bounds([1,0,0],[3,1,3]),
                  constraints=LinearConstraint([[100,-140,0],[100,-140,-100],
                                                [100,-140,-100]],
                                               [-89,50,0],[189,149,cap-140]))
    if result.status == 2:
        return None
    assert result.success, result.message
    return round(result.x[0])


@pytest.mark.parametrize("cap", [190,199,200,210,240,270])
def test_independent_integer_model(repo_root, monkeypatch, cap):
    host, day = conversion_example(repo_root, monkeypatch, cap)
    b = host.g.book
    b.weights = host.g.weekly
    b.begin(day, [])
    prices = [.5,1.4,1.,1.,1.,1.]
    b.open(prices)
    orders, _, ok = host.app["m09"].attempt(b,[[p,p,0,2,0] for p in prices],510)
    expected = independent_lots(cap)
    assert ok == (expected is not None)
    # At the next lower tier only the 50 lot needs buying. One sale
    # and one replacement are necessary and sufficient on all six caps.
    plan = {}
    host.app["m09"].TargetModel(b,[[p,p,0,2,0] for p in prices],510).solve(plan)
    assert plan["solution"]["net_lots"] == [1,int(ok),0,0,0,0]
    assert plan["orders"][0]["qty"] == -100*(expected or 1)
    if ok:
        assert orders[0]["qty"] == -100*expected
        for order in orders:
            b.fill(order)
        assert b.quantity() == [100,100,300,0,0,0]
        assert b.debt() == (240 if expected == 1 else 200)
        assert b.cash[1] == pytest.approx(b.debt()-190)


def test_payment_and_lot_oracle(repo_root, monkeypatch):
    # Exhaust the tiny ledger independently. One lot costs 100, the pending
    # bill comes first, then same-symbol principal plus unsettled interest.
    host, day = opening(repo_root, monkeypatch, [.8,1.,1.,1.,1.,1.],
                        [81/681,600/681,0,0,0,0], 0, 500)
    m = host.app["m09"]
    prices = [.8,1.,1.,1.,1.,1.]
    for bill in (0, 30, 101):
        for cap in (250, 350, 500):
            b = m.Accounts(cfg=host.g.cfg, limits={"broker":cap}, calendar=host.g.book.calendar)
            b.begin(day, [])
            b.weights, b.cash = host.g.weekly, [0.,0.]
            b.pos[1][1] = 600
            b.loans = [[1,100.,100,"2026-06-30",10.,day]]
            b.due[1], b.interest[1] = bill, bill+10.
            b.open(prices)
            options = []
            for sold in range(1,7):
                free = 100*sold-bill-110-80
                if free >= 0:
                    cash_lots = free//100
                    borrowed = 100*(sold-cash_lots)
                    if borrowed <= cap-100 and borrowed <= (600-100*sold+80+100*cash_lots)*.9+free%100-100:
                        options.append((3+int(cash_lots>0),sold,borrowed,free%100))
            orders, _, ok = m.attempt(b,[[p,p,0,2,0] for p in prices],681)
            assert ok == bool(options)
            if ok:
                count, sold, borrowed, cash = min(options)
                assert (len(orders),orders[0]["qty"]) == (count,-100*sold)
                for leg in orders:
                    b.fill(leg)
                assert (b.debt(),b.cash[1],b.paid[1],b.locked[1]) == (borrowed,cash,bill+10,100)


@pytest.mark.parametrize("price", [1.,1.1])
def test_only_fee_missing(repo_root, monkeypatch, price):
    host, day = opening(repo_root, monkeypatch, [price]+[1.]*5,[.2,.68,.12,0,0,0],round(price*100),200)
    host.g.cfg.Minimum = 5.
    host.g.book.pos[1][1] = 400
    host.call(day,"open")
    assert not any(o["qty"] < 0 for o in host.g.plan["orders"])


@pytest.mark.parametrize("at_upper_limit,expected", [(False,2),(True,1)])
def test_merged_sales(repo_root,monkeypatch,at_upper_limit,expected):
    host, day = opening(repo_root,monkeypatch,[1.]*6,[.5,.25,.25,0,0,0],0,1000)
    b = host.g.book
    b.cfg.Minimum = 5.
    b.cfg.haircuts[2] = .8
    b.begin(day, [])
    b.cash = [20., 0.]
    b.pos[1][1:3] = [400,400]
    b.weights = host.g.weekly
    b.open([1.]*6)
    bars = [[1.,1.,0,2.,.1] for _ in range(6)]
    # Sell two lots of each, but proceeds are 390 after fees.
    # A buy at the upper limit cannot be used for a round trip.
    if at_upper_limit:
        bars[2][3] = 1.

    orders,_,ok = host.app["m09"].attempt(b,bars,800)
    assert ok
    assert [(o["j"],o["qty"]) for o in orders] == [
        (1,-300 if expected==1 else -200),(2,-200 if expected==1 else -300),
        (0,400),(expected,100)]
    for leg,credit in zip(orders,[295 if expected==1 else 195,490,85,80],strict=True):
        b.fill(leg)
        assert leg["fee"] == 5 and b.cash == [20,credit]
    assert b.debt() == 100


@pytest.mark.parametrize("budget",[1250,1500,2500])
def test_budget_is_not_monotone(repo_root, monkeypatch, budget):
    host, day = opening(repo_root,monkeypatch,[1.,2.,5.,4.,1.,1.],
                        [0,.15,.50,.35,0,0],600,budget-600, Own=600, Margin=.25,
                        Haircut_511090_XSHG=1., Haircut_512890_XSHG=1.,
                        Haircut_513100_XSHG=1., Limit_513100_XSHG=100.)
    host.call(day,"open")
    plan = host.g.plan
    # Every lot interval in this example contains a whole yuan. Only
    # security three must be fully cash funded (400 > its limit of 100).
    def affordable(amount):
        cash = 600
        targets = [amount*15//20000, amount*50//50000, amount*35//40000]
        for count,unit in zip(targets,[200,500,400],strict=True):
            paid = min(count,cash//unit)
            cash -= paid*unit
            if unit == 400 and paid != count:
                return None
        return targets

    assert affordable(1250) is None and affordable(1500) == [1,1,1]
    highest = max(x for x in range(budget+1) if affordable(x) is not None)
    assert highest == {1250:1142,1500:1500,2500:2285}[budget]
    assert plan["original_budget"] == budget
    assert plan["solution"]["net_lots"][1:4] == affordable(highest)
    assert plan["solution"]["lower"] <= plan["budget"] <= plan["solution"]["upper"]
    check_local_and_platform_orders(host,day,repo_root,monkeypatch)
    assert highest <= plan["budget"] < highest+1
    if highest == budget:
        assert plan["budget"] == budget
    if budget == 2500:
        assert [(o["j"],o["qty"]) for o in plan["orders"]] == [(1,100),(3,100),(2,200)]
    if highest < budget:
        import math
        above = math.nextafter(plan["budget"],math.inf)
        assert int(above*.35/4/100) == affordable(highest)[2]+1
        assert plan["unspent"] == "funding"
    assert [sum(o["qty"] for o in plan["orders"] if o["j"]==j)
            for j in (1,2,3)] == [100*n for n in affordable(highest)]


def check_local_and_platform_orders(host,day,repo_root,monkeypatch):
    import numpy as np
    from types import SimpleNamespace
    monkeypatch.syspath_prepend(str(repo_root/"joinquant/strategies/strategy-002/guard"))
    import m09_local
    prices = list(host.frame.open)
    market = SimpleNamespace(calendar=("2025-12-30",)+host.g.book.calendar, start=1, claims=[],
                             units=np.ones((1,6)),prior=prices,first_split=[1.]*6,
                             bars=np.array([[[p,p,0,p*1.1,p*.9] for p in prices]]))
    monkeypatch.setattr(m09_local,"selected_market",lambda *_:
                        (market,[dict(day=day,scheduled=host.g.weekly)]))
    local = m09_local.run(dict(m09="accounts",snapshot="isolated",start=day,until=day,
                          scenario=host.g.cfg.data,ordinary=None,limits={"broker":host.g.book.ceiling}))
    row = local["daily"][0]
    assert row["plan"] == host.g.plan
    assert row["orders"] == host.g.plan["orders"]
    assert sum(x["amount"] for x in row["orders"]) == row["account"]["assets"]-sum(row["account"]["cash"])


@pytest.mark.parametrize("cash,cap,expected", [(100,0,100),(50,50,0)])
def test_cash_only_target(repo_root,monkeypatch,cash,cap,expected):
    host,day = opening(repo_root,monkeypatch,[1.]*6,[1.,0,0,0,0,0],cash,cap,Own=cash,Margin=.25)
    host.call(day,"open")
    plan = host.g.plan
    check_local_and_platform_orders(host,day,repo_root,monkeypatch)
    assert plan["original_budget"] == 100
    assert sum(leg["qty"] for leg in plan["orders"]) == expected
    if not expected:
        assert plan["unspent"] == "funding" and plan["budget"] < 100
    else:
        assert plan["budget"] == 100 and "reduced_by" not in plan


def test_old_runtime_calendar(repo_root,monkeypatch):
    import datetime
    host = Host(repo_root,monkeypatch)
    # Python 3.6 only provides the numeric date constructor.
    monkeypatch.setattr(host.app["m09"], "date", lambda y,m,d: datetime.date(y,m,d))
    host.prepare("2025-12-30")
    host.call("2025-12-30","open")
    assert host.orders


@pytest.mark.parametrize("action",["reject","partial","delayed"])
def test_repeat_recovery(repo_root,monkeypatch,action):
    host = Host(repo_root,monkeypatch)
    host.prepare("2026-01-06")
    host.g.book.guard.action = "restore"
    host.g.weekly = [0,.5,.5,0,0,0]
    api = host.callbacks["open"].__globals__
    for day in ("2026-01-06","2026-01-07"):
        def limited(symbol,qty):
            if action == "reject":
                return None
            result = host.order(symbol,qty)
            result.filled = 0 if action == "delayed" else 100
            return result
        api["order"] = limited
        host.call(day,"open")
        if action == "delayed":
            last = host.orders[len(host.orders)]
            last.filled = last.amount
        host.call(day,"15:30")
        assert host.g.book.retry
        assert len(host.g.last_row["orders"]) == int(action != "reject")
    api["order"] = host.order
    peak = host.g.book.guard.peak
    host.call("2026-01-08","open")
    host.call("2026-01-08","15:30")
    assert host.g.last_row["orders"] and not host.g.book.retry
    if action != "reject":
        assert host.g.book.guard.peak == peak


@pytest.mark.parametrize("action",["reject","partial","late"])
@pytest.mark.parametrize("recover",[True,False])
def test_local_shortfall(repo_root,monkeypatch,action,recover):
    import numpy as np
    from types import SimpleNamespace
    from scripts.research.local_quant_research.vectorbt_runtime import nb, vbt
    host = Host(repo_root,monkeypatch)
    monkeypatch.syspath_prepend(str(repo_root/"joinquant/strategies/strategy-002/guard"))
    import m09_local
    m = host.app["m09"]
    dates = ("2026-01-05","2026-01-06","2026-01-07","2026-01-08")
    market = SimpleNamespace(calendar=dates,start=1,claims=[],units=np.ones((3,6)),
                             prior=[10.]*6,first_split=[1.]*6,
                             bars=np.array([[[10.,10.,0.,11.,9.]]*6]*3))
    initial = [0,.5,.5,0,0,0]
    schedule = [initial,None if recover else [0,0,0,1.,0,0],None]
    rows = [dict(day=d,scheduled=w) for d,w in zip(dates[1:],schedule,strict=True)]
    monkeypatch.setattr(m09_local,"selected_market",lambda *_:(market,rows))
    class Seed(m.Accounts):
        def __init__(self,*args,**kwargs):
            super().__init__(*args,**kwargs)
            if recover:
                self.guard.action = "restore"
    monkeypatch.setattr(m,"Accounts",Seed)
    original = nb.order_nb
    changed = False
    withheld = False
    def interrupt(**kwargs):
        # The daily engine receives final fills only. A delayed first
        # order fills by close, dependent purchases have zero execution.
        nonlocal changed,withheld
        if action == "late" and changed and not withheld and kwargs["size"] > 1:
            kwargs["size"] = 0
            withheld = True
        if not changed and kwargs["size"] == (500 if recover else -500):
            changed = True
            if action != "late":
                kwargs["size"] = 0 if action=="reject" else kwargs["size"]/5
        return original(**kwargs)
    monkeypatch.setattr(nb,"order_nb",interrupt)
    engine = vbt.Portfolio.from_order_func
    recorded = []
    def capture(*args,**kwargs):
        portfolio = engine(*args,**kwargs)
        recorded.extend(portfolio.orders.records_arr["fees"].tolist())
        return portfolio
    monkeypatch.setattr(vbt.Portfolio,"from_order_func",capture)
    scenario = dict(parameters=dict(Own=10100,Bank=0,FacilityLimit=0,Commission=.002,
                                    Minimum=5,Slippage=0))
    actual = m09_local.run(dict(m09="accounts",snapshot="isolated",start=dates[1],until=dates[-1],
                           scenario=scenario,ordinary=None,limits={}))["daily"]
    assert recorded == [x["fee"] for r in actual for x in r["orders"]]
    assert changed
    if recover:
        assert actual[1]["orders"]
        assert actual[1]["account"]["positions"][1][1:3] == [500,500]
        assert not actual[2]["orders"]
    else:
        assert actual[1]["orders"][-1]["j"] == 2
        assert all(o["qty"]<0 for o in actual[1]["orders"])

    # Replay the same external execution reports through the platform.
    api = host.callbacks["open"].__globals__
    api["SCENARIO"] = scenario
    host.app["initialize"](host.context)
    host.prepare(dates[1])
    interrupted = False
    pending = []
    def platform_order(symbol,qty):
        nonlocal interrupted
        if not interrupted and qty == (500 if recover else -500):
            interrupted = True
            if action=="reject":
                return None
            result = host.order(symbol,qty)
            if action == "late":
                pending.append(result)
                result.filled = 0
            else:
                result.filled = 100
            return result
        return host.order(symbol,qty)
    api["order"] = platform_order
    for row in actual:
        host.g.weekly = row["scheduled"]
        host.call(row["day"],"open")
        if pending:
            late = pending.pop()
            assert all(leg["qty"]<0 or oid in (None,late.order_id) for leg,oid in host.g.requests)
            late.filled = late.amount
        host.call(row["day"],"15:30")
        for field in ("orders","rejected","account","plan"):
            assert host.g.last_row[field] == row[field], (row["day"],field)

def test_integer_plan_exact_cash(repo_root,monkeypatch):
    h,day=opening(repo_root,monkeypatch,[1.1]*6,[1.,0,0,0,0,0],1100,0,Own=1100)
    h.call(day,"open")
    assert [x["qty"] for x in h.g.plan["orders"]]==[1000]
    m = h.app["m09"]
    assert m.lot_change(1099.99999999999,1.,1.1,0,100)==900
    assert m.lot_change(1100.,1.,1.1,2000,100)==-1000
    assert m.lot_change(1100.00000000001,1.,1.1,2000,100)==-900

@pytest.mark.parametrize("cash,expected", [(112.,100),(111.99999999999999,0)])
def test_decimal_price_boundary(repo_root,monkeypatch,cash,expected):
    h,day=opening(repo_root,monkeypatch,[1.12]*6,[1.,0,0,0,0,0],cash,1,Own=cash)
    h.call(day,"open")
    assert sum(o["qty"] for o in h.g.plan["orders"])==expected

def test_decimal_price_two_orders(repo_root,monkeypatch):
    h,day=opening(repo_root,monkeypatch,[1.12,.88,1.,1.,1.,1.],[.56,.44,0,0,0,0],200.,0,Own=200)
    h.call(day,"open")
    assert [o["qty"] for o in h.g.plan["orders"]]==[100,100]
    assert len(h.orders)==2

def test_decimal_sell_then_buy(repo_root,monkeypatch):
    h,day=opening(repo_root,monkeypatch,[1.222,1.322,1.,1.,1.,1.],[1.,0,0,0,0,0],0,0)
    b=h.g.book
    b.cfg.Minimum=5.
    b.pos[0][1]=100
    from types import SimpleNamespace
    h.context.portfolio=SimpleNamespace(available_cash=0.)
    h.call(day,"open")
    assert [o["qty"] for o in h.g.plan["orders"]]==[-100,100]
    assert len(h.orders)==2 and not h.g.shortage
    fills, rejected, _ = h.app["reconcile"]()
    assert len(fills)==2 and not rejected
    for leg in fills:
        h.g.book.fill(leg)
    assert h.g.book.cash==[0.,0.]


def test_decimal_slippage(repo_root,monkeypatch):
    h,day=opening(repo_root,monkeypatch,[.55,.45,1.,1.,1.,1.],[.55,.45,0,0,0,0],110.05,0)
    h.g.book.cfg.Slippage=.0005
    h.g.book.cfg.Minimum=5.
    h.call(day,"open")
    assert [o["qty"] for o in h.g.plan["orders"]]==[100,100]
    assert len(h.orders)==2 and not h.g.shortage


@pytest.mark.parametrize("due,minimum,qty", [(99.9475,5.,100),(99.94750001,5.,200),(104.9475,0.,100)])
def test_decimal_maturity(repo_root,monkeypatch,due,minimum,qty):
    h,day=opening(repo_root,monkeypatch,[1.05]*6,[1.,0,0,0,0,0],0,0)
    b=h.g.book
    b.cfg.Slippage=.0005
    b.cfg.Minimum=minimum
    b.pos[1][1]=200
    b.loans=[[1,due,100,day,0.,"2025-06-30"]]
    h.call(day,"open")
    assert [o["qty"] for o in h.g.plan["orders"]]==[-qty]
    assert len(h.orders)==1

@pytest.mark.parametrize("cash,principal,fee,tail",[(71.0525,171.,5.,0.),(67.0525,172.,0.,0.),(71.0525,170.,5.,1.),
    (28.06250000000018,128.,5.,.01000000000018),(23.06250000000018,128.,0.,.01000000000018)])
def test_decimal_part_payment(repo_root,monkeypatch,cash,principal,fee,tail):
    h,day=opening(repo_root,monkeypatch,[1.05]*6,[1.,0,0,0,0,0],cash,0)
    b=h.g.book
    b.cfg.Slippage=.0005
    b.cfg.Minimum=fee
    b.pos[1][1]=150
    b.interest[1]=tail
    b.loans=[[1,principal,100,day,tail,"2025-06-30"]]
    h.call(day,"open")
    current=h.g.book
    assert current.maturing()==(99.9475 if fee else 104.9475)
    assert current.locked[1]==pytest.approx(principal*cash/(principal+tail),abs=1e-12)
    assert current.loans[0][4]==pytest.approx(tail*(1-cash/(principal+tail)),abs=1e-12)
    assert [o["qty"] for o in h.g.plan["orders"]]==[-100]
    assert len(h.orders)==1

def test_decimal_partial_above_boundary(repo_root,monkeypatch):
    h,day=opening(repo_root,monkeypatch,[1.05]*6,[1.,0,0,0,0,0],28.06250000000018,0)
    b=h.g.book
    b.cfg.Slippage=.0005
    b.cfg.Minimum=5.
    b.pos[1][1]=150
    b.interest[1]=.01000000000019
    b.loans=[[1,128.,100,day,b.interest[1],"2025-06-30"]]
    h.call(day,"open")
    assert [o["qty"] for o in h.g.plan["orders"]]==[-150]

@pytest.mark.parametrize("from_sale,cash,due,principal,expected",[
    (False,28.1625,100.2,128.,100),(True,28.1625,100.2,128.,100),
    (False,512.1,100.20000000000002,611.9375,150),
    (False,512.1,10.200000000000003,611.9475,150)])
def test_decimal_bill(repo_root,monkeypatch,from_sale,cash,due,principal,expected):
    h,day=opening(repo_root,monkeypatch,[1.05]*6,[1.,0,0,0,0,0],cash,0)
    b=h.g.book
    b.cfg.Slippage=.0005
    b.cfg.Minimum=5.
    b.pos[1][1]=150
    interest,paid=(.01,100.1) if due>100 else (0.,10.1)
    b.interest[1],b.due[1],b.paid[1]=due+interest,due,paid
    b.loans=[[1,principal,100,day,interest,"2025-06-30"]]
    if from_sale:
        b.cash[1]=0.
        b.pos[1][2]=100
        b.begin(day,[])
        b.open([1.05]*6)
        b.fill(h.app["m09"].ticket(1,2,-100,.331625,"sell",b.cfg))
        assert b.cash[1]==28.0625
    else:
        h.call(day,"open")
        assert [o["qty"] for o in h.g.plan["orders"]]==[-expected]
    assert h.g.book.paid[1]==h.g.book.due[1]

def test_partial_calendar_sale_settlement(repo_root,monkeypatch):
    m=Host(repo_root,monkeypatch).app["m09"]
    b=m.Accounts(calendar=["2026-12-11","2026-12-15","2026-12-29"])
    b.begin("2026-12-11",[])
    b.pos[1][4]=400
    b.loans=[[i,x,100,d,0.,"2026-06-29"] for i,x,d in [
        (1,100.,"2026-12-15"),(2,500.,"2026-12-29"),
        (3,100.,"2027-01-06"),(4,100.,"2027-01-07")]]
    b.open_prices=[1.55]*6
    leg=m.ticket(1,4,-100,1.55,"repay",b.cfg)
    assert b.permits_sale(leg)
    b.fill(leg)
    assert b.loans[0][1]==450.
    assert not b.permits_sale(m.ticket(1,4,-100,5.05,"repay",b.cfg))

@pytest.mark.parametrize("debts,cash", [([100.],.052499999999997),([100.,99.9475],99.99999999)])
def test_delayed_decimal_settlement(repo_root,monkeypatch,debts,cash):
    h,day=opening(repo_root,monkeypatch,[1.05]*6,[1.,0,0,0,0,0],cash,0)
    m=h.app["m09"]
    b=h.g.book
    b.cfg.Slippage=.0005
    b.cfg.Minimum=5.
    b.cfg.BrokerRate=0.
    b.pos[1][1]=150
    b.loans=[[1,x,50,day,0.,"2025-06-30"] for x in debts]
    b.begin(day,[])
    b.open([1.05]*6)
    assert len(b.loans)==len(debts)
    plan=dict(orders=[],blocked=[])
    m.due_sales(b,[[1.05,1.,True,2.,0.]]*6,plan)
    assert not plan["orders"]
    next_book=m.deepcopy(b)
    next_book.begin(b.calendar[1],[])
    next_book.open([1.05]*6)
    m.due_sales(next_book,[[1.05,1.,False,2.,0.]]*6,plan)
    assert [o["qty"] for o in plan["orders"]]==[-150]
    assert not next_book.loans
