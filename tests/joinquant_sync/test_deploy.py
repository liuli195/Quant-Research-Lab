"""Offline public deployment commands."""
import json
import os
import subprocess
import sys
import pytest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / ".agents/skills/quant-research"


def cli(root, *args, status=0, skill=SKILL, entry="jq_sync.py", prepare_experiment=False):
    # Keep copied installations and portable working-directory checks in new processes.
    if skill == SKILL and (
        (entry == LOCAL and args[0] in {"study", "expand"})
        or (prepare_experiment and args[:2] == ("backtest", "experiment"))
        or (entry == "jq_sync.py" and args[0] == "query")
        or (entry == "jq_sync.py" and args[:2] == ("backtest", "finish") and status == 2)
        or (entry == "jq_sync.py" and args[:2] in {
            ("backtest", "check"), ("backtest", "prepare"), ("backtest", "rehearse"),
        })
    ):
        from contextlib import redirect_stdout
        from io import StringIO
        import jq_sync
        from joinquant_sync import rehearsal
        from scripts.research import actions
        from scripts.research.local_quant_research import cli as research

        output = StringIO()
        with pytest.MonkeyPatch.context() as patch, redirect_stdout(output):
            patch.chdir(root)
            patch.setenv("QUANT_PROJECT_ROOT", str(root))
            patch.setattr(actions, "ROOT", root)
            patch.setattr(research, "REPO_ROOT", root)
            patch.setattr(rehearsal, "ROOT", root)
            patch.setattr(rehearsal, "LOCAL", root / ".local")
            main = research.main if entry == LOCAL else jq_sync.main
            result = main(list(map(str, args)))
        assert result == status, output.getvalue()
        return json.loads(output.getvalue())
    result = subprocess.run([sys.executable, str(skill/"scripts"/entry), *map(str,args)],
                            cwd=root, env=dict(os.environ, QUANT_PROJECT_ROOT=str(root),
                                              PYTHONPATH="", PYTHONIOENCODING="utf-8"),
                            text=True, encoding="utf8", capture_output=True, timeout=35)
    assert result.returncode == status, (result.stdout, result.stderr)
    return json.loads(result.stdout)


@pytest.mark.real
def test_readiness(tmp_path):
    code = ROOT/"joinquant/strategies/strategy-001/backtests/115/code.py"
    checks = cli(tmp_path, "backtest", "check", "--source", code)["checks"]
    assert checks["syntax"]["status"] == "verified"
    assert checks["fills"]["status"] == "pending"
    assert checks["ledger"]["status"] == "not_applicable"
    bad = tmp_path/"bad.py"
    bad.write_text("def initialize(ctx): pass")
    report = cli(tmp_path, "backtest", "check", "--source", bad, status=2)
    assert report["checks"]["audit"]["status"] == "failed"
    assert not (tmp_path/".local").exists()
    source = code.read_text("utf8")
    start = source.index("    write_file(path,")
    bad.write_text(source[:start]+"    pass"+source[source.index("\n", start):], "utf8")
    check = cli(tmp_path, "backtest", "check", "--source", bad, status=2)
    assert "append" in check["checks"]["audit"]["evidence"]
    for wrong in ['write_file("other",', 'x = lambda: write_file(path,']:
        bad.write_text(source.replace("write_file(path,", wrong), "utf8")
        cli(tmp_path, "backtest", "check", "--source", bad, status=2)
    bad.write_text(source.replace("    write_file(path,", '    path = "other"\n    write_file(path,'), "utf8")
    cli(tmp_path, "backtest", "check", "--source", bad, status=2)
    for assignment in ['path = "other"\n    if flag: path: str\n    ', 'path = "other"; path: str; ', 'path: str = "other"; ', 'path = "other"; ']:
        bad.write_text(source.replace("    write_file(path,", '    '+assignment+'write_file(path,'), "utf8")
        result = cli(tmp_path, "backtest", "check", "--source", bad, status=2)
        assert result["checks"]["audit"]["evidence"] == "wrong log destination"
    failed = cli(tmp_path, "backtest", "prepare", "--run", "bad", "--archive",
                 tmp_path/"audit-missing", "--study", "a", "--account", "b", status=2)
    assert failed["next"] == failed["checks"]["inputs"]["next"]


LOCAL = "research/local_quant_research/cli.py"


@pytest.mark.real
def test_portable_axes(tmp_path):
    import shutil
    skill = tmp_path / "copy"
    shutil.copytree(SKILL, skill, ignore=shutil.ignore_patterns("__pycache__"))
    baseline = tmp_path/"input.json"
    config = dict(project_id="orchard", universe=["a","b"],
                  parameters=dict(speed=-2, ceiling=4),
                  expansion=dict(fields={"parameters.speed": [-5,5], "parameters.ceiling":[1,8]},
                                 pool=["a","b","c"], constraints=[["parameters.speed","<","parameters.ceiling"]]))
    baseline.write_text(json.dumps(config))
    def expand(*args, cwd=tmp_path, status=0):
        # Prove portability with both real working directories. Other axes exercise the parser.
        tool = skill if "--product" in args else SKILL
        return cli(cwd, "expand", "--baseline", baseline, *args, entry=LOCAL, skill=tool, status=status)
    axes = ["--axis","parameters.speed=-2:0:2","--axis",'universe={"choose":{"from":["a","b","c"],"count":2}}']
    assert expand(*axes)["count"] == 5
    first = expand(*axes, "--product")
    assert first["unique"] == 6 and first == expand(*axes,"--product",cwd=skill)
    assert expand("--axis",'universe=[["a","b"],["b","a"]]')["unique"] == 1
    for op in ['{"add":["c"]}', '{"remove":["a"]}', '{"replace":[["b","c"]]}']:
        assert expand("--axis","universe="+op)["count"] == 1
    out = tmp_path/"case.json"
    expand(*axes,"--select","case-2","--out",out)
    assert json.loads(out.read_text())["parameters"]["speed"] == 0
    for bad in ['parameters.speed=[4]', 'parameters.speed=[-6]', 'parameters.speed=[0.5]',
                'parameters.no=[1]', 'universe=[["z"]]', 'parameters.speed=1:2000:1']:
        assert expand("--axis",bad,status=2)["reason"]


def setup_project(tmp_path):
    import shutil
    (tmp_path/".local").mkdir(exist_ok=True)
    project = "strategy-004"
    home = tmp_path/"joinquant"/"strategies"/project/"research"
    shutil.copytree(ROOT/"joinquant/strategies"/project/"research", home)
    shutil.copytree(ROOT/"joinquant/libraries", tmp_path/"joinquant/libraries")
    cli(tmp_path,"study","question","--id","compare","--strategy",project,"--text","compare",entry=LOCAL)
    return home


def prepare(root, home, run, index):
    case = root/(run+".json")
    cli(root, "expand","--baseline",home/"baseline.json","--axis",
        "parameters.FacilityLimit=[700000,1350000]", "--select","case-"+str(index),"--out",case,entry=LOCAL)
    cli(root,"backtest","prepare","--run",run,"--project",home/"deployment.json",
        "--scenario",case,"--account","offline","--study","compare")
    return root/".local"/("backtest-"+run)/"plan.json"


