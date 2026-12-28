"""Public research commands with isolated six-asset quotes only."""
import json
import os
from pathlib import Path
import shutil
import tempfile

import pytest

from test_allocation import allocation
from test_gold import LOCAL, cli
from test_guard import ANALYSIS, snapshot
from test_multiyear import START, END, alter, run_paths, replay, report

pytestmark = [pytest.mark.real, pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)]


def single(root, source, key, ok=True, *extras):
    out = root/(key+".json")
    return cli(root, LOCAL, "guard-run", "--start", START, "--until", END, "--snapshot", source,
               "--funding","C","--facility","capacity","--ma",key,"--out",out,*extras,ok=ok,timeout=300)


def test_long_grid(allocation):
    root,_ = allocation
    source = snapshot(root)
    single(root,source,"G15-240")
    path = root/"G15-240.json"
    days = cli(root,LOCAL,"guard-read","--source",path,timeout=300)["daily"]
    assert days[202]["index"]["ma240"] is None
    assert days[203]["index"]["ma240"]>0
    assert days[239]["index"]["ma240"]==pytest.approx(sum(d["index"]["value"] for d in days[:240])/240)
    assert days[239]["index"]["ma15"]==pytest.approx(sum(d["index"]["value"] for d in days[225:240])/15)
    assert cli(root,LOCAL,"guard-verify","--source",path,timeout=300)["verified"]
    for key in ("G60-60","G60-20","G12-120"):
        assert "invalid choice" in single(root,source,key,False)
    assert "ma needs" in single(root,source,"G15-240",False,"--wait","20")


@pytest.mark.parametrize("old,new",[("C5","G20-60"),("C6","G20-120"),("C7","G60-120")])
def test_grid_original(allocation,old,new):
    root,_ = allocation
    source = snapshot(root)
    for key in (old,new):
        single(root,source,key)
    original,grid = [json.loads((root/(key+".json")).read_bytes()) for key in (old,new)]
    assert grid["daily"]==original["daily"] and grid["summary"]==original["summary"]
    assert any(d["guard"]["action"]<0 for d in grid["daily"])
    path = root/(new+".json")
    alter(path,lambda v:v["request"].update(ma="G10-200"))
    assert "mismatch" in cli(root,LOCAL,"guard-verify","--source",path,ok=False,timeout=300)


def test_equal_grid(allocation):
    from test_m09_protected import revise_prices
    root,_ = allocation
    last = {}
    def flat(r):
        if r["date"] < "2026-01-07":
            return
        px = last.get(r["security"],float(r["open"]))
        last[r["security"]] = px*(1.07 if r["date"]=="2026-06-01" else 1.)
        r.update(pre_close=px,open=px,high=px*1.09,low=px*.91,low_limit=px*.9,
                 high_limit=px*1.1,close=last[r["security"]])
    revise_prices(root,flat)
    source = snapshot(root)
    single(root,source,"G10-60")
    days=json.loads((root/"G10-60.json").read_bytes())["daily"]
    i=next(i for i,r in enumerate(days) if r["day"]=="2026-06-01")
    before=days[i-1]["index"]
    assert before["ma10"]==before["ma60"] and days[i-1]["guard"]["action"]==0
    assert not days[i]["held"] and days[i]["guard"]["action"]==1 and days[i+1]["bought"]
    assert "duplicate" in single(root,source,"G10-60",False,"--ma","G20-60")


@pytest.mark.parametrize("x,y",[(x,y) for x in [10,15,20,30,40,50,60]
                               for y in [60,80,100,120,150,180,200,240] if x<y])
def test_period_mapping(allocation,x,y):
    root,_ = allocation
    key = f"G{x}-{y}"
    path = root/(key+".json")
    single(root,snapshot(root),key)
    days = cli(root,LOCAL,"guard-read","--source",path,timeout=300)["daily"]
    assert cli(root,LOCAL,"guard-verify","--source",path,timeout=300)["verified"]
    for i,r in enumerate(days):
        row = r["index"]
        assert r["guard"]["trend"] == (i+37>=y and row[f"ma{x}"]>row[f"ma{y}"])
    for period in (x,y):
        assert days[-1]["index"][f"ma{period}"] == pytest.approx(
            sum(r["index"]["value"] for r in days[-period:])/period)


