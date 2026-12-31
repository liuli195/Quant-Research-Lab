"""Run the delivered strategy in an offline host. No account or network."""
import datetime as dt
import runpy
from types import SimpleNamespace as NS

import pandas as pd
import pytest

pytestmark = pytest.mark.real


class Host:
    def __init__(self, repo_root, monkeypatch):
        root = repo_root / "joinquant/strategies/strategy-004/research"
        monkeypatch.syspath_prepend(str(root))
        monkeypatch.syspath_prepend(str(repo_root/"joinquant/libraries"))
        self.files = {}
        self.orders = {}
        self.logs = []
        self.callbacks = {}
        self.g = NS()
        self.context = NS(run_params=NS(type="sim_trade"))
        self.dates = pd.bdate_range(end="2025-12-31", periods=138).append(
            pd.bdate_range("2026-01-05", periods=160))
        self.api = dict(g=self.g, set_option=lambda *a: None, run_daily=self.schedule,
                        get_all_trade_days=lambda: self.dates.date, get_price=self.prices,
                        get_current_data=self.current, order=self.order, get_orders=lambda: self.orders,
                        log=NS(info=self.logs.append, warning=self.logs.append),
                        set_order_cost=lambda *a, **kw: None, OrderCost=dict,
                        set_slippage=lambda *a, **kw: None, PriceRelatedSlippage=float)
        self.app = runpy.run_path(str(root/"m09_joinquant.py"), init_globals=self.api)
        import uuid
        key = "jq93"+uuid.uuid4().hex
        compile_path = "jq93"+uuid.uuid4().hex+".jsonl"
        self.files = {key+".jsonl":"",key+"live.jsonl":"",compile_path:""}
        def write(path,text,append):
            assert append
            self.files[path] += text
        self.app["initialize"].__globals__.update(JQ_AUTO_AUDIT_PATH=key+".jsonl", JQ_COMPILE_LOG=compile_path,
            JQ_LIVE_LOG=key+"live.jsonl", JQ_LIVE_OWNER="offline", read_file=self.files.__getitem__,
            write_file=write)
        # Account/calendar component fixtures have neither a platform cash ledger
        # nor native tables. Full decision checks use Platform and actual products.
        env=self.app["initialize"].__globals__
        def component_events(day):
            # Component cases supply their own splits and dividends before prepare.
            self.g.event_inputs=(env["DIVIDENDS"],env["SPLIT_ANNOUNCEMENTS"])
            self.g.effective_splits=env["SPLITS"]
            return []
        env.update(decide_events=component_events,check_clock=lambda *args:None,
                   verify_decision=lambda context:None,save_decision=lambda:None,
                   recheck_conflict=lambda day,code:None,compare_equity=lambda *a:None)
        self.codes = self.app["m09"].SYMBOLS
        self.frame = pd.DataFrame([dict(time=d, code=s, open=10., close=10., pre_close=10.,
                                        paused=0, high_limit=11., low_limit=9.)
                                   for d in self.dates for s in self.codes])
        self.app["initialize"].__globals__["enable_profile"]=lambda:pytest.fail("simulation profiling")
        self.start_experiment()

    def start_experiment(self):
        # A different scenario starts with fresh platform state. A restart keeps g.
        env=self.app["initialize"].__globals__
        vars(self.g).clear()
        self.app["initialize"](self.context)
        self.g.event_inputs=(env["DIVIDENDS"],env["SPLIT_ANNOUNCEMENTS"])
        self.g.equity_ready=None
        self.g.table_seal=env["table_version"]()

    def prepare(self, start):
        day = max(d for d in self.g.calendar if d < start)
        self.call(day,"open")
        self.call(day,"15:30")
        assert not self.orders

    def schedule(self, callback, time, **kwargs):
        self.callbacks[time] = callback

    def prices(self, symbols, start_date, end_date, **kwargs):
        assert pd.Timestamp(end_date) <= pd.Timestamp(self.context.current_dt.date())
        return self.frame[self.frame.time.between(str(start_date), str(end_date))]

    def current(self):
        rows = self.frame[self.frame.time == pd.Timestamp(self.context.current_dt.date())]
        return {r.code: NS(day_open=r.open, pre_close=getattr(r, "pre_close", None), high_limit=r.high_limit,
                           low_limit=r.low_limit, paused=r.paused) for r in rows.itertuples()}

    def order(self, symbol, qty):
        result = NS(order_id=len(self.orders)+1, filled=abs(qty), price=self.current()[symbol].day_open,
                    amount=abs(qty), status="filled")
        self.orders[result.order_id] = result
        return result

    def call(self, day, time):
        self.callbacks[time].__globals__["SESSION_RELEASES"] = getattr(self, "releases", [
            dict(known_at="2000-01-01T00:00",source="fixture",through=self.g.calendar[-1],
                 days=self.g.calendar)])
        self.context.current_dt = dt.datetime.combine(pd.Timestamp(day).date(),
            dt.time(9,30) if time == "open" else dt.time.fromisoformat(time))
        if not self.g.audit_count and not getattr(self.g,"activation",None):
            self.callbacks[time].__globals__["JQ_ORIGINAL_START"] = day
        self.callbacks[time].__globals__["wall_time"] = lambda: getattr(self,"clock",day+"T15:40")
        self.callbacks[time](self.context)


def test_net_performance_archive():
    import json
    from scripts.joinquant_sync.shared_log import restore_daily

    # 100 -> 102, interest 1, draw 50, then +2%. Flat day only settles debt.
    def read(version, first_value, repeat=False, update=None):
        cfg = dict(universe=["x"], parameters=dict(Own=100))
        lines = [dict(event="run_start", schema=version, config_json=json.dumps(cfg))]
        for i, day in enumerate(("2025-12-31", "2026-01-05")):
            if repeat:
                day = "2025-12-31"
            def event(seq, kind, payload):
                return json.dumps(dict(event=kind, sequence=seq, version=version,
                                       simulated=day, payload=payload))+"\n"
            cash = 104.04 if i else 155.04
            book = dict(assets=cash, equity=104.04, debt=0 if i else 50, cash=[cash],
                        interest=[0,1], positions=[[0]], pending=0, opening_assets=155.04 if i else 102,
                        protection_value=1.0404)
            if version=="M09/5":
                book.update(gross_value=1.0404,gross_annualized=None,net_annualized=None,annualized_gap_pp=None)
                if update:
                    update(book)
            if first_value is not None:
                book["performance_value"] = 1.0302 if i else first_value
            close = dict(account=book, day=day, quotes=[[0,0,0]], requests=[], outcomes=[], orders=[])
            data = "" if i else event(0,"prepare",{})
            data += event(1+2*i,"open",{}) + event(2+2*i,"close",close)
            lines.append(dict(event="day", current_dt=day, data=data))
        return restore_daily(("\n".join(map(json.dumps, lines))+"\n").encode(), active=True)

    assert read("M09/5",1.0302)["results"][0]["gross_value"]==1.0404
    for change in (lambda b:b.update(equity=float("nan")),lambda b:b.update(debt=-1),
                   lambda b:b.pop("net_annualized"),lambda b:b.update(gross_value=1.04),
                   lambda b:b.update(annualized_gap_pp=0.),lambda b:b.update(gross_annualized=.3)):
        with pytest.raises(ValueError):
            read("M09/5",1.0302,update=change)
    assert [d["returns"] for d in read("M09/4",1.0302)["results"]] == pytest.approx([.0302,.0302])
    assert read("M09/3",None)["results"][0]["returns"] == pytest.approx(.0404)
    for version, basis in (("M09/3","own_equity"), ("M09/4","total_after_interest")):
        tables = read(version,1.0302)
        for key in ("balances","results"):
            assert tables[key][0]["return_basis"] == basis
            assert tables[key][0]["schema"] == version
    with pytest.raises(ValueError, match="duplicate"):
        read("M09/4",1.0302,True)
    for bad in (1.04, None):
        with pytest.raises(ValueError):
            read("M09/4",bad)


