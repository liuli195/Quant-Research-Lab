"""Synthetic M09 scenarios through the shipped research commands."""
import json
import pytest

from test_allocation import allocation
from test_gold import LOCAL
from test_m09_execution import calendar_args, cli, snapshot
from test_multiyear import START


def baseline(root, **values):
    path = root / "inputs/base.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(dict(project_id="m09", parameters=values)))
    return path


@pytest.mark.real
@pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)
def test_pool(allocation):
    root, _ = allocation
    expand = (LOCAL, "expand", "--baseline", baseline(root, Own=1000000),
              "--axis", 'universe={"remove":["159985.XSHE"]}',
              "--axis", "parameters.FacilityLimit=[700000,1350000]", "--product")
    assert cli(root, *expand)["unique"] == 2
    data = snapshot(root)
    for i in (1, 2):
        selected, out = root/f"{i}.json", root/f"run{i}.json"
        cli(root, *expand, "--select", f"case-{i}", "--out", selected)
        cli(root, LOCAL, "guard-run", "--snapshot", data, "--start", START,
            "--until", START, "--m09", *calendar_args(root), "--scenario", selected, "--out", out)
        from scripts.research.guard_cli import verified
        report = verified(out)
        assert len(report["config"]["universe"]) == 5
        assert "159985.XSHE" not in report["config"]["universe"]
        first = report["daily"][0]["account"]
        assert (first["debt"] > 700000) == (i == 2)
        if i == 1:
            assert cli(root, LOCAL, "guard-verify", "--source", out)["verified"]


@pytest.mark.real
@pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)
def test_warmup(allocation):
    root, _ = allocation
    data = snapshot(root)
    def first(mode):
        out = root/(mode+".json")
        cli(root, LOCAL, "guard-run", "--snapshot", data, "--start", START,
            "--until", "2024-01-03", mode, *(calendar_args(root) if mode=="--m09" else []), "--out", out)
        return json.loads(out.read_bytes())["daily"][0]
    actual, expected = first("--m09"), first("--m09-signals")
    for field in ("value","weights","target"):
        assert actual[field] == pytest.approx(expected[field], abs=1e-9)
    args = (LOCAL, "expand", "--baseline", baseline(root), "--axis", "parameters.Own=[1000000]")
    case = cli(root, *args, "--select", "case-1")["selected"]["params"]
    del case["parameters"]["FacilityLimit"]
    path = root / "broken.json"
    path.write_text(json.dumps(case))
    assert "incomplete" in cli(root, LOCAL, "expand", "--baseline", path,
                               "--axis","parameters.Own=[900000]",ok=False)
    del case["scenario_id"]
    path.write_text(json.dumps(case))
    assert "selected M09" in cli(root, LOCAL, "guard-run", "--snapshot", data,
        "--start", START, "--until", "2024-01-05", "--m09", "--scenario", path,
        "--out", root/"invalid.json", ok=False)


def single(root, data, end, name="sample", *args):
    out = root / (name+".json")
    cli(root, LOCAL, "guard-run", "--snapshot", data, "--start", START,
        "--until", end, "--m09", *calendar_args(root), "--out", out, *args)
    return json.loads(out.read_bytes())["daily"]


@pytest.mark.real
@pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)
def test_settlement(allocation):
    root, _ = allocation
    scenario = root/"stable.json"
    cli(root, LOCAL, "expand", "--baseline", baseline(root, Drawdown=1., RebalanceThreshold=.9),
        "--axis", "parameters.Power=[0]", "--select", "case-1", "--out", scenario)
    rows = single(root, snapshot(root), "2024-07-03", "sample", "--scenario", scenario)
    days = {r["day"]:r["account"] for r in rows}
    first = days[START]
    assert first["debt"] > 0
    assert first["interest"][1] == 0
    assert 0.998 < first["protection_value"] <= 1
    assert days["2024-01-03"]["interest"][1] == pytest.approx(first["debt"]*.04/360)
    assert days["2024-01-19"]["due"][1] == 0
    assert days["2024-01-22"]["due"][1] > 0
    assert days["2024-01-22"]["paid"][0] == 0
    assert not any(r["plan"]["reason"]=="payment" for r in rows)
    assert all(x[3] == "2024-07-02" for x in first["contracts"])
    due = days["2024-06-28"]
    assert due["direct_principal"]+due["direct_interest"] == pytest.approx(due["direct"])
    notice = next(r["preview"]["notice"] for r in rows if r["day"]=="2024-06-27")
    previous = days["2024-06-27"]
    principal = sum(x[1] for x in previous["contracts"] if x[3]=="2024-07-02")
    assert notice["interest_due"] == pytest.approx(due["due"][1]-previous["paid"][1],abs=.01)
    assert principal <= notice["principal"]+.01 < previous["debt"]
    assert notice["principal"] == pytest.approx(previous["debt"]-due["debt"],abs=.01)
    assert any(r["day"]=="2024-06-28" and r["plan"]["reason"]=="maturity" for r in rows)
    assert not any(x[3] <= "2024-07-02" for x in days["2024-07-02"]["contracts"])


def test_contracts(repo_root, monkeypatch):
    monkeypatch.syspath_prepend(str(repo_root/"joinquant/strategies/strategy-004/research"))
    import m09
    b = m09.Accounts(calendar=["2024-01-01","2024-01-31","2024-02-01"])
    b.begin("2024-01-01", [])
    b.loans = [[1,100.,100,"2024-01-31",0., "2023-07-31"],
               [2,100.,100,"2024-02-01",0., "2023-08-01"]]
    b.repay(2, 10, ordinary=True)
    b.repay(2, 20)
    assert [x[1] for x in b.loans] == [80.,90.]
    b.begin("2024-01-02", [])
    b.repay(2, 40)
    assert b.loans[1][1] == 90
    b = m09.Accounts()
    b.begin("2024-01-02", [])
    b.cash[1] = 0
    b.pos[1][1] = 8000
    prices = [96.]*6
    b.open(prices)
    assert b.nav == pytest.approx(.96)
    order = m09.ticket(1, 1, 2000, 96., "finance")
    order["fee"] = 0.
    b.fill(order)
    b.mark([91.2]*6)
    assert b.nav == pytest.approx(.912)
    assert b.guard.check(.92, True, {}) == "exit"

    assert b.calendar_gap()
    orders = []
    m09.sell(b, 1, 3000, 96., orders)
    assert orders[0]["method"] == "sell" and b.cash[1] > 90000
    b = m09.Accounts(calendar=["2024-01-02","2024-06-28","2024-07-01","2024-07-03"])
    b.begin("2024-01-02", [])
    assert b.maturity() == "2024-07-03"
    b.loans = [[1,100.,100,b.maturity(),0., "2024-01-02"]]
    assert not b.calendar_gap() and not b.maturing()
    b.begin("2024-06-28", [])
    assert b.maturing() > 0

    b.calendar = b.calendar[:2]
    with pytest.raises(ValueError, match="calendar"):
        b.maturing()
    assert b.repay(2, 90) == 0
    # Day 30 is a confirmed closure; debt due then rolls outside the window.
    b=m09.Accounts()
    b.begin("2026-12-01",[])
    b.use_calendar(["2026-12-01"],[dict(known_at="2026-11-30T14:00",source="early",
                   days=["2026-12-01","2026-12-30"],through="2026-12-31")],"2026-12-01",True)
    b.loans=[[1,200.,0,"2026-12-31",0.,"2026-06-30"],[2,100.,0,"2027-01-02",0.,"2026-07-02"]]
    assert b.repay(2,50.)==0 and b.loans[1][1]==50.
    for month, trade, first_due in ((10,11,15),(17,18,22)):
        b = m09.Accounts(calendar=["2026-12-%02d"%i for i in (month,trade,first_due,29)])
        b.begin("2026-12-%02d"%trade, [])
        b.loans = [[j,v,100,d,0.,"2026-06-29"] for j,v,d in (
            (1,100.,"2026-12-%02d"%first_due),(2,500.,"2026-12-29"),
            (3,100.,"2027-01-06"),(4,100.,"2027-01-07"))]
        assert b.repay(4,150.)==0 and b.loans[0][1]==450
        with pytest.raises(ValueError,match="priority"):
            b.repay(4,500.)
        assert b.loans[0][1]==450


