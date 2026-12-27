"""Only public commands, using synthetic six-security fixtures."""
import hashlib
import json

import pytest

from test_allocation import allocation
from test_gold import LOCAL, cli
from test_guard import ANALYSIS, snapshot

pytestmark = [pytest.mark.real, pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)]
START = "2024-01-02"
END = "2026-12-25"


def alter(path, fn):
    record = json.loads(path.read_text())
    record.pop("digest")
    fn(record)
    record["digest"] = hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()
    path.write_text(json.dumps(record))


def single(root, source, key, end=END, cap="fixed", cost="normal"):
    out = root / f"{key}-{end}-{cap}-{cost}.json"
    cli(root, LOCAL, "guard-run", "--snapshot", source, "--start", START, "--until", end,
        "--funding", key, "--facility", cap, "--cost", cost, "--out", out)
    return out, cli(root, LOCAL, "guard-read", "--source", out)


def test_continuous(allocation):
    root, _ = allocation
    import csv
    actions = root / "actions.csv"
    with actions.open() as f:
        entries = list(csv.DictReader(f))
    for event in entries:
        if event["security"] == "600900.XSHG":
            event["pay_date"] = "2025-01-03"
    with actions.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=entries[0])
        writer.writeheader()
        writer.writerows(entries)
    source = snapshot(root)
    out, data = single(root, source, "B")
    days = data["daily"]
    assert len(days) == 723
    assert days[0]["bank_interest"] == 32.88
    assert days[0]["broker_interest"] == round(days[0]["broker"]*.04/365, 2)
    assert days[4]["shares"][3] == 5*days[3]["shares"][3]
    assert any(r["deferred"] and days[i+1]["resumed"] for i,r in enumerate(days[:-1]))
    assert all(r["bank"] == 300000 and r["cash"] >= -.005 for r in days)
    assert len([r for r in days if r["bank_paid"] > 0]) == 35
    assert sum(r["bank_paid"] for r in days) == pytest.approx(12000*1064/365, abs=.02)
    assert sum(r["broker_paid"] for r in days) > 0
    assert all(r["equity"] == pytest.approx(r["assets"] - 300000 - r["broker"]
               - r["bank_unpaid"] - r["broker_unpaid"], abs=.01) for r in days)
    lookup = {r["day"]:r for r in days}
    assert lookup["2024-12-31"]["pending"] > 0
    assert lookup["2025-01-02"]["pending"] == pytest.approx(lookup["2024-12-31"]["pending"])
    assert lookup["2025-01-03"]["pending"] < .005
    payment = lookup["2025-01-03"]
    assert payment["cash"] == pytest.approx(lookup["2025-01-02"]["cash"] + lookup["2025-01-02"]["pending"], abs=.01)
    assert any(r["resumed"] and (r["skipped"] or r["bought"] or r["sold"]) for r in days)
    _, prefix = single(root, source, "B", "2025-12-31")
    assert prefix["daily"] == days[:len(prefix["daily"])]
    assert days[-1]["held"] > 0 and days[-1]["broker"] > 0
    assert data["summary"]["net"] == days[-1]["equity"]
    before = out.read_bytes()
    alter(out, lambda z: z["daily"][40].update(cash=0, bank_paid=100000))
    assert "mismatch" in cli(root, LOCAL, "guard-verify", "--source", out, ok=False)
    out.write_bytes(before)
    assert cli(root, LOCAL, "guard-verify", "--source", out)["verified"]


def test_blocked_interest(allocation):
    import pandas as pd
    root, _ = allocation
    path = root / "prices.csv"
    data = pd.read_csv(path, float_precision="round_trip")
    data.loc[data.date.between("2024-02-01","2024-02-05"), "paused"] = 1
    data.to_csv(path,index=False)
    _, result = single(root, snapshot(root), "C", "2024-03-01")
    days = {r["day"]:r for r in result["daily"]}
    for day in ("2024-02-01","2024-02-05"):
        assert days[day]["overdue"] > 0
        assert not days[day]["drawn"] and not days[day]["bought"]
    assert days["2024-02-06"]["overdue"] == 0
    assert days["2024-02-06"]["sold"] > 0
    assert days["2024-03-01"]["bank_paid"] == pytest.approx(29*12000/365,abs=.01)


def test_delay(allocation):
    root, _ = allocation
    source = snapshot(root)
    _, a = single(root, source, "A", "2024-12-31")
    _, b = single(root, source, "A", "2024-12-31", cost="delay")
    assert b["daily"][1]["bought"] > 0
    skipped = [i for i,d in enumerate(a["daily"][:-1]) if d["skipped"]]
    assert skipped and not b["daily"][0]["bought"]
    assert all(not b["daily"][i+1]["bought"] for i in skipped)