def test_grid_plan(allocation):
    root,_ = allocation
    plan=cli(root,ANALYSIS,"guard-plan","--multiyear","--protected","--ma-stage","grid")
    assert len(plan["cases"])==56 and plan["logical"]==55000
    assert (plan["original"],plan["equivalent"],plan["new"])==(3000,13520,38480)
    assert plan["cases"]["G60-120"]=="C7"
    assert plan["policies"]["G30-200"]==[30,200]


def test_wrong_grid_source(allocation):
    from scripts.research.guard_cli import save
    root,_=allocation
    save(root/"wrong.json",dict(manifests={"B":{}}))
    msg=run_paths(root,"unused",root/"new",10,"--sample","--seed","1","--protected",
                  "--ma-stage","grid","--reuse",root/"old","--matrix-report",root/"wrong.json",ok=False)
    assert "grid requires C report" in msg


def terminal_snapshot(root):
    from test_m09_protected import revise_prices
    # Seed 249 draws this observation only on the final day, seed 81 never draws it.
    def drop(r):
        if r["date"]>="2024-07-29":
            r["close"]=float(r["close"])*.80
            r["low"]=min(float(r["low"]),r["close"]-.01)
            if r["date"]>"2024-07-29":
                for name in ("open","pre_close"):
                    r[name]=float(r[name])*.80
                r["low"]=min(r["low"],r["open"]-.01)
    revise_prices(root,drop)
    return snapshot(root)


def test_terminal_grid(allocation):
    root,_=allocation
    single(root,terminal_snapshot(root),"G15-240",True,"--seed","249")
    days=json.loads((root/"G15-240.json").read_bytes())["daily"]
    assert [r["day"] for r in days if r["guard"]["action"]]==[days[-1]["day"]]
    assert days[-1]["held"] and days[-1]["guard"]["action"]==-1


SEEDS = (81,249,250,705)


def sample_args(ids):
    return ("--sample",*(v for seed in ids for v in ("--seed",str(seed))))


def grid_run(root,source,output,prior,ids,ok=True):
    return run_paths(root,source,output,10,*sample_args(ids),"--protected","--ma-stage","grid",
                     "--reuse",prior/"C","--matrix-report",prior/"C.json",ok=ok)


def build_sample(root,source,folder):
    from concurrent.futures import ThreadPoolExecutor
    from test_m09_protected import matrix_sample
    old,_,expand = matrix_sample(root,source,SEEDS,output=folder)
    # Create each manifest once before independent workers write disjoint seed files.
    with ThreadPoolExecutor(max_workers=3) as pool:
        expand(SEEDS[0])
        list(pool.map(expand,SEEDS[1:]))
        report(root,old,folder/"97.json",*sample_args(SEEDS))
        run_paths(root,source,folder/"C",10,*sample_args(SEEDS),"--protected","--ma-stage","C",
                  "--reuse",old,"--matrix-report",folder/"97.json")
        report(root,folder/"C",folder/"C.json",*sample_args(SEEDS))

        def screen(seed):
            return grid_run(root,source,folder/"grid",folder,[seed])
        results = [screen(SEEDS[0]),*pool.map(screen,SEEDS[1:])]
    assert [sum(r[k] for r in results) for k in ("new","original","equivalent","references")]==[156,12,52,4]