@pytest.mark.real
@pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)
def test_reinvest(allocation):
    root,_ = allocation
    rows = single(root, snapshot(root), "2024-07-03")
    topups = [r for r in rows if r["plan"]["reason"] == "invest" and r["orders"]]
    assert topups
    for row in topups:
        assert row["scheduled"]
        assert all(x["qty"]>0 for x in row["orders"])
    assert all(r["plan"]["unspent"] for r in rows if r["scheduled"] and r["plan"]["reason"] in ("invest","rebalance"))


def test_conversion(repo_root, monkeypatch):
    monkeypatch.syspath_prepend(str(repo_root/"joinquant/strategies/strategy-004/research"))
    import m09
    bars = [[10.,10.,False,11.,9.]]*6
    assert not m09.adjust([.5,.5],[.45,.55])
    for count in (1,2):
        book = m09.Accounts(calendar=["2024-01-02","2024-01-03","2024-01-04"])
        book.begin("2024-01-02", [])
        book.cash[1] = 500
        book.pos[1][1] = 80000//count
        if count == 2:
            book.pos[1][2] = 40000
        book.open([10.]*6)
        book.weights = [.4,.6,0,0,0,0] if count==1 else [.4,.3,.3,0,0,0]
        orders, blocked, ok = m09.attempt(book,bars,1334000)
        assert ok and not blocked
        assert sum(x["qty"]<0 for x in orders)==count
        assert next(x for x in orders if x["qty"]>0)["j"] == 0
        assert all(x["method"]!="finance" for x in orders if x["j"]==0)
        for x in orders:
            book.fill(x)
        assert min(book.cash)>=0

        room = book.capacity([10.]*6)
        j = book.loans[0][0]
        sale = m09.ticket(1,j,-10000,10.,"sell")
        book.fill(sale)
        assert book.capacity([10.]*6) <= room+.01


def test_split_cash(repo_root, monkeypatch):
    monkeypatch.syspath_prepend(str(repo_root/"joinquant/strategies/strategy-004/research"))
    import m09
    bars = [[10.,10.,False,11.,9.]]*6
    book = m09.Accounts(calendar=["2024-01-02","2024-01-03","2024-01-04"])
    book.begin("2024-01-02", [])
    book.cash = [600.,600.]
    book.pos[1][1] = 80000
    book.open([10.]*6)
    book.weights = [1000/801000,800000/801000,0,0,0,0]
    orders,_,ok = m09.attempt(book,bars,801000)
    assert ok and orders[0]["qty"] == -100 and orders[1]["j"]==0
    book.pos[1][1:3] = [40000,40000]
    book.caps[1:3] = [300000,300000]
    book.weights = [.4,.3,.3,0,0,0]
    orders,_,ok = m09.attempt(book,bars,1334000)
    assert ok and len([x for x in orders if x["qty"]<0]) == 2

    book.pos[1][1:3] = [300,300]
    book.cash = [0.,510.]
    bars[2] = [13.,13.,False,14.,12.]
    book.weights = [5000/11900,3000/11900,3900/11900,0,0,0]
    orders,_,ok = m09.attempt(book,bars,11900)
    assert ok and [x["qty"] for x in orders if x["qty"]<0]==[-200,-200]

    book.cash = [650.,650.]
    book.pos[0][1] = book.pos[1][1] = 200
    book.pos[1][2] = 0
    book.cfg = m09.Settings({"parameters":{"Margin":.25}})
    book.weights = [2000/3040,1040/3040,0,0,0,0]
    bars[1] = [2.6,2.6,False,3.,2.]
    orders,_,ok = m09.attempt(book,bars,3040)
    assert ok and [x["qty"] for x in orders if x["qty"]<0]==[-200,-200]


def test_collateral_conversion(repo_root,monkeypatch):
    monkeypatch.syspath_prepend(str(repo_root/"joinquant/strategies/strategy-004/research"))
    import m09
    cfg = m09.Settings({"parameters":{"Haircut_159985_XSHE":.6}})
    book = m09.Accounts(cfg=cfg,calendar=["2024-01-02","2024-01-03","2024-01-04"])
    book.begin("2024-01-02", [])
    book.cash = [0.,150.]
    book.pos[1][5] = 300
    book.weights = [1000/5400,1400/5400,0,0,0,3000/5400]
    bars = [[p,p,False,11.,0.] for p in [10.,1.,10.,10.,10.,10.]]
    book.open([x[0] for x in bars])
    # Place both buys inside their lot intervals: str(1000/5400)
    # times 5400 is strictly below the first cash-only lot.
    orders,_,ok = m09.attempt(book,bars,5400.01)
    assert ok and orders[0]["qty"]==-200