def test_limits(allocation):
    root, _ = allocation
    source = snapshot(root)
    plan = cli(root, ANALYSIS, "guard-plan", "--multiyear")
    assert len(plan["cases"]) == 24 and plan["cases"]["fixed:L"] == "fixed:C"
    assert plan["examples"]["800000"] == {"H":740000, "I":560000, "J":481250}
    _, full = single(root, source, "L", cap="capacity")
    first = full["daily"][0]
    assert first["limit"] == 800000 and 710000 < first["broker"] <= first["purchase_limit"] < 720000
    assert any(d["frozen"] and not d["drawn"] for d in full["daily"])
    assert any(d["constrained"] for d in full["daily"])
    assert all(not d["constrained"] for d in full["daily"] if not d["scheduled"])
    assert all(d["target"] == 1350000 for d in full["daily"])
    assert all(not d["drawn"] or d["broker"] <= d["purchase_limit"]+.005 for d in full["daily"])
    assert any(d["scheduled"] and not d["constrained"] for d in full["daily"])
    for key in "HIJK":
        _, result = single(root, source, key, cap="capacity")
        days = result["daily"]
        assert days[0]["target"] == 350000
        changes = [(days[i-1],d) for i,d in enumerate(days) if i and d["reset"]]
        assert len(changes) == (5 if key == "K" else 2)
        for prior,row in changes:
            n = prior["equity"]
            expected = {"H":2.3*n-prior["assets"]+prior["broker"],"J":.4375*(n+300000)}.get(key,.7*n)
            assert row["target"] == max(0,int(expected+1e-8))
        assert any(r["sold"] and not r["reset"] and not r["interest_sale"] for r in days)


def test_stress_budget(allocation):
    root, _ = allocation
    source = snapshot(root)
    _, small = single(root, source, "G","2024-12-31",cap="capacity")
    _, long = single(root, source, "G",cap="capacity")
    _, delayed = single(root, source, "G","2024-12-31",cap="capacity",cost="delay")
    assert all(a["target"]==b["target"] for a,b in zip(small["daily"],delayed["daily"][1:]))
    assert not small["daily"][0]["target"]
    assert long["daily"][:len(small["daily"])] == small["daily"]


def test_repayment(allocation):
    import pandas as pd
    root, _ = allocation
    path = root / "prices.csv"
    data = pd.read_csv(path, float_precision="round_trip")
    data.loc[data.date.between("2024-01-22","2024-01-23"),"paused"] = 1
    data.to_csv(path,index=False)
    source = snapshot(root)
    _, regular = single(root,source,"F","2024-03-01")
    days = {d["day"]:d for d in regular["daily"]}
    for day in ("2024-01-22","2024-01-23"):
        assert days[day]["reduction_due"] > 0 and not days[day]["drawn"]
    assert days["2024-01-24"]["repaid"] > 0 and not days["2024-01-24"]["reduction_due"]
    _, delayed = single(root,source,"F","2024-03-01",cost="delay")
    assert all(a["target"]==b["target"] for a,b in zip(regular["daily"],delayed["daily"][1:]))


def run_paths(root, source, folder, years, *extra, ok=True):
    return cli(root, ANALYSIS, "guard-batch", "--multiyear", "--snapshot", source,
               "--start", START, "--workspace", folder, "--years", str(years), *extra, ok=ok,
               timeout=600 if "--matrix97" in extra else 120)


def replay(root, folder, seed, case="fixed:C", ok=True):
    return cli(root, ANALYSIS, "guard-replay", "--workspace", folder,
               "--case", case, "--seed", str(seed), ok=ok)