@pytest.fixture
def grid_sample(allocation,pytestconfig):
    from scripts.research.guard_batch import identity
    from scripts.research.guard_cli import digest
    from scripts.research.market_data.storage import _exclusive_storage_lock
    root,_ = allocation
    source = terminal_snapshot(root)
    cache = pytestconfig.cache.mkdir("m09-grid")
    key = digest([source,identity(),SEEDS,os.getenv("NUMBA_DISABLE_JIT")])
    # Keep absolute pointers to the original ledgers intact. Never mutate the shared sample.
    with _exclusive_storage_lock(cache,timeout_seconds=600):
        name = pytestconfig.cache.get("m09-grid/"+key,None)
        if not name or not (cache/name/"C.json").is_file() or not all(
            (cache/name/batch/f"{seed}.json").is_file()
            for batch in ("baseline","guarded","matrix97","C","grid")
            for seed in ("manifest",*SEEDS)
        ):
            folder = Path(tempfile.mkdtemp(dir=cache))
            try:
                build_sample(root,source,folder)
                pytestconfig.cache.set("m09-grid/"+key,folder.name)
            except BaseException:
                shutil.rmtree(folder)
                raise
        else:
            folder = cache/name
    return root,source,folder


def test_grid_terminal_batch(grid_sample):
    from scripts.research.guard_cli import verified
    _,_,sample=grid_sample
    terminal=verified(sample/"grid/249.json")
    assert len(terminal["audit"])==56
    assert not terminal["equivalent"]
    assert all(a["first_cut"]==terminal["calendar"][-1] and not a["exit_count"]
               for k,a in terminal["audit"].items() if k!="capacity:C")


def test_grid_replay(grid_sample):
    root,source,sample=grid_sample
    folder=sample/"grid"
    history=replay(root,folder,81,"G10-240")
    assert history["source"]=="capacity:C"
    single(root,source,"G10-240",True,"--seed","81")
    original=json.loads((root/"G10-240.json").read_bytes())["daily"]
    assert not any(r["guard"]["action"] for r in original)
    assert any(r["bank_paid"] and r["broker_paid"] for r in original)
    assert history["daily"]==[{k:v for k,v in r.items() if k not in ("index","guard")} for r in original]
    assert replay(root,folder,705,"G20-60")["daily"]==replay(root,sample/"C",705,"C5")["daily"]
    single(root,source,"G15-240",True,"--seed","705")
    assert replay(root,folder,705,"G15-240")["daily"]==json.loads((root/"G15-240.json").read_bytes())["daily"]


def test_grid_resume(grid_sample):
    root,source,sample=grid_sample
    folder=shutil.copytree(sample/"grid",root/"grid")
    assert grid_run(root,source,folder,sample,SEEDS)["executions"]==0
    # Mix one unchanged and one terminal-trigger path in the same real batch.
    for seed in (81,249):
        (folder/f"{seed}.json").rename(root/f"{seed}.json")
    result=grid_run(root,source,folder,sample,SEEDS)
    assert (result["completed"],result["reused"])==(2,2)
    assert (result["new"],result["original"],result["equivalent"],result["references"])==(52,6,52,2)
    assert grid_run(root,source,folder,sample,SEEDS)["reused"]==4


def test_grid_bad_prior(grid_sample):
    root,source,sample=grid_sample
    shutil.copytree(sample/"C",root/"C")
    shutil.copyfile(sample/"C.json",root/"C.json")
    prior = root/"C/81.json"
    assert grid_run(root,source,root/"grid",root,[81])["equivalent"]==52
    alter(prior,lambda v:v["index"].update(warm=0))
    assert "mismatch" in grid_run(root,source,root/"grid",root,[81],False)


