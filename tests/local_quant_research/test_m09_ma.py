"""M09 index and recovery at the public command boundary, isolated markets only."""
import pytest

from test_allocation import allocation
from test_gold import LOCAL, cli
from test_guard import ANALYSIS, snapshot
from test_multiyear import START, END, alter

pytestmark = [pytest.mark.real, pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)]


def test_index(allocation):
    root, _ = allocation
    out = root / "index.json"
    cli(root, LOCAL, "guard-run", "--pure-index", "--start", START, "--until", END,
        "--snapshot", snapshot(root), "--out", out)
    result = cli(root, LOCAL, "guard-read", "--source", out)
    assert result["summary"]["warm"] == 36
    assert result["warm"][-1]["value"] == pytest.approx(1000)
    days = result["daily"]
    # Flat prices over dividend ex-date, split and payment; no second credit.
    assert [row["value"] for row in days[:8]] == pytest.approx([1000.]*8)
    assert days[0]["before"] == pytest.approx(result["warm"][-1]["weights"])
    assert days[8]["value"] > 1000 and days[8]["opening"] != days[8]["weights"]
    assert days[9]["before"] == pytest.approx(days[8]["weights"])
    assert days[20]["ma20"] == pytest.approx(sum(r["value"] for r in days[1:21])/20)
    for row in days:
        if row["target"]:
            distance = sum(abs(a-b) for a,b in zip(row["before"],row["target"]))
            assert row["traded"] == (distance > .10)
    assert any(row["traded"] for row in days)
    assert next(r for r in days if r["day"]=="2026-01-05")["value"] == pytest.approx(
        next(r for r in days if r["day"]=="2025-12-31")["value"])
    assert result["daily"][82]["ma120"] is None
    assert result["daily"][83]["ma120"] > 0
    assert cli(root, LOCAL, "guard-verify", "--source", out)["verified"]
    alter(out, lambda d:d["daily"][0].update(value=9))
    assert "mismatch" in cli(root, LOCAL, "guard-verify", "--source", out, ok=False)


def test_week_boundary(allocation):
    from test_m09_protected import revise_prices
    from test_allocation import MATRIX
    root, _ = allocation
    def gaps(r):
        sign = 1 if r["security"] in sorted(MATRIX["M"])[:3] else -1
        if r["date"] in ("2025-03-03", "2025-03-10", "2025-03-11"):
            delta = .10 if r["date"] == "2025-03-03" else .12
            price = float(r["close"])
            r.update(open=price*(1+delta*sign), high=price*1.14, low=price*.86,
                     high_limit=price*1.15, low_limit=price*.85)
    revise_prices(root, gaps)
    src = snapshot(root)
    def read(day, end="2025-03-12"):
        out = root / (day+end+src[:8]+".json")
        cli(root, LOCAL, "guard-run", "--pure-index", "--start", day, "--until", end,
            "--snapshot", src, "--out", out)
        return cli(root, LOCAL, "guard-read", "--source", out)["daily"]
    rows = read("2025-03-03")
    # Equal thirds of pairs, one half gaps up and half down. All close flat.
    assert rows[0]["value"] == pytest.approx(1000.)
    assert not rows[0]["traded"]
    assert rows[0]["ma20"] == pytest.approx(1000.)
    assert rows[5]["traded"]
    assert rows[5]["value"] == pytest.approx(500/.88 + 500/1.12)
    tuesday = read("2025-03-11")[0]
    assert tuesday["target"] is None
    assert tuesday["value"] == pytest.approx(1000.)
    revise_prices(root, lambda r: r.update(open=r["close"]) if r["date"]=="2025-03-10" else None)
    (root/".local/market-data").rename(root/"original-market")
    src = snapshot(root)
    changed = read("2025-03-03")
    assert changed[:5] == rows[:5]
    assert changed[5]["value"] == pytest.approx(1000.)


