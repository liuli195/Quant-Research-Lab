"""Continuous guard checks through the public commands on synthetic funds."""
import pytest

from test_allocation import allocation
from test_gold import LOCAL, cli
from test_guard import ANALYSIS, snapshot
from test_multiyear import START, END, single, alter

pytestmark = [pytest.mark.real, pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)]


def guarded(root, source, wait=20, defer=20, end=END):
    out = root / f"protected-{wait}-{defer}-{end}.json"
    cli(root, LOCAL, "guard-run", "--snapshot", source, "--start", START, "--until", end,
        "--funding", "C", "--facility", "capacity", "--rule", "6", "--line", "8",
        "--wait", str(wait), "--defer", str(defer), "--out", out)
    return out, cli(root, LOCAL, "guard-read", "--source", out)["daily"]


def test_single(allocation):
    root, _ = allocation
    source = snapshot(root)
    out, days = guarded(root, source)
    assert days[0]["guard"]["cap"] == 1
    assert cli(root, LOCAL, "guard-verify", "--source", out)["verified"]
    _, base = single(root, source, "C", cap="capacity")
    for day, ref in zip(days, base["daily"], strict=True):
        if day["guard"]["cap"] < 1:
            break
        assert all(day[k] == v for k,v in ref.items())
    original = out.read_bytes()
    alter(out, lambda d: d["request"].update(facility="fixed"))
    assert "requires capacity" in cli(root, LOCAL, "guard-verify", "--source", out, ok=False)
    out.write_bytes(original)
    alter(out, lambda d: d["daily"][0]["guard"].update(cap=0))
    assert "mismatch" in cli(root, LOCAL, "guard-verify", "--source", out, ok=False)
    out.write_bytes(original)
    def legacy(d):
        d["request"]["guard"] = [20,20]
        d["sources"].update({
            "protection.py":"2e1e8bf9c22a5364c3452fdb9b34bda62ac67b61c877a35ef3c041dde791c85c",
            "continuous.py":"cda11792a7a4e9852fe3e82457cdc89553e1148c4ef7703dd825345652b9e10d",
            "guard_engine.py":"bdb26f2a825e7781f2dda65d42651c7d4d49853a8059b35ff2aa6e8e897d18b7"})
    alter(out, legacy)
    assert cli(root, LOCAL, "guard-verify", "--source", out)["verified"]
    alter(out, lambda d:d["sources"].update({"continuous.py":"0"*64}))
    assert "mismatch" in cli(root, LOCAL, "guard-verify", "--source", out, ok=False)


def test_cross_year(allocation):
    root, _ = allocation
    source = snapshot(root)
    _, days = guarded(root, source, 0, 0)
    cuts = [i for i,r in enumerate(days) if r["guard"]["action"] == -1]
    assert cuts
    for i in cuts:
        d = days[i]["guard"]
        assert d["cap"] == pytest.approx(max(0, (d["value"]/d["peak"]-.92)/.02))
    assert any(r["held"] == 0 and r["broker"] == 0 for r in days[cuts[0]+1:])
    assert all(r["guard"]["peak"] >= a["guard"]["peak"] for a,r in zip(days,days[1:]))
    assert all(r["guard"]["value"] == pytest.approx(
        r["equity"]+1000000+r["bank_interest"]+r["broker_interest"]) for r in days)
    assert any(r["interest_sale"] and r["sold"] > 0 for r in days)
    assert any(r["guard"]["action"] == 1 and days[i+1]["guard"]["action"] == -1
               for i,r in enumerate(days[:-1]))
    assert any(r["repaid"] and not r["drawn"] for r in days[cuts[0]+1:])
    _, short = guarded(root, source, 0, 0, "2025-12-31")
    assert days[:len(short)] == short


def revise_prices(root, change):
    import csv
    price = root / "prices.csv"
    with price.open() as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        change(r)
    with price.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def test_locked_exit(allocation):
    root, _ = allocation
    def lock(r):
        if r["date"] == "2026-01-07":
            r["low_limit"] = r["low"] = r["open"]
    revise_prices(root, lock)
    source = snapshot(root)
    _, days = guarded(root, source, 20, 0)
    by_date = {r["day"]:r for r in days}
    blocked = by_date["2026-01-07"]
    assert blocked["guard"]["flat"] == -1 and blocked["held"] > 0
    sold = by_date["2026-01-08"]
    assert not sold["held"] and sold["guard"]["flat"] == days.index(sold)
    assert all(not r["bought"] for r in days[days.index(sold):days.index(sold)+21])
    assert by_date["2025-12-31"]["guard"]["cap"] < 1
    assert by_date["2026-01-05"]["broker"] == 0
    cli(root, LOCAL, "guard-run", "--snapshot", source, "--start", START, "--until", END,
        "--funding", "C", "--facility", "fixed", "--rule", "6", "--line", "8",
        "--out", root / "bad.json", ok=False)