def test_delayed_week(repo_root, monkeypatch):
    host = Host(repo_root, monkeypatch)
    host.prepare("2025-12-30")
    for day in ("2025-12-30", "2025-12-31", "2026-01-05"):
        host.call(day, "open")
        count = len(host.orders)
        host.call(day, "open")
        assert count == len(host.orders) > 0
        host.call(day, "15:30")
        host.call(day, "15:30")
        if day.endswith("31"):
            assert host.g.next_day == "2026-01-05" and host.g.weekly is not None
    assert host.g.last_row["day"] == "2026-01-05"
    assert len(host.orders) == count


def test_same_week_stop_and_missing_bar(repo_root, monkeypatch):
    host = Host(repo_root, monkeypatch)
    host.prepare("2025-12-30")
    host.frame.loc[host.frame.time == "2025-12-30", "close"] = 9
    host.frame.loc[host.frame.time == "2025-12-31", ["pre_close","open","close"]] = 9
    host.call("2025-12-30","open")
    host.call("2025-12-30","15:30")
    assert host.g.last_row["account"]["action"] == "exit"
    host.call("2025-12-31","open")
    host.call("2025-12-31","15:30")
    assert host.g.last_row["account"]["action"] == "exit"  # lower limit
    assert host.g.plan["blocked"] == list(range(6))
    host.frame.loc[host.frame.time == "2026-01-05", "pre_close"] = 9
    host.call("2026-01-05","open")
    host.call("2026-01-05","15:30")
    assert host.g.last_row["account"]["action"] == "flat"
    assert all(x["qty"] < 0 for x in host.g.last_row["orders"])
    with pytest.raises(ValueError, match="expired"):
        host.call("2026-01-07","open")
    host.frame.loc[host.frame.time == "2026-01-06", "close"] = None
    host.call("2026-01-06","open")
    with pytest.raises(ValueError, match="incomplete"):
        host.call("2026-01-06","15:30")


def test_retry_corrected_reference(repo_root, monkeypatch):
    h = Host(repo_root, monkeypatch)
    h.prepare("2025-12-30")
    h.call("2025-12-30", "open")
    n = len(h.g.index.closes)
    today = h.frame.time == "2025-12-30"
    h.frame.loc[today, "pre_close"] = 8
    with pytest.raises(ValueError, match="unverified"):
        h.call("2025-12-30","15:30")
    h.frame.loc[today, "pre_close"] = 10
    h.call("2025-12-30","15:30")
    assert len(h.g.index.closes) == n+1


def test_rejected_sale(repo_root, monkeypatch):
    h = Host(repo_root, monkeypatch)
    h.prepare("2025-12-31")
    h.call("2025-12-31","open")
    h.call("2025-12-31","15:30")
    h.frame.loc[(h.frame.time == "2026-01-05") & (h.frame.code == h.codes[0]),"open"] = 40
    attempts = []

    def reject(symbol, qty):
        attempts.append(qty)
        return None

    h.callbacks["open"].__globals__["order"] = reject
    h.call("2026-01-05","open")
    assert attempts and max(attempts) < 0


@pytest.mark.parametrize("live", [True, False])
def test_notice(repo_root, monkeypatch, live):
    h = Host(repo_root, monkeypatch)
    h.context.run_params.type = "sim_trade" if live else "full_backtest"
    h.prepare("2025-12-30")
    sent = []
    api = h.callbacks["open"].__globals__
    api["NOTIFY"] = True
    api["FeishuRelayTools"] = NS(report_signal_plan=lambda p: sent.append(p) or len(sent) > 1)
    h.context.run_params.type = "sim_trade" if live else "full_backtest"
    h.frame.loc[h.frame.time == "2025-12-30", "close"] = 9.
    h.call("2025-12-30","open")
    h.call("2025-12-30","15:30")
    h.call("2025-12-30","15:40")
    h.call("2025-12-30","15:30")
    assert h.g.last_row["preview"]["reason"] == "exit"
    if not live:
        assert not sent
        return
    ids = [m["batch_id"] for m in sent]
    assert all(key.startswith(h.g.audit_path+"/") for key in ids)
    assert len(ids) == 3 and len(set(ids)) == 2
    assert any("勿重复" in m["text"] for m in sent)
    plan = next(m for m in sent if m["phase"] == "plan")
    assert all(key in plan["text"] for key in ("信用", "普通", "目标", "元", "0.00%", "卖券还款"))
    assert "2025-12-31" == plan["trade_date"]
    assert len(plan["holdings"]) == 6
    assert any("notice" in x for x in h.logs)

    h.frame.loc[h.frame.time == "2025-12-31", ["pre_close","open","close"]] = 9
    h.call("2025-12-31","open")
    h.call("2025-12-31","15:30")
    receipt = next(m for m in sent if m["phase"]=="receipt" and m["trade_date"]=="2025-12-31")
    assert receipt["signal_date"] == "2025-12-30"
    assert receipt["plan_id"] == plan["batch_id"]
    assert "未完成" in receipt["text"] and "剩余" in receipt["text"]


@pytest.mark.parametrize("extra, expected", [(0,False), (.001,True)])
def test_ten_point_boundary(repo_root, monkeypatch, extra, expected):
    host = Host(repo_root, monkeypatch)
    host.prepare("2025-12-31")
    host.call("2025-12-31","open")
    host.call("2025-12-31","15:30")
    # One asset goes from 1/6 to 13/60 of the index, the other five lose 5pp together.
    mask = (host.frame.time == "2026-01-05") & (host.frame.code == host.codes[0])
    host.frame.loc[mask,"open"] = 10*65/47 + extra
    host.call("2026-01-05","open")
    host.call("2026-01-05","15:30")
    assert host.g.last_row["traded"] is expected


def test_restart_and_partial_receipt(repo_root, monkeypatch):
    import pickle
    host = Host(repo_root, monkeypatch)
    host.prepare("2025-12-30")
    host.call("2025-12-30","open")
    api = host.callbacks["open"].__globals__
    host.g = api["g"] = pickle.loads(pickle.dumps(host.g))
    count = len(host.orders)
    host.call("2025-12-30","open")
    assert len(host.orders) == count
    host.orders[1].filled -= 100
    host.call("2025-12-30","15:30")
    assert host.g.last_row["rejected"]
    assert any("剩余100股/份" in line for line in host.logs)
    host.g = api["g"] = pickle.loads(pickle.dumps(host.g))
    host.call("2025-12-30","15:30")
    assert len(host.orders) == count


def test_preflight(repo_root, monkeypatch):
    h = Host(repo_root,monkeypatch)
    sent = []
    api = h.callbacks["open"].__globals__
    api.update(NOTIFY=True, FeishuRelayTools=NS(report_signal_plan=lambda m: sent.append(m) or True))
    h.call("2025-12-29","open")
    assert not h.orders
    h.call("2025-12-29","15:30")
    assert h.g.book.last is None and len(sent)==1
    assert sent[0]["trade_date"]=="2025-12-30" and "%" in sent[0]["text"]
    h.call("2025-12-30","open")
    assert h.orders
    h.call("2025-12-30","15:30")
    assert sent[-1]["plan_id"]==sent[0]["batch_id"]
    assert "融资余额" in sent[-1]["text"] and "直接还本" in sent[-1]["text"]
    assert h.g.book.interest[1]==0


def test_platform_capacity_and_expiry(repo_root,monkeypatch):
    host = Host(repo_root,monkeypatch)
    api = host.callbacks["open"].__globals__
    api.update(NOTIFY=True,FeishuRelayTools=NS(report_signal_plan=lambda m:False))
    host.prepare("2025-12-30")
    api["get_orders"] = lambda: pytest.fail("no platform orders")
    host.context.portfolio = NS(available_cash=1.)
    host.call("2025-12-30","open")
    assert not host.orders
    host.call("2025-12-30","15:30")
    assert any("平台资金不足" in x for x in host.logs)
    assert any("过期计划" in x for x in host.logs)