def test_bad_index_source(allocation):
    from test_gold import SCRIPTS
    from test_allocation import MATRIX, STOCK
    from test_m09_protected import revise_prices
    root, _ = allocation
    cmd = (SCRIPTS + "research/market_data/cli.py", "receive-mixed", "--source", root,
           "--root", root / ".local/market-data",
           *(part for s in MATRIX["M"] for part in ("--security", s)))
    actions = root / "actions.csv"
    original = actions.read_text()
    actions.write_text(original.replace("issuer", "wrong_source"))
    assert "source" in cli(root, *cmd, ok=False)
    actions.write_text(original)
    revise_prices(root, lambda r: r.update(open="") if r["security"] == STOCK else None)
    assert "missing" in cli(root, *cmd, ok=False)


@pytest.mark.parametrize("case", [*("A"+str(i) for i in range(1,5)),
                                  "B1","B2","B3",*("C"+str(i) for i in range(1,8))])
def test_restore(allocation, case):
    root, _ = allocation
    out = root / "ma.json"
    args = ("guard-run","--snapshot",snapshot(root),"--start",START,"--until",END,
            "--funding","C","--facility","capacity","--ma",case,"--out",out)
    cli(root, LOCAL, *args, timeout=240)
    import json
    days = cli(root, LOCAL,"guard-read","--source",out,timeout=240)["daily"]
    assert cli(root, LOCAL,"guard-verify","--source",out,timeout=240)["verified"]
    flat = next(i for i,d in enumerate(days) if i and not d["held"] and days[i-1]["held"])
    assert days[flat-1]["guard"]["action"] == -1 and days[flat]["day"] == "2026-01-07"
    index = {"A1":0,"A2":1,"A3":2,"A4":3,"B1":4,"B2":5,"B3":6}
    n = index[case] if case in index else int(case[1])-1
    x,y = [(0,20),(0,60),(0,100),(0,120),(20,60),(20,120),(60,120)][n]
    def above(i):
        row = days[i]["index"]
        return row[f"ma{x}" if x else "value"] > row[f"ma{y}"]
    signal = next((i for i in range(flat,len(days)) if above(i)
                   and (not case.startswith("C") or (i>flat and not above(i-1)))),None)
    actions = [i for i,d in enumerate(days) if d["guard"]["action"]==1]
    assert (actions[0] if actions else None) == signal
    if signal is not None:
        buy = days[signal+1]
        assert buy["bought"] and buy["drawn"] and not days[signal]["held"]
        assert buy["guard"]["peak"] == max(days[signal]["guard"]["value"],buy["guard"]["value"])
    if case == "A1":
        original = root/"original.json"
        cli(root,LOCAL,*args[:-4],"--first-cut","A","--out",original,timeout=240)
        before = json.loads(original.read_bytes())["daily"]
        assert [r["equity"] for r in days[:flat+1]] == [r["equity"] for r in before[:flat+1]]
        assert not before[flat]["held"]
        assert "ma" in cli(root, LOCAL,*args,"--wait","20",ok=False)
        alter(out, lambda r:r["request"].update(wait=20))
        assert "invalid ma" in cli(root, LOCAL,"guard-verify","--source",out,ok=False)


@pytest.mark.parametrize("case,drop", [("A1","12"),("A1","13"),("C1","13")])
def test_same_close_and_retry(allocation, case, drop):
    import json
    from test_allocation import STOCK
    from test_m09_protected import revise_prices
    root,_ = allocation
    last = {}
    def move(row):
        day, symbol = row["date"],row["security"]
        if day=="2026-01-07" and symbol==STOCK:
            row["low_limit"] = row["low"] = row["open"]
        if day<"2026-01-08":
            return
        price = last.get(symbol,float(row["open"]))
        blocked = day=="2026-01-09" or (day=="2026-01-12" and symbol==STOCK)
        rise = day=="2026-01-08" or (case=="A1" and day=="2026-01-15")
        change = 1.25 if rise else .87 if day=="2026-01-"+drop else 1.
        row.update(open=price, close=price*change, pre_close=price, low_limit=price*.7,low=price*.75,
                   high_limit=price if blocked else price*1.3, high=price if blocked else price*1.26)
        last[symbol] = row["close"]
    revise_prices(root,move)
    out = root/"edge.json"
    cli(root, LOCAL,"guard-run","--snapshot",snapshot(root),"--start",START,"--until","2026-01-16",
        "--funding","C","--facility","capacity","--ma",case,"--out",out)
    d = {v["day"][-2:]:v for v in json.loads(out.read_bytes())["daily"] if v["day"] >= "2026-01-07"}
    assert d["07"]["held"] and d["07"]["sold"] and d["07"]["guard"]["flat"] < 0
    assert not d["08"]["held"] and d["08"]["guard"]["trend"]
    if case == "C1":
        assert not any(v["bought"] or v["guard"]["action"]>0 for v in d.values())
        return
    assert d["08"]["guard"]["action"]==1 and not d["09"]["bought"] and d["09"]["rejected"]
    assert d["12"]["bought"] and d["12"]["rejected"] and d["12"]["drawn"]
    if drop=="12":
        assert d["12"]["guard"]["action"] == -1 and not d["13"]["held"]
        return
    assert d["13"]["bought"] and d["13"]["guard"]["peak"] == d["09"]["guard"]["value"]
    assert d["13"]["guard"]["action"] == -1 and not d["14"]["held"]
    assert d["15"]["bought"] or d["16"]["bought"]