def test_grid_report(grid_sample):
    root,_,sample=grid_sample
    folder=sample/"grid"
    seeds=sample_args(SEEDS)
    out=root/"screen.json"
    assert report(root,folder,out,*seeds)["cases"]==55
    data=json.loads(out.read_bytes())
    groups=data["groups"]
    assert len(groups["all"]["pairs"])==95
    assert set(data["neighbors"]["G20-120"])=={"G15-120","G30-120","G20-100","G20-150"}
    assert groups["normal"]["cases"]["G20-60"]["reexit"]["60"]["rate"] is None
    assert groups["unsold"]["cases"]["base"]["paths"]==2
    assert groups["stress"]["cases"]["base"]["paths"]==2
    assert data["terminal_signals"]["249"]["exit_count"]==0
    case="G20-120"
    rows=[json.loads((folder/f"{i}.json").read_bytes()) for i in SEEDS]
    assert groups["all"]["cases"][case]["net"]==pytest.approx(sum(v["rows"]["C6"]["net"] for v in rows)/4)
    detail=data["details"]["705"]
    assert detail["ready"]==(rows[-1]["calendar"].index(detail["first"])+37>=240)
    pair=groups["all"]["pairs"]["G30-120/G20-120"]
    assert detail["ready"] and data["original_failures"]==["705"]
    saved=groups["all"]["cases"][case]
    acct=rows[-1]["rows"]["C6"]
    assert saved["saved_net"]==acct["net"]
    ready=[]
    for row in rows:
        events=row["audit"]["C6"]["episodes"]
        if events and row["calendar"].index(events[0]["exit"])+37>=240:
            ready.append(row["rows"]["C6"]["net"])
    common=groups["ready"]["cases"][case]
    assert common["paths"]==len(ready)==2
    assert common["net"]==pytest.approx(sum(ready)/len(ready))
    assert saved["saved_minimum"]==pytest.approx(499855.5845)
    assert detail["accounts"][case]["episodes"][0]["cash"]=="2026-01-09"
    assert detail["accounts"][case]["episodes"][0]["exit"]=="2025-05-30"
    gaps=[]
    for row in rows:
        x,y=[row["rows"][k] for k in ("G30-120","C6")]
        gaps.append(x["net"]-y["net"])
    omitted=data["without"]["G30-120/G20-120"]["best"]
    assert omitted["net"]==pytest.approx((sum(gaps)-max(gaps))/3)
    for period in ("months","years"):
        totals=[]
        for row,gap in zip(rows,gaps):
            x,y=[row["rows"][k]["checks"][period] for k in ("G30-120","C6")]
            if period=="years":
                x,y=([p["end"]-p["base"] for p in arr] for arr in (x,y))
            best=y.index(max(y))
            totals.append(gap-x[best]+y[best])
        assert pair["without_"+period]==pytest.approx(sum(totals)/4)
    cal={date:i for i,date in enumerate(rows[-1]["calendar"])}
    for code,account in detail["accounts"].items():
        events=account["episodes"]
        loops=sum(cal[b["exit"]]-cal[a["cash"]]<=20 and bool(b["cash"]) and cal[b["cash"]]-cal[b["exit"]]<=5
                  for a,b in zip(events,events[1:]))
        assert account["short_loops"]==loops
        assert account["next_day"]==sum(cal[e["cash"]]-cal[e["exit"]]==1 for e in events if e["cash"])
    verify_prices(rows,groups["all"]["pairs"],data["manifests"]["grid"]["cases"])
    assert set(pair["by_window"])=={"1","5","10","20","60"}
    assert data["without"]["G30-120/G20-120"]["best"]["paths"]==3


def test_grid_report_missing_case(grid_sample):
    root,_,sample=grid_sample
    folder=shutil.copytree(sample/"grid",root/"grid")
    seeds=sample_args(SEEDS)
    path=folder/"705.json"
    alter(path,lambda r:r["rows"].pop("C6"))
    assert "mismatch" in report(root,folder,root/"bad.json",*seeds,ok=False)


def test_grid_mixed_report(allocation):
    from scripts.research.guard_cli import save
    from scripts.research.continuous_batch import ma_cases
    root,_=allocation
    source=snapshot(root)
    (root/"grid").mkdir()
    save(root/"grid/manifest.json",dict(multiyear=True,protected=True,sample=True,calibrate=False,
         start=START,snapshot=source,sources=cli(root,ANALYSIS,"guard-plan","--multiyear","--protected",
         "--ma-stage","grid")["sources"],ma_stage="grid",cases=ma_cases("grid")))
    msg=report(root,root/"grid",root/"bad.json","--sample","--seed","1","--ma-join",root/"A",
               "--ma-join",root/"C",ok=False)
    assert "grid report requires one batch" in msg