@pytest.mark.real
def test_source_deployment(tmp_path):
    home = setup_project(tmp_path)
    configs = []
    for i, cap in enumerate((700000,1350000),1):
        run = "trial"+str(i)
        path = prepare(tmp_path,home,run,i)
        plan = json.loads(path.read_text("utf8"))
        code = plan["form"]["code"]
        artifact = path.with_name("strategy.py")
        assert artifact.read_text("utf8") == code
        loaded = subprocess.check_output([sys.executable,"-I","-B","-c",
            "import sys,runpy,json;sys.path.insert(0,'joinquant/libraries');"
            "d=runpy.run_path(sys.argv[1]);print(json.dumps(d['Settings'](d['SCENARIO']).data))",
            str(artifact)], cwd=tmp_path)
        actual = json.loads(loaded)
        assert actual == plan["scenario"]
        actual.pop("scenario_id")
        assert actual["parameters"].pop("FacilityLimit") == cap
        configs.append(actual)
        assert "import m09" not in code
        assert plan["scenario"]["parameters"]["FacilityLimit"] == cap
        assert plan["token"]+".jsonl" in code
        library = tmp_path/"joinquant/libraries/JQAuditLog.py"
        library.rename(library.with_suffix(".bak"))
        assert cli(tmp_path,"backtest","rehearse","--run",run,status=2)["reason"]
        library.with_suffix(".bak").rename(library)
        artifact.write_bytes((code+"# changed").encode())
        assert cli(tmp_path,"backtest","rehearse","--run",run,status=2)["reason"]
        artifact.write_bytes(code.encode())
        plan["scenario"]["parameters"]["FacilityLimit"] = 99
        path.write_text(json.dumps(plan))
        assert cli(tmp_path,"backtest","rehearse","--run",run,status=2)["reason"]


    assert configs[0] == configs[1]


def test_baseline_export():
    import runpy
    home = ROOT/"joinquant/strategies/strategy-004/research"
    raw = json.loads((home/"baseline.json").read_text("utf8"))
    spec = raw.pop("expansion")
    cfg = runpy.run_path(str(home/"m09_config.py"))["Settings"]({"project_id":"strategy-004"})
    assert raw == cfg.data and sorted(spec["pool"]) == list(cfg.codes)
    fields = cfg.describe()
    assert spec["fields"] == {"parameters."+n:[d["minimum"],d["maximum"]] for n,d in fields.items()}
    assert spec["units"] == {"parameters."+n:d["unit"] for n,d in fields.items()}


@pytest.mark.real
def test_missing_rules_and_mixed_plan(tmp_path):
    home = setup_project(tmp_path)
    plan = prepare(tmp_path,home,"clean",1)
    data = json.loads(plan.read_text("utf8"))
    cli(tmp_path,"study","question","--id","second","--strategy","strategy-004","--text","other",entry=LOCAL)
    plan.write_bytes(json.dumps(dict(data, study="second")).encode())
    assert cli(tmp_path,"backtest","rehearse","--run","clean",status=2)["reason"]
    cli(tmp_path,"expand","--baseline",tmp_path/"clean.json","--axis","parameters.FastWindow=[200]",entry=LOCAL,status=2)
    src = home/"m09_joinquant.py"
    original = src.read_text("utf8")
    for n, line in enumerate(["HEADERS={'X-API-Key':'sample'}","g.api_key='sample'","AUTH=dict(api_key='sample')","AUTH={'service_api_key':'sample'}","API_KEY='sample'", "BACKTEST_NOTIFY: str = 'all'"]):
        src.write_bytes((original+"\n"+line+"\n").encode())
        assert cli(tmp_path,"backtest","prepare","--run","bad"+str(n),"--project",home/"deployment.json",
                   "--scenario",tmp_path/"clean.json","--account","offline","--study","compare",status=2)["reason"]


class Platform:
    def __init__(self, home, file, monkeypatch, end="2023-12-29", next_day="2024-01-02",days=None, *, simulation=False, files=None):
        import runpy
        import pandas as pd
        from types import SimpleNamespace as NS
        monkeypatch.syspath_prepend(str(home.parents[2]/"libraries"))
        self.days = days or list(pd.bdate_range(end=end,periods=136).date)
        self.future = [pd.Timestamp(next_day).date()]
        self.g, self.callbacks, self.orders, self.messages = NS(), {}, {}, []
        self.reads, self.writes = [], []
        self.files = files if files is not None else {"equity004.json":(home/"equity004.json").read_bytes()}
        self.context = NS(run_params=NS(type="sim_trade" if simulation else "full_backtest"),
                          portfolio=NS(cash=2150000.,available_cash=2150000.,total_value=2150000.,positions={}))
        self.log = ""
        self.trades = {}
        self.events={"fund":[],"stock":[dict(id=268802,code="600900.XSHG",implementation_pub_date="2023-07-17",
            a_registration_date="2023-07-20",a_xr_date="2023-07-21",a_bonus_date="2023-07-21",bonus_ratio_rmb=8.533)]}
        self.queries, self.timeline = [], []
        class Value:
            def __init__(self,fn): self.fn=fn
            def __and__(self,other): return Value(lambda row:self.fn(row) and other.fn(row))
            def __or__(self,other): return Value(lambda row:self.fn(row) or other.fn(row))
            def label(self,name): return self
        class Column:
            def __init__(self,kind,name): self.kind,self.name=kind,name
            def __eq__(self,value): return Value(lambda row:row.get(self.name)==value)
            def in_(self,values): return list(values)
            def __lt__(self,day): return ("lt",day) if self.name=="id" else str(day)
            def __ge__(self,day): return ("ge",day) if self.name=="id" else str(day)
        class Query:
            def __init__(self,table,*args): self.table,self.args=table,args
            def filter(self,*criteria): self.criteria=criteria;return self
            def limit(self,n): self.maximum=n;return self
        def read(q):
            codes,cutoff,start,*bounds=q.criteria
            assert cutoff<=str(self.context.current_dt.date()) and codes and start
            kind=q.table.kind
            pub="pub_date" if kind=="fund" else "implementation_pub_date"
            rows=[row for row in self.events[kind] if row["code"] in codes and start<=row[pub]<cutoff]
            for op,n in bounds:
                rows=[r for r in rows if (r["id"]<n)==(op=="lt")]
            rows=rows[:getattr(q,"maximum",3000)]
            self.timeline.append((self.context.current_dt.isoformat(),kind,tuple(sorted(codes)),start,cutoff,len(rows),bool(q.args)))
            self.queries.append((kind,bool(q.args),start,cutoff,len(rows)))
            if q.args:
                rows=[dict(id=r["id"],unchanged=int(q.args[-1].fn(r)),**{pub:r[pub]}) for r in rows]
            return pd.DataFrame(rows)
        class Table:
            def __init__(self,kind): self.kind=kind
            def __getattr__(self,name): return Column(self.kind,name)
        fund,stock=Table("fund"),Table("stock")
        monkeypatch.setitem(sys.modules,"jqdata",NS(get_all_trade_days=lambda:self.days+self.future,query=Query,finance=NS(FUND_DIVIDEND=fund,STK_XR_XD=stock,run_query=read)))
        self.price = {("2023-07-20","600900.XSHG"):dict(close=22.40),
                      ("2023-07-21","600900.XSHG"):dict(pre_close=21.58, high_limit=23.74, low_limit=19.42)}
        self.profiles=[]
        self.api = dict(g=self.g,enable_profile=lambda:self.profiles.append(True),set_option=lambda *a:None,run_daily=lambda f,time,**k:self.callbacks.update({time:f}),
            any=None,all=None,sum=None,divmod=None,
            get_price=self.prices, get_current_data=lambda:{s:NS(day_open=10.,high_limit=11.,low_limit=9.,paused=False)
                                                            for s in self.g.cfg.codes},
            order=self.order,get_trades=lambda:self.trades,get_orders=lambda:{o.order_id:o for o in self.orders.values() if o.add_time.date()==self.context.current_dt.date()},log=NS(info=self.messages.append,warning=self.messages.append),
            set_order_cost=lambda *a,**k:None, OrderCost=dict,set_slippage=lambda *a,**k:None,PriceRelatedSlippage=float,
            read_file=self.read,write_file=self.write)
        self.app = runpy.run_path(str(file),init_globals=self.api)
        self.log_path = self.app["JQ_AUTO_AUDIT_PATH"]
        if simulation:
            self.log_path = "jq93simoffline.jsonl"
            init = self.app["initialize"].__globals__
            assert init["NOTIFY"] is False
            init["wall_time"] = lambda: self.context.current_dt.strftime("%Y-%m-%dT%H:%M")
            init.update(JQ_LIVE_LOG=self.log_path, JQ_LIVE_OWNER="offline",
                        JQ_ORIGINAL_START=end)
        self.app["initialize"](self.context)

    def read(self, path):
        self.reads.append(path)
        if path == self.log_path:
            return self.log
        return self.files[path]


    def write(self,path,line,append):
        assert append and path==self.log_path
        self.writes.append((path,len(line.encode("utf8"))))
        self.log += line

    def order(self,symbol,qty):
        from types import SimpleNamespace as NS
        self.timeline.append((self.context.current_dt.isoformat(),"order",symbol,qty))
        i = len(self.orders)+1
        self.orders[i] = NS(order_id=i,security=symbol,filled=abs(qty),price=10.,amount=abs(qty),signed=qty,status="filled")
        order=self.orders[i]
        order.add_time=self.context.current_dt
        order.is_buy=qty>0
        order.commission=5.
        self.trades[i]=NS(time=self.context.current_dt,trade_id=i,order_id=i,amount=abs(qty),price=10.,security=symbol)
        portfolio=self.context.portfolio
        portfolio.cash-=qty*10+order.commission
        portfolio.available_cash=portfolio.cash
        portfolio.total_value-=order.commission
        portfolio.positions.setdefault(symbol,NS(total_amount=0)).total_amount+=qty
        return order

    def prices(self,codes,start_date,end_date,**kw):
        import pandas as pd
        assert end_date <= str(self.context.current_dt.date()) and self.context.current_dt.hour==15
        return pd.DataFrame([dict(dict(time=d,code=s,open=10.,close=10.,pre_close=10.,paused=0),**self.price.get((str(d),s),{}))
                             for d in self.days+self.future if start_date<=str(d)<=end_date for s in codes])

    def call(self,day,time):
        import datetime
        self.context.current_dt=datetime.datetime.strptime(day+" "+("09:30" if time=="open" else time),"%Y-%m-%d %H:%M")
        if time=="open":
            self.trades={k:v for k,v in self.trades.items() if str(v.time.date())==day}
        self.timeline.append((self.context.current_dt.isoformat(),"enter"))
        self.callbacks[time](self.context)
        self.timeline.append((self.context.current_dt.isoformat(),"return"))