def test_paths(allocation):
    root, _ = allocation
    source = snapshot(root)
    plan = cli(root, ANALYSIS, "guard-plan", "--multiyear")
    sample = plan["illustration"]
    assert sample["check"]["original"]["ok"] and not sample["check"]["opening"]["ok"]
    assert sample["check"]["opening"]["gap"]==80000
    assert sample["duplicate"]["status"]=="ambiguous" and sample["outside"]["status"]=="outside"
    assert sample["rescue"]["saved"] == 1 and sample["rescue"]["harmed"] == 2
    assert sample["rescue"]["near"] == 1 and sample["rescue"]["coverage"] == 1/3
    assert sample["open_loss"]["recovery"] is None and sample["open_loss"]["underwater"] == 1
    assert sample["endpoint"]["residual"]==0 and sample["tail"]==1.5
    assert plan["logical"] == 48096 and plan["runs"] == 46092
    assert len(plan["paths"]["5"]) == 1000
    assert plan["paths"]["10"][-1]["events"][-1]["year"] == 10
    history = root / "history"
    small = ("--sample","--case","fixed:C","--case","fixed:L")
    r = run_paths(root,source,history,0,*small,"--seed","-1")
    assert r["completed"] == 1 and r["executions"] == 1
    _, single_result = single(root,source,"C")
    assert replay(root,history,-1,"fixed:L")["daily"] == single_result["daily"]
    for years in (5,10):
        folder = root / str(years)
        result = run_paths(root,source,folder,years,*small,"--seed","1")
        print("synthetic",years,result)
        assert result["bytes"] and result["peak_bytes"] and result["elapsed"]
        daily = replay(root,folder,1)["daily"]
        if years==5:
            prefix = daily
        else:
            assert daily[:len(prefix)] == prefix
    assert "duplicate" in run_paths(root,source,folder,10,*small,"--seed","1","--seed","1",ok=False)
    assert run_paths(root,source,folder,10,*small,"--seed","1","--seed","995")["reused"] == 1
    assert "mismatch" in run_paths(root,source,folder,5,*small,"--seed","1",ok=False)
    report(root,folder,root/"shock.json","--sample","--seed","1","--seed","995")
    assert "late" in json.loads((root/"shock.json").read_text())["without_shock"]
    file = folder / "1.json"
    original = file.read_bytes()
    alter(file,lambda data:data.update(events="wrong"))
    assert "mismatch" in replay(root,folder,1,ok=False)
    file.write_bytes(original)
    alter(file, lambda data:data["market"].pop("events"))
    assert "mismatch" in run_paths(root,source,folder,10,*small,"--seed","1",ok=False)
    file.write_bytes(original)
    alter(file, lambda data:data["rows"]["fixed:C"].update(market="other"))
    assert "mismatch" in replay(root,folder,1,ok=False)
    file.write_bytes(original)
    assert replay(root,folder,1)["daily"] == daily


def test_checkpoint(allocation):
    root, _ = allocation
    source, folder = snapshot(root), root/"resume"
    small = ("--sample","--case","fixed:B","--seed","-1")
    run_paths(root,source,folder,0,*small)
    file = folder/"-1.json"
    alter(file,lambda data:data["rows"]["fixed:B"].pop("ledger"))
    assert "mismatch" in run_paths(root,source,folder,0,*small,ok=False)


def report(root, folder, out, *args, ok=True):
    return cli(root, ANALYSIS, "guard-report", "--workspace", folder,"--out",out,*args,ok=ok)


def test_comparison(allocation):
    root, _ = allocation
    source = snapshot(root)
    cal, folder = root/"cal",root/"study"
    sample = ("--sample","--seed","0")
    run_paths(root,source,cal,5,*sample,"--calibrate","--case","fixed:D")
    with_cal = ("--calibration",cal)
    options = (*sample,*with_cal,"--case","fixed:B","--case","fixed:A","--case","fixed:C","--case","fixed:D")
    run_paths(root,source,folder,5,*options)
    manifest = json.loads((folder/"manifest.json").read_text())
    assert manifest["calibration"]["amounts"]["fixed:D"]>=0
    assert json.loads((cal/"0.json").read_text())["path"]["rng"]!=0
    assert "sample" in report(root,folder,root/"bad",*with_cal,ok=False)
    out = root/"result.json"
    report(root,folder,out,*sample,*with_cal)
    data = json.loads(out.read_text())
    assert data["sample"] and data["groups"]["normal"]["pairs"]["fixed:D/fixed:B"]["interval"] is None
    assert data["groups"]["normal"]["cases"]["fixed:B"]["tail"] is None
    run_paths(root,source,folder,5,*options,"--seed","1")
    assert manifest==json.loads((folder/"manifest.json").read_text())
    out2 = root/"more.json"
    report(root,folder,out2,*sample,*with_cal,"--seed","1")
    pair = json.loads(out2.read_text())["groups"]["normal"]["pairs"]["fixed:D/fixed:B"]
    assert len(pair["interval"])==2
    evidence = [r["contrasts"]["fixed:D/fixed:B"] for r in json.loads(out2.read_text())["details"].values()]
    assert pair["paths"]==2 and pair["coverage"]==sum(r["near"] for r in evidence)/2
    assert pair["saved"]==sum(r["saved"] for r in evidence)
    detail = replay(root,folder,0,"fixed:B")
    checks = detail["evidence"]["rows"]["fixed:B"]["checks"]
    assert len(checks["years"])==5 and len(checks["rolling"])==60
    assert checks["years"][1]["base"] == checks["years"][0]["end"]
    assert checks["rolling"][0]["partial"]
    file = folder/"0.json"
    original = file.read_bytes()
    alter(file,lambda data:data["rows"]["fixed:B"].update(net=0))
    assert "mismatch" in report(root,folder,root/"bad",*sample,*with_cal,ok=False)
    file.write_bytes(original)
    alter(file,lambda data:data["rows"].pop("fixed:B"))
    assert "mismatch" in report(root,folder,root/"bad",*sample,*with_cal,ok=False)
    file.write_bytes(original)
    report(root,folder,root/"again",*sample,*with_cal)
    assert json.loads((root/"again").read_text())==data