@pytest.mark.real
@pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)
def test_catalog(allocation,repo_root,monkeypatch):
    from scripts.research.local_quant_research.cli import _parser
    from test_m09_platform import Host
    root,_ = allocation
    host = Host(repo_root,monkeypatch)
    import m09_config as config
    parser = _parser()
    path = baseline(root)
    from scripts.research import guard_cli
    import pandas as pd
    monkeypatch.syspath_prepend(str(repo_root/"joinquant/strategies/strategy-002/guard"))
    import m09_local
    from test_gold import SCRIPTS
    source = cli(root,SCRIPTS+"research/market_data/cli.py","receive-mixed","--source",root,
                 "--root",root/".local/market-data",
                 *(x for code in [*config.ASSETS,"159819.XSHE"] for x in ("--security",code)))["snapshot"]
    fixture = m09_local.guard_engine.open_snapshot(source,root=root/".local/market-data")
    monkeypatch.setattr(m09_local.guard_engine,"open_snapshot",lambda *a,**kw:fixture)
    # Reuse only read-only source data. Every execution recreates both accounts.
    data = pd.read_csv(root/"prices.csv",parse_dates=["date"]).rename(columns={"date":"time","security":"code"})
    host.frame = data
    days = sorted(set(data.time.dt.strftime("%Y-%m-%d")))
    fields = config.catalog(config.ASSETS)
    values = dict(Own=1000000,Bank=200000,Ordinary=100000,FacilityLimit=700000,Frozen=20000,
                  BankRate=.03,BrokerRate=.03,BankDays=360,BrokerDays=365,SettlementDay=2,
                  Months=3,LeadDays=1,Margin=1.2,Warning=2.,Danger=1.2,Release=1.45,
                  Transfer=4.,VolWindow=59,RiskWindow=39,AnnualDays=240,Power=.7,
                  RebalanceThreshold=.07,Drawdown=.06,FastWindow=30,SlowWindow=99,
                  Commission=.0003,Minimum=30,Slippage=.001,Stamp=.002,TransferFee=.0005)
    for name in fields.keys()-values.keys():
        values[name] = dict(Haircut=.55,Lot=300,Limit=10000)[name.split("_")[0]]
    assert len(fields)==len(values)==47
    reference = observe_effect(config.Settings())
    alternate = dict(config.ASSETS["518880.XSHG"],name="样例")
    path.write_text(json.dumps(dict(project_id="m09",assets={"159819.XSHE":alternate})))
    pool = list(config.ASSETS)
    axes = {k:f"parameters.{k}=[{v}]" for k,v in values.items()}
    axes.update(default="parameters.FacilityLimit=[1350000]",five='universe={"remove":["159985.XSHE"]}',
                seven='universe={"add":["159819.XSHE"]}',
                reverse="universe="+json.dumps([pool[::-1]]))
    observed = {}
    for name,axis in axes.items():
        src = root/(name+".json")
        args = parser.parse_args(["expand","--baseline",str(path),"--axis",
                                  axis,"--select","case-1","--out",str(src)])
        selected = args.handler(args)["selected"]["params"]
        if name in values:
            assert selected["parameters"][name]==values[name]
            ranged = parser.parse_args(["expand","--baseline",str(path),"--axis",
                f"parameters.{name}={values[name]}:{values[name]}:1","--select","case-1"])
            assert ranged.handler(ranged)["selected"]["params"]==selected
        else:
            assert len(selected["universe"])=={"five":5,"seven":7,"reverse":6,"default":6}[name]
        if name not in {"default", "Bank", "Commission", "Drawdown", "five", "AnnualDays", "VolWindow", "RiskWindow"}:
            continue
        api = host.callbacks["open"].__globals__
        api["SCENARIO"] = selected
        import uuid
        api["JQ_AUTO_AUDIT_PATH"] = "jq93"+uuid.uuid4().hex+".jsonl"
        host.files[api["JQ_AUTO_AUDIT_PATH"]] = ""
        # Each synthetic universe has its own actions below, outside the frozen six.
        api.update(load_equity=lambda context:None, public_events=lambda day:[],
                   apply_events=lambda day,rows,staging:None)
        host.context.run_params.type = "full_backtest"
        host.start_experiment()
        assert host.g.cfg.data == selected
        assert host.g.book.cfg is host.g.cfg and host.g.index.cfg is host.g.cfg
        if name in values:
            assert host.g.cfg.describe()[name]["expandable"]
            assert observe_effect(host.g.cfg)!=reference,name
        end = "2024-01-03"
        request = dict(m09="accounts",releases=json.loads(calendar_args(root)[1].read_bytes()),scenario=json.loads(src.read_bytes()),ordinary=None,limits={},
                       start=START,until=end,snapshot=source)
        out = root/(name+".result.json")
        guard_cli.save(out,m09_local.run(request))
        actual = guard_cli.verified(out)
        assert actual["config"]==selected
        assert guard_cli.digest(m09_local.run(request))==guard_cli.digest(actual)
        host.g.calendar = days
        api["SPLITS"] = {"2024-01-08":{"513100.XSHG":5,"512890.XSHG":2}}
        api["DIVIDENDS"] = [(x.security,x.record_date,x.ex_date,x.pay_date,x.cash_per_share)
                            for x in pd.read_csv(root/"actions.csv").itertuples() if x.event_type!="split"]
        host.orders.clear()
        host.logs.clear()
        host.prepare(START)
        original = host.order
        def fill(code,qty):
            result = original(code,qty)
            result.price *= 1+host.g.cfg.Slippage*(1 if qty>0 else -1)
            return result
        api["order"] = fill
        for row in actual["daily"]:
            host.call(row["day"],"open")
            host.call(row["day"],"15:30")
            other = host.g.last_row
            for received,expected in zip(other["orders"],row["orders"],strict=True):
                assert received==pytest.approx(expected,abs=1e-7,rel=0),(name,row["day"])
            assert other["plan"]["reason"]==row["plan"]["reason"]
            for field in ("volatility","portfolio_vol","scheduled"):
                if row[field] is None:
                    assert other[field] is None,(name,row["day"],field)
                else:
                    assert other[field]==pytest.approx(row[field],abs=1e-9,rel=0),(name,row["day"],field)
            if row["day"]==START:
                observed[name] = (other["volatility"],other["portfolio_vol"])
            for n in (host.g.cfg.FastWindow,host.g.cfg.SlowWindow):
                key = "ma"+str(n)
                if row[key] is None:
                    assert other[key] is None
                else:
                    assert other[key]==pytest.approx(row[key],abs=1e-7,rel=0)
            for key in ("equity","debt","protection_value","interest","paid","cash","capacity"):
                assert other["account"][key]==pytest.approx(row["account"][key],abs=1e-7,rel=0),(name,key)
        assert actual["summary"]["financing_peak"] == max(x["account"]["debt"] for x in actual["daily"])


    assert observed["AnnualDays"][0]!=pytest.approx(observed["default"][0],abs=1e-10)
    assert observed["VolWindow"][0]!=pytest.approx(observed["default"][0],abs=1e-10)
    assert observed["RiskWindow"][1]!=pytest.approx(observed["default"][1],abs=1e-10)