@pytest.mark.parametrize("case, expected", [
    ("regular",519000), ("monthly",519000), ("no_fee_cash",40000), ("partial_fee",75500), ("frozen",0), ("warning",0),
    ("reserved",0), ("exhausted",0), ("maturing",0), ("overdue",0), ("margin",0),
])
def test_monthly_credit(repo_root, monkeypatch, case, expected):
    host = Host(repo_root, monkeypatch)
    host.prepare("2025-12-30")
    book = host.g.book
    book.cash = [0., 0.]
    book.pos[1][1] = 100000
    maturity = {"maturing":"2025-12-31","overdue":"2025-12-29"}.get(case,"2026-04-30")
    book.loans = [[1,200000.,20000,maturity,0.,"2025-10-30"]]
    book.interest[1] = 1000.
    book.due[1] = 0. if case=="regular" else 1000.
    if case=="frozen":
        book.frozen = True
    if case=="warning":
        book.cfg.Warning = 5.
    if case=="reserved":
        book.reserved = 519000.
    if case=="exhausted":
        book.ceiling = 200000.
    if case=="margin":
        book.pos[1][1] = 40000
    host.g.weekly = None
    if case=="partial_fee":
        book.cash[1] = 5.
        book.due[1] = 0.
    if case in ("no_fee_cash","partial_fee"):
        book.ceiling = 275500. if case=="partial_fee" else 240000.
        host.g.weekly = [0.,1.,0.,0.,0.,0.]
    host.call("2025-12-30","open")
    if case in ("no_fee_cash","partial_fee"):
        assert host.g.plan["reason"]=="invest" and host.g.plan["funding_gap"]
        assert [x.filled for x in host.orders.values()] == ([4900] if case=="partial_fee" else [])
        host.call("2025-12-30","15:30")
        from scripts.joinquant_sync.shared_log import restore_daily
        records = restore_daily(host.files[host.g.audit_path].encode(), active=True)["events"]
        opening_event = next(e for e in records if e["event"] == "open")
        assert opening_event["payload"]["plan"]["fee_cash_shortage"]
    opening = host.g.plan["opening"]
    # 80,000 unfinanced units at 10, haircut 90%, less 200,000 and 1,000.
    assert opening["capacity"] == pytest.approx(expected)
    assert opening["paid"][1] == 0
    if case in ("regular","monthly"):
        assert not host.orders
        assert opening["debt"] == 200000.


def check_budget(case, plan):
    # The old 24-step bisection stopped inside the selected lot interval.
    # Keep its orders and target lots, and now require the very top of it.
    import math

    def lots(amount):
        from decimal import Decimal
        # Exact decimal inputs, independent of binary multiply/divide order.
        return [int((Decimal(str(amount))*Decimal(str(w))/Decimal(str(p))-q)/100) for w,p,q in
                zip(case["target"],case["prices"],case["positions"][1],strict=True)]

    chosen = plan["budget"]
    assert chosen >= case["budget"]
    assert lots(chosen) == lots(case["budget"])
    assert lots(math.nextafter(chosen,math.inf)) != lots(chosen)
    assert plan["reduced_by"] == plan["original_budget"]-chosen


def test_maturity_orders(repo_root, monkeypatch):
    """Six isolated opening snapshots from the two archived runs, no full backtest."""
    import json
    import time
    from pathlib import Path
    cases = json.loads((Path(__file__).parent / "fixtures/m09_slow_days.json").read_text())
    for case in cases:
        host = Host(repo_root, monkeypatch)
        day = case["day"]
        host.g.prepared = "prior"
        host.g.previous_day, host.g.next_day = "prior", day
        host.g.weekly = case["target"]
        book = host.g.book
        book.calendar = tuple(pd.bdate_range(day, periods=280).strftime("%Y-%m-%d"))
        book.cash = [0., 0.]
        book.pos, book.loans = case["positions"], case["contracts"]
        book.interest, book.paid, book.due = case["interest"], case["paid"], case["due"]
        book.ceiling = case["cap"]
        host.frame = pd.DataFrame([dict(time=pd.Timestamp(day), code=s, open=p,
            paused=0, high_limit=p*1.1, low_limit=p*.9) for s,p in zip(host.codes,case["prices"])])
        start = time.perf_counter()
        host.call(day, "open")
        elapsed = time.perf_counter()-start
        print(day, case["cap"], elapsed)
        assert all(x["owner"]==1 for x in host.g.plan["orders"])
        assert [[x["j"], x["qty"], x["method"]] for x in host.g.plan["orders"]] == case["orders"]
        check_budget(case,host.g.plan)
        assert elapsed < 2  # broad regression guard, not the production target


@pytest.mark.parametrize("mandatory", [True,False])
def test_bill_precedes_partial_same_security_repayment(repo_root, monkeypatch,mandatory):
    m = Host(repo_root, monkeypatch).app["m09"]
    book = m.Accounts(calendar=("2025-01-02","2025-01-03","2025-01-06","2025-07-02"))
    book.begin("2025-01-02", [])
    book.cash = [0.,0.]
    book.pos[1][:3] = [500,100,100]
    book.loans = [[1,1000. if mandatory else 993.5,100,"2025-07-02",0.,"2025-01-02"]]
    book.interest[1] = book.due[1] = 15.
    prices = [9.76,10.,10.,10.,10.,10.]
    book.open(prices)
    bars = [[p,p,False,11.,9.] for p in prices]
    book.weights = [5856/7856,1000/7856,1000/7856,0,0,0]
    if mandatory:
        # Principal alone must exceed the 979.50 left after the bill.
        prices[0] = 9.80
        bars[0][:2] = [9.80,9.80]
        book.open(prices)
        book.weights = [5880/6880,1000/6880,0,0,0,0]
    orders,_,ok = m.attempt(book,bars,None,targets=[1,0,-int(mandatory),0,0,0])
    assert ok and [x["qty"] for x in orders] == [-100,-100,100,100]+([] if mandatory else [100])
    for order in orders:
        book.fill(order)
    assert book.paid[1] == 15.
    assert book.loans[0][1] == pytest.approx(20.5 if mandatory else 14.)
    assert book.cash[1] == pytest.approx(4.01 if mandatory else 3.012)


def test_bill_can_be_cleared_without_full_same_symbol_repayment(repo_root, monkeypatch):
    m = Host(repo_root, monkeypatch).app["m09"]
    book = m.Accounts(calendar=("2025-01-02","2025-01-03","2025-01-06","2025-07-02"))
    book.begin("2025-01-02", [])
    book.cash = [0.,0.]
    book.pos[1][:3] = [10000,2000,200]
    book.loans = [[1,19950.,2000,"2025-07-02",0.,"2025-01-02"]]
    book.interest[1] = book.due[1] = 299.25
    prices = [18.,10.,10.,10.,10.,10.]
    book.open(prices)
    bars = [[p,p,False,p*1.1,p*.9] for p in prices]
    book.weights = [181800/203800,20000/203800,2000/203800,0,0,0]
    orders,_,ok = m.attempt(book,bars,None,targets=[1,0,0,0,0,0])
    assert ok and [x["qty"] for x in orders] == [-100,-200,100,100,200]
    for order in orders:
        book.fill(order)
    assert book.paid[1] == 299.25
    assert book.loans[0][1] == pytest.approx(19254.75)
    assert book.cash[1] == pytest.approx(178.10)


def test_lot_rounding(repo_root, monkeypatch):
    host = Host(repo_root, monkeypatch)
    m09 = host.app["m09"]
    cfg = m09.Settings({"parameters": dict(Commission=0, Minimum=0, Slippage=0)})
    book = m09.Accounts(cfg=cfg)
    book.cash = [0., 1100.]
    book.open([1.1]*6)
    orders = []
    m09.purchases(book, [1.1]*6, [1000]+[0]*5, orders)
    assert [x["qty"] for x in orders] == [1000]
    book.cash = [0.,1099.999999]
    orders=[]
    m09.purchases(book,[1.1]*6,[1000]+[0]*5,orders)
    assert orders[0]["qty"]==900