class NativeTables(Platform):
    """Only for component tests injecting platform table changes into a tax ledger.

    No historical file can represent a live edit made between callbacks.
    Production selection, file binding and rehearsal use unmodified Platform.
    """
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        env = self.callbacks["open"].__globals__
        env["retry_events"] = env["retry_tables"]
        env["public_events"] = lambda day: [v for v in self.snapshot if v["known"]<day]

    def call(self,day,time):
        if not getattr(self.g,"prepared",None) and time=="15:30":
            env = self.callbacks["open"].__globals__
            self.context.current_dt = __import__("datetime").datetime.fromisoformat(day)
            self.snapshot = []
            def capture(stamp):
                self.snapshot = env["update_events"](stamp)
                return self.snapshot
            env["decide_events"] = capture
        super().call(day,time)
        self.callbacks["open"].__globals__["decide_events"] = self.app["update_events"]



@pytest.fixture(scope="module")
def platform_template(tmp_path_factory, real_module_temp):
    root = tmp_path_factory.mktemp("platform")
    home = setup_project(root)
    artifact = prepare(root, home, "platform", 1).with_name("strategy.py")
    return artifact.read_bytes()


@pytest.fixture
def platform_files(platform_template, tmp_path, monkeypatch):
    home = setup_project(tmp_path)
    artifact = tmp_path / "strategy.py"
    artifact.write_bytes(platform_template)
    monkeypatch.delitem(sys.modules, "JQAuditLog", raising=False)
    return home, artifact


@pytest.mark.real
def test_dynamic_sessions(platform_files,monkeypatch):
    home, file = platform_files
    h = Platform(home,file,monkeypatch,next_day="2024-01-03")
    h.call("2023-12-29","open")
    import pytest
    h.future=[]
    for d in h.days[:60]:
        h.price[(str(d),h.g.cfg.codes[0])]=dict(paused=1)
    with pytest.raises(ValueError,match="历史"):
        h.call("2023-12-29","15:30")
    h.call("2023-12-29","15:40")
    h.price={key:v for key,v in h.price.items() if "paused" not in v}
    h.call("2023-12-29","15:30")
    import datetime
    h.future=[datetime.date(2024,1,2)]
    assert "sessions" in h.log
    assert h.g.next_day=="2024-01-02" and h.g.forecast and not h.orders
    h.call("2023-12-29","15:40")
    h.call("2024-01-02","open")
    assert h.orders
    before=len(h.orders)
    h.call("2024-01-02","open")
    assert len(h.orders)==before
    # The same artifact embeds the same log token. Each independent replay owns its writer.
    monkeypatch.delitem(sys.modules, "JQAuditLog", raising=False)
    prior=Platform(home,file,monkeypatch,"2023-12-26")
    prior.call("2023-12-26","15:30")
    assert prior.g.next_day is None and not prior.orders


@pytest.mark.real
def test_dynamic_actions(platform_files,monkeypatch):
    import pytest
    home, file = platform_files
    h=NativeTables(home,file,monkeypatch)
    cash=dict(id=2,code="511090",event_id=404001,pub_date="2023-12-28",process_id=405002,
              record_date="2024-01-02",ex_date="2024-01-03",pay_date="2024-01-05",proportion=1.5)
    h.events["fund"]=[cash,dict(cash,id=3,dividend_cancel_date="2023-12-28"),dict(cash,id=4,pub_date="2024-01-02")]
    h.call("2023-12-29","15:30")
    assert "511090.XSHG" in h.log
    h.call("2024-01-02","open")
    h.callbacks["open"].__globals__["DIVIDENDS"]=[]
    h.call("2024-01-02","15:30")
    assert sum(r[-1] for _,r in h.g.book.registered)==1.5*h.g.book.quantity()[1]>0
    assert "equity_events" in h.log
    h.events["fund"]=[cash,dict(cash,ex_date="2024-01-04")]
    import datetime
    h.future.append(datetime.date(2024,1,3))
    h.call("2024-01-03","open")
    assert "511090" in h.g.equity_block and not any(o["qty"]>0 for o,_ in h.g.requests)
    assert h.g.equity_block
    with pytest.raises(ValueError,match="511090"):
        h.call("2024-01-03","15:30")
    assert "pending_equity" in h.log
    h.events["fund"]=[cash,dict(cash,id=3,dividend_cancel_date="2023-12-28")]
    h.price[("2024-01-03","511090.XSHG")]=dict(paused=1)
    h.price[("2024-01-04","511090.XSHG")]=dict(pre_close=8.5)
    entitlement = 1.5*h.g.book.quantity()[1]
    h.context.portfolio.cash += entitlement
    h.context.portfolio.available_cash += entitlement
    h.context.portfolio.total_value += entitlement
    for day in ("2024-01-03","2024-01-04","2024-01-05"):
        if day>"2024-01-03":
            h.future.append(datetime.date.fromisoformat(day))
        if day>"2024-01-03":
            h.call(day,"open")
        h.call(day,"15:30")
        if day=="2024-01-03":
            assert h.g.last_row["platform"]["verified"]
            bridge = h.g.last_row["platform"]["bridge"]
            assert bridge["timing_gap"] == bridge["platform_dividend"] == entitlement
            assert bridge["tax_total"] == 0
            assert h.g.last_row["platform"]["mark_difference"]>0
        if day<"2024-01-05":
            assert h.g.last_row["account"]["pending"]>0
    from scripts.joinquant_sync.shared_log import restore_daily
    report=restore_daily(h.log.encode(),active=True)
    assert any(x["amount"]>0 and x["security"]=="511090.XSHG" and x["price"]==8.5 for x in report["positions"])
    assert report["balances"][-1]["cash"]==sum(h.g.book.cash)
    assert h.g.last_row["account"]["pending"]==0
    assert h.g.last_row["platform"]["verified"]
    assert h.g.last_row["platform"]["bridge"]["dividend_gap"] == 0
    assert sum(v[-1] for v in h.g.last_row["account"]["dividends"])>0