@pytest.mark.parametrize("delay", [0, 20])
def test_restore(allocation, delay):
    root, _ = allocation
    last = {}
    def rise(r):
        if r["date"] < "2026-01-07":
            return
        key = r["security"]
        px = last.get(key, float(r["open"]))
        r.update(pre_close=px, open=px, low=px, high=px*1.01, high_limit=px*1.1,
                 low_limit=px if key=="600900.XSHG" and not key in last else px*.9,
                 close=px*1.009)
        last[key] = r["close"]
    revise_prices(root, rise)
    _, days = guarded(root, snapshot(root), 0, delay)
    partial = next(r for r in days if r["day"]=="2026-01-07")
    assert partial["sold"] and partial["held"] and partial["guard"]["flat"]==-1
    flat = next(i for i,r in enumerate(days) if r["guard"]["flat"]==i)
    cash = next(i for i,r in enumerate(days) if i>flat and r["bought"])
    done = next(i for i,r in enumerate(days) if i>=cash and r["guard"]["cash_done"]==i)
    draw = next(i for i,r in enumerate(days) if i>=cash and r["drawn"])
    assert not days[cash]["drawn"] and draw>done and draw>=done+delay+1
    assert draw == done + delay + 1
    assert days[draw]["drawn"] <= 175000.01


def test_payment_on_cut(allocation):
    root, _ = allocation
    def move_drop(r):
        if r["date"] == "2025-12-30":
            r["close"] = r["open"]
        if r["date"] == "2025-12-31":
            op = float(r["close"])/.93
            r.update(pre_close=op, open=op, high=op+.01)
    revise_prices(root, move_drop)
    _, days = guarded(root, snapshot(root))
    i = next(i for i,r in enumerate(days) if r["day"]=="2026-01-05")
    prior, due, after = days[i-1:i+2]
    assert prior["guard"]["action"] == -1 and due["interest_sale"]
    assert 0 < due["sold"] < 20000 and not due["drawn"]
    assert due["bank_paid"] == pytest.approx(round(300000*.04*730/365,2) -
        sum(r["bank_paid"] for r in days[:i]), abs=.01)
    assert due["overdue"] == pytest.approx(0,abs=.01)
    assert after["sold"]>100000 and after["repaid"]>0 and not after["drawn"]


def sample_batch(root, source, seeds, *, output=None):
    from test_multiyear import run_paths
    output = output or root
    baseline, folder = output/"baseline", output/"guarded"
    paths = [v for seed in seeds for v in ("--seed",str(seed))]
    run_paths(root, source, baseline, 10, "--sample", "--case","capacity:C", *paths)
    def execute(ok=True):
        return run_paths(root, source, folder, 10, "--sample", "--protected", "--reuse",
                         baseline, *paths, ok=ok)
    return baseline, folder, execute


def test_batch(allocation):
    from test_multiyear import replay
    root, _ = allocation
    plan = cli(root, ANALYSIS, "guard-plan", "--multiyear", "--protected")
    assert (plan["logical"],plan["references"],plan["new"]) == (5000,1000,4000)
    baseline, folder, run = sample_batch(root, snapshot(root), [703])
    old = baseline/"703.json"
    original = old.read_bytes()
    result = run()
    assert result["references"] == 1 and result["new"] == 4
    assert run()["executions"] == 0 and original == old.read_bytes()
    a = replay(root, folder, 703, "A")
    b = replay(root, folder, 703, "B")
    assert len(a["daily"]) == len(b["daily"])
    assert any(r["guard"]["action"] < 0 for r in b["daily"])
    single_out = root/"single-seed.json"
    import json
    source = json.loads((folder/"manifest.json").read_text())["snapshot"]
    cli(root, LOCAL, "guard-run", "--snapshot", source, "--start", START, "--until", END,
        "--funding", "C", "--facility", "capacity", "--rule", "6", "--line", "8",
        "--wait", "20", "--defer", "20", "--seed", "703", "--out", single_out)
    assert json.loads(single_out.read_text())["daily"] == b["daily"]
    alter(old, lambda d:d["rows"]["capacity:C"].update(ledger="0"*64))
    assert "mismatch" in run(False)
    old.write_bytes(original)
    assert run()["reused"] == 1