def test_archived_openings_local(repo_root, monkeypatch):
    """Seed both ledgers before one opening. No historical market access."""
    import json
    from pathlib import Path
    from copy import deepcopy
    import numpy as np
    monkeypatch.syspath_prepend(str(repo_root/"joinquant/strategies/strategy-002/guard"))
    monkeypatch.syspath_prepend(str(repo_root/"joinquant/strategies/strategy-004/research"))
    from scripts.research.local_quant_research.vectorbt_runtime import vbt
    import m09_local
    import m09
    original = vbt.Portfolio.from_order_func
    accounts = m09.Accounts
    for case in json.loads((Path(__file__).parent / "fixtures/m09_slow_days.json").read_text()):
        day, prices = case["day"], case["prices"]
        calendar = tuple(pd.bdate_range(day, periods=280).strftime("%Y-%m-%d"))
        market = NS(calendar=calendar, claims=[], start=0, units=np.ones((1,6)),
                    prior=prices, first_split=[1.]*6,
                    bars=np.array([[[p,p,0,p*1.1,p*.9] for p in prices]]))
        def seed(ordinary, limits, cfg, dates):
            book = accounts(ordinary, limits, cfg, dates)
            book.cash = [0.,0.]
            book.pos, book.loans = deepcopy(case["positions"]), deepcopy(case["contracts"])
            book.interest, book.paid, book.due = case["interest"], case["paid"], case["due"]
            return book
        def balances(c):
            c.last_position[:12] = np.ravel(case["positions"])
            c.last_cash[0] = case["cap"]-sum(x[1] for x in case["contracts"])
            return ()
        def seeded(*args, **kwargs):
            return original(*args, pre_sim_func_nb=balances, fill_pos_record=False, **kwargs)
        monkeypatch.setattr(m09, "Accounts", seed)
        monkeypatch.setattr(vbt.Portfolio, "from_order_func", seeded)
        monkeypatch.setattr(m09_local, "selected_market",
                            lambda *_: (market,[dict(day=day,scheduled=case["target"])]))
        data = m09_local.run(dict(m09="accounts",snapshot="isolated",start=day,until=day,
                              scenario={"parameters":{"FacilityLimit":case["cap"]}},ordinary=None,limits={}))
        row = data["daily"][0]
        assert all(x["owner"]==1 for x in row["orders"])
        assert [[x["j"],x["qty"],x["method"]] for x in row["orders"]] == case["orders"]
        check_budget(case,row["plan"])


@pytest.mark.parametrize("bill", [0., 50.])
def test_conversion_at_credit_boundary(repo_root, monkeypatch, bill):
    # Five lots of collateral. Sell two for cash, buy one cash-only lot
    # and finance one new lot plus the two replacements. Only the last
    # financed order needs its fee and slippage left under the ceiling.
    m = Host(repo_root, monkeypatch).app["m09"]
    bars = [[10.,10.,False,11.,9.]]*6
    for cap, feasible in ((3007.49,False),(3007.51,True)):
        book = m.Accounts(limits={"broker":cap}, calendar=("2025-01-02","2025-01-03","2025-01-06","2025-07-02"))
        book.begin("2025-01-02", [])
        book.pos[1][2] = 500
        book.cash[1] = 0.
        book.interest[1] = book.due[1] = bill
        book.open([10.]*6)
        book.weights = [1/7,1/7,5/7,0,0,0]
        orders,_,ok = m.attempt(book,bars,None,targets=[1,1,0,0,0,0])
        assert ok == feasible
        if ok:
            assert [(o["j"],o["qty"]) for o in orders] == [(2,-200),(0,100),(1,100),(2,200)]
            for order in orders:
                book.fill(order)
            assert book.paid[1] == bill
            assert book.debt() == pytest.approx(3001.5)
            assert book.cash[1] == pytest.approx(978.5-bill)


def test_conversion_tie_and_infeasible(repo_root, monkeypatch):
    host = Host(repo_root, monkeypatch)
    m = host.app["m09"]
    bars = [[10.,10.,False,11.,9.]]*6
    for cap in (0, 100000):
        b = m.Accounts(limits={"broker":cap})
        b.begin("2025-01-02", [])
        b.pos[1][1:3] = [300,300]
        b.cash[1] = 100.
        b.open([10.]*6)
        b.weights = [1/7,3/7,3/7,0,0,0]
        orders,_,ok = m.attempt(b,bars,None,targets=[1,0,0,0,0,0])
        assert ok == bool(cap)
        if ok:
            assert orders[0]["j"] == 1 and orders[0]["qty"] == -100


def test_once_per_order_day(repo_root, monkeypatch):
    h = Host(repo_root, monkeypatch)
    h.prepare("2025-12-30")
    calls = []
    h.callbacks["open"].__globals__["get_orders"] = lambda: calls.append(1) or h.orders
    for day in ("2025-12-30", "2025-12-31"):
        h.call(day, "open")
        for o in h.orders.values():
            o.filled = 100 if o.order_id == 1 else 0
        calls.clear()
        h.call(day, "15:30")
        assert len(calls) == int(day == "2025-12-30")


def test_archive_replay(repo_root, monkeypatch):
    import json
    from scripts.joinquant_sync.archive import detect_attribution_writer
    h = Host(repo_root, monkeypatch)
    h.context.run_params.type = "full_backtest"
    h.prepare("2025-12-30")
    for day in ("2025-12-30","2025-12-31"):
        h.call(day,"open")
        h.call(day,"15:30")
    h.context.portfolio = NS(total_value=100., cash=12.)
    h.app["on_strategy_end"](h.context)
    from scripts.joinquant_sync.shared_log import replay
    raw = h.files[h.g.audit_path].encode()
    code = (repo_root/"joinquant/strategies/strategy-004/research/m09_joinquant.py").read_text(encoding="utf8")
    writer = detect_attribution_writer(code.replace("jq93UNSET.jsonl",h.g.audit_path).replace("jq93COMPILEUNSET.jsonl",h.app["initialize"].__globals__["JQ_COMPILE_LOG"]))
    tables = replay(raw, writer, "2025-12-29", day, dict(total_value=100.,cash=12.))
    assert len(tables["balances"]) == len(tables["results"]) == 2
    assert len(tables["orders"]) == len(h.orders)
    assert sum(x["amount"] for x in tables["positions"] if x["time"]==day)==sum(h.g.book.quantity())
    assert tables["balances"][-1]["equity"] == h.g.last_row["account"]["equity"]
    assert any(x["event"]=="notice" for x in tables["events"])
    from scripts.joinquant_sync.shared_log import restore_daily
    parts = [json.loads(line) for line in raw.splitlines()]
    for batch in parts[1:-1]:
        items=[json.loads(line) for line in batch["data"].splitlines()]
        for item in items:
            if item["event"]=="close" and item["payload"]["orders"]:
                item["payload"]["orders"][0]["qty"] *= -1
                break
        else:
            continue
        batch["data"]="".join(json.dumps(i)+"\n" for i in items)
        break
    with pytest.raises(ValueError,match="order mismatch"):
        restore_daily(("\n".join(map(json.dumps,parts))+"\n").encode())
    lines = raw.splitlines(keepends=True)
    for bad in (lines[:-1],lines[:1]+lines[2:],lines[:2]+lines[1:],lines[::-1]):
        with pytest.raises((ValueError,RuntimeError)):
            replay(b"".join(bad),writer,"2025-12-29",day,None)