@pytest.mark.real
@pytest.mark.parametrize("ratio,ex",[(5.,3),(.5,4)])
def test_native_split(platform_files,monkeypatch,ratio,ex):
    import datetime
    from types import SimpleNamespace as NS
    home, file = platform_files
    h=NativeTables(home,file,monkeypatch)
    symbol="513100.XSHG"
    h.events["fund"]=[dict(id=3,code="513100",pub_date="2023-12-28",event_id=404002,
                           process_id=405002,ex_date="2024-01-0"+str(ex),split_ratio=ratio)]
    h.call("2023-12-29","15:30")
    h.call("2024-01-02","open")
    h.call("2024-01-02","15:30")
    qty=h.g.book.quantity()[3]
    assert qty>0
    count=len(h.orders)
    for d,multiple in ((3,1),(4,ratio)):
        day="2024-01-0"+str(d)
        h.future.append(datetime.date(2024,1,d))
        h.context.portfolio.positions[symbol]=NS(total_amount=qty*multiple)
        h.price[(day,symbol)]=dict(open=10/multiple,pre_close=10/multiple,close=10/multiple,paused=int(d==3))
        old=h.api["get_current_data"]()
        old[symbol].day_open=10/multiple
        old[symbol].paused=d==3
        h.callbacks["open"].__globals__["get_current_data"]=lambda:old
        h.call(day,"open")
        if d==4:
            original=h.events["fund"]
            for changed in ([],[dict(original[0],split_ratio=4)]):
                h.events["fund"]=changed
                for _ in range(2):
                    with pytest.raises(ValueError,match="513100.*2024-01-0"+str(ex)+".*重放"):
                        h.call(day,"15:30")
            h.events["fund"]=original
        h.call(day,"15:30")
        assert h.g.book.quantity()[3]==qty*multiple
        assert len(h.orders)==count and h.g.book.guard.action!="exit"


@pytest.mark.real
def test_archive_switch():
    import pandas as pd
    data=ROOT/"joinquant/strategies/strategy-002/backtests/12/data"
    def rows(name):
        frame=pd.read_parquet(data/(name+".parquet"))
        return frame[(frame.security=="513100.XSHG") & frame.time.astype(str).str[:10].isin(["2022-01-13","2022-01-14"])]
    assert list(rows("positions").sort_values("time").amount)==[24200,121000]
    assert rows("orders").empty


@pytest.mark.real
@pytest.mark.parametrize("multiple,price",[(1,2.),(5,10.)])
def test_unsynced_units(platform_files,monkeypatch,multiple,price):
    from types import SimpleNamespace as NS
    import datetime
    home, file = platform_files
    h=NativeTables(home,file,monkeypatch)
    h.events["fund"]=[dict(id=4,code="513100",pub_date="2023-12-28",event_id=404002,
                           process_id=405002,ex_date="2024-01-03",split_ratio=5.)]
    h.call("2023-12-29","15:30")
    h.call("2024-01-02","open")
    h.call("2024-01-02","15:30")
    h.events["fund"]+=[dict(id=7,code="511090",pub_date="2023-12-29",event_id=404002,
                         process_id=405002,ex_date="2024-01-03",split_ratio=.5)]*2
    h.g.book.guard.action="exit"
    symbol="513100.XSHG"
    h.context.portfolio.positions[symbol]=NS(total_amount=h.g.book.quantity()[3]*multiple)
    current=h.api["get_current_data"]()
    current[symbol].pre_close=current[symbol].day_open=price
    h.callbacks["open"].__globals__["get_current_data"]=lambda:current
    h.future.append(datetime.date(2024,1,3))
    h.call("2024-01-03","open")
    assert h.g.blocked_codes=={symbol,"511090.XSHG"} and h.g.requests
    assert all(leg["symbol"]!=symbol and leg["qty"]<0 for leg,oid in h.g.requests if oid)
    assert any(oid for leg,oid in h.g.requests)


@pytest.mark.real
def test_initial_pending(platform_files,monkeypatch):
    import datetime
    home, file = platform_files
    h=NativeTables(home,file,monkeypatch)
    h.call("2023-12-29","15:30")
    h.events["fund"]=[dict(id=9,code="511090",pub_date="2023-12-29",process_id=None)]
    h.call("2024-01-02","open")
    assert not h.orders
    h.events["fund"]=[]
    h.call("2024-01-02","15:30")
    assert h.g.book.deferred
    h.future.append(datetime.date(2024,1,3))
    h.call("2024-01-03","open")
    assert h.orders
    h.price[("2024-01-03","511090.XSHG")]=dict(pre_close=7.)
    with pytest.raises(ValueError,match="511090"):
        h.call("2024-01-03","15:30")
    from scripts.joinquant_sync.shared_log import restore_daily
    report=restore_daily(h.log.encode(),active=True)
    assert report["events"][-1]["payload"]["orders"]
    del h.price[("2024-01-03","511090.XSHG")]
    h.call("2024-01-03","15:30")
    assert len(restore_daily(h.log.encode(),active=True)["orders"])==len(h.orders)


@pytest.mark.real
def test_trade_evidence(platform_files,monkeypatch):
    home, file = platform_files
    h=Platform(home,file,monkeypatch)
    h.call("2023-12-29","15:30")
    h.call("2024-01-02","open")
    assert h.orders
    item=h.trades.pop(1)
    with pytest.raises(ValueError,match="成交"):
        h.call("2024-01-02","15:30")
    h.trades[1]=item
    h.call("2024-01-02","15:30")
    evidence=h.g.last_row["platform"]
    assert evidence["verified"] and len(evidence["trades"])==len(h.orders)
    assert evidence["cash"]==h.context.portfolio.cash
    assert h.g.book.quantity()==evidence["quantities"]
    h.app["on_strategy_end"](h.context)
    from scripts.joinquant_sync.shared_log import restore_daily
    report=restore_daily(h.log.encode())
    assert len(report["orders"])==len(h.orders) and report["events"][-1]


@pytest.mark.real
@pytest.mark.parametrize("missing",["fee","tax","quantity"])
def test_unverified_platform(platform_files,monkeypatch,missing):
    home, file = platform_files
    h=Platform(home,file,monkeypatch)
    h.call("2023-12-29","15:30")
    h.call("2024-01-02","open")
    if missing=="fee":
        h.orders[1].commission=None
    elif missing=="tax":
        h.context.portfolio.cash-=.01
        h.context.portfolio.total_value-=.01
    else:
        h.context.portfolio.positions[h.orders[1].security].total_amount+=1
    h.call("2024-01-02","15:30")
    assert not h.g.last_row["platform"]["verified"]
    assert "暂停买入" in h.log and "目标" in h.log
    assert not any(o["qty"]>0 for o in h.g.forecast["orders"])
    assert "目标" in h.g.forecast["notice"]["text"] and "%" in h.g.forecast["notice"]["text"]
    with pytest.raises(ValueError,match="未核实 2024-01-02"):
        h.app["on_strategy_end"](h.context)
    assert "run_end" not in h.log