def test_batch_rejects_unrelated(allocation):
    from test_multiyear import run_paths
    root, _ = allocation
    source = snapshot(root)
    original = root/"other"
    args = ("--sample","--seed","14")
    run_paths(root, source, original, 10, *args, "--case","fixed:C")
    def run():
        return run_paths(root, source, root/"new", 10, *args, "--protected",
                         "--reuse", original, ok=False)
    assert "wrong continuous baseline" in run()
    manifest = original/"manifest.json"
    alter(manifest, lambda h:h.update(cases={"capacity:C":"capacity:C"},sources={}))
    assert "wrong continuous baseline" in run()
    assert not (root/"new"/"14.json").exists()


def test_resume(allocation):
    from test_multiyear import run_paths
    root, _ = allocation
    source = snapshot(root)
    prior, folder, run = sample_batch(root, source, [1,703])
    assert run()["completed"] == 2
    files = [folder/f"{seed}.json" for seed in (1,703)]
    expected = [f.read_bytes() for f in files]
    files[1].rename(root/"before.json")
    result = run()
    assert result["references"] == result["reused"] == result["completed"] == 1
    assert [f.read_bytes() for f in files] == expected


def test_report(allocation):
    import json
    from test_multiyear import report
    root, _ = allocation
    _, folder, run = sample_batch(root, snapshot(root), [1,703])
    run()
    out = root/"protected.json"
    args = ("--sample","--seed","1","--seed","703")
    report(root, folder, out, *args)
    result = json.loads(out.read_text())
    assert result["groups"]["normal"]["cases"]["A"]["paths"]==1
    assert result["groups"]["all"]["pairs"]["B/A"]["interval"] is None
    raw = [json.loads((folder/f"{seed}.json").read_text()) for seed in (1,703)]
    for key in "BCDE":
        left = [item["rows"][key] for item in raw]
        right = [item["rows"]["capacity:C"] for item in raw]
        pair = result["groups"]["all"]["pairs"][key+"/A"]
        assert pair["net"]==pytest.approx(sum(a["net"]-b["net"] for a,b in zip(left,right))/2)
        assert pair["rescued"]==sum(a["minimum"]>0>=b["minimum"] for a,b in zip(left,right))
        assert pair["new_failures"]==sum(b["minimum"]>0>=a["minimum"] for a,b in zip(left,right))
        # In this fixture the simultaneous limit event can wipe out the account
        # before liquidation. A sell signal is not evidence of a completed exit.
        crash = result["details"]["703"]["accounts"][key]
        assert crash["triggered"] and crash["insolvent"] and not crash["exit_count"]
        normal = result["details"]["1"]["accounts"][key]
        assert normal["exit_count"] == len(normal["episodes"]) > 0
        assert all(e["cash"] is None or e["cash"]>e["exit"] for e in normal["episodes"])
        assert normal["missed"] == pytest.approx(sum(e["missed"] for e in normal["episodes"]))
        assert pair["opportunity_loss"] == pytest.approx(-pair["net"])
        assert result["groups"]["all"]["cases"][key]["exhausted"] == 1
        assert result["groups"]["all"]["cases"][key]["tail"] is None
        assert pair["without_months"] == pytest.approx(sum(
            a["net"]-b["net"]-a["checks"]["months"][b["checks"]["months"].index(max(b["checks"]["months"]))]
            +max(b["checks"]["months"]) for a,b in zip(left,right))/2)
        assert len(left[0]["checks"]["rolling"])==120
    assert "duplicate" in report(root,folder,root/"bad",*args,"--seed","1",ok=False)
    path = folder/"703.json"
    original = path.read_bytes()
    alter(path, lambda d:d["rows"].pop("B"))
    assert "mismatch" in report(root,folder,root/"bad",*args,ok=False)
    path.write_bytes(original)
    alter(path, lambda d:d["audit"]["B"].update(exit_count=99))
    assert "mismatch" in report(root,folder,root/"bad",*args,ok=False)
    path.write_bytes(original)
    def change_audit(data, **fields):
        import hashlib
        audit = data["audit"]["B"]
        audit.pop("proof")
        audit.update(fields)
        value = [data["rows"]["B"]["ledger"],audit]
        audit["proof"] = hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()
    for change in (dict(missed=999999),dict(pending_exit=False)):
        alter(path, lambda d:change_audit(d, **change))
        assert "mismatch" in report(root,folder,root/"bad",*args,ok=False)
        path.write_bytes(original)
    first = folder/"1.json"
    snapshot_bytes = first.read_bytes()
    episodes = json.loads(snapshot_bytes)["audit"]["B"]["episodes"]
    for bad_date in ("2024-02-30","2023-12-31",None,episodes[0]["exit"],"2034-01-01"):
        alter(first, lambda d:change_audit(d,first_cut=bad_date))
        assert "mismatch" in report(root,folder,root/"bad",*args,ok=False)
        first.write_bytes(snapshot_bytes)
    episodes[1]["exit"] = episodes[0]["exit"]
    alter(first, lambda d:change_audit(d,episodes=episodes))
    assert "mismatch" in report(root,folder,root/"bad",*args,ok=False)
    first.write_bytes(snapshot_bytes)
    assert result["details"]["703"]["accounts"]["B"]["pending_exit"]
    report(root,folder,root/"second",*args)
    assert out.read_bytes()==(root/"second").read_bytes()