def test_grid_windows(allocation):
    from scripts.research.continuous_ma_report import cycles,balance
    from scripts.research.continuous_reentry import recovery,WINDOWS
    calendar={f"t{i}":i for i in range(65)}
    def account(net,*events):
        episodes=[dict(exit=f"t{x}",cash=f"t{y}" if y else None,loan=None) for x,y in events]
        return dict(net=net,clock=recovery(episodes,calendar,WINDOWS+(60,)))
    episodes=[dict(exit="t0",cash="t1"),dict(exit="t21",cash="t26"),dict(exit="t30",cash=None)]
    assert cycles(episodes,calendar)==dict(next_day=1,short_loops=1)
    normal=account(95,(0,1))
    repeated=account(100,(0,1),(21,26))
    rows=[dict(a=normal,b=repeated),dict(a=account(90,(0,None)),b=repeated)]
    assert balance(rows,"a","b",20)["cost_per_avoided"]==5
    assert balance(rows,"a","b",10)["cost_per_avoided"] is None
    long=balance(rows,"a","b",60)
    assert long["short"]==long["unreturned"]==1 and not long["comparable"]



def verify_prices(rows,pairs,cases):
    def counts(row,code,span):
        calendar={d:i for i,d in enumerate(row["calendar"])}
        events=row["audit"][code]["episodes"]
        if not events or not events[-1]["cash"] or calendar[events[-1]["cash"]]+span>=len(calendar):
            return None
        return sum(calendar[b["exit"]]-calendar[a["cash"]]<=span for a,b in zip(events,events[1:]))

    priced=False
    for pair,stats in pairs.items():
        a,b=[cases[k] for k in pair.split("/")]
        for w,value in stats["by_window"].items():
            gaps=[]
            fewer=0
            for row in rows:
                x,y=[counts(row,k,int(w)) for k in (a,b)]
                if None not in (x,y):
                    gaps.append(row["rows"][a]["net"]-row["rows"][b]["net"])
                    fewer+=y-x
            assert (value["comparable"],value["avoided"])==(len(gaps),fewer)
            assert value["comparable_net"]==(pytest.approx(sum(gaps)/len(gaps)) if gaps else None)
            assert value["cost_per_avoided"]==(pytest.approx(-sum(gaps)/fewer) if fewer>0 else None)
            priced |= fewer>0 and sum(gaps)!=0
    assert priced


def freeze(root,cases,ok=True):
    return cli(root,ANALYSIS,"guard-plan","--multiyear","--protected","--ma-stage","holdout",
               "--reuse",root/"grid","--matrix-report",root/"screen.json","--criteria","no added failures",
               *(x for key in cases for x in ("--case",key)),ok=ok)


def test_candidate_limits(allocation):
    root,_=allocation
    for cases in ([],["G10-60"]*5,[f"G{i}-60" for i in range(10)]):
        assert "5..9" in freeze(root,cases,False)


def test_holdout_shocks(allocation):
    import numpy as np
    from scripts.research.continuous_paths import scenario, validation_path, stages
    import pandas as pd
    dates=pd.bdate_range("2024-01-01","2033-12-31")
    for seed,field in ((410,"duration"),(412,"loss"),(417,"rhythm")):
        path=validation_path(seed)
        base=scenario(10,seed)
        assert path["rng"]==seed+200000
        assert path["events"][0].keys()-base["events"][0].keys()=={field}
        def moves(p):
            g=np.zeros((len(dates),6))
            stages(p,dates,g,g.copy())
            return g[dates.year==2024]
        old,new=moves(base),moves(path)
        assert not np.allclose(old,new)
        if field=="duration":
            assert (new!=0).any(axis=1).sum()==72
        elif field=="loss":
            assert np.expm1(new.sum(axis=0))==pytest.approx([-.24]*6)
        else:
            assert (new!=0).tolist()==(old!=0).tolist()
        if field!="loss":
            assert old.sum(axis=0)==pytest.approx(new.sum(axis=0))