@pytest.mark.real
def test_platform_bounds(platform_files,monkeypatch):
    import datetime
    home, file = platform_files
    h=Platform(home,file,monkeypatch)
    h.context.portfolio.cash+=1
    with pytest.raises(ValueError,match="垫资"):
        h.call("2023-12-29","15:30")
    h.context.portfolio.cash-=1
    h.call("2023-12-29","15:30")
    def later(code,qty):
        result=h.order(code,qty)
        h.trades[result.order_id].time+=datetime.timedelta(minutes=1)
        return result
    h.callbacks["open"].__globals__["order"]=later
    h.call("2024-01-02","open")
    assert len(h.orders)==1
    h.call("2024-01-02","15:30")
    assert h.g.last_row["platform"]["verified"]
    h.context.portfolio.cash-=1
    h.context.portfolio.total_value-=1
    with pytest.raises(ValueError,match="终值"):
        h.app["on_strategy_end"](h.context)


@pytest.mark.real
@pytest.mark.parametrize("fill",[0,100])
def test_partial_and_retry(platform_files,monkeypatch,fill):
    import runpy
    from types import SimpleNamespace as NS
    home, file = platform_files
    h=Platform(home,file,monkeypatch)
    api=h.callbacks["open"].__globals__
    sent=[]
    fake=NS(report_signal_plan=lambda msg: sent.append(msg) or len(sent)>1)
    api.update(BACKTEST_NOTIFY="all",FeishuRelayTools=fake)
    h.call("2023-12-29","15:30")
    h.call("2023-12-29","15:40")
    h.call("2023-12-29","15:40")
    assert len(sent)==2 and sent[0]==sent[1] and "勿执行" in sent[0]["text"]
    assert "004 多资产长期配置" in sent[0]["text"]
    calls=[]
    def partial(code,qty):
        calls.append(code)
        if not fill:
            return None
        result=h.order(code,fill)
        result.amount=qty
        result.status="cancelled"
        return result
    api["order"]=partial
    h.call("2024-01-02","open")
    before=list(calls)
    from copy import deepcopy
    h.api["g"]=h.g=deepcopy(h.g)
    app=runpy.run_path(str(file),init_globals=h.api)
    app["on_open"].__globals__["order"]=partial
    app["on_open"](h.context)
    h.context.current_dt=h.context.current_dt.replace(hour=15)
    app["on_close"](h.context)
    app["on_close"](h.context)
    assert h.g.last_row["platform"]["verified"]
    assert before==calls and before
    assert sum(h.g.book.quantity())==fill
    assert h.g.last_row["rejected"]
    assert len(h.orders)==int(bool(fill))
    outcomes = h.g.last_row["outcomes"]
    if not fill:
        assert outcomes[0]["reason"] == "order_returned_none"
    else:
        assert outcomes[0]["filled"] == fill
    assert outcomes[1]["reason"] == "prior_shortfall"


@pytest.mark.real
def test_split_exit_notice(platform_files,monkeypatch):
    home, file = platform_files
    h=NativeTables(home,file,monkeypatch)
    h.events["fund"]=[dict(id=4,code="513100",pub_date="2023-12-28",event_id=404002,
                           process_id=405002,ex_date="2024-01-03",split_ratio=5.)]
    h.call("2023-12-29","15:30")
    with pytest.raises(ValueError,match="缺少交易日"):
        h.app["on_strategy_end"](h.context)
    h.call("2024-01-02","open")
    for symbol in h.g.cfg.codes:
        h.price[("2024-01-02",symbol)]=dict(close=9.)
    h.context.portfolio.cash-=.01
    h.context.portfolio.total_value-=sum(o.amount for o in h.orders.values())+.01
    h.call("2024-01-02","15:30")
    msg=h.g.forecast["notice"]
    assert "暂停买入" in msg["text"] and "目标" in msg["text"]
    assert sum(o["qty"] for o in msg["orders"] if o["j"]==3)==-5*h.g.book.quantity()[3]<0


@pytest.mark.real
def test_no_relay_import(platform_files, tmp_path, monkeypatch):
    home, file = platform_files
    monkeypatch.delitem(sys.modules, "FeishuRelayTools", raising=False)
    marker = home/"registered"
    (home/"FeishuRelayTools.py").write_text(
        f"open({str(marker)!r}, 'w').close()\nraise AssertionError('order hooks registered')")
    monkeypatch.syspath_prepend(str(home))
    h = Platform(home, file, monkeypatch)
    h.call("2023-12-29", "15:30")
    h.call("2024-01-02", "open")
    h.call("2024-01-02", "15:30")
    import datetime
    import runpy
    from copy import deepcopy
    h.future.append(datetime.date(2024, 1, 3))
    h.api["g"] = h.g = deepcopy(h.g)
    app = runpy.run_path(str(file), init_globals=h.api)
    h.context.current_dt = datetime.datetime(2024, 1, 3, 9, 30)
    h.trades.clear()
    app["on_open"](h.context)
    h.context.current_dt = h.context.current_dt.replace(hour=15, minute=30)
    app["on_close"](h.context)
    app["deliver"](h.context)
    app["on_strategy_end"](h.context)
    assert len(h.orders) > 1 and "offline" in h.log and not marker.exists()
    for line in ("import FeishuRelayTools as relay", "import UnknownRelay",
                 "from jqdata import send_message as relay", "jqdata.send_message('test')",
                 "from jqdata import *", "import math as NOTIFY",
                 "x: __import__('FeishuRelayTools')"):
        unsafe = tmp_path/"unsafe.py"
        unsafe.write_bytes(file.read_bytes() + f"{line}\n".encode())
        checks = cli(tmp_path, "backtest", "check", "--source", unsafe, status=2)["checks"]
        assert checks["notice"]["status"] == "failed"


@pytest.mark.real
def test_sender_timeout(platform_files, monkeypatch):
    import runpy
    from types import SimpleNamespace
    home, file = platform_files
    h = Platform(home, file, monkeypatch)
    sent = []

    def send(message):
        sent.append(message)
        raise TimeoutError()

    relay = SimpleNamespace(report_signal_plan=send)
    h.callbacks["open"].__globals__.update(BACKTEST_NOTIFY="all", FeishuRelayTools=relay)
    h.call("2023-12-29", "15:30")
    app = runpy.run_path(str(file), init_globals=h.api)
    app["deliver"].__globals__.update(BACKTEST_NOTIFY="all", FeishuRelayTools=relay)
    app["deliver"](h.context)
    assert len(sent) == 1 and "unknown" in h.log
    h.call("2024-01-02", "open")
    assert h.orders