def test_terminal_examples(allocation):
    root, _ = allocation
    cases = cli(root, ANALYSIS, "guard-plan", "--multiyear", "--protected")["recovery_examples"]
    assert cases["partial"]["pending_exit"] and not cases["partial"]["exit_count"]
    assert cases["second_cut"]["episodes"][0]["complete"]
    assert cases["second_cut"]["pending_exit"]
    assert not cases["recovered"]["pending_exit"]


def test_matrix_single(allocation):
    root, _ = allocation
    source = snapshot(root)
    out = root/"step.json"
    args = ("guard-run", "--snapshot", source, "--start", START, "--until", END,
            "--funding", "C", "--facility", "capacity", "--rule", "3", "--out", out)
    cli(root, LOCAL, *args, ok=False)
    cli(root, LOCAL, *args, "--line", "7")
    days = cli(root, LOCAL, "guard-read", "--source", out)["daily"]
    cuts = [d["guard"]["cap"] for d in days if d["guard"]["action"] == -1]
    assert cuts[:2] == [.5, 0.]
    first = next(i for i,d in enumerate(days) if d["guard"]["cap"] < 1)
    loss = lambda i: 1-days[i]["guard"]["value"]/days[i]["guard"]["peak"]
    assert loss(first-1) < .06 <= loss(first) < .07
    assert loss(next(i for i,d in enumerate(days) if not d["guard"]["cap"])) >= .07
    assert cli(root, LOCAL, "guard-verify", "--source", out)["verified"]


def test_matrix_plan(allocation):
    root, _ = allocation
    args = ("guard-plan", "--multiyear", "--protected", "--matrix97")
    plan = cli(root, ANALYSIS, *args)
    assert (plan["logical"], plan["references"], plan["imported"], plan["new"]) == (97000,1000,5000,92000)
    annual = cli(root, ANALYSIS, "guard-plan")["cases"]
    expected = {tuple(p[1:]) for p in annual.values() if p[0] == 700000}
    assert len(plan["cases"]) == len(expected) == 97
    assert set(map(tuple,plan["policies"].values())) == expected
    assert plan["policies"]["D"] == [6,8,0,20]
    assert "requires" in cli(root, ANALYSIS, "guard-plan", "--matrix97", ok=False)


def matrix_sample(root, source, seeds, *, output=None):
    from test_multiyear import report, run_paths
    output = output or root
    _, five, run = sample_batch(root, source, seeds, output=output)
    run()
    proof, folder = output/"five.json", output/"matrix97"
    paths = [v for seed in seeds for v in ("--seed",str(seed))]
    report(root, five, proof, "--sample", *paths)
    def expand(*ids, ok=True):
        selected = [v for seed in ids for v in ("--seed",str(seed))]
        return run_paths(root, source, folder, 10, "--sample", "--protected", "--matrix97",
                         "--reuse", five, "--five-report", proof, *selected, ok=ok)
    return folder, five, expand


def test_matrix_resume(allocation):
    import json
    from test_multiyear import replay
    root, _ = allocation
    folder, five, run = matrix_sample(root, snapshot(root), [1,703])
    old = five/"1.json"
    saved = old.read_bytes()
    counts = run(1,703)
    assert [counts[k] for k in ("executions","references","imported","new")] == [186,2,10,184]
    path = folder/"1.json"
    raw = path.read_bytes()
    row = json.loads(raw)
    assert len(row["rows"]) == len(row["audit"]) == 97
    assert old.read_bytes() == saved
    for section in ("rows","audit"):
        for key,value in json.loads(saved)[section].items():
            assert row[section][key] == value
    second = folder/"703.json"
    previous = second.rename(root/"before-resume.json")
    resumed = run(1,703)
    assert [resumed[k] for k in ("completed","reused","references","new")] == [1,1,1,92]
    assert previous.read_bytes() == second.read_bytes() and path.read_bytes() == raw
    assert run(1,703)["executions"] == 0
    for key in ("70-1-5-0-0","D"):
        assert replay(root,folder,1,key)["daily"][-1]["equity"] == row["rows"][key]["net"]
    alter(old, lambda d:d["rows"].pop("B"))
    assert "mismatch" in run(1,ok=False)
    old.write_bytes(saved)
    alter(path, lambda d:d["rows"].pop("70-1-5-0-0"))
    assert "mismatch" in run(1,ok=False)
    path.write_bytes(raw)
    assert run(1)["reused"] == 1