def test_archive_limits(repo_root,monkeypatch):
    import json
    from scripts.joinquant_sync import shared_log
    from scripts.joinquant_sync.archive import detect_simulation_attribution_writer
    first = Host(repo_root,monkeypatch)
    first.prepare("2025-12-30")
    api = first.callbacks["open"].__globals__
    source = (repo_root/"joinquant/strategies/strategy-004/research/m09_joinquant.py").read_text(encoding="utf8")
    for name in ("JQ_AUTO_AUDIT_PATH","JQ_COMPILE_LOG","JQ_LIVE_LOG","JQ_LIVE_OWNER","JQ_ORIGINAL_START"):
        import re
        source = re.sub("^"+name+" = .*",name+" = "+repr(api[name]),source,flags=re.M)
    writer = detect_simulation_attribution_writer([dict(code=source,add_time="2025-12-29")],
        current_code=source, start_date="2025-12-29",owner="offline")
    assert shared_log.check_rows(first.files[first.g.audit_path].encode(),writer,"2025-12-29")=="2025-12-29"
    h = Host(repo_root,monkeypatch)
    h.context.run_params.type = "full_backtest"
    h.prepare("2025-12-30")
    assert h.g.audit_path != first.g.audit_path
    h.call("2025-12-30","open")
    for i in range(1001):
        h.app["audit_event"]("notice",h.context,dict(index=i,text="abc"*120))
    h.call("2025-12-30","15:30")
    h.context.portfolio = NS(total_value=100.,cash=0.)
    h.app["on_strategy_end"](h.context)
    raw = h.files[h.g.audit_path].encode()
    assert len(raw.splitlines())>4
    assert len(shared_log.restore_daily(raw)["events"])>1000
    bad = [json.loads(x) for x in raw.splitlines()]
    bad[2]["data"] = bad[2]["data"].split("\n",1)[1]
    with pytest.raises(ValueError):
        shared_log.restore_daily("".join(json.dumps(x)+"\n" for x in bad).encode())
    old = h.files[h.g.audit_path]
    h.app["initialize"].__globals__["enable_profile"] = lambda: None
    with pytest.raises(ValueError,match="重启权益来源不符"):
        h.app["initialize"](h.context)
    # Cold start with a fresh state must also refuse the occupied path.
    path=h.g.audit_path
    h.g=h.app["initialize"].__globals__["g"]=NS()
    h.files["equity004.json"]=(repo_root/"joinquant/strategies/strategy-004/research/equity004.json").read_bytes()
    h.app["initialize"](h.context)
    h.app["initialize"].__globals__["public_events"]=lambda day:[]
    with pytest.raises(ValueError,match="log|boundary"):
        h.prepare("2025-12-30")
    assert h.files[path] == old

@pytest.mark.parametrize("live",[False,True])
def test_replay_partial(repo_root,monkeypatch,tmp_path,live):
    archive_example(repo_root,monkeypatch,tmp_path,live)


def archive_example(repo_root,monkeypatch,tmp_path,live=False,legacy=False,missing_return=False,delayed=False):
    import json
    from scripts.joinquant_sync import shared_log
    h=Host(repo_root,monkeypatch)
    h.context.run_params.type="sim_trade" if live else "full_backtest"
    if delayed:
        h.releases=[]
        h.prepare("2025-12-29")
        del h.releases
    h.prepare("2025-12-30")
    day="2025-12-30"
    h.call(day,"open")
    h.orders[1].filled=0
    h.orders[2].filled=100
    h.call(day,"15:30")
    raw=h.files[h.g.audit_path].encode()
    rows=shared_log.restore_daily(raw,active=True)["orders"]
    assert [r["filled"] for r in rows[:2]]==[0,100]
    assert rows[1]["requested"]>100 and rows[1]["order_id"]==2
    with pytest.raises(ValueError):
        shared_log.restore_daily(raw.replace(b'\\"sequence\\": 0',b'\\"sequence\\": 9'),active=True)
    h.context.portfolio=NS(total_value=100.,cash=12.)
    if not live:
        h.app["on_strategy_end"](h.context)
    raw=h.files[h.g.audit_path].encode()
    archive_and_query(repo_root,tmp_path,h,raw,(["2025-12-26"] if delayed else [])+["2025-12-29",day],live,legacy,missing_return)


def archive_and_query(repo_root,tmp_path,h,raw,days,live=False,legacy=False,missing_return=False,prepared=None):
    import json
    from scripts.joinquant_sync import shared_log, archive, sync_pipeline, query
    start,day=days[0],days[-1]
    code=(repo_root/"joinquant/strategies/strategy-004/research/m09_joinquant.py").read_text(encoding="utf8").replace("jq93UNSET.jsonl",h.g.audit_path).replace("jq93COMPILEUNSET.jsonl",h.app["initialize"].__globals__["JQ_COMPILE_LOG"])
    if prepared:
        code=prepared["form"]["code"]
    target=dict(status="done",page_ordinal="1",detail_url="https://www.joinquant.com/algorithm/backtest/detail?backtestId=offline",date_range=start+" "+day,fence=dict(before_sha256="a"*64,after_sha256="a"*64),collection_fence=dict(collection_before_sha256="b"*64,collection_after_sha256="b"*64))
    browser=dict(performance_profile_surface_supported=False,code=code,source_raw=code.encode(),official_summary=("day\n"+"".join(str(i+1)+"\n" for i in range(len(days)))).encode(),normal_log=b"",normal_log_status="complete",normal_log_rows=0,normal_log_raw_pages=[dict(offset=0,response=dict(data=dict(logArr=[])))])
    bundle=dict(params=dict(start_date=start,end_date=day),status="done",results=[dict(time=d,returns=0.) for d in days],
        balances=[dict(time=d,total_value=100.,cash=12.) for d in days],
        orders=[],positions=[],records=[],risk=dict(alpha=0.),period_risks={})
    if prepared:
        a=h.context.portfolio
        bundle["params"].update(name="004-offline",initial_cash=2150000,frequency="day")
        bundle["balances"]=[dict(time=start,total_value=2150000.,cash=2150000.),
                            dict(time=day,total_value=a.total_value,cash=a.cash)]
        bundle["results"][-1]["returns"]=a.total_value/2150000-1
        bundle["positions"]=[dict(time=day,security=c,pindex=0,side="long",amount=v.total_amount,price=10.)
                             for c,v in a.positions.items()]
        bundle["orders"]=[dict(time=day,security=v.security,pindex=0,side="long",entrust_time=day,amount=v.amount,filled=v.filled,price=v.price,
                               action="open",status="filled",commission=v.commission) for v in h.orders.values()]
        from scripts.research.analysis_data.views import _SCHEMAS
        for table in ("results","balances","orders","positions","risk"):
            for record in ([bundle[table]] if table=="risk" else bundle[table]):
                if "time" in record:
                    record["time"]+=" 15:00:00"
                for field,kind in _SCHEMAS[table]:
                    record.setdefault(field,dict(VARCHAR="",BIGINT=0,DOUBLE=0.)[kind])
    if missing_return=="date":
        for i,record in enumerate(bundle["balances"]):
            record["time"]=start+" 15:0"+str(i)+":00"
    elif missing_return:
        for record in bundle["results"]:
            del record["returns"]
    bundle.update(metadata=dict(schema_version=1,extraction_method="joinquant_research_get_backtest",incremental_after={},transfer_modes=dict.fromkeys(bundle,"full")))
    research=dict(bundle=bundle,raw=json.dumps(bundle).encode(),attribution=raw)
    if live:
        import re
        api=h.callbacks["open"].__globals__
        for name in ("JQ_AUTO_AUDIT_PATH","JQ_COMPILE_LOG","JQ_LIVE_LOG","JQ_LIVE_OWNER","JQ_ORIGINAL_START"):
            code=re.sub("^"+name+" = .*",name+" = "+repr(api[name]),code,flags=re.M)
        versions=[dict(code=code,add_time=start,history_ordinal=1,source_backtest_id="offline")]
        writer=archive.detect_simulation_attribution_writer(versions,current_code=code,start_date=start,owner="offline")
        browser.update(code=code,code_versions=[code],params=dict(start_date=start,end_date=day),
                       source_backtest="offline",code_history_versions=versions,source_raw=code.encode(),
                       code_history_pages=[dict(data=dict(list=[dict(addTime=start,sourceBacktestId="offline")]))])
        target.update(status="active",local_id="1")
        dest=tmp_path/"object"
        sync_pipeline.commit_simulation_evidence(dest,tmp_path/"stage",target,browser,research,writer)
        assert query.query_rows(dest/"manifest.json","audit_orders")==shared_log.restore_daily(raw,active=True)["orders"]
        return
    if legacy:
        code='JQ_AUTO_AUDIT_TOKEN="offline"\nJQ_AUTO_AUDIT_DIR="jq_auto_audit"\ndef audit_event(): write_file()'
        browser.update(code=code,source_raw=code.encode())
        research["attribution"]=b"".join((json.dumps(dict(token="offline",seq=i+1,event=e,current_dt=d,
            total_value=100.,cash=12.))+"\n").encode() for i,(d,e) in enumerate(((start,"run_start"),(day,"run_end"))))
    pair=dict(browser=sync_pipeline._backtest_browser_fingerprint(browser),
              research=sync_pipeline._research_remote_fingerprint(research))
    fence=sync_pipeline._canonical_sha256(dict(pair,target=sync_pipeline._target_fingerprint(target)))
    target.update(fence=dict.fromkeys(target["fence"],fence),
                  collection_fence=dict.fromkeys(target["collection_fence"],sync_pipeline._canonical_sha256(pair)))
    if prepared:
        return target,browser,research
    manifest,_=sync_pipeline._build_backtest_batch(tmp_path,target,browser,research,archive.detect_attribution_writer(code))
    (tmp_path/"params.json").write_bytes((tmp_path/manifest["code"]["params"]["path"]).read_bytes())
    path=tmp_path/"manifest.json"
    path.write_text(json.dumps(manifest),encoding="utf8")
    if legacy:
        archive.verify_existing_manifest(tmp_path)
        return
    for key,values in shared_log.restore_daily(raw).items():
        assert query.query_rows(path,"audit_"+key,limit=max(1,len(values)))==values
        if key=="events":
            assert query.query_rows(path,"audit_events",limit=2,offset=1)==values[1:3]


