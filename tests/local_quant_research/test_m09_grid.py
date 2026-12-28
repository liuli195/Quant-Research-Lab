"""Public research commands with isolated six-asset quotes only."""
import json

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