def test_matrix_missing_seed(allocation):
    root, _ = allocation
    folder, _, run = matrix_sample(root, snapshot(root), [1])
    assert "missing" in run(703,ok=False)
    assert not (folder/"manifest.json").exists()


def test_matrix_report(allocation):
    import json
    from test_multiyear import report
    root, _ = allocation
    folder, _, run = matrix_sample(root, snapshot(root), [1,703])
    run(1,703)
    out = root/"all97.json"
    args = ("--sample","--seed","1","--seed","703")
    report(root,folder,out,*args)
    data = json.loads(out.read_bytes())
    old = json.loads((root/"five.json").read_bytes())
    for family,group in old["groups"].items():
        for field in ("cases","pairs"):
            for key,stats in group[field].items():
                actual = data["groups"][family][field][key]
                assert all(actual[k] == v for k,v in stats.items())
    group = data["groups"]["all"]
    assert len(group["cases"]) == 97
    assert {"70-2-5-0-0/70-1-5-0-0","D/B","E/D","E/70-6-7-0-0"} <= group["pairs"].keys()
    key = "70-1-5-0-0"
    row = json.loads((folder/"703.json").read_bytes())
    case, audit = row["rows"][key],row["audit"][key]
    assert (key in data["details"]["703"]["rescued"]) == (not case["insolvent"])
    assert (key in data["details"]["703"]["still_out"]) == audit["pending_exit"]
    stats = data["groups"][row["path"]["family"]]["cases"][key]
    assert stats["broker_interest"] == pytest.approx(case["debt_days"]*.04/365,abs=.00501)
    assert stats["bank_interest"] == pytest.approx(case["days"]*300000*.04/365,abs=.00501)
    anniversaries = [w for w in case["checks"]["anniversaries"] if not w["partial"]]
    assert stats["anniversaries_original"] == all(w["end"]>=500000 for w in anniversaries)
    assert stats["anniversaries_opening"] == all(w["end"]>=w["base"] for w in anniversaries)
    assert stats["repeat_paths"] == (audit["exit_count"]>1)
    assert stats["years_original"] == all(w["end"]>=500000 for w in case["checks"]["years"])
    normal = json.loads((folder/"1.json").read_bytes())["rows"]
    assert data["groups"]["normal"]["pairs"][key+"/A"]["opportunity_loss"] == (
        normal["capacity:C"]["net"]-normal[key]["net"])
    assert group["pairs"][key+"/A"]["new_failures"] == sum(
        v[key]["minimum"]<=0 and v["capacity:C"]["minimum"]>0 for v in (normal,row["rows"]))
    for seed in ("1","703"):
        path = json.loads((folder/f"{seed}.json").read_bytes())
        expected = {k for k,a in path["audit"].items() if a["first_cut"] and not a["episodes"]}
        assert set(data["details"][seed]["triggered_without_exit"]) == expected
    assert "duplicate" in report(root,folder,root/"bad",*args,"--seed","1",ok=False)
    raw = (folder/"1.json").read_bytes()
    alter(folder/"1.json",lambda d:d["rows"].pop(key))
    assert "mismatch" in report(root,folder,root/"bad",*args,ok=False)
    (folder/"1.json").write_bytes(raw)
    report(root,folder,root/"again.json",*args)
    assert out.read_bytes() == (root/"again.json").read_bytes()