def test_ma_flags(allocation):
    root,_ = allocation
    for flag in ("--wait","--defer"):
        msg = cli(root,LOCAL,"guard-run","--snapshot","unused","--start",START,"--until",END,
                  "--funding","C","--facility","capacity","--ma","C2",flag,"0","--out",root/"x",ok=False)
        assert "ma needs" in msg


def test_ma_plan(allocation):
    root,_ = allocation
    args = ("guard-plan","--multiyear","--protected","--ma-stage")
    for stage,count in zip("ABC",(4,3,7)):
        plan = cli(root,ANALYSIS,*args,stage)
        assert plan["references"]==1000 and plan["logical"]==1000*count
        assert set(plan["cases"])=={"base",*(stage+str(i+1) for i in range(count))}
    assert "requires" in cli(root,ANALYSIS,*args,"A","--first-cut",ok=False)
    for stage in ("A","B"):
        assert "duplicate" in cli(root,ANALYSIS,*args,"A","--ma-stage",stage,ok=False)


def test_batch_ma(allocation):
    import json
    from test_m09_protected import matrix_sample
    from test_multiyear import report,run_paths,replay
    root,_ = allocation
    source = snapshot(root)
    proof = root/"proof.json"
    seeds = ("--sample","--seed","13","--seed","410")
    def run(stage,ok=True):
        return run_paths(root,source,root/stage,10,*seeds,"--protected","--ma-stage",stage,
                         "--reuse",root/"matrix97","--matrix-report",proof,ok=ok)
    assert "proof.json" in run("A",ok=False)
    old,_,expand = matrix_sample(root,source,[13,410])
    expand(13,410)
    report(root,old,proof,*seeds)
    fingerprints = set()
    for stage,n in zip("ABC",(4,3,7)):
        counts = run(stage)
        assert counts["references"]==2 and counts["new"]==counts["equivalent"]==n
        assert run(stage)["executions"]==0
        row = json.loads((root/stage/"410.json").read_bytes())
        fingerprints.add(row["index"]["digest"])
    assert len(fingerprints)==1
    assert replay(root,root/"A",13,"A1")["source"]=="capacity:C"
    history = replay(root,root/"A",410,"A1")
    out = root/"single.json"
    cli(root,LOCAL,"guard-run","--snapshot",source,"--start",START,"--until",END,"--funding","C",
        "--facility","capacity","--ma","A1","--seed","410","--out",out)
    assert history["daily"] == json.loads(out.read_bytes())["daily"]
    path = root/"A/410.json"
    raw = path.read_bytes()
    alter(path,lambda r:r["index"].update(digest="0"*64))
    assert "mismatch" in run("A",False)
    path.write_bytes(raw)
    assert run("A")["reused"]==2
    assert "batch mismatch" in run_paths(root,source,root/"A",10,*seeds,"--protected","--ma-stage","B",
                                         "--reuse",old,"--matrix-report",proof,ok=False)
    (root/"A"/"13.json").rename(root/"backup.json")
    assert run("A")["reused"]==1
    joined = root/"all.json"
    assert report(root,root/"A",root/"one.json",*seeds)["cases"]==4
    assert "duplicate" in report(root,root/"A",joined,*seeds,"--ma-join",root/"B","--ma-join",root/"A",ok=False)
    assert report(root,root/"A",joined,*seeds,"--ma-join",root/"B","--ma-join",root/"C")["cases"]==14
    data=json.loads(joined.read_bytes())
    groups=data["groups"]
    assert groups["normal"]["cases"]["A1"]["reexit"]["5"]["rate"] is None
    assert groups["stress"]["cases"]["A1"]["flat_paths"]==1
    assert groups["sold"]["cases"]["base"]["paths"]==1
    assert data["terminal_signals"]=={}
    assert any(e["cash"] and e["loan"]==e["cash"] for a in data["details"]["410"]["accounts"].values()
               for e in a["episodes"])
    assert groups["all"]["cases"]["A1"]["net"]==json.loads((root/"one.json").read_bytes())["groups"]["all"]["cases"]["A1"]["net"]
    pairs=groups["all"]["pairs"]
    assert "B2/A4" in pairs and "B2/A3" not in pairs and "C7/B3" in pairs
    assert "C1/A2" not in pairs and data["without"]["C1/A1"]["best"]["paths"]==1
    for pair,stats in pairs.items():
        a,b=pair.split("/")
        accounts=data["details"]["410"]["accounts"]
        assert stats["idle"]==1
        eligible=all(not accounts[k]["unreturned"] and accounts[k]["windows"]["5"][1]==accounts[k]["exit_count"]
                     for k in (a,b))
        assert stats["comparable"]==int(eligible)
        count=accounts[b]["windows"]["5"][0]-accounts[a]["windows"]["5"][0] if eligible else 0
        assert stats["avoided"]==count
        if count>0:
            assert stats["cost_per_avoided"]==pytest.approx((accounts[b]["net"]-accounts[a]["net"])/count)
        else:
            assert stats["cost_per_avoided"] is None