def observe_effect(cfg):
    """Exercise every numeric setting on binding prices, dates and debt."""
    import numpy as np
    import m09
    prices = [10.]*cfg.n
    bars = [[p,p,False,11.,9.] for p in prices]
    b = m09.Accounts(cfg=cfg,calendar=["2024-01-01","2024-01-02","2024-06-27","2024-06-28","2024-07-01"])
    b.begin("2024-01-01",[])
    weights = [1/cfg.n]*cfg.n
    first = m09.plan(b,bars,weights)
    initial = (b.cash[:],b.capacity(prices),first["orders"])
    b.fill(m09.ticket(1,1,1000,10.,"finance",cfg))
    maturity = b.maturity()
    b.begin("2024-01-02",[])
    b.open(prices)
    interest = (b.interest[:],b.due[:])
    b.begin("2024-06-27",[])
    early = b.maturing()
    by_security = []
    for j in range(cfg.n):
        single = m09.Accounts(cfg=cfg)
        single.cash = [0.,0.]
        single.pos[1][j] = 10000
        by_security.append((single.capacity(prices),single.available_for(j)))
    rows = np.random.default_rng(9).uniform(10,12,(cfg.warm,cfg.n))
    index = m09.Index(cfg)
    for i in range(110):
        item = index.step(str(i),prices,prices,rows[i%cfg.warm],weights)
    lines = []
    for ratio in (1.25,1.42,1.8,3.5):
        z = m09.Accounts(cfg=cfg,calendar=b.calendar)
        z.begin("2024-01-01",[])
        z.cash = [700000.,ratio*10000.]
        z.loans = [[1,10000,0,"2024-07-01",0.,"2024-01-01"]]
        z.open(prices)
        mark = z.finish(prices,dict(day="2024-01-01"))
        lines.append((mark["alert"],mark["releasable"],mark["transferable"]))
    return (initial,interest,maturity,early,by_security,m09.allocation(rows,cfg),
            m09.adjust([.54,.46],[.5,.5],cfg),m09.Protection(cfg).check(.93,True,{}),
            sorted(v for k,v in item.items() if k.startswith("ma")),
            m09.charge(5,1000000,True,cfg),m09.charge(5,100,True,cfg),lines)


def test_rejected_axes(repo_root,monkeypatch):
    monkeypatch.syspath_prepend(str(repo_root/"joinquant/strategies/strategy-004/research"))
    from scripts.research.parameters import preview
    from m09_config import ASSETS, Settings
    base = dict(project_id="m09")
    codes = list(ASSETS)
    for axis in ["parameters.FastWindow=[101]","parameters.LeadDays=[0.5]",
                 "parameters.LeadDays=[true]","parameters.Haircut_159985_XSHE=[2]",
                 "parameters.ProtectionBase=[1500000]","parameters.PriorityDays=[31]",
                 "parameters.NOTIFY=[1]","universe=[[]]",'universe=[["000000.XSHG"]]',
                 "universe="+json.dumps([codes+codes[:1]])]:
        with pytest.raises(ValueError):
            list(preview(base,[axis]))
    duplicate = list(preview(base,["universe="+json.dumps([codes,codes[::-1]])]))
    assert duplicate[1]["duplicate_of"]=="case-1"
    choose = "universe="+json.dumps(dict(choose=dict(count=5,**{"from":codes})))
    assert len(list(preview(base,[choose])))==6
    assert Settings().codes==tuple(sorted(codes))
    with pytest.raises(ValueError,match="159985"):
        list(preview(dict(base,assets={"159985.XSHE":dict(ASSETS["159985.XSHE"],finance=True)}),
                     ["parameters.FacilityLimit=[700000]"]))
    with pytest.raises(ValueError):
        Settings({"assets":{"000000.XSHG":{"name":"缺属性"}}})
    with pytest.raises(ValueError):
        Settings({"parameters":{"LeadDays":1.0}})


@pytest.mark.real
@pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)
@pytest.mark.parametrize("price,threshold,action",[(456,.08,"exit"),(460,.08,"exit"),(456,.09,"hold")])
def test_split_flow(allocation,repo_root,monkeypatch,price,threshold,action):
    import pandas as pd
    from test_m09_platform import Host
    root,_ = allocation
    code = "513100.XSHG"
    path = root/"prices.csv"
    frame = pd.read_csv(path)
    target = frame.security==code
    before = target & (frame.date<"2024-01-08")
    after = target & ~before
    for mask,px in ((before,2500.),(after,float(price))):
        frame.loc[mask,["open","close","pre_close","low","high","high_limit"]] = [px,px,px,px,px,3000.]
    frame.loc[target & (frame.date=="2024-01-08"),["pre_close","open","high"]] = [500.,480.,500.]
    frame.to_csv(path,index=False)
    base = baseline(root,Own=1000000,Bank=0,FacilityLimit=240000,Slippage=0,Minimum=0,Commission=0)
    raw = json.loads(base.read_bytes())
    raw["universe"]=[code]
    base.write_text(json.dumps(raw))
    case = root/"picked.json"
    cli(root,LOCAL,"expand","--baseline",base,"--axis",f"parameters.Drawdown=[{threshold}]",
        "--select","case-1","--out",case)
    out = root/"split.json"
    cli(root,LOCAL,"guard-run","--snapshot",snapshot(root),"--start","2024-01-04","--until","2024-01-09",
        "--m09",*calendar_args(root),"--scenario",case,"--out",out)
    rows = json.loads(out.read_bytes())["daily"]
    host = Host(repo_root,monkeypatch)
    host.callbacks["open"].__globals__["SCENARIO"] = json.loads(case.read_bytes())
    host.start_experiment()
    host.frame = frame.rename(columns={"date":"time","security":"code"})
    host.g.calendar = sorted(set(frame.date))
    host.frame.time = pd.to_datetime(host.frame.time)
    host.app["SPLITS"]["2024-01-08"]={code:5}
    host.prepare("2024-01-04")
    for row in rows:
        host.call(row["day"],"open")
        host.call(row["day"],"15:30")
        assert host.g.last_row["orders"]==row["orders"]
        for account in (host.g.last_row["account"],row["account"]):
            if row["day"]=="2024-01-08":
                assert account["debt"]==240000
                assert account["protection_value"]==pytest.approx(.96*price/480)
                assert account["action"]==action
    assert bool(rows[-1]["orders"])==(action=="exit")
    if action=="exit":
        last=root/"exit-last.json"
        cli(root,LOCAL,"guard-run","--snapshot",json.loads(out.read_bytes())["request"]["snapshot"],
            "--start","2024-01-04","--until","2024-01-08","--m09",*calendar_args(root),
            "--scenario",case,"--out",last)
        assert json.loads(last.read_bytes())["daily"][-1]["preview"]==rows[-2]["preview"]