@pytest.mark.parametrize("rule,confirm", [(2,10),(2,20),(6,10),(6,20)])
def test_reentry(allocation, rule, confirm):
    root, _ = allocation
    last = {}
    def rebound(r):
        if rule==6 and "2025-12-17" <= r["date"] < "2026-01-07":
            price = last.get(r["security"],float(r["open"]))
            change = .93 if r["date"]<="2025-12-18" else 1.06
            r.update(pre_close=price, open=price, low=price*.91, high=price*1.08,
                     low_limit=price*.9, high_limit=price*1.1, close=price*change)
            last[r["security"]] = r["close"]
            return
        if r["date"] < "2026-01-07":
            return
        price = last.get(r["security"], float(r["open"]))
        r.update(pre_close=price, open=price, low=price, high=price*1.08,
                 low_limit=price*.9, high_limit=price*1.1, close=price*1.06)
        if rule==2 and confirm==10 and r["date"]=="2026-01-23":
            r.update(high_limit=price,high=price,close=price)
        last[r["security"]] = r["close"]
    revise_prices(root, rebound)
    out = root/"confirmed.json"
    args = ("guard-run","--snapshot",snapshot(root),"--start",START,"--until",END,
            "--funding","C","--facility","capacity","--rule",str(rule),"--line","8",
            "--confirm",str(confirm),"--out",out)
    cli(root, LOCAL, *args)
    days = cli(root, LOCAL, "guard-read", "--source",out)["daily"]
    flat = next(i for i,d in enumerate(days) if d["guard"].get("exit_index")==i)
    assert days[flat]["guard"]["streak"] == 0
    buy = next(i for i in range(flat+1,len(days)) if days[i]["bought"])
    decision = next(i for i in range(flat,len(days)) if days[i]["guard"]["action"]==1)
    assert days[decision]["guard"]["streak"] == confirm
    if rule==6:
        assert days[flat]["day"] < "2026" <= days[buy]["day"]
    if rule==2 and confirm==10:
        assert days[decision+1]["guard"]["exit_index"] == flat and buy==decision+2
    else:
        assert buy==decision+1
    assert not days[buy]["drawn"]
    assert days[buy]["guard"]["exit_index"] == -1
    assert cli(root, LOCAL, "guard-verify","--source",out)["verified"]
    assert "confirmation" in cli(root,LOCAL,*args,"--wait","20",ok=False)


def recovery_days(root, source, rule, wait=0, confirm=None, end=END):
    import json
    out = root/f"{rule}-{wait}-{confirm}-{end}.json"
    extra = ("--confirm",str(confirm)) if confirm else ()
    cli(root,LOCAL,"guard-run","--snapshot",source,"--start",START,"--until",end,
        "--funding","C","--facility","capacity","--rule",str(rule),"--line","8",
        "--wait",str(wait),"--defer","0",*extra,"--out",out)
    return json.loads(out.read_bytes())["daily"]


@pytest.mark.parametrize("rule,wait", [(2,0),(2,20),(6,0),(6,20)])
def test_prior_accounts(allocation,rule,wait):
    import hashlib, json
    root, _ = allocation
    source = snapshot(root)
    days = recovery_days(root,source,rule,wait)
    stamp = hashlib.sha256(json.dumps(days,sort_keys=True).encode()).hexdigest()
    # Daily ledgers from the unchanged b3d556f strategy on this fixture.
    expected = {
        (2, 0): "506e08fe87efdb0fa11c1f9b0b88116baf13dc0eac4e629120f374ed1356dd7e",
        (2, 20): "51d6455844fc0706ed737cc98f654a69cc38dddf31000593bfa034ae6d637347",
        (6, 0): "ac8dae4daa5151e97325119a4e5161868a6faf70fce80bdf6437ce084e580f1c",
        (6, 20): "f1a5c80358ea4d855df0a10bf29e8b9663a6ec98bae135ffb2d1f5ef146ff942",
    }
    assert stamp == expected[rule,wait]
    before = recovery_days(root,source,rule,confirm=10 if wait==0 else 20,end="2025-12-31")
    assert before == days[:len(before)]