@pytest.mark.real
def test_old_rights(platform_files, monkeypatch):
    home, file = platform_files
    import pandas as pd
    h = Platform(home, file, monkeypatch, days=list(pd.bdate_range("2023-06-13","2023-12-29").date))
    h.events["fund"].append(dict(id=99335, code="511090", pub_date="2023-05-31",
        record_date="2023-05-29", ex_date="2023-05-30", event_id=404003, split_ratio=.01))
    h.events["stock"].extend([
        dict(id=141322,code="600900.XSHG",implementation_pub_date="2005-08-09",
             a_registration_date="2005-08-11",a_bonus_date="2005-08-17",
             transfer_ratio=.421,bonus_ratio_rmb=1.74,plan_progress="实施方案"),
        dict(id=141331,code="600900.XSHG",implementation_pub_date="2010-07-14",
             a_registration_date="2010-07-19",a_xr_date="2010-07-20",a_bonus_date="2010-07-23",
             transfer_ratio=5.,bonus_ratio_rmb=3.2199,plan_progress="实施方案")])
    h.price[("2023-06-13","511090.XSHG")] = dict(pre_close=100.597)
    h.events["stock"][0].update(implementation_pub_date="2023-07-17", id=268802)
    h.call("2023-12-29", "15:30")
    assert h.g.event_inputs[0][0][-1] == pytest.approx(.8533)
    paused = Platform(home, file, monkeypatch, days=h.days)
    paused.events["fund"] = h.events["fund"]
    paused.price[("2023-06-13","511090.XSHG")] = dict(paused=1, pre_close=100.597)
    with pytest.raises(ValueError, match="511090"):
        paused.call("2023-12-29", "15:30")
    for value in (0, None):
        bad = Platform(home, file, monkeypatch)
        bad.events["stock"].append(dict(h.events["stock"][2], transfer_ratio=value))
        with pytest.raises(ValueError, match="600900.*送转"):
            bad.call("2023-12-29", "15:30")
    for change in (dict(id=123), dict(transfer_ratio=.4), dict(plan_progress="取消")):
        bad = Platform(home, file, monkeypatch)
        bad.events["stock"].append(dict(h.events["stock"][1], **change))
        with pytest.raises(ValueError, match="600900"):
            bad.call("2023-12-29", "15:30")
    for change in (dict(id=123), dict(pay_date="2023-06-14"), dict(process_id=405003),
                   dict(ex_date=None), dict(split_ratio=2)):
        bad = Platform(home, file, monkeypatch, days=h.days)
        bad.price.update(h.price)
        bad.events["fund"] = [dict(h.events["fund"][0], **change)]
        with pytest.raises(ValueError, match="511090"):
            bad.call("2023-12-29", "15:30")

    bad = Platform(home, file, monkeypatch)
    bad.price[("2023-07-21","600900.XSHG")].update(high_limit=23.71)
    with pytest.raises(ValueError, match="600900"):
        bad.call("2023-12-29", "15:30")


@pytest.mark.real
def test_stock_tax_bridge(platform_files, monkeypatch):
    import datetime
    home, file = platform_files
    h = NativeTables(home, file, monkeypatch)
    h.future.append(datetime.date(2024, 1, 3))
    h.events["stock"].append(dict(id=2, code="600900.XSHG", implementation_pub_date="2023-12-28",
        a_registration_date="2024-01-02", a_xr_date="2024-01-03", a_bonus_date="2024-01-03", bonus_ratio_rmb=8.))
    h.call("2023-12-29","15:30")
    h.call("2024-01-02","open")
    h.call("2024-01-02","15:30")
    gross = .8*h.g.book.quantity()[-1]
    assert gross > 0
    h.price[("2024-01-03","600900.XSHG")] = dict(pre_close=9.2)
    h.context.portfolio.cash += gross*.8
    h.context.portfolio.total_value += gross*.8
    h.call("2024-01-03","open")
    h.call("2024-01-03","15:30")
    h.call("2024-01-03","15:30")
    p = h.g.last_row["platform"]
    assert p["verified"] and p["dividend_before_tax"] == gross
    assert p["bridge"]["tax_total"] == pytest.approx(.2*gross)
    assert p["bridge"]["timing_gap"] == 0


@pytest.mark.real
def test_prepare_record_date(platform_files, monkeypatch):
    home, file = platform_files
    h = NativeTables(home, file, monkeypatch)
    h.events["fund"].append(dict(id=4, code="511090", pub_date="2023-12-27",
        record_date="2023-12-29", ex_date="2024-01-02", pay_date="2024-01-03",
        event_id=404001, process_id=405002, proportion=.5))
    h.price[("2024-01-02","511090.XSHG")] = dict(pre_close=9.5)
    h.call("2023-12-29","15:30")
    h.call("2024-01-02","open")
    h.call("2024-01-02","15:30")
    p = h.g.last_row["platform"]
    assert h.g.book.quantity()[1] > 0 and p["verified"] and p["bridge"]["platform_dividend"] == 0


@pytest.mark.real
@pytest.mark.parametrize("legacy", [False, True])
def test_precision_scope(tmp_path, legacy):
    case = tmp_path/"legacy.json"
    case.write_text(json.dumps(dict(project_id="m09", scenario_id="case-1")))
    args = ["--scenario", case] if legacy else []
    result = cli(tmp_path, "guard-run", "--m09", "--start", "2024-01-02", "--until", "2024-01-02",
                 "--snapshot", "unused", "--jq-fill-precision", "--out", tmp_path/"none.json",
                 *args, entry=LOCAL, status=2)
    assert "strategy-004" in result["reason"]


def test_raw_difference(monkeypatch):
    monkeypatch.syspath_prepend(str(SKILL))
    from scripts.research.parity import compare_records
    day = "2024-01-02"
    account = dict(equity=100, performance_value=1, gross_annualized=0, net_annualized=0, protection_value=1)
    local = dict(request={}, config=dict(parameters=dict(FastWindow=1, SlowWindow=2, Own=100), universe=[]),
                 daily=[dict(day=day, quotes=[], initial=dict(signal_date="2023-12-29"), account=account,
                             plan=1, orders=[dict(qty=100)])])
    close = dict(day=day, raw_quotes=[], account=account, platform=dict(verified=True, cash=100,
                 total_value=100, quantities=[]), requests=[], outcomes=[], plan=1.0000000001, orders=[])
    rows = dict(events=[dict(event="prepare", payload=dict(preview=local["daily"][0]["initial"])),
                        dict(event="open", payload=dict(day=day)), dict(event="close", payload=close)])
    platform = {day:dict(balances=[dict(cash=100,total_value=100)], results=[dict(returns=0)],
                         positions=[], orders=[])}
    report = compare_records(local, rows, platform, 100)
    assert dict(day=day, field="orders[0]", local=dict(qty=100), cloud="<missing>") in report["differences"]
    close["orders"] = local["daily"][0]["orders"]
    report = compare_records(local, rows, platform, 100)
    assert not report["summary"]["consistent"]
    assert report["differences"] == [dict(day=day, field="plan", local=1, cloud=close["plan"])]


@pytest.mark.real
def test_complete_rights(platform_files,monkeypatch):
    import datetime
    from copy import deepcopy
    home, file = platform_files
    h = NativeTables(home,file,monkeypatch)
    h.call("2023-12-29","15:30")
    original = deepcopy(h.g.event_history)
    assert len(h.queries)==2
    changes = dict(id=2,code="511090",event_id=404001,pub_date="2023-12-31",process_id=405002,
                   record_date="2024-01-04",ex_date="2024-01-05",pay_date="2024-01-09",proportion=1.5)
    h.events["fund"]=[changes]
    h.call("2024-01-02","open")
    assert h.g.event_inputs[0][0][-1]==1.5
    assert original != h.g.event_history
    assert h.queries[-1][:2]==("stock",False)
    api = h.callbacks["open"].__globals__
    update = api["update_events"]
    for day in ("2024-01-02","2024-01-03","2024-01-04"):
        h.context.current_dt=datetime.datetime.fromisoformat(day)
        count = len(h.queries)
        if day=="2024-01-03":
            changes["proportion"]=2.
        if day=="2024-01-04":
            changes["dividend_cancel_date"]="2024-01-03"
        got = update(day)
        assert len(h.queries)==count+2 and all(not q[1] and q[2]=="2000-01-01" for q in h.queries[count:])
        assert got==list(api["native_events"](day))
        assert update(day)==got
        if day=="2024-01-03":
            assert got[0]["cash"]==2.
        if day=="2024-01-04":
            assert all(e["source"]!="fund" for e in got)
    stock = dict(id=3, code="600900.XSHG",implementation_pub_date="2023-10-01",
                 a_registration_date="2024-01-08",a_xr_date="2024-01-09",
                 a_bonus_date="2024-01-09",bonus_ratio_rmb=8.)
    h.events["stock"].append(stock)
    for value in (8.,9.,None,"delete"):
        if value=="delete":
            h.events["stock"].pop()
            with pytest.raises(ValueError,match="消失"):
                update(day)
            h.events["stock"].append(stock)
        elif value is None:
            stock["bonus_cancel_pub_date"]="2024-01-03"
        else:
            stock["bonus_ratio_rmb"]=value
        assert update(day)==list(api["native_events"](day))
    ok = deepcopy(h.g.event_history)
    h.events["stock"]=[]
    with pytest.raises(ValueError,match="既有权益"):
        update(day)
    assert ok==h.g.event_history
    h.events["fund"]=[changes]*3000
    with pytest.raises(ValueError,match="不完整"):
        update(day)
    assert ok==h.g.event_history