@pytest.mark.real
@pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)
def test_unpublished_first_split(allocation,repo_root,monkeypatch):
    import pandas as pd
    from test_m09_platform import Host
    root,_=allocation
    base=baseline(root)
    raw=json.loads(base.read_bytes())
    raw["universe"]=["513100.XSHG"]
    base.write_text(json.dumps(raw))
    case=root/"picked.json"
    cli(root,LOCAL,"expand","--baseline",base,"--axis","parameters.Drawdown=[0.08]",
        "--select","case-1","--out",case)
    out=root/"first.json"
    cli(root,LOCAL,"guard-run","--snapshot",snapshot(root),"--start","2024-01-08","--until","2024-01-08",
        "--m09",*calendar_args(root),"--scenario",case,"--out",out)
    row=json.loads(out.read_bytes())["daily"][0]
    frame=pd.read_csv(root/"prices.csv").rename(columns={"date":"time","security":"code"})
    host=Host(repo_root,monkeypatch)
    host.callbacks["open"].__globals__["SCENARIO"]=json.loads(case.read_bytes())
    host.start_experiment()
    host.frame=frame
    host.g.calendar=sorted(set(frame.time))
    host.frame.time=pd.to_datetime(frame.time)
    host.app["SPLITS"]["2024-01-08"]={"513100.XSHG":5}
    host.prepare("2024-01-08")
    px=frame[(frame.code=="513100.XSHG") & (frame.time=="2024-01-05")].close.iloc[0]
    for plan in (row["initial"],host.g.forecast):
        assert plan["orders"][0]["price"]==pytest.approx(px*1.0005)
    assert row["orders"][0]["price"]==pytest.approx(row["quotes"][0][0]*1.0005)

@pytest.mark.real
@pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)
def test_end_at_registration(allocation):
    root,_=allocation
    out=root/"registration.json"
    cli(root,LOCAL,"guard-run","--snapshot",snapshot(root),"--start","2024-01-03",
        "--until","2024-01-04","--m09",*calendar_args(root),"--out",out)
    assert json.loads(out.read_bytes())["daily"][-1]["account"]["pending"]==0
    assert cli(root,LOCAL,"guard-verify","--source",out)["verified"]


