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