@pytest.mark.real
def test_history_vs_delta(platform_files,monkeypatch):
    import datetime
    import time
    from copy import deepcopy
    home, file = platform_files
    def replay(full):
        monkeypatch.delitem(sys.modules, "JQAuditLog", raising=False)
        h = NativeTables(home,file,monkeypatch)
        h.events["fund"]=[dict(id=44,code="511090",event_id=404001,pub_date="2023-12-28",
             process_id=405002,record_date="2024-01-10",ex_date="2024-01-11",
             pay_date="2024-01-15",proportion=1.5)]
        stock = dict(id=2,code="600900.XSHG",implementation_pub_date="2023-12-28",
                     a_registration_date="2024-01-02",a_xr_date="2024-01-03",
                     a_bonus_date="2024-01-03",bonus_ratio_rmb=8.)
        h.events["stock"].append(stock)
        h.call("2023-12-29","15:30")
        days = []
        h.queries.clear()
        start = time.perf_counter()
        for day in ("2024-01-02","2024-01-03","2024-01-04","2024-01-05"):
            if day>"2024-01-02":
                h.future.append(datetime.date.fromisoformat(day))
            if full or day=="2024-01-04":
                h.g.event_history = {}
            if day=="2024-01-03":
                gross = .8*h.g.book.quantity()[-1]
                h.price[(day,"600900.XSHG")] = dict(pre_close=9.2)
                h.context.portfolio.cash += gross*.8
                h.context.portfolio.total_value += gross*.8
                h.events["fund"].append(dict(h.events["fund"][0],code="513100",id=45,
                                              pub_date="2023-11-25"))
            if day=="2024-01-05":
                h.events["fund"][-1]["dividend_cancel_date"]="2024-01-04"
            h.call(day,"open")
            h.call(day,"15:30")
            row=deepcopy(h.g.last_row)
            preview=row.get("preview") or {}
            if preview.get("plan_id"):
                assert preview["plan_id"].startswith(h.g.audit_path+"/")
                preview["plan_id"]=preview["plan_id"][len(h.g.audit_path):]
            days.append(row)
        print(full,len(h.queries),sum(q[-1] for q in h.queries),
              sum(not q[-1] for q in h.queries),sum(q[1] for q in h.queries),
              time.perf_counter()-start)
        assert gross>0
        assert days[1]["platform"]["bridge"]["tax_total"]==pytest.approx(.2*gross)
        stock["bonus_ratio_rmb"]=9.
        if full:
            h.g.event_history={}
        h.future.append(datetime.date(2024,1,8))
        h.call("2024-01-08","open")
        assert h.g.equity_block
        with pytest.raises(ValueError,match="600900") as failure:
            h.call("2024-01-08","15:30")
        return days,h.g.equity_block,str(failure.value)
    a,b=replay(False),replay(True)
    for x,y in zip(a[0],b[0]):
        for k in x: assert x[k]==y[k],(x["day"],k,x[k],y[k])
    assert a==b

@pytest.mark.real
def test_query_cost(platform_files,monkeypatch):
    import time
    home, file = platform_files
    h=NativeTables(home,file,monkeypatch)
    h.events["stock"].append(dict(h.events["stock"][0],id=2,implementation_pub_date="2023-12-28",
        a_registration_date="2024-01-02",a_xr_date="2024-01-03",a_bonus_date="2024-01-03"))
    h.call("2023-12-29","15:30")
    from jqdata import query,finance
    t=finance.STK_XR_XD
    def measure(narrow,start,copies):
        h.queries.clear()
        begin=time.perf_counter()
        for _ in range(100*copies):
            q=query(t.id,t.implementation_pub_date,t.id==2) if narrow else query(t)
            result=finance.run_query(q.filter(["600900.XSHG"],"2023-12-29",start))
        print(narrow,start,copies,len(h.queries),sum(q[-1] for q in h.queries),
              sum(not q[-1] for q in h.queries),time.perf_counter()-begin)
        return result.id.tolist()
    assert measure(False,"2000-01-01",1)==measure(True,"2000-01-01",1)==[268802,2]
    assert measure(False,"2023-12-27",1)==measure(False,"2023-12-27",2)==[2]

@pytest.mark.real
def test_profile_choice(tmp_path,monkeypatch):
    from scripts.joinquant_sync.archive import classify_performance_profile
    home=setup_project(tmp_path)
    for diagnostic in (False,True):
        if diagnostic:
            module=home/"m09_joinquant.py"
            module.write_text(module.read_text().replace("# diagnostic only","enable_profile()"))
        file=prepare(tmp_path,home,"mode"+str(int(diagnostic)),1).with_name("strategy.py")
        h=Platform(home,file,monkeypatch)
        code=file.read_text()
        assert h.profiles==([True] if diagnostic else [])
        report=classify_performance_profile(code,surface_supported=True)
        assert report["status"]==("failed" if diagnostic else "missing_at_source")
        if diagnostic:
            assert classify_performance_profile(code,surface_supported=True,
                payload=b"Timer unit: 1\nTotal time: 1\nLine #")["status"]=="complete"
        h.call("2023-12-29","15:30")
        assert h.g.timings["preview"][0]==1 and h.g.timings["prices"][0]==1
        assert h.g.timings["query"][0]==2