def test_stage_guard(allocation):
    root,_=allocation
    from test_multiyear import run_paths
    reason = run_paths(root,"unused",root/"new",10,"--sample","--seed","1","--protected",
                       "--ma-stage","A","--reuse",root/"old","--matrix-report",root/"previous.json",ok=False)
    assert "previous.json" in reason
    reason = run_paths(root,"unused",root/"new",10,"--sample","--seed","1","--protected",
                       "--ma-stage","A","--ma-stage","B",ok=False)
    assert "duplicate" in reason


def test_ma_join(allocation):
    from test_multiyear import report
    root,_=allocation
    reason=report(root,root,root/"invalid.json","--ma-join",root/"B",ok=False)
    assert "requires three stages" in reason


def test_ma_balanced_windows(allocation):
    from scripts.research.continuous_reentry import recovery
    from scripts.research import continuous_ma_report as ma
    dates = ["2025-12-30","2025-12-31","2026-01-05","2026-01-06","2026-01-07",
             "2026-01-08","2026-01-09","2026-01-12","2026-01-13"]
    def case(net,*events):
        episodes=[dict(exit=dates[i],cash=dates[j] if j else None,loan=dates[j] if j else None)
                  for i,j in events]
        return dict(net=net,insolvent=net<=0,clock=recovery(episodes,dict(zip(dates,range(9)))))
    plain=case(99,(0,1))
    twice=case(100,(0,1),(2,3))
    assert twice["clock"]["windows"][5]==(1,2) and twice["clock"]["loans"]==[1,1]
    indexed={"763":dict(a=case(130,(0,None)),b=twice),"799":dict(a=case(110,(0,4)),b=twice),
             "42":dict(a=plain,b=twice)}
    result=ma.balance(list(indexed.values()),"a","b")
    assert result["comparable"]==result["unreturned"]==result["short"]==1
    assert result["cost_per_avoided"]==1
    assert ma.balance([indexed["763"]],"a","b")["cost_per_avoided"] is None
    assert ma.sensitivity(indexed,[("a","b")])["a/b"]["763+799"]["net"]==-1
    failures={str(i):{"base":dict(insolvent=i<20)} for i in range(25)}
    assert ma.original_failures(failures)==list(map(str,range(20)))
    example={"139":dict(last=dates[-1],accounts={"A1":dict(first_cut=dates[-1],exit_count=0)})}
    assert ma.terminal_signals(example)["139"]["last"]==dates[-1]