def validation_batch(root,source,token,ok=True,folder="validation"):
    return run_paths(root,source,root/folder,10,"--protected","--ma-stage","holdout","--sample",
                     "--seed","13","--seed","410","--seed","705","--reuse",root/"grid",
                     "--matrix-report",root/"screen.json","--freeze-id",token,ok=ok)


def test_missing_freeze(allocation):
    root,_=allocation
    assert "freeze" in validation_batch(root,snapshot(root),"invalid",False)
    assert not (root/"validation").exists()


@pytest.fixture
def screened_grid(grid_sample):
    root,source,sample=grid_sample
    folder=shutil.copytree(sample/"grid",root/"grid")
    report(root,folder,root/"screen.json",*sample_args(SEEDS))
    return root,source,["G15-120","G20-100","G20-120","G20-150","G30-120"]


def test_grid_bad_anchors(screened_grid):
    root,_,keys=screened_grid
    screen_path=root/"screen.json"
    alter(screen_path,lambda s:s["groups"]["all"]["cases"]["G20-60"].update(net=-1))
    assert "screening evidence mismatch" in freeze(root,keys,False)
    assert not (root/"grid/ma-freeze.json").exists()


def test_grid_holdout(screened_grid):
    root,source,keys=screened_grid
    plan=freeze(root,keys)
    token=plan["freeze_id"]
    assert len(plan["paths"])==1000 and sum(p["family"]=="normal" for p in plan["paths"])==250
    assert {p["rng"] for p in plan["paths"]}==set(range(200000,201000))
    assert freeze(root,keys,False)
    assert "freeze" in validation_batch(root,source,"0"*64,False)
    result=validation_batch(root,source,token)
    assert (result["new"],result["references"],result["imported"])==(15,3,0)
    assert not validation_batch(root,source,token)["executions"]
    folder=root/"validation"
    old=folder/"705.json"
    previous=old.read_bytes()
    old.write_bytes((root/"grid/705.json").read_bytes())
    assert "mismatch" in validation_batch(root,source,token,False)
    old.write_bytes(previous)
    ids=(13,410,705)
    sample=sample_args(ids)
    out=root/"validated.json"
    assert report(root,folder,out,*sample)["cases"]==5
    data=json.loads(out.read_bytes())
    assert set(data["periods"])==set(keys)
    assert len(data["groups"]["all"]["pairs"])==4
    screen=json.loads((root/"screen.json").read_bytes())
    assert data["manifests"]["holdout"]["freeze_id"]==token
    for i in ids:
        row=json.loads((folder/f"{i}.json").read_bytes())
        assert row["path"]==plan["paths"][i]
        assert row["market"] not in [json.loads((root/f"grid/{s}.json").read_bytes())["market"]
                                     for s in screen["details"]]
        assert len({r["market"] for r in row["rows"].values()})==1
        for name in ("base","G20-120"):
            replayed=replay(root,folder,i,name)
            assert replayed["evidence"]["index"]==row["index"]
    assert report(root,folder,root/"cross.json",*sample,"--ma-join",root/"grid",ok=False)
    manifest=folder/"manifest.json"
    original=manifest.read_bytes()
    alter(manifest,lambda h:h["cases"].pop(keys[0]))
    assert validation_batch(root,source,token,False)
    manifest.write_bytes(original)
    frozen=root/"grid/ma-freeze.json"
    raw=frozen.read_bytes()
    alter(frozen,lambda h:h["anchors"]["G20-60"].update(net=0))
    assert "freeze" in validation_batch(root,source,token,False)
    assert "freeze" in replay(root,folder,13,"base",ok=False)
    frozen.write_bytes(raw)
    assert validation_batch(root,source,token,False,"grid")