@pytest.mark.real
@pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)
@pytest.mark.parametrize("tier,variants", [
    pytest.param(1, False, id="1"),
    pytest.param(2, False, id="2"),
    pytest.param(1, True, id="1-variants", marks=pytest.mark.extended_rehearsal),
])
def test_same_session_inputs(allocation,repo_root,monkeypatch,tier,variants,request):
    import pandas as pd
    import shutil
    monkeypatch.syspath_prepend(str(repo_root/"tests/joinquant_sync"))
    from test_deploy import Platform, prepare, cli as command, LOCAL as entry
    base,_=allocation
    root=base/"isolated"
    root.mkdir()
    for name in ("prices.csv","actions.csv","manifest.json"):
        shutil.copyfile(base/name,root/name)
    project="joinquant/strategies/strategy-004/research"
    shutil.copytree(repo_root/project,root/project)
    copy=root/"tools"
    shutil.copytree(repo_root/".agents/skills/quant-research",copy,ignore=shutil.ignore_patterns("__pycache__"))
    import test_deploy
    run_command = command
    def command(root, *args, **options):
        # The independent variant also runs setup through the copied installation.
        if not variants and args[0] == "receive-mixed":
            from test_gold import SCRIPTS
            return cli(root, SCRIPTS + options["entry"], *args)
        if not variants and (args[0] in ("study", "expand") or args[:2] == ("backtest", "prepare")):
            return run_command(root, *args, **options)
        if args[0] == "query" or (args[:2] == ("backtest", "finish") and options.get("status") == 2):
            return run_command(root, *args, **options)
        if args[0] == "guard-run" and "--jq-fill-precision" in args:
            return cli(root, LOCAL, *args)
        return run_command(root, *args, skill=copy, **options)
    monkeypatch.setattr(test_deploy,"cli",command)
    home=root/"joinquant/strategies/strategy-004/research"
    shutil.copytree(repo_root/"joinquant/libraries",root/"joinquant/libraries")
    (root/".local").mkdir(exist_ok=True)
    command(root,"study","question","--id","compare","--strategy","strategy-004","--text","compare",entry=entry)
    manifest=home/"deployment.json"
    manifest.write_bytes(json.dumps(dict(json.loads(manifest.read_bytes()),end_date=START)).encode())
    file=prepare(root,home,"matching",tier).with_name("strategy.py")
    frame=pd.read_csv(root/"prices.csv")
    for col in ("open","close","pre_close","high","low"):
        frame[col]=10.
    frame = frame.astype({"high_limit":float,"low_limit":float})
    stock=frame.security=="600900.XSHG"
    frame.loc[stock & (frame.date=="2023-07-20"),["high","close","high_limit"]] = [22.4,22.4,23.]
    frame.loc[stock & (frame.date=="2023-07-21"),["pre_close","high_limit","low_limit","open","high","low","close"]] = [21.58,23.74,19.42,21.6,21.85,21.56,21.6]
    next_day = frame.loc[stock & (frame.date>"2023-07-21"),"date"].min()
    frame.loc[stock & (frame.date==next_day),["pre_close","high_limit"]]=[21.6,24.]
    frame.to_csv(root/"prices.csv",index=False)
    actions=pd.read_csv(root/"actions.csv")
    row=actions[actions.security=="600900.XSHG"].copy()
    row["announcement_date"]="2023-07-17"
    row["source_event_id"]="STOCK_DIVIDEND:1217309077"
    row["source_record_sha256"]="61fc608260693f603d4f3507dc47a1e535768958adcacb1b71ac5b4543202a7a"
    row["record_date"]="2023-07-20"
    for name in ("ex_date","effective_date","pay_date"):
        row[name]="2023-07-21"
    row["cash_per_share"]=.8533
    row.to_csv(root/"actions.csv",index=False)
    host=Platform(home,file,monkeypatch,days=list(pd.to_datetime(sorted(set(frame.date[frame.date<START]))).date))
    from types import SimpleNamespace as NS
    rows=frame[frame.security.isin(host.g.cfg.codes)]
    host.price={(v.date,v.security):dict(open=v.open,close=v.close,pre_close=v.pre_close,paused=v.paused,high_limit=v.high_limit,low_limit=v.low_limit)
                for v in rows.itertuples()}
    current={v.security:NS(day_open=v.open,paused=v.paused,high_limit=v.high_limit,low_limit=v.low_limit)
             for v in rows[rows.date==START].itertuples()}
    host.callbacks["open"].__globals__["get_current_data"]=lambda:current
    host.call("2023-12-29","15:30")
    host.call(START,"open")
    for order in host.orders.values():
        order.status = "held"
    host.orders[1].commission += .004
    host.context.portfolio.cash -= .004
    host.context.portfolio.total_value -= .004
    if tier == 1:
        path=root/"release.json"
        path.write_bytes(json.dumps(host.app["PUBLICATIONS"]).encode())
        out=root/"session.json"
        snap=command(root,"receive-mixed","--source",root,"--root",root/".local/market-data",
                     *(part for code in host.g.cfg.codes for part in ("--security",code)),entry="research/market_data/cli.py")["snapshot"]
        command(root,"guard-run","--snapshot",snap,"--start",START,"--until",START,
            "--m09","--calendar",path,"--scenario",root/"matching.json","--out",out,entry=entry)
        from scripts.research.guard_cli import verified
        first=verified(out)["daily"][0]
        for field in ("signal_date","trade_date","orders"):
            assert first["initial"][field]==host.g.forecast[field]
        rounded = root/"ticks.json"
        command(root,"guard-run","--snapshot",snap,"--start",START,"--until",START,
            "--m09","--calendar",path,"--scenario",root/"matching.json","--jq-fill-precision",
            "--out",rounded,entry=entry)
        trial_day = verified(rounded)["daily"][0]
        assert trial_day["plan"] == first["plan"]
        assert all(o["price"]==round(o["price"], 2 if o["symbol"]=="600900.XSHG" else 3)
                   for o in trial_day["orders"])
        assert first["plan"]["orders"]==host.g.plan["orders"]
        assert first["orders"] and [(v["symbol"],v["qty"]) for v in first["orders"]]==[
            (o.security,o.signed) for o in host.orders.values()]

    from test_m09_platform import archive_and_query
    plan=file.with_name("plan.json")
    prepared=json.loads(plan.read_bytes())
    assert command(root,"backtest","rehearse","--run","matching")["offline"]
    host.call(START,"15:30")
    host.app["on_strategy_end"](host.context)
    folder=home.parent/"backtests"/str(int(prepared["token"][4:],16))
    import sys
    from pathlib import Path
    monkeypatch.syspath_prepend(str(copy))
    def discard_copy():
        for name,mod in list(sys.modules.items()):
            if name=="scripts" or name.startswith("scripts."):
                if copy in Path(getattr(mod,"__file__",None) or "").parents:
                    del sys.modules[name]
    request.addfinalizer(discard_copy)
    for module in list(sys.modules):
        if module=="scripts" or module.startswith("scripts."):
            monkeypatch.delitem(sys.modules,module)
    from scripts.joinquant_sync import sync_pipeline as pipeline
    assert copy in Path(pipeline.__file__).parents
    from scripts.research.deployment import digest
    target,browser,research=archive_and_query(repo_root,folder,host,host.log.encode(),["2023-12-29",START],prepared=prepared)
    for order in research["bundle"]["orders"]:
        order.update(status="done", commission=round(order["commission"], 2), match_time=START+" 09:30:00")
    for key in ("total_value","cash"):
        balance = research["bundle"]["balances"][-1]
        balance[key] = round(balance[key], 2)
    research["raw"]=json.dumps(research["bundle"]).encode()
    research["bundle"]["params"]["name"]="【测试】004-offline"
    research["raw"]=json.dumps(research["bundle"]).encode()
    target.update(name="【测试】004-offline",aliases=["offline"])
    target["detail_url"]=target["detail_url"].replace("=offline","="+prepared["token"][4:36])
    browser.update(normal_log=b'{"offset":0,"text":"line"}\n',normal_log_rows=1,
                   normal_log_raw_pages=[dict(cursor=0,response=dict(data=dict(logArr=["line"])))])
    # This deployment has profiling disabled, so the browser has no profile payload.
    assert "enable_profile(" not in browser["code"]
    browser.update(performance_profile_surface_supported=True,performance_profile=b"")
    if tier==2:
        research["bundle"]["orders"][0]["price"]+=.1
        research["raw"]=json.dumps(research["bundle"]).encode()
    monkeypatch.setattr(pipeline,"fetch_strategy_default_code",lambda *a:{})
    monkeypatch.setattr(pipeline,"discover_history_targets",lambda *a:[dict(target)])
    monkeypatch.setattr(pipeline,"fetch_backtest_browser_evidence",lambda *a:dict(browser))
    monkeypatch.setattr(pipeline,"fetch_research_backtest",lambda *a,**k:dict(research))
    # Synthetic transport evidence stays inside the fixture. Never invoke a browser.
    from scripts.joinquant_sync import trial, research_cloud
    from scripts.research import deployment
    from copy import deepcopy
    # Reconstruct once from the copied project. Every receipt, alias and file
    # is still checked by the real archive operation on each attempt.
    render = deployment.archived_form
    form_inputs = (prepared["source"], json.dumps(prepared["scenario"]), prepared["token"])
    rendered = render(prepared["source"], prepared["scenario"], prepared["token"])
    assert rendered == prepared["form"]
    def archived_form(source, scenario, token):
        if (source, json.dumps(scenario), token) == form_inputs:
            return deepcopy(rendered)
        return render(source, scenario, token)
    monkeypatch.setattr(deployment, "archived_form", archived_form)
    from types import SimpleNamespace
    obj = trial.Trial(plan.parent)
    obj.name, obj.token, obj.shared = target["name"], prepared["token"], True
    obj.form, obj.path = prepared["form"], prepared["token"]+".jsonl"
    obj.writer = trial.detect_attribution_writer(obj.form["code"])
    obj.short_path = obj.writer["shared"].get("JQ_COMPILE_LOG")
    obj.save("submit-intent.json",dict(strategy=obj.name,
        binding=trial.fingerprint([obj.name,obj.token,prepared["account"]])))
    target.update(created_at="2026-12-30 05:42:49", aliases=[prepared["token"][4:]])
    page = SimpleNamespace(locator=lambda _:SimpleNamespace(first=SimpleNamespace(inner_text=lambda:"row")))
    monkeypatch.setattr(trial,"discover_history_targets",lambda *a:[dict(target)])
    monkeypatch.setattr(trial,"read_backtest_source",lambda *a:(browser["code"],None))
    monkeypatch.setattr(research_cloud,"fetch_research_backtest",lambda *a,**kw:dict(research,export_path="offline"))
    monkeypatch.setattr(trial.Trial,"account",lambda *a,**kw:0)
    receipt = target["detail_url"]
    sha=digest(browser["code"].strip())
    if tier == 1:
        obj.save("receipt.json",dict(url=receipt,binding=digest(json.dumps([receipt,obj.token,sha]))))
    with monkeypatch.context() as patch:
        patch.setattr(trial,"discover_history_targets",lambda *a:[dict(target),dict(target,page_ordinal="2")])
        with pytest.raises(ValueError, match="unconfirmed_history"):
            obj.history(page,"collect")
    obj.history(page,"status")
    target.update(detail_url=receipt.split("=")[0]+"="+"a"*32,aliases=["a"*32])
    if tier == 2:
        # A previous interruption after requesting collection must never submit again.
        obj.save("collect-intent.json", {})
        with pytest.raises(ValueError, match="partial_collection"):
            obj.history(page,"collect")
        assert not plan.with_name("execution.json").exists()
        plan.with_name("collect-intent.json").unlink()  # reset the isolated failure fixture
    obj.history(page,"collect")
    path=plan.with_name("execution.json")
    proof=json.loads(path.read_bytes())
    assert proof["receipt"] == (receipt if tier == 1 else target["detail_url"])
    assert proof["history"]["created_at"] == target["created_at"]
    if tier == 2:
        # A second collection resumes the same execution without submitting again.
        obj.history(page, "collect")
        assert json.loads(path.read_bytes()) == proof
        return
    target.update(detail_url=receipt.split("=")[0]+"="+"b"*32,aliases=["b"*32])
    obj.history(page,"collect")
    with pytest.raises(ValueError):
        deployment.archive_target(proof,dict(target,created_at="other"),browser["code"])
    with pytest.raises(pipeline.IntegrityError):
        pipeline.sync_selected_backtest(None,root,target["name"],"1")
    assert not folder.exists()
    offline=dict(target,detail_url=target["detail_url"].split("=")[0]+"=offline")
    fake=dict(proof,receipt=offline["detail_url"],receipt_binding=digest(json.dumps([offline["detail_url"],proof["token"],sha])))
    from scripts.research.deployment import archive_target
    with pytest.raises(ValueError):
        archive_target(fake,offline,browser["code"])
    result=pipeline.sync_selected_backtest(None,root,target["name"],proof["receipt"],execution=path)
    target.update(detail_url=receipt.split("=")[0]+"="+"c"*32,aliases=["c"*32])
    assert result["status"]=="committed", [(k,v["status"],v.get("evidence")) for k,v in result["manifest"]["datasets"].items() if v["status"]!="complete"]
    saved_manifest = (folder/"manifest.json").read_bytes()
    wrong_time = json.loads(saved_manifest)
    wrong_time["source"]["created_at"] = "2026-12-30 05:42:50"
    (folder/"manifest.json").write_bytes(json.dumps(wrong_time).encode())
    with pytest.raises(pipeline.IntegrityError, match="existing project archive"):
        pipeline.sync_selected_backtest(None,root,target["name"],"1",execution=path)
    with monkeypatch.context() as patch:
        partial_doc = dict(json.loads(saved_manifest), gate={"status":"fail"})
        (folder/"manifest.json").write_bytes(json.dumps(partial_doc).encode())
        patch.setattr(pipeline,"_load_existing_for_sync",lambda *_:(partial_doc,False))
        with pytest.raises(pipeline.IntegrityError, match="incomplete existing project archive"):
            pipeline.sync_selected_backtest(None,root,target["name"],"1",execution=path)
        assert json.loads((folder/"manifest.json").read_bytes()) == partial_doc
    (folder/"manifest.json").write_bytes(saved_manifest)
    repeat = pipeline.sync_selected_backtest(None,root,target["name"],"1",execution=path)
    assert repeat["status"]=="unchanged"
    assert (folder/"manifest.json").read_bytes() == saved_manifest
    assert "c"*32 in (root/".local"/"joinquant-sync"/"observations"/folder.name/"aliases.jsonl").read_text()
    links=root/".local"/"joinquant-sync"/"observations"/folder.name/"aliases.jsonl"
    if variants:
        observed=links.read_bytes()
        assert pipeline.sync_selected_backtest(None,root,target["name"],proof["receipt"],execution=path)["status"]=="unchanged"
        assert links.read_bytes()==observed
    # The previous receipt must still resolve after another run becomes row one.
    newer = dict(target, created_at="2026-12-31 05:42:49", aliases=["e"*32],
                 detail_url=receipt.split("=")[0]+"="+"e"*32)
    target.update(page_ordinal="2")
    monkeypatch.setattr(pipeline,"discover_history_targets",lambda *a:[dict(newer),dict(target)])
    with pytest.raises(pipeline.IntegrityError):
        pipeline.sync_selected_backtest(None,root,target["name"],"1",execution=path)
    assert pipeline.sync_selected_backtest(None,root,target["name"],proof["receipt"],execution=path)["status"]=="unchanged"
    assert (folder/"manifest.json").read_bytes() == saved_manifest
    assert result["strategy_id"]=="strategy-004" and result["backtest_id"]==folder.name
    if variants:
        # A retired observation must still protect this execution, even when today's
        # detail is already frozen in the original manifest and adds no new aliases.
        target.update(detail_url=receipt.split("=")[0]+"="+"b"*32,aliases=["b"*32])
        newer.update(detail_url=receipt.split("=")[0]+"="+"c"*32,aliases=["c"*32])
        with pytest.raises(pipeline.IntegrityError,match="alias"):
            pipeline.sync_selected_backtest(None,root,target["name"],proof["receipt"],execution=path)
        assert links.read_bytes()==observed and (folder/"manifest.json").read_bytes()==saved_manifest
        target.update(detail_url=receipt.split("=")[0]+"="+"c"*32,aliases=["c"*32])
        newer.update(detail_url=receipt.split("=")[0]+"="+"e"*32,aliases=["e"*32])
    # Resume a pending run locally. A missing creation receipt cannot release the slot.
    with monkeypatch.context() as patch:
        patch.setenv("LOCALAPPDATA",str(root/"device"))
        key=trial.fingerprint([proof["history"]["account"],"strategy-004"])
        slot=root/"device"/"QuantResearchLab"/"joinquant-fixed"/key
        slot.mkdir(parents=True)
        previous=dict(target,created_at="2026-12-29 05:42:49",aliases=["d"*32],
                      detail_url=receipt.split("=")[0]+"="+"d"*32)
        state=dict(name=obj.name,anchor=proof,pending=obj.token,history=[previous])
        (slot/"state.json").write_text(json.dumps(state))
        obj.save("binding.json",dict(name=obj.name,fixed=key,identity=trial.fingerprint([obj.token,obj.name])))
        obj.save("submitted-history.json",[previous,dict(target,page_ordinal="1")])
        owner=dict(token=obj.token,slot=key,path=obj.path,space="b"*64,file=dict(ino=2,dev=1,ctime=1,size=0))
        obj.save("ownership.json",owner)
        plan.with_name("submit-intent.json").write_text(json.dumps(dict(strategy=obj.name,
            binding=obj.submission_binding(),slot=key,owner=trial.fingerprint(owner),before=[previous],count=1)))
        (slot/(obj.token+".submit.json")).write_bytes(plan.with_name("submit-intent.json").read_bytes())
        (slot/(obj.token+".receipt.json")).write_bytes(plan.with_name("receipt.json").read_bytes())
        finish=("backtest","finish","--run","matching","--target",obj.name,"--repository",root)
        assert command(root,*finish,status=2)["stopped"]=="finish"
        assert json.loads((slot/"state.json").read_bytes())["pending"]==obj.token
        obj.save("creation-intent.json",dict(token=obj.token,path=obj.path,space=owner["space"]))
        conflict=dict(state,known_ids=["b"*32])
        (slot/"state.json").write_text(json.dumps(conflict))
        assert command(root,*finish,status=2)["reason"]=="receipt_mismatch"
        assert not plan.with_name("archived.json").exists()
        state.update(current_ids=["f"*32])
        (slot/"state.json").write_text(json.dumps(state))
        if variants:
            legacy=folder.parent/"500"/"manifest.json"
            legacy.parent.mkdir()
            legacy.write_text(json.dumps(dict(source=dict(url=receipt.split("=")[0]+"="+"c"*32,aliases=[]))))
            with pytest.raises(pipeline.IntegrityError,match="alias"):
                pipeline.sync_selected_backtest(None,root,target["name"],proof["receipt"],execution=path)
            assert command(root,*finish,status=2)["reason"]=="receipt_mismatch"
            assert json.loads((slot/"state.json").read_bytes())["pending"]==obj.token
            assert not plan.with_name("archived.json").exists()
            legacy.unlink()
        assert command(root,*finish)["archived"]
        assert "f"*32 in links.read_text()
        if variants:
            newer.update(detail_url=receipt.split("=")[0]+"="+"f"*32,aliases=["f"*32])
            with pytest.raises(pipeline.IntegrityError,match="alias"):
                pipeline.sync_selected_backtest(None,root,target["name"],proof["receipt"],execution=path)
        assert json.loads((slot/"state.json").read_bytes())["pending"] is None
        assert json.loads((slot/(obj.token+".json")).read_bytes())["archive"]["rows"]["results"]==2
    command(root,"verify","--object",folder)
    import gzip
    doc=json.loads((folder/"manifest.json").read_bytes())
    drift=json.loads(research["raw"])
    drift["orders"][0]["commission"] += .01
    (folder/"other.gz").write_bytes(gzip.compress(json.dumps(drift).encode()))
    doc["research_response"]["path"]="other.gz"
    with pytest.raises(ValueError,match="trial result changed"):
        deployment.verify_archived(proof,proof["scenario"],doc,folder)
    (folder/"other.gz").unlink()

    command(root,"deliver","--source",folder,"--execution",path,"--config",root/"matching.json",
            "--out",root/"package",entry=entry)
    if variants:
        for table in ("orders","audit_orders"):
            def page(offset,limit):
                return command(root,"query","--object",folder,"--dataset",table,"--offset",offset,"--limit",limit)
            first_two=page(0,2)
            assert len(first_two)==2 and first_two[0]!=first_two[1] and page(1,1)==first_two[1:]
    report=command(root,"parity","--cloud",folder,"--local",out,"--plan",plan,
                   "--out",root/"difference",entry="analyze_quant_robustness.py")

    assert report["comparison"]["first"]["day"]==START
    assert report["comparison"]["offline"]
    assert report["comparison"]["platform_verified"] == (tier == 1)
    assert not report["comparison"]["consistent"]
    assert any(x["field"] == "platform.cash" for x in json.loads((root/"difference").read_bytes())["normalized"])
    differences=json.loads((root/"difference").read_bytes())["differences"]
    assert [v["field"].split(".")[-1] for v in differences if v["field"].startswith("platform.")]==([] if tier==1 else ["price"])
    assert report["comparison"]["first"]["field"].startswith("orders")
    if not variants:
        return
    # Keep the successful command above. Exercise each broken input against
    # the same installed action without restarting the interpreter every time.
    from scripts.research.parity import parity_action
    def failed(name, *, use_plan=False):
        args = SimpleNamespace(cloud=folder, local=out, out=root/name,
                               execution=None if use_plan else path, plan=plan if use_plan else None,
                               cloud_report=None, local_report=None, cloud_sha256=None,
                               local_sha256=None, market=None)
        with monkeypatch.context() as patch:
            patch.setenv("QUANT_PROJECT_ROOT", str(root))
            patch.chdir(root)
            with pytest.raises(ValueError):
                parity_action(args)
        return json.loads(args.out.read_bytes())["first"]
    prepared["study"]="wrong"
    plan.write_bytes(json.dumps(prepared).encode())
    assert failed("wrong", use_plan=True)["reason"]=="wrong run"
    path.write_bytes(json.dumps(dict(proof,ordinal="2")).encode())
    wrong=failed("ordinal")
    assert (wrong["field"],wrong["expected"],wrong["actual"])==("source.page_ordinal","2","1")
    path.write_bytes(json.dumps(proof).encode())
    path.write_bytes(json.dumps(dict(proof,receipt=target["detail_url"]+"0")).encode())
    assert failed("receipt")["field"]=="source.url"
    path.write_bytes(json.dumps(proof).encode())
    raw=folder/"manifest.json"
    original=raw.read_bytes()
    doc=json.loads(original)
    doc["datasets"]["orders"]["pagination"]["terminal"]=False
    raw.write_bytes(json.dumps(doc).encode())
    missing=failed("missing")
    assert missing["field"]=="orders.pagination.terminal" and missing["expected"] and not missing["actual"]
    assert missing["day"] is None and missing["date_reason"]
    doc=json.loads(original)
    normal=doc["datasets"]["normal_log"]
    if tier==1:
        normal["pagination"]["pages"]=2
    else:
        for i,item in enumerate(normal["files"]):
            if item["format"]=="json.gz":
                normal["files"][i]=pipeline._gzip_record(b"[]",folder/"raw/normal-log-pages-test.json.gz",folder,"json.gz")
    raw.write_bytes(json.dumps(doc).encode())
    pages=failed("pages")
    assert (pages["field"],pages["expected"],pages["actual"])==("normal_log.pagination.pages",3-tier,2-tier),pages
    assert pages["day"] is None and pages["date_reason"]
    raw.write_bytes(original)
    # Separate evidence with unchanged row count and a missing session.
    good=folder
    folder=root/"gap"/good.relative_to(root)
    shutil.copytree(good,folder,ignore=shutil.ignore_patterns(
        "research-response-*.json.gz",*(n+suffix for suffix in (".parquet",".json.gz") for n in (
            "orders","positions","balances","results","records","risk","period_risks"))))
    doc=json.loads(original)
    bundle=json.loads(research["raw"])
    if tier==1:
        bundle["results"][1]["time"]="2023-12-29 15:01:00"
    else:
        bundle["results"].pop()
    pipeline._stage_structured(folder,bundle,doc["datasets"])
    doc["research_response"],_=pipeline._stage_research_response(
        folder,dict(raw=json.dumps(bundle).encode()),doc["datasets"])
    doc["research_lineage"]=[doc["research_response"]]
    (folder/"manifest.json").write_bytes(json.dumps(doc).encode())
    gap=failed("dates")
    assert gap["day"]==START and gap["field"]=="balances/results.time",gap["reason"]
    assert gap["expected"]==START and gap["actual"] is None
    folder=good
    data=next((folder/"raw").glob("attribution-log-*.jsonl.gz"))
    data.write_bytes(data.read_bytes()[:-7])
    command(root,"query","--object",folder,"--dataset","audit_events",status=3)
    broken=failed("broken")
    assert data.name in broken["field"] and broken["expected"]!=broken["actual"]