@pytest.mark.parametrize("flat_market",[False,True,"slope"])
def test_clock_checks(allocation,flat_market):
    root,_ = allocation
    last = {}
    def change(r):
        day = r["date"]
        if day < "2026-01-07":
            return
        px = last.get(r["security"],float(r["open"]))
        if flat_market is True and day > "2026-01-07":
            r.update(paused=1,high=px,low=px,open=px,close=px,pre_close=px)
            return
        move = 1 if flat_market else (.91 if "2026-01-12"<=day<="2026-01-15" or
                                      "2026-05-06"<=day<="2026-05-20" else (1.07 if day<"2026-01-12" else 1.024))
        if flat_market=="slope":
            move = .98 if day < "2026-02-02" else 1.009
        if not flat_market and day>"2026-06-17":
            move=1.008
        r.update(pre_close=px,open=px,high=px*1.09,low=px*.91,low_limit=px*.9,
                 high_limit=px*1.1,close=px*move)
        last[r["security"]] = r["close"]
    revise_prices(root,change)
    source = snapshot(root)
    days = recovery_days(root,source,6,confirm=20)
    guards = [d["guard"] for d in days]
    exits = [i for i,g in enumerate(guards) if g.get("exit_index")==i]
    import pandas as pd
    ref = pd.Series([g["reference"] for g in guards])
    mean = ref.rolling(120).mean()
    if flat_market=="slope":
        assert any(g.get("streak",0)>=20 and not g["trend"] and g["action"]==0 for g in guards)
        return
    if flat_market:
        equal = [i for i in range(620,len(days)) if ref[i]==mean[i]]
        assert equal and all(not guards[i]["above"] and guards[i]["streak"]==0 for i in equal)
        return
    assert len(exits)==2 and all(guards[i]["streak"]==0 for i in exits)
    assert any(g.get("streak",0)>0 and not nxt["above"] and nxt["streak"]==0
               for g,nxt in zip(guards,guards[1:]) if g.get("exit_index",-1)>=0)
    inside_buffer = []
    for start in exits:
        streak = 0
        for i in range(start+1,len(days)):
            if days[i]["bought"]:
                break
            streak = streak+1 if ref[i]>mean[i] else 0
            assert guards[i]["streak"]==streak
            peak = max(1500000,ref[:start].max())
            if streak>=20 and mean[i]>mean[i-20]:
                if .92 <= ref[i]/peak < .93:
                    inside_buffer.append(i)
                    assert guards[i]["action"]==0
            if guards[i]["action"]==1:
                assert streak>=20 and mean[i]>mean[i-20]
    assert inside_buffer
    prefix = recovery_days(root,source,6,confirm=20,end="2026-05-29")
    assert prefix==days[:len(prefix)]


def test_recovery_plan(allocation):
    root,_ = allocation
    plan = cli(root, ANALYSIS, "guard-plan","--multiyear","--protected","--reentry")
    assert (plan["logical"],plan["imported"],plan["new"],plan["references"])==(8000,4000,4000,1000)
    assert plan["cases"]["A"]=="capacity:C" and len(plan["cases"])==9
    assert "requires" in cli(root,ANALYSIS,"guard-plan","--reentry",ok=False)
    folder = root/"duplicate"
    folder.mkdir()
    (folder/"manifest.json").write_text('{"cases":{"01":"X","01":"Y"}}')
    assert "duplicate" in cli(root,ANALYSIS,"guard-replay","--workspace",folder,
                              "--seed","1","--case","01",ok=False)


def test_recovery_batch(allocation):
    import json
    from test_multiyear import report,run_paths,replay
    root,_ = allocation
    source = snapshot(root)
    matrix,_,expand = matrix_sample(root,source,[13,405])
    expand(13,405)
    proof,folder = root/"old97.json",root/"reentry"
    args = ("--sample","--seed","13","--seed","405")
    report(root,matrix,proof,*args)
    def run(dest=folder,ok=True):
        return run_paths(root,source,dest,10,*args,"--protected","--reentry",
                         "--reuse",matrix,"--matrix-report",proof,ok=ok)
    raw = (matrix/"13.json").read_bytes()
    assert "separate" in run(matrix,False)
    counts = run()
    assert counts["references"]==2 and counts["imported"]==8
    assert counts["new"]+counts["equivalent"]==8 and counts["equivalent"]>=4
    assert run()["executions"]==0 and (matrix/"13.json").read_bytes()==raw
    original = (folder/"405.json").rename(root/"detached.json")
    assert run()["completed"]==1 and original.read_bytes()==(folder/"405.json").read_bytes()
    partial = json.loads((folder/"13.json").read_bytes())
    assert partial["audit"]["E"]["triggered"] and not partial["audit"]["E"]["episodes"]
    assert not partial["audit"]["70-2-8-0-0"]["triggered"]
    assert partial["equivalent"]=={"R2-10":"70-2-8-0-0","R2-20":"70-2-8-0-0","R6-10":"E","R6-20":"E"}
    assert not json.loads(original.read_bytes())["equivalent"]
    for first,second,old in (("03","04","01"),("07","08","05")):
        expected = replay(root,folder,13,old)["daily"]
        if old=="05":
            assert_partial_sale(expected)
        for key in (first,second):
            assert replay(root,folder,13,key)["daily"]==expected
    assert any(d["guard"].get("exit_index",-1)>=0 for d in replay(root,folder,405,"08")["daily"])
    alter(matrix/"13.json",lambda d:d["rows"].pop("E"))
    assert "mismatch" in run(ok=False)
    (matrix/"13.json").write_bytes(raw)
    assert run()["reused"]==2
    out = root/"recovery.json"
    report(root,folder,out,*args)
    result = json.loads(out.read_bytes())
    all_paths = result["groups"]["all"]
    assert len(all_paths["pairs"])==24 and len(all_paths["cases"])==9
    assert {"03/01","04/02","07/05","08/06","08/04"}<=all_paths["pairs"].keys()
    assert result["groups"]["stress"]["cases"]["08"]["paths"]==1
    assert result["common"]["06"]["cases"]["08"]["paths"]==1
    assert result["groups"]["normal"]["cases"]["08"]["reexit"]["5"]["rate"] is None
    events = json.loads(original.read_bytes())["path"]["events"]
    assert set(result["by_shock"])=={event["family"] for event in events}
    for comparison in result["by_shock"].values():
        assert len(comparison["pairs"])==24 and comparison["cases"]["08"]["paths"]==1
    check_recovery(result,json.loads(original.read_bytes()),partial)
    previous = json.loads(proof.read_bytes())["groups"]["all"]["cases"]
    for key in ("01","02","05","06"):
        old = previous[result["manifest"]["cases"][key]]
        assert all(all_paths["cases"][key][k]==v for k,v in old.items())
    fresh = root/"rebuilt.json"
    saved = (folder/"405.json").read_bytes()
    alter(folder/"405.json",lambda d:d["rows"].pop("R6-20"))
    assert "mismatch" in report(root,folder,fresh,*args,ok=False)
    (folder/"405.json").write_bytes(saved)
    alter(folder/"405.json",lambda d:d["calendar"].pop())
    assert "mismatch" in report(root,folder,fresh,*args,ok=False)
    (folder/"405.json").write_bytes(saved)
    report(root,folder,fresh,*args)
    assert fresh.read_bytes()==out.read_bytes()