def test_bad_write(repo_root,monkeypatch):
    h=Host(repo_root,monkeypatch)
    h.context.run_params.type="full_backtest"
    h.prepare("2025-12-30")
    h.call("2025-12-30","open")
    h.call("2025-12-30","15:30")
    h.context.portfolio=NS(total_value=100.,cash=12.)
    h.files[h.g.audit_path]=h.files[h.g.audit_path].replace("prepare","changed")
    with pytest.raises(ValueError):
        h.app["on_strategy_end"](h.context)
    assert "run_end" not in h.files[h.g.audit_path]

def test_uncertain_append(repo_root,monkeypatch):
    h=Host(repo_root,monkeypatch)
    h.prepare("2025-12-30")
    api=h.callbacks["open"].__globals__
    count=[]
    def broken(path,line,append):
        count.append(path)
        h.files[path]+=line
        api["read_file"]=lambda path: ""
        raise OSError("lost connection")
    api["read_file"]=lambda path: "" if count else h.files[path]
    api["write_file"]=broken
    with pytest.raises(OSError):
        h.call("2025-12-30","open")
    with pytest.raises(ValueError):
        api["flush"](h.context)
    assert len(count)==1

@pytest.mark.parametrize("switch,expected", [
    ("off",0),("all",2),(("2025-12-29","2025-12-30"),2),
    (("2025-12-30","2025-12-31"),1),(("2025-12-30","2025-12-29"),0),
    (("2025-02-29","2025-12-30"),0),(True,0)])
@pytest.mark.parametrize("mode",["simple_backtest","full_backtest","unknown"])
def test_history_delivery(repo_root,monkeypatch,switch,expected,mode):
    from scripts.joinquant_sync.shared_log import restore_daily
    h=Host(repo_root,monkeypatch)
    h.context.run_params.type=mode

    sent=[]
    api=h.callbacks["open"].__globals__
    api.update(BACKTEST_NOTIFY=switch,FeishuRelayTools=NS(report_signal_plan=lambda x:sent.append(x) or len(sent)>1))
    if mode=="unknown":
        with pytest.raises(ValueError, match="run type"):
            h.prepare("2025-12-30")
            h.call("2025-12-29","15:40")
        assert not any(h.files.values())
        return
    h.prepare("2025-12-30")
    h.call("2025-12-29","15:40")
    key = "JQ_COMPILE_LOG" if mode=="simple_backtest" else "JQ_AUTO_AUDIT_PATH"
    assert h.g.audit_path == api[key]
    assert all(not data for path,data in h.files.items() if path != api[key])
    h.call("2025-12-30","open")
    h.orders[1].filled=0
    for time in ("15:30","15:40","15:40"):
        h.call("2025-12-30",time)
    h.context.portfolio=NS(total_value=100.,cash=12.,starting_cash=1000.)
    h.context.run_params=NS(type=mode,start_date="2025-12-29",end_date="2025-12-30",frequency="day")
    api["on_strategy_end"](h.context)
    if mode=="simple_backtest":
        import json
        perf = json.loads(h.files[h.g.audit_path].splitlines()[-1])["performance"]
        assert perf["seconds"] > 0 and perf["timings"]["day_write"][0] > 0
        assert "compile-complete "+h.g.audit_path in h.logs
        assert perf["settings"]["capital"] == "1000"
    records=[e["payload"] for e in restore_daily(h.files[h.g.audit_path].encode())["events"] if e["event"]=="notice"]
    assert len(sent)==expected+bool(expected)
    assert [e["content"]["text"] for e in records if e["status"] in ("failed","sent")]==[m["text"] for m in sent]
    assert len(set(m["batch_id"] for m in sent))==expected
    for e in records:
        text=e["content"]["text"]
        assert text.startswith("历史回测，勿执行") and "目标" in text and "%" in text
    assert "未完成" in records[-1]["content"]["text"]
    if expected:
        assert sent[0]["batch_id"]==sent[1]["batch_id"]

def test_offline_profile(repo_root,monkeypatch):
    h=Host(repo_root,monkeypatch)
    h.context.run_params.type="full_backtest"
    profile=OfflineProfile(h)
    profile.start("2025-12-30")
    profile.day("2025-12-30")
    h.context.portfolio=NS(total_value=100.,cash=12.)
    report,tables=profile.finish()
    assert report["weekly"]["days"]==1 and report["complex"]["days"]==0
    assert report["writes"]==4 and report["bytes"]>report["max_batch"]>0
    assert report["total"]>=report["write_seconds"]>0 and report["verify"]>0
    assert report["relay"]==0 and len(tables["results"])==1

class OfflineProfile:
    """Measure only callbacks. Assertion and replay time are outside the run."""
    def __init__(self,h):
        from time import perf_counter
        self.now=perf_counter
        self.h=h
        self.days=[]
        self.stats=dict(writes=0,bytes=0,max_batch=0,write_seconds=0.,platform=0.,relay=0.)
        api=h.callbacks["open"].__globals__
        self.stats["calls"] = {}
        def timed(fn,field,name="notify"):
            def wrapped(*args,**kwargs):
                calls = self.stats["calls"]
                calls[name] = calls.get(name,0)+1
                before=self.now()
                result=fn(*args,**kwargs)
                self.stats[field]+=self.now()-before
                if field=="write_seconds":
                    size=len(args[1].encode("utf8"))
                    self.stats["writes"]+=1
                    self.stats["bytes"]+=size
                    self.stats["max_batch"]=max(self.stats["max_batch"],size)
                return result
            return wrapped
        for name in ("get_price","get_current_data","order","get_orders","read_file","write_file"):
            api[name]=timed(api[name],"write_seconds" if name=="write_file" else "platform",name)
        if api.get("BACKTEST_NOTIFY")=="all":
            api["FeishuRelayTools"]=NS(report_signal_plan=timed(api["FeishuRelayTools"].report_signal_plan,"relay"))

    def start(self,day):
        start=self.now()
        self.h.prepare(day)
        self.stats["prepare"]=self.now()-start

    @staticmethod
    def kind(reason,deferred,weekly):
        if deferred or reason=="maturity":
            return "complex"
        return "weekly" if weekly or reason in ("rebalance","invest") else "daily"

    def day(self,day):
        deferred=self.h.g.book.deferred
        start=self.now()
        for time in ("open","15:30","15:40"):
            moment = self.now()
            self.h.call(day,time)
            seconds = self.now()-moment
            key = "peak_"+time
            if seconds > self.stats.get(key,(0.,))[0]:
                self.stats[key] = (seconds,day)
        elapsed=self.now()-start
        row=self.h.g.last_row
        kind=self.kind(row["plan"]["reason"],deferred,row["scheduled"] is not None)
        self.days.append((day,kind,elapsed))

    def finish(self):
        from scripts.research.local_quant_research.performance import PerformanceSample
        from scripts.joinquant_sync.shared_log import restore_daily
        import hashlib
        h=self.h
        start=self.now()
        h.app["on_strategy_end"](h.context)
        s=self.stats
        s["end"]=self.now()-start
        s["total"]=s["prepare"]+s["end"]+sum(x[2] for x in self.days)
        s["without_relay"]=s["total"]-s["relay"]
        start=self.now()
        raw=h.files[h.g.audit_path].encode()
        assert len(raw)==s["bytes"]
        tables=restore_daily(raw)
        s["sample"]=PerformanceSample("offline",s["total"],hashlib.sha256(raw).hexdigest()).to_document()
        s["verify"]=self.now()-start
        for kind,limit in (("daily",.005),("weekly",.03),("complex",.5)):
            values=[(sec,day) for day,k,sec in self.days if k==kind]
            s[kind]=dict(days=len(values),peak=max(values,default=None),
                         over=[d for sec,d in values if sec>limit])
        return s,tables

