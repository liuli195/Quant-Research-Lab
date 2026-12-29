"""Offline public deployment commands."""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / ".agents/skills/quant-research"


def cli(root, *args, status=0, skill=SKILL, entry="jq_sync.py"):
    result = subprocess.run([sys.executable, str(skill/"scripts"/entry), *map(str,args)],
                            cwd=root, env=dict(os.environ, QUANT_PROJECT_ROOT=str(root),
                                              PYTHONPATH="", PYTHONIOENCODING="utf-8"),
                            text=True, encoding="utf8", capture_output=True, timeout=35)
    assert result.returncode == status, (result.stdout, result.stderr)
    return json.loads(result.stdout)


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
        return cli(cwd, "expand", "--baseline", baseline, *args, entry=LOCAL, skill=skill, status=status)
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
        assert cli(tmp_path,"backtest","rehearse","--run",run)["offline"]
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
    def __init__(self, home, file, monkeypatch, end="2023-12-29", next_day="2024-01-02",days=None):
        import runpy
        import pandas as pd
        from types import SimpleNamespace as NS
        monkeypatch.syspath_prepend(str(home.parents[2]/"libraries"))
        self.days = days or list(pd.bdate_range(end=end,periods=136).date)
        self.future = [pd.Timestamp(next_day).date()]
        self.g, self.callbacks, self.orders, self.messages = NS(), {}, {}, []
        self.context = NS(run_params=NS(type="full_backtest"),
                          portfolio=NS(cash=2150000.,available_cash=2150000.,total_value=2150000.,positions={}))
        self.log = ""
        self.price = {("2023-07-21","600900.XSHG"):dict(pre_close=9.15)}
        self.api = dict(g=self.g,set_option=lambda *a:None,run_daily=lambda f,time,**k:self.callbacks.update({time:f}),
            get_all_trade_days=lambda:self.days+self.future,
            get_price=self.prices, get_current_data=lambda:{s:NS(day_open=10.,high_limit=11.,low_limit=9.,paused=False)
                                                            for s in self.g.cfg.codes},
            order=self.order,get_orders=lambda:self.orders,log=NS(info=self.messages.append,warning=self.messages.append),
            set_order_cost=lambda *a,**k:None, OrderCost=dict,set_slippage=lambda *a,**k:None,PriceRelatedSlippage=float,
            read_file=lambda path:self.log,write_file=self.write)
        self.app = runpy.run_path(str(file),init_globals=self.api)
        self.app["initialize"](self.context)

    def write(self,path,line,append):
        assert append and path==self.app["JQ_AUTO_AUDIT_PATH"]
        self.log += line

    def order(self,symbol,qty):
        from types import SimpleNamespace as NS
        i = len(self.orders)+1
        self.orders[i] = NS(order_id=i,security=symbol,filled=abs(qty),price=10.,amount=abs(qty),status="filled")
        return self.orders[i]

    def prices(self,codes,start_date,end_date,**kw):
        import pandas as pd
        assert end_date <= str(self.context.current_dt.date()) and self.context.current_dt.hour==15
        return pd.DataFrame([dict(dict(time=d,code=s,open=10.,close=10.,pre_close=10.,paused=0),**self.price.get((str(d),s),{}))
                             for d in self.days+self.future if start_date<=str(d)<=end_date for s in codes])

    def call(self,day,time):
        import datetime
        self.context.current_dt=datetime.datetime.strptime(day+" "+("09:30" if time=="open" else time),"%Y-%m-%d %H:%M")
        self.callbacks[time](self.context)


def test_dynamic_sessions(tmp_path,monkeypatch):
    home = setup_project(tmp_path)
    file = prepare(tmp_path,home,"dynamic",1).with_name("strategy.py")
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
    prior=Platform(home,prepare(tmp_path,home,"prior",1).with_name("strategy.py"),monkeypatch,"2023-12-26")
    prior.call("2023-12-26","15:30")
    assert prior.g.next_day is None and not prior.orders