def check_recovery(result,case,other):
    import statistics
    for name,key in result["manifest"]["cases"].items():
        stats = result["groups"]["all"]["cases"][name]
        rows = [r["rows"][key] for r in (case,other)]
        assert stats["median_net"]==statistics.median(r["net"] for r in rows)
        assert stats["exhausted"]==sum(r["minimum"]<=0 for r in rows)
        for k in ("broker_interest","bank_interest","profit","trading_cost"):
            assert stats[k]==pytest.approx(sum(r[k] for r in rows)/2)
        for window in ("years","anniversaries","rolling"):
            for target in ("original","opening"):
                values = [all(w[target]["ok"] for w in r["checks"][window] if not w["partial"]) for r in rows]
                assert stats[window+"_"+target]==sum(values)/2
        if name!="A":
            pair = result["groups"]["all"]["pairs"][name+"/A"]
            base = [data["rows"]["capacity:C"]["minimum"]<=0 for data in (case,other)]
            assert pair["rescued"]==sum(b and r["minimum"]>0 for b,r in zip(base,rows))
            assert pair["new_failures"]==sum(not b and r["minimum"]<=0 for b,r in zip(base,rows))
        calendar = case["calendar"]
        episodes = case["audit"][key]["episodes"]
        for data in (case,other):
            detail = result["details"][str(data["path"]["seed"])]["accounts"][name]
            assert detail["exit_count"]==len(data["audit"][key]["episodes"])
        buys = [e for e in episodes if e["cash"]]
        waits = [calendar.index(e["cash"])-calendar.index(e["exit"]) for e in buys]
        assert stats["unreturned"]==len(episodes)-len(buys)
        assert stats["cash_sessions"]==(statistics.mean(waits) if buys else None)
        exits = {e["exit"] for e in episodes}
        for span in (1,5,10,20):
            windows = [calendar[i+1:i+1+span] for i,d in enumerate(calendar) if any(e["cash"]==d for e in buys)]
            completed = [w for w in windows if len(w)==span]
            count = sum(bool(exits.intersection(w)) for w in completed)
            assert stats["reexit"][str(span)]==dict(count=count,eligible=len(completed),
                short=len(windows)-len(completed),rate=count/len(completed) if completed else None)


def assert_partial_sale(days):
    assert any(prev["guard"]["action"]==-1 and 0<prev["guard"]["cap"]<1
               and d["sold"]>0 and d["held"]>0 and not d["interest_sale"]
               for prev,d in zip(days,days[1:]))


def test_recovery_partial_fill(allocation):
    root,_ = allocation
    out = root/"partial.json"
    cli(root,LOCAL,"guard-run","--snapshot",snapshot(root),"--start",START,"--until",END,
        "--funding","C","--facility","capacity","--rule","6","--line","8",
        "--wait","0","--defer","0","--seed","13","--out",out)
    assert_partial_sale(cli(root,LOCAL,"guard-read","--source",out)["daily"])