def test_profile_kind():
    assert OfflineProfile.kind("invest",False,True)=="weekly"
    assert OfflineProfile.kind("rebalance",True,False)=="complex"
    assert OfflineProfile.kind("hold",False,False)=="daily"

def test_calendar_known_at_close(repo_root, monkeypatch):
    host = Host(repo_root, monkeypatch)
    host.releases = [dict(source="dated", known_at="2025-12-30T10:00",
                          through="2026-01-06", days=["2025-12-31","2026-01-05","2026-01-06"])]
    host.prepare("2025-12-30")
    assert host.g.forecast is None and host.g.next_day is None
    host.call("2025-12-30","open")
    assert not host.orders
    host.call("2025-12-30","15:30")
    assert host.g.forecast["trade_date"]=="2025-12-31"
    host.call("2025-12-31","open")
    assert host.orders

def test_unknown_repay_order_keeps_independent_exit(repo_root,monkeypatch):
    h=Host(repo_root,monkeypatch)
    h.prepare("2025-12-30")
    h.releases=[dict(source="partial",known_at="2025-12-30T09:00",
                     days=["2025-12-30","2025-12-31"],through="2025-12-31")]
    b=h.g.book
    b.guard.action="exit"
    b.cash=[0.,0.]
    b.pos[0][0]=100
    b.pos[1][2]=100
    b.loans=[[1,1500.,0,"2026-01-05",0.,"2025-07-05"],
             [2,1500.,100,"2026-01-06",0.,"2025-07-06"]]
    h.call("2025-12-30","open")
    assert h.g.plan["blocked"]==[2]
    assert h.g.plan["pending_dates"]==["2026-01-05","2026-01-06"]
    assert [o["j"] for o in h.g.plan["orders"]]==[0]

def test_noon_release_updates_close_without_changing_open(repo_root, monkeypatch):
    h=Host(repo_root,monkeypatch)
    h.releases=[dict(source="before",known_at="2025-12-28T09:00",through="2025-12-31",
                     days=["2025-12-30","2025-12-31"])]
    h.prepare("2025-12-30")
    h.call("2025-12-30","open")
    h.releases.append(dict(source="extension",known_at="2025-12-30T12:00",
                           through="2026-07-01",days=["2025-12-31","2026-01-05","2026-07-01"]))
    h.call("2025-12-30","15:30")
    assert h.g.last_row["calendar"]["source"]=="extension"
    assert {x[3] for x in h.g.last_row["account"]["contracts"]}=={"2026-07-01"}

def test_revised_session_and_delayed_restore(repo_root,monkeypatch):
    h=Host(repo_root,monkeypatch)
    h.releases=[dict(source="first",known_at="2025-12-29T10:00",
                     days=["2025-12-30"],through="2025-12-30")]
    h.prepare("2025-12-30")
    h.releases.append(dict(source="changed",known_at="2025-12-30T08:00",
                           days=["2025-12-31"],through="2025-12-31"))
    h.dates = h.dates.drop(pd.Timestamp("2025-12-30"))
    h.g.book.retry=True
    h.g.book.loans=[[1,100.,0,"2026-04-01",0.,"2025-10-01"]]
    h.call("2025-12-31","open")
    assert h.g.plan["reason"]=="calendar" and h.g.book.retry
    h.call("2025-12-31","15:30")
    h.releases.append(dict(source="extension",known_at="2026-01-05T08:30",
        days=["2026-01-05","2026-01-06","2026-01-07","2026-04-01"],through="2026-04-01"))
    h.call("2026-01-05","open")
    assert h.g.plan["recovery"] and h.orders

@pytest.mark.parametrize("lead",[0,120])
def test_calendar_evidence_restarts(repo_root,monkeypatch,lead):
    from copy import deepcopy
    h=Host(repo_root,monkeypatch)
    h.g.cfg.Months=5
    h.g.cfg.LeadDays=lead
    h.releases=[dict(known_at="2025-12-01T09:00",source="original",
                     days=h.g.calendar,through=h.g.calendar[-1]),
                dict(known_at="2026-01-06T10:00",source="future",
                     days=["2026-01-08"],through="2026-01-08")]
    h.prepare("2025-12-31")
    assert h.g.forecast["trade_date"]=="2025-12-31"
    h.call("2025-12-31","open")
    h.call("2025-12-31","15:30")
    h.g.book=deepcopy(h.g.book)
    h.releases[-1]["days"]=["2026-01-07"]
    h.call("2026-01-05","open")
    assert h.g.book.evidence["source"]=="original"
    assert h.g.plan["reason"]==("maturity" if lead else "invest")

def test_end_checks_observed_calendar_after_closure(repo_root,monkeypatch):
    h=Host(repo_root,monkeypatch)
    h.prepare("2025-12-30")
    h.call("2025-12-30","open")
    h.dates=h.dates.drop(pd.Timestamp("2025-12-31"))
    h.releases=[dict(known_at="2025-12-30T10:00",source="closure",
                     days=["2026-01-05","2026-01-06","2026-01-07"],through="2026-01-07")]
    h.call("2025-12-30","15:30")
    assert h.g.next_day=="2026-01-05"
    h.call("2026-01-05","open")
    assert "2025-12-31" not in h.g.book.calendar
    h.g.book.cfg.Months=5
    assert h.g.book.maturity(dt.date(2025,7,31))=="2026-01-05"
    h.call("2026-01-05","15:30")
    h.context.portfolio=NS(total_value=800000,cash=0.)
    h.app["on_strategy_end"](h.context)

def test_conversion_snapshot_model(repo_root,monkeypatch):
    import json,time
    from pathlib import Path
    cases = json.loads((Path(__file__).parent/"fixtures/m09_conversion_days.json").read_text())
    for c in cases:
        host=Host(repo_root,monkeypatch)
        m=host.app["m09"]
        b=host.g.book
        day=c["day"]
        b.calendar=tuple(pd.bdate_range(c["previous"],periods=200).strftime("%Y-%m-%d"))
        b.last=dt.date.fromisoformat(c["previous"])
        b.pos,b.loans,b.cash=c["positions"],c["contracts"],c["cash"]
        b.interest,b.paid,b.due=c["interest"],c["paid"],c["due"]
        b.ceiling=c["cap"]
        start=time.perf_counter()
        if c["stage"]=="preview":
            plan=m.preview(b,dict(day=c["previous"]),c["prices"],day,c["target"],[1.]*6)
        else:
            host.g.prepared = c["previous"]
            host.g.previous_day,host.g.next_day,host.g.weekly=c["previous"],day,c["target"]
            host.frame=pd.DataFrame([dict(time=pd.Timestamp(day),code=s,open=p,paused=0,
                high_limit=p*1.1,low_limit=p*.9) for s,p in zip(host.codes,c["prices"])])
            host.call(day,"open")
            plan=host.g.plan
        elapsed=time.perf_counter()-start
        print(c["stage"],day,elapsed,plan["solution"])
        assert plan["budget"]==pytest.approx(c["budget"],abs=1e-6)
        assert [[o["j"],o["qty"],o["method"]] for o in plan["orders"]]==c["orders"]
        assert plan["opening"]["cash"] == pytest.approx(c["opening_cash"])
        assert plan["opening"]["debt"] == pytest.approx(c["opening_debt"])
        assert plan["unspent"] == "funding" and all(x["owner"]==1 for x in plan["orders"])
        assert [o["fee"] for o in plan["orders"]] == pytest.approx(c["fees"])
        assert plan["solution"]["settlements"]<100 and elapsed<2

