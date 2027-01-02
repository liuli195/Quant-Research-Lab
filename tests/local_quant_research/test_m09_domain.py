"""Independent finite ledger in whole lots and 100-yuan units."""
from itertools import product
from time import perf_counter

from fractions import Fraction

import pytest

from test_m09_platform import Host


def possible_orders(prices, holdings, wallets, changes, cap):
    n = len(prices)
    mandatory = {}
    available = {}
    for j, delta in enumerate(changes):
        left = max(0, -delta)
        for owner in range(2):
            held = holdings[owner*n+j]
            sale = min(left, held)
            if sale:
                mandatory[j, owner] = sale
                left -= sale
            if j and held > sale:
                available[j, owner] = held-sale
    # With zero fees, switching is permitted only for a cash-only shortage.
    shortage = max(0,changes[0]) > sum(
        (wallets[o]+sum(prices[j]*v for (j,k),v in mandatory.items() if k == o))//prices[0]
        for o in range(2))
    if not shortage:
        available.clear()
    for extra in product(*(range(k+1) for k in available.values())):
        sales = mandatory.copy()
        need = [max(0,x) for x in changes]
        for (j,o), count in zip(available, extra):
            if count:
                sales[j,o] = sales.get((j,o),0)+count
                need[j] += count
        cash = list(wallets)
        credit_value = sum(p*q for p,q in zip(prices, holdings[n:]))
        orders = []
        for (j,o), q in sorted(sales.items()):
            cash[o] += prices[j]*q
            if o:
                credit_value -= prices[j]*q
            orders.append((j,o,-q,'sell'))
        for indices in ([0], range(1,n)):
            for o in range(2):
                for j in indices:
                    q = min(need[j], cash[o]//prices[j])
                    if q:
                        cash[o] -= prices[j]*q
                        if o:
                            credit_value += prices[j]*q
                        need[j] -= q
                        orders.append((j,o,q,'collateral' if o else 'ordinary'))
        debt = 0
        for j,q in enumerate(need):
            if not q:
                continue
            debt += q*prices[j]
            if not j or debt > cap or 10*debt > 10*cash[1]+9*credit_value:
                break
            orders.append((j,1,q,'finance'))
        else:
            yield tuple(orders)


def oracle(prices, holdings, wallets, weights, cap, limit):
    # Weights in halves, prices 1 or 2. All edges are integers.
    # Half-unit probes cover every open interval as well as both endpoints.
    n = len(prices)
    tiers = {}
    for half in range(2*limit,-1,-1):
        changes = tuple(int((half*w/(4*p))-holdings[i]-holdings[i+n])
                        for i,(w,p) in enumerate(zip(weights,prices)))
        tiers.setdefault(changes,[]).append(half)
    for changes, points in tiers.items():
        a,b = points[-1],points[0]
        edges = (a//2*100, (b+1)//2*100, a%2==0, b%2==0)
        choices = list(possible_orders(prices,holdings,wallets,changes,cap))
        def rank(orders):
            return (len(orders),sum(abs(q)*prices[j] for j,o,q,_ in orders),
                    tuple((j,o,abs(q)) for j,o,q,_ in orders))
        yield changes, edges, min(choices,key=rank) if choices else None


def compare(actual, expected, context):
    assert actual == expected, (context, actual, expected)


@pytest.mark.parametrize('n,total,empty', [(2,15360,60),(3,4608,18)])
def test_all_lot_plans(repo_root,monkeypatch,n,total,empty):
    m = Host(repo_root,monkeypatch).app["m09"]
    cfg = m.Settings(dict(universe=list(m.Settings().codes[:n]),
                          parameters=dict(Bank=0,Commission=0,Slippage=0,Minimum=0)))
    universe = product(product((1,2) if n==2 else (1,), repeat=n),
                       product(range(2),repeat=2*n),
                       product(range(4 if n==2 else 2),repeat=2),
                       (w for w in product(range(3),repeat=n) if sum(w)==2),
                       range(5 if n==2 else 3))
    count = zero = probes = 0
    start = perf_counter()
    # Keep the complete oracle available for a deliberate offline sweep.
    import os
    from random import Random
    if os.environ.get("M09_EXHAUSTIVE") != "1":
        cases = list(universe)
        boundaries = [case for case in cases if not any(case[1]+case[2])]
        if n == 3:
            # Regression: empty ordinary wallet, one cash unit, mixed holdings.
            boundaries.append(((1,1,1), (0,0,1,0,1,1), (0,1), (0,1,1), 2))
        pool = sorted(set(cases) - set(boundaries))
        universe = boundaries + Random(105).sample(pool, 256-len(boundaries))
        assert {case[-1] for case in universe if any(case[1]+case[2])} == set(range(5 if n==2 else 3))
        assert any(any(c[1][:n]) and any(c[1][n:]) for c in universe)
        total = 256
    for case in universe:
        prices,held,wallets,w,cap = case
        count += 1
        assets = sum(wallets)+sum(x*p for x,p in zip(held,prices*2))
        if not assets:
            zero += 1
            continue
        b = m.Accounts(cfg=cfg,limits={'broker':cap*100},calendar=('2025-01-02','2025-01-03','2025-01-06','2025-07-02'))
        b.begin('2025-01-02',[])
        b.pos = [[100*x for x in held[i:i+n]] for i in (0,n)]
        b.cash = [100.*x for x in wallets]
        b.weights = [x/2 for x in w]
        bars = [[p,p,0,3,0] for p in prices]
        b.open(list(prices))
        limit = assets+cap
        plan = {}
        excluded = []
        model = m.TargetModel(b,bars,limit*100,evidence=excluded)
        model.solve(plan)
        winner = None
        reference = list(oracle(*case,limit))
        check_partition(model,reference,limit)
        for lo,hi,proof in excluded:
            assert proof
            assert all(choice is None for d,_,choice in reference
                       if all(a<=x<=z for x,a,z in zip(d,lo,hi))), (case,lo,hi)
        for delta, edges, expected in reference:
            probes += 1
            orders,_,ok = m.attempt(b,bars,None,targets=delta)
            compare(signature(orders) if ok else None,raw(expected),(case,delta))
            if winner is None and expected is not None:
                winner = delta,raw(expected)
        for kind,*args in model.resources.trace:
            check_discard(kind,args,case,reference,winner)
        compare((tuple(plan['solution']['net_lots']),signature(plan['orders'])),winner,case)
    print(n,count,zero,probes,perf_counter()-start)
    assert (count,zero)==(total,empty)


def check_discard(kind,args,case,reference,winner):
    prices,held,wallets,_,cap = case
    if kind=='pattern':
        lo,hi,group,steps = args
        assert steps
    else:
        lo = hi = args[0]
        group = args[1]
        if kind=='box':
            assert args[-1]
    for delta,_,choice in reference:
        if choice is None or not all(a<=x<=b for x,a,b in zip(delta,lo,hi)):
            continue
        for orders in possible_orders(prices,held,wallets,delta,cap):
            extra = {}
            for j,o,q,_ in orders:
                if q<0:
                    mandatory = max(0,-delta[j]-(held[j] if o else 0))
                    if -q>mandatory:
                        extra[j,o] = -q-mandatory
            if set(extra)!=set(group):
                continue
            if kind in ('box','turnover') and not all(
                    a<=extra[key]<=b for a,key,b in zip(args[2],group,args[3])):
                continue
            # Infeasibility cuts may not contain a feasible point. For
            # objective cuts the independently selected winner must survive.
            assert kind!='pattern'
            assert kind!='box' or args[4]
            assert (delta,raw(orders))!=winner


def signature(orders):
    return tuple((o['j'],o['owner'],o['qty'],o['method']) for o in orders)


def raw(orders):
    if orders is not None:
        return tuple((j,o,100*q,method) for j,o,q,method in orders)


def check_partition(model,reference,limit):
    # Sample every endpoint and each open interval independently of the search.
    observed = list(dict.fromkeys(tuple(model.target(Fraction(x*50)))
                                  for x in range(limit*2,-1,-1)))
    assert observed == [delta for delta,_,_ in reference]
    for delta,edges,_ in reference:
        model.describe(list(delta))
        assert (*map(Fraction,model.audit['exact']),*model.audit['closed']) == edges


def test_oracle_rejects_mutations(repo_root,monkeypatch):
    m = Host(repo_root,monkeypatch).app['m09']
    cfg = m.Settings(dict(universe=list(m.Settings().codes[:2])))
    b = m.Accounts(cfg=cfg)
    b.begin('2025-01-02',[])
    b.weights = [.5,.5]
    model = m.TargetModel(b,[[1,1,0,2,0]]*2,200)
    tiers = list(oracle((1,1),(0,0,0,0),(2,0),(1,1),0,2))
    check_partition(model,tiers,2)
    with pytest.raises(AssertionError):
        check_partition(model,tiers[:-1],2)
    delta,_,orders = tiers[0]
    with pytest.raises(AssertionError):
        check_partition(model,[(delta,(200,200,False,True),orders)]+tiers[1:],2)
    for mutant in (None,raw(orders)[::-1],((0,0,101,'ordinary'),raw(orders)[1])):
        with pytest.raises(AssertionError):
            compare(mutant,raw(orders),'mutation')


def replay_case(m,c,cfg):
    opening = c['opening']
    b = m.Accounts(cfg=cfg,limits={'broker':opening['broker_ceiling']},
                   calendar=c['calendar'])
    # Snapshot after direct payments. Contract calendar supplied by caller.
    b.begin(c['trade_day'],[])
    b.evidence = c['evidence']
    b.pos,b.cash,b.loans = opening['positions'],opening['cash'],opening['contracts']
    b.due,b.paid = opening['due'],opening['paid']
    b.interest[1] = b.due[1]+sum(x[4] for x in b.loans)
    b.weights = c['target']
    b.open_prices = c['prices']
    bars = c.get('bars') or [[p,p,False,float('inf'),0] for p in c['prices']]
    plan = {}
    start = perf_counter()
    m.TargetModel(b,bars,c['budget']).solve(plan)
    elapsed = perf_counter()-start
    if 'fee_warning' in c:
        assert plan.get('fee_cash_shortage',False) is c['fee_warning']
    result = plan['solution']
    print(c['day'],c['stage'],elapsed,result['ranges'],result['tiers'],result['settlements'],flush=True)
    assert result['net_lots']==c['lots']
    assert [list(x) for x in signature(plan['orders'])]==[
        [j,o,q,method] for j,o,q,method,_ in c['orders']]
    assert [x['fee'] for x in plan['orders']]==pytest.approx([x[-1] for x in c['orders']],abs=1e-8)
    return elapsed,result


def test_timing_archive(repo_root,monkeypatch):
    import json
    from pathlib import Path
    m = Host(repo_root,monkeypatch).app['m09']
    cases = json.loads((Path(__file__).parent/'fixtures/m09_timing.json').read_bytes())
    for c in cases:
        elapsed,result = replay_case(m,c,m.Settings())
        assert elapsed < 2 and result['settlements'] <= min(100,c['prior'])


def test_seeded_growth(repo_root,monkeypatch):
    from random import Random
    rng = Random(704)
    m = Host(repo_root,monkeypatch).app['m09']
    for n in (2,3,6):
        cfg = m.Settings(dict(universe=list(m.Settings().codes[:n]),parameters=dict(Bank=0)))
        for size in (1,10,100,1000):
            for shift in (-.001,0,.001):
                b = m.Accounts(cfg=cfg,limits={'broker':100*size},
                               calendar=('2025-01-02','2025-01-03','2025-01-06','2025-07-02'))
                b.begin('2025-01-02',[])
                b.cash = [0.,100.*size]
                b.pos[1][1] = size*100
                b.loans = [[1,20.*size,size*20,'2025-07-02',0.,'2025-01-02']]
                prices = [1.+shift]+[float(rng.randrange(1,4)) for _ in range(n-1)]
                bars = [[p,p,False,p*1.1,p*.9] for p in prices]
                plan = m.plan(b,bars,[1./n]*n)
                assert plan['solution']['ranges'] < 1000, (n,size,shift)
                for o in plan['orders']:
                    b.fill(o)
                assert min(b.cash)>=0 and b.debt()<=b.ceiling


def test_declared_exposure(repo_root,monkeypatch):
    """Additional weighted borrowing rule, enumerated without the planner."""
    m = Host(repo_root,monkeypatch).app['m09']
    codes = list(m.Settings().codes[:3])
    cfg = m.Settings(dict(universe=codes,parameters=dict(Bank=0,Commission=0,Minimum=5,Slippage=0)))
    prices, sizes = (.999, 1., 1.001), (1, 3)
    candidates = {
        (price, size): {(step*5//round(price*10000), step//2000)
                        for step in range(8000*size+1)}
        for price, size in product(prices, sizes)
    }
    for price,reverse,limit,size in product(prices,(False,True),(None,2,3,4,6),sizes):
        exposures = (0,2,1) if reverse else (0,1,2)
        b = m.Accounts(cfg=cfg,limits=dict(broker=700*size),
                       calendar=('2025-01-02','2025-01-03','2025-01-06','2025-07-02'))
        b.begin('2025-01-02',[])
        b.pos[1][0] = 1000*size
        b.cash = [0.,10.]
        b.weights = [0.,.5,.5]
        bars = [[1.,1.,True,2.,0.],[price,price,0,2.,0.],[1.,1.,0,2.,0.]]
        if reverse:
            bars[1],bars[2] = bars[2],bars[1]
        b.open([v[0] for v in bars])
        rules = [] if limit is None else [(exposures,limit)]
        plan,proof = {},[]
        m.TargetModel(b,bars,800*size,limits=rules,evidence=proof).solve(plan)
        feasible = set()
        for a, z in candidates[price, size]:
            if reverse:
                a,z = z,a
            fees = 5*((a>0)+(z>0))
            if fees<=10 and a*100*bars[1][0]+z*100*bars[2][0]+5<=700*size and (
                    limit is None or exposures[1]*a+exposures[2]*z<=limit):
                feasible.add((a,z))
        assert plan['solution']['tiers']<=2 and plan['solution']['settlements']==0
        assert tuple(plan['solution']['net_lots'][1:])==max(feasible)
        for lo,hi,steps in proof:
            assert steps and not any(lo[1]<=a<=hi[1] and lo[2]<=z<=hi[2] for a,z in feasible)


def test_outward_and_purchase_order(repo_root,monkeypatch):
    m = Host(repo_root,monkeypatch).app['m09']
    for v in [999999999999.9921875,-999999999999.9921875,1e-15,-1e-15]:
        assert m.LinearDomain.outward(v)>=Fraction(v)*100000
    cfg = m.Settings(dict(universe=list(m.Settings().codes[:3]),
                          parameters=dict(Bank=0,Minimum=5,Slippage=0,Commission=0)))
    for first in (1,2):
        for scale in (1,10):
            b = m.Accounts(cfg=cfg,limits={'per_symbol':{cfg.codes[first]:0}},
                           calendar=('2025-01-02','2025-01-03','2025-01-06','2025-07-02'))
            b.begin('2025-01-02',[])
            b.pos[1][0] = 500*scale
            b.cash = [100.*scale+5.,5.]
            b.weights = [0.,.5,.5]
            b.open([1.]*3)
            plan = {}
            m.TargetModel(b,[[1.,1.,True,2.,0.]]+[[1.,1.,False,2.,0.]]*2,
                          200*scale,limits=[((0,1,1),scale)]).solve(plan)
            assert [(o['j'],o['method'],o['qty']) for o in plan['orders']]==[
                (first,'ordinary',100*scale),(3-first,'finance',100*scale)]
            assert plan['solution']['tiers']==1


def test_shared_dual_wallet(repo_root,monkeypatch):
    m = Host(repo_root,monkeypatch).app['m09']
    cfg = m.Settings(dict(parameters=dict(Bank=0,Commission=0,Minimum=0,Slippage=0,
                                          Stamp=0,TransferFee=0)))
    b = m.Accounts(cfg=cfg,calendar=('2025-01-02','2025-01-03','2025-01-06','2025-07-02'))
    b.begin('2025-01-02',[])
    b.pos = [[0]+[100]*5 for _ in range(2)]
    b.cash = [0.,0.]
    b.weights = [1/11]+[2/11]*5
    b.open([1.]*6)
    model = m.TargetModel(b,[[1.,1.,False,2.,0.]]*6,1101,evidence=[])
    plan = {}
    model.solve(plan)
    assert plan['solution']['net_lots']==[1,0,0,0,0,0]
    assert len(plan['orders'])==3
    assert 0<model.resources.pattern_checks<=10


def test_dual_wallet_across_tiers(repo_root,monkeypatch):
    # Two 100 purchases would require replacing at least two 130 lots,
    # but the credit ceiling funds only one. Check the next tier independently.
    m = Host(repo_root,monkeypatch).app['m09']
    cfg = m.Settings(dict(parameters=dict(Bank=0,Commission=0,Minimum=0,Slippage=0,
                                          Stamp=0,TransferFee=0)))
    b = m.Accounts(cfg=cfg,calendar=('2025-01-02','2025-01-03','2025-01-06','2025-07-02'))
    b.begin('2025-01-02',[])
    b.pos = [[0]+[100]*5 for _ in range(2)]
    b.cash = [0.,0.]
    b.weights = [200/1500]+[260/1500]*5
    b.ceiling=200
    prices=[1.]+[1.3]*5
    b.open(prices)
    model = m.TargetModel(b,[[p,p,False,2.,0.] for p in prices],1501,evidence=[])
    plan = {}
    model.solve(plan)
    assert model.audit['tiers']==2
    assert model.audit['net_lots']==[1,0,0,0,0,0]
    assert [(r['owner'],r['j'],r['qty'],r['method']) for r in plan['orders']]==[
        (0,1,-100,'sell'), (0,0,100,'ordinary'), (1,1,100,'finance')]
    assert 0<model.resources.pattern_checks<=2**10-1