@pytest.mark.real
def test_physical_batches(platform_files,monkeypatch):
    import datetime
    import time
    from scripts.joinquant_sync.shared_log import restore_daily
    home, file = platform_files
    def run(batch,broken=False,trace=False):
        monkeypatch.delitem(sys.modules, "JQAuditLog", raising=False)
        h=Platform(home,file,monkeypatch)
        api=h.callbacks["open"].__globals__
        h.call("2023-12-29","15:30")
        assert len(h.log.splitlines())==2
        if batch:
            h.g.timings["day_write"][1]=3.01
        start=time.perf_counter()
        previous=sys.gettrace()
        def count(frame,event,arg):
            return count
        try:
            if trace:
                sys.settrace(count)
            for i in (2,3,4,5,8,9,10,11,12,15,16):
                if i>2:
                    h.future.append(datetime.date(2024,1,i))
                day=str(h.future[-1])
                h.call(day,"open")
                h.call(day,"15:30")
                assert len(h.log.splitlines())==2+(len(h.g.sessions)//10*10 if batch else len(h.g.sessions))
        finally:
            sys.settrace(previous)
        if batch:
            with pytest.raises(ValueError):
                restore_daily(h.log.encode())
        if broken:
            calls=[]
            def fail(path,line,append):
                calls.append(path)
                raise OSError("lost batch")
            api["write_file"]=fail
            with pytest.raises(OSError):
                api["on_strategy_end"](h.context)
            with pytest.raises(ValueError):
                api["on_strategy_end"](h.context)
            assert len(calls)==1 and "run_end" not in h.log
            return
        api["on_strategy_end"](h.context)
        print(batch,trace,h.g.timings,time.perf_counter()-start,len(h.log.encode()))
        raw=h.log.encode()
        rows=raw.splitlines(True)
        assert len(rows)==14
        from scripts.joinquant_sync.shared_log import replay
        from scripts.joinquant_sync.archive import detect_attribution_writer, AttributionIncomplete
        writer=detect_attribution_writer(file.read_text())
        report=replay(raw,writer,"2023-12-29","2024-01-16")
        for corrupted in (rows[:-1],rows[:2]+rows[1:],rows[:1]+rows[2:4]+rows[1:2]+rows[4:],
                          [rows[0],rows[1].replace(h.g.audit_path[:-6].encode(),b"other")]+rows[2:]):
            with pytest.raises((ValueError,AttributionIncomplete)):
                replay(b"".join(corrupted),writer,"2023-12-29","2024-01-16")
        return json.dumps(report,sort_keys=True,default=str).replace(h.g.audit_path[:-6],"RUN")
    daily=run(False)
    assert run(True)==daily
    assert run(False,trace=True)==daily
    run(True,broken=True)

@pytest.mark.real
def test_batch_bytes(platform_files,monkeypatch):
    home, file = platform_files
    h=Platform(home,file,monkeypatch)
    h.call("2023-12-29","15:30")
    api=h.callbacks["open"].__globals__
    h.g.timings["day_write"][1]=3.
    api["_append"](h.context,"day",data="at boundary")
    assert len(h.log.splitlines())==3
    sizes=[]
    def record(path,line,append):
        sizes.append(len(line.encode()))
        h.write(path,line,append)
    api["write_file"]=record
    large="大"*200000
    h.g.timings["day_write"][1]=0.
    api["_append"](h.context,"day",data=large)
    assert max(sizes)<=256*1024
    sizes.clear()
    h.g.timings["day_write"][1]=3.01
    api["_append"](h.context,"day",data="small")
    assert not sizes
    api["_append"](h.context,"day",data=large)
    assert max(sizes)<=256*1024
    assert json.loads(h.log.splitlines()[-1])["data"]==large
    assert api["jq_logger"].inspect_log(h.log,h.g.audit_path[:-6])[0]==6
    h.context.run_params.type="sim_trade"
    h.g.live=True
    api["_append"](h.context,"day",data="live")
    assert len(h.log.splitlines())==7 and not h.g.batch_lines


@pytest.mark.real
def test_source_rehearsals(tmp_path, monkeypatch):
    from playwright.sync_api import Browser, BrowserType

    launch, new_context = BrowserType.launch, Browser.new_context
    browsers, contexts, closed = [], [], []

    def start(engine, **options):
        browser = launch(engine, **options)
        browsers.append(browser)
        return browser

    def fresh(browser, **options):
        assert not browser.contexts and options["offline"] and options["service_workers"] == "block"
        context = new_context(browser, **options)
        assert not context.pages and not context.cookies()
        context.on("close", lambda ctx: closed.append(ctx))
        contexts.append(context)
        return context

    monkeypatch.setattr(BrowserType, "launch", start)
    monkeypatch.setattr(Browser, "new_context", fresh)
    home = setup_project(tmp_path)
    for index in (1, 2):
        run = "trial" + str(index)
        prepare(tmp_path, home, run, index)
        report = cli(tmp_path, "backtest", "rehearse", "--run", run)
        assert report["offline"] and report["compiles"] == report["submits"] == 1
        assert len(set(report["paths"])) == 2
        assert not browsers[-1].is_connected()
    assert len(set(contexts)) == 10 and contexts == closed
    assert len(browsers) == 2

    from joinquant_sync import rehearsal

    def fail(*args):
        raise ValueError("interrupted rehearsal")

    monkeypatch.setattr(rehearsal.editor, "inspect", fail)
    failure = cli(tmp_path, "backtest", "rehearse", "--run", run, status=2)
    assert failure["reason"] == "interrupted rehearsal"
    assert len(contexts) == 11 and closed == contexts
    assert len(browsers) == 3 and not browsers[-1].is_connected()


@pytest.mark.real
@pytest.mark.extended_rehearsal
def test_independent_project_rounds(tmp_path, offline_browser):
    """Exercise a different module, calendar, capital and parameter domain through the CLI."""
    import hashlib
    import shutil

    (tmp_path/".local").mkdir()
    project = "strategy-827"
    home = tmp_path / "joinquant" / "strategies" / project / "research"
    home.mkdir(parents=True)
    library = tmp_path / "joinquant/libraries/JQAuditLog.py"
    library.parent.mkdir()
    shutil.copyfile(ROOT / "joinquant/libraries/JQAuditLog.py",library)
    baseline = home/"baseline.json"
    baseline.write_text(json.dumps(dict(project_id=project, universe=["a"],
        parameters=dict(speed=1),expansion=dict(fields={"parameters.speed":[1,9]},constraints=[],pool=["a","b"]))))
    (home/"independent.py").write_text(f"""
import JQAuditLog as jq_logger
SCENARIO = None
PLATFORM_CAPITAL = None
JQ_COMPILE_LOG = ""
JQ_AUTO_AUDIT_PATH = ""
JQ_LIVE_LOG = "inactive"
JQ_LOG_RELEASE = "2.0.0"
JQ_LIBRARY_SHA = "{hashlib.sha256(library.read_bytes()).hexdigest()}"
NOTIFY = False
BACKTEST_NOTIFY = "off"
FeishuRelayTools = None
def initialize(ctx):
    ctx.value = SCENARIO['parameters']['speed']
def audit_event(ctx):
    path = {{"simple_backtest":JQ_COMPILE_LOG,"full_backtest":JQ_AUTO_AUDIT_PATH}}[ctx.mode]
    return jq_logger.append_event(read_file,write_file,path,path[:-6],0,'run_start',dict(run_type=ctx.mode))
""")
    cli(tmp_path,"study","question","--id","portable","--strategy",project,"--text","different",entry=LOCAL)
    seen = set()
    for i in (1,3,5):
        run = f"sample-{i}"
        scenario = tmp_path/(run+".json")
        cli(tmp_path, "expand","--baseline",baseline,"--axis",f"parameters.speed=[{i}]",
            "--select","case-1","--out",scenario,entry=LOCAL)
        manifest = home/"deployment.json"
        manifest.write_text(json.dumps(dict(project_id=project,modules=["independent"],
            start_date=f"2022-0{i}-03",end_date="2022-09-30",capital=12345*i)))
        report = cli(tmp_path,"backtest","prepare","--project",manifest,"--run",run,
                     "--study","portable","--account","different","--scenario",scenario)
        assert report["settings"]["capital"] == str(12345*i)
        assert report["settings"]["start_date"] == f"2022-0{i}-03"
        check = cli(tmp_path,"backtest","rehearse","--run",run)
        assert check["compiles"] == check["uploads"] == check["submits"] == 1
        assert len(set(check["paths"])) == 2 and not seen.intersection(check["paths"])
        seen.update(check["paths"])
        file=tmp_path/".local"/("backtest-"+run)/"strategy.py"
        actual = subprocess.check_output([sys.executable,"-I","-B","-c",
            "import sys,runpy;sys.path.insert(0,'joinquant/libraries');"
            "d=runpy.run_path(sys.argv[1]);print(d['SCENARIO']['parameters']['speed'])",
            str(file)],cwd=tmp_path)
        assert int(actual) == i