def test_next_lot_funding_proof():
    # Independent upper bound. No planner, fee or account helpers.
    import json
    from pathlib import Path
    from fractions import Fraction
    cases=json.loads((Path(__file__).parent/"fixtures/m09_conversion_days.json").read_text())
    for c,change in zip(cases,[0,0,0,1],strict=True):
        p=c["prices"]
        held=c["positions"][1]
        lots=[int((Fraction(str(c["budget"]))*Fraction(str(w))/Fraction(str(v))-h)/100)
              for h,w,v in zip(held,c["target"],p,strict=True)]
        assert change==min(range(6),key=lambda i:
            (held[i]+100*(lots[i]+int(lots[i]>=0)))*p[i]/c["target"][i])
        lots[change]+=1
        elapsed=(dt.date.fromisoformat(c["day"])-dt.date.fromisoformat(c["previous"])).days
        debt=[sum(x[1]*(1+.04*elapsed/360)+x[4] for x in c["contracts"] if x[0]==i)
              for i in range(6)]
        room=c["cap"]-c["opening_debt"]
        source=5 if c["day"]=="2026-05-06" else 1
        # Any different credit source must first repay its whole loan.
        # Even ignoring every cost this would exceed available funding.
        cash=p[0]*100*lots[0]*1.0005
        cash+=max(5,cash*.0001)
        for i in range(1,6):
            if i!=source:
                assert cash+debt[i]+100*p[i]*lots[i]>room
        cap=int(room/(100*p[source]*1.0005))
        sale=(cap-lots[source])*100*p[source]*.9995
        left=sale-debt[source]-max(5,sale*.0001)-cash
        if source==5:
            left-=sale*.00051
            assert cap==83 and left==pytest.approx(-188.935886 if change==0 and lots[0]==935 else -132.616516,abs=.00001)
        else:
            # December settlement collects all unpaid interest from
            # the first credit sale, not just the interest of the bond.
            assert cap==6 and lots[2]==34
            left-=sum(debt)-debt[source]-sum(x[1] for x in c["contracts"] if x[0]!=source)
            assert left<0

def test_annual_boundary(repo_root,monkeypatch):
    m=Host(repo_root,monkeypatch).app["m09"]
    b=m.Accounts(cfg=m.Settings({"parameters":{"BankRate":0.}}))
    prices=[1.]*6
    for day in ("2025-01-01","2025-12-30","2025-12-31"):
        b.begin(day,[])
        b.open(prices)
        row=b.finish(prices,dict(day=day))
        for key in ("gross_annualized","net_annualized","annualized_gap_pp"):
            assert row[key]==(0. if day=="2025-12-31" else None)

def test_open_credit_price_gap(repo_root,monkeypatch):
    host=Host(repo_root,monkeypatch)
    host.prepare("2025-12-30")
    api=host.callbacks["open"].__globals__
    m=api["m09"]
    book=host.g.book
    leg=m.ticket(1,1,100,10.005,"finance",book.cfg)
    book.open_prices=[10.]*6
    book.ceiling=leg["amount"]+leg["fee"]+.25
    monkeypatch.setattr(m,"plan",lambda *args:dict(orders=[leg]))
    host.call("2025-12-30","open")
    assert not host.orders

def test_declared_date_not_future_resumption(repo_root, monkeypatch):
    h=Host(repo_root,monkeypatch)
    code="513100.XSHG"
    # Same Friday publication schedule, different eventual resumption.
    h.app["SPLIT_ANNOUNCEMENTS"]["2025-12-26"]={code:("2025-12-24",5)}
    h.app["SPLITS"]["2025-12-29"]={code:5}
    h.prepare("2025-12-26")
    prices=[leg["price"] for leg in h.g.forecast["orders"] if leg["symbol"]==code]
    assert prices and all(p==pytest.approx(2.001) for p in prices)


@pytest.mark.parametrize("clock,phase",[("2025-12-30T03:30","plan"),("2025-12-30T09:30","expired")])
def test_delayed_clock(repo_root,monkeypatch,clock,phase):
    h=Host(repo_root,monkeypatch)
    h.clock=clock
    api=h.callbacks["open"].__globals__
    sent=[]
    api.update(NOTIFY=True,FeishuRelayTools=NS(report_signal_plan=lambda p:sent.append(p) or True))
    h.prepare("2025-12-30")
    h.call("2025-12-29","15:40")
    assert [p["phase"] for p in sent] == ([] if phase == "expired" else [phase])


def test_new_live_calendar_before_expiry(repo_root,monkeypatch):
    h=Host(repo_root,monkeypatch)
    api=h.callbacks["open"].__globals__
    api["SESSION_RELEASES"]=None
    h.dates=pd.bdate_range(end="2026-12-31",periods=136).append(pd.DatetimeIndex(["2027-01-04"]))
    h.frame=pd.DataFrame([dict(time=d,code=s,open=10.,close=10.,pre_close=10.,paused=0)
                          for d in h.dates for s in h.codes])
    api["JQ_ORIGINAL_START"]="2026-12-30"
    api["wall_time"]=lambda:"2026-12-31T03:00"
    for day,phase in (("2026-12-30","15:30"),("2026-12-31","open"),("2026-12-31","15:30")):
        h.context.current_dt=pd.Timestamp(day+(" 09:30" if phase=="open" else " 15:30"))
        if phase=="open":
            h.current=lambda:{s:NS(day_open=10.,high_limit=11.,low_limit=9.,paused=False) for s in h.codes}
            api["get_current_data"]=h.current
        h.callbacks[phase](h.context)
    assert h.g.next_day=="2027-01-04"


def test_retry_clock_crosses_open(repo_root,monkeypatch):
    h=Host(repo_root,monkeypatch)
    h.prepare("2025-12-30")
    api=h.callbacks["open"].__globals__
    clock=iter(["2025-12-30T09:29","2025-12-30T09:30"])
    sent=[]
    api.update(NOTIFY=True,wall_time=lambda:next(clock),
               FeishuRelayTools=NS(report_signal_plan=lambda p:sent.append(p) or True))
    h.g.outbox={k:dict(phase="plan",trade_date="2025-12-30",batch_id=k) for k in ("a","b")}
    h.callbacks["15:40"](h.context)
    assert [p["phase"] for p in sent]==["plan"]


@pytest.mark.parametrize("minute,known",[("30","2027-01-04"),("31",None)])
def test_live_cutoff(repo_root,monkeypatch,minute,known):
    h=Host(repo_root,monkeypatch)
    api=h.callbacks["open"].__globals__
    api.update(SESSION_RELEASES=None,wall_time=lambda:"2026-12-31T15:"+minute)
    h.dates=pd.DatetimeIndex(["2026-12-31","2027-01-04"])
    api["refresh_calendar"](h.g.book,"2026-12-31")
    assert h.g.next_day==known


def test_partial_compile_identity(repo_root, monkeypatch):
    import json
    from scripts.joinquant_sync.shared_log import check_rows
    h=Host(repo_root,monkeypatch)
    h.context.run_params.type="simple_backtest"
    h.prepare("2025-12-30")
    api=h.callbacks["open"].__globals__
    writer=dict(path=h.g.audit_path,shared={name:api[name] for name in
        ("JQ_COMPILE_LOG","JQ_NATIVE_AUDIT","JQ_LIBRARY_SHA","JQ_LOG_RELEASE")})
    head=h.files[h.g.audit_path].splitlines(keepends=True)[0].encode()
    row=json.loads(head)
    conflict=dict(row,token=row["audit_token"],audit_token="foreign")
    with pytest.raises(ValueError,match="identity"):
        check_rows((json.dumps(conflict)+"\n").encode(),writer,"2025-12-29",partial_compile=True)
    assert check_rows(head,writer,"2025-12-29",partial_compile=True)=="2025-12-29"
    with pytest.raises(ValueError):
        check_rows(head,writer,"2025-12-29")
