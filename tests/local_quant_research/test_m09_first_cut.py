"""First decline only. Synthetic market through the published commands."""
import pytest

from test_allocation import allocation
from test_gold import LOCAL, cli
from test_guard import ANALYSIS, snapshot
from test_multiyear import START, END

pytestmark = [pytest.mark.real, pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)]


@pytest.mark.parametrize("case", list("ABCDEF"))
def test_first_only(allocation, case):
    root, _ = allocation
    out = root / "first.json"
    args = ("guard-run", "--snapshot", snapshot(root), "--start", START, "--until", END,
            "--funding", "C", "--facility", "capacity", "--first-cut", case, "--out", out)
    cli(root, LOCAL, *args)
    days = cli(root, LOCAL, "guard-read", "--source", out)["daily"]
    caps = [d["guard"]["cap"] for d in days]
    assert caps == sorted(caps, reverse=True) and caps[-1] < 1
    first = next(i for i,v in enumerate(caps) if v < 1)
    assert days[first+1]["sold"] and days[first+1]["repaid"]
    assert all(not d["drawn"] for d in days[first+1:])
    if case in "AF":
        assert caps[first] == 0
    elif case == "B":
        # This path crosses both thresholds in one close.
        assert 1-days[first-1]["guard"]["value"]/days[first-1]["guard"]["peak"] < .07
        assert days[first]["guard"]["value"] <= .92*days[first]["guard"]["peak"]
        assert caps[first] == 0
    elif case == "C":
        assert caps[first] == .5
    elif case == "D":
        assert caps[first] in (.8,.6)
        assert set(caps) <= {1, .8, .6, .4, .2, 0}
    else:
        assert .5 < caps[first] < 1
    assert all(not d["held"] for d in days[caps.index(0)+1:])
    assert all(d["guard"]["action"] <= 0 for d in days)
    assert cli(root, LOCAL, "guard-verify", "--source", out)["verified"]
    assert "first-cut" in cli(root, LOCAL, *args, "--wait", "20", ok=False)

def test_blocked_exit(allocation):
    from test_m09_protected import revise_prices
    root, _ = allocation
    def lock(row):
        if row["date"] == "2026-01-07":
            row["low_limit"] = row["low"] = row["open"]
    revise_prices(root, lock)
    source = snapshot(root)
    def account(end):
        out = root / (end+".json")
        cli(root, LOCAL, "guard-run", "--snapshot", source, "--start", START, "--until", end,
            "--funding", "C", "--facility", "capacity", "--first-cut", "D", "--out", out)
        return cli(root, LOCAL, "guard-read", "--source", out)["daily"]
    days = account(END)
    i = next(i for i,d in enumerate(days) if d["day"]=="2026-01-07")
    assert days[i-1]["guard"]["action"] == -1 and days[i-1]["guard"]["cap"] == 0
    assert days[i]["rejected"] and not days[i]["sold"] and days[i+1]["sold"]
    assert days[i]["held"] and days[i]["guard"]["flat"] == -1
    assert not days[i+1]["held"] and days[i+1]["guard"]["flat"] == i+1
    assert any(d["bank_paid"] for d in days[i:])
    prefix = account("2025-12-31")
    assert days[:len(prefix)] == prefix


@pytest.mark.parametrize("case,loss,limit", [
    ("D",.06,.8), ("D",.065,.6), ("D",.07,.4), ("D",.075,.2), ("D",.08,0),
    ("E",.06,1), ("B",.07,.5),
])
def test_at_boundary(allocation,case,loss,limit):
    import json
    from test_m09_protected import revise_prices
    root, _ = allocation
    def run(label):
        out = root / (label+".json")
        cli(root, LOCAL, "guard-run", "--snapshot", snapshot(root), "--start", START,
            "--until", END, "--funding", "C", "--facility", "capacity",
            "--first-cut", case, "--out", out)
        return next(d for d in json.loads(out.read_bytes())["daily"] if d["day"]=="2025-12-30")
    base = run("before")
    (root/".local/market-data").rename(root/".local/pre-adjustment")
    # Change only the closing marks, keeping the already executed open identical.
    delta = base["guard"]["peak"]*(1-loss)-base["guard"]["value"]
    def at_line(r):
        if r["date"]=="2025-12-31":
            r["pre_close"] = float(r["pre_close"])*(1+delta/base["held"])
        if r["date"]=="2025-12-30":
            price = float(r["close"])*(1+delta/base["held"])
            r.update(close=price,low=min(price,float(r["low"])),high=max(price,float(r["high"])))
    revise_prices(root, at_line)
    guard = run("boundary")["guard"]
    assert 1-guard["value"]/guard["peak"] == pytest.approx(loss,abs=1e-12)
    assert guard["cap"] == pytest.approx(limit,abs=1e-10)


def test_cut_plan(allocation):
    root,_ = allocation
    args = ("guard-plan","--multiyear","--protected","--first-cut")
    plan = cli(root, ANALYSIS, *args)
    assert (plan["logical"], plan["references"], plan["max_new"]) == (6000,1000,6000)
    assert set(plan["cases"]) == {"base", *"ABCDEF"}
    assert plan["thresholds"] == dict(A=.08,B=.07,C=.06,D=.06,E=.06,F=.05)
    assert "requires" in cli(root, ANALYSIS, *args, "--reentry", ok=False)


def test_first_batch(allocation):
    import json
    from test_m09_protected import matrix_sample
    from test_multiyear import report, run_paths, replay, alter
    root, _ = allocation
    source = snapshot(root)
    folder, proof = root/"first", root/"matrix-proof.json"
    args = ("--sample","--seed","13")
    def run(ok=True):
        return run_paths(root,source,folder,10,*args,"--protected","--first-cut",
                         "--reuse",root/"matrix97","--matrix-report",proof,ok=ok)
    assert "matrix" in run(ok=False)
    matrix,_,expand = matrix_sample(root,source,[13])
    expand(13)
    report(root,matrix,proof,*args)
    raw = (matrix/"13.json").read_bytes()
    counts = run()
    assert counts["references"] == 1 and counts["new"]+counts["equivalent"] == 6
    assert run()["executions"] == 0
    row = json.loads((folder/"13.json").read_bytes())
    assert row["equivalent"]["cut:A"] == "capacity:C"
    assert "cut:E" not in row["equivalent"]
    file = folder/"13.json"
    original = file.read_bytes()
    def tamper(record):
        from hashlib import sha256
        entry = record["rows"]["cut:A"]
        entry["minimum"] -= 1
        entry.pop("proof")
        entry["proof"] = sha256(json.dumps(entry,sort_keys=True).encode()).hexdigest()
    alter(file,tamper)
    assert "mismatch" in run(ok=False)
    file.write_bytes(original)
    assert len(row["rows"]) == 7 and raw == (matrix/"13.json").read_bytes()
    days = replay(root,folder,13,"D")["daily"]
    assert days[-1]["equity"] == row["rows"]["cut:D"]["net"]
    assert replay(root,folder,13,"A")["source"] == "capacity:C"
    assert not any(d.get("guard",{}).get("action",0)>0 for d in days)
    alter(matrix/"13.json", lambda d:d["rows"].pop("C"))
    assert "mismatch" in run(ok=False)
    (matrix/"13.json").write_bytes(raw)
    assert run()["reused"] == 1
    dest = root/"decline.json"
    assert report(root,folder,dest,*args)["cases"] == 6
    result = json.loads(dest.read_bytes())
    detail = result["details"]["13"]
    assert detail["period"]["start"] and detail["period"]["end"]
    assert detail["cases"]["A"]["signal"] is None
    assert result["groups"]["normal"]["A"]["triggered"] == 0
    assert result["groups"]["normal"]["A"]["rescue_rate"] is None
    assert detail["cases"]["A"]["minimum"] == detail["cases"]["base"]["minimum"]
    assert set(result["pairs"]) == {"A/F","B/A","C/B","D/C","E/C","E/D"}
    inside = [d for d in days if detail["period"]["start"] <= d["day"] <= detail["period"]["end"]]
    assert min(d["equity"] for d in inside) == detail["cases"]["D"]["minimum"]
    assert all(d["guard"]["action"]<=0 for d in inside)
    alter(file,lambda d:d["rows"].pop("cut:D"))
    assert "mismatch" in report(root,folder,root/"missing.json",*args,ok=False)


def test_first_options(allocation):
    root,_ = allocation
    args = ("guard-batch","--start", START, "--snapshot", "invalid", "--multiyear",
            "--years","10","--sample","--first-cut","--protected","--seed","1")
    folder = root/"same"
    assert "requires" in cli(root,ANALYSIS,*args,"--workspace",folder,ok=False)
    linked = (*args,"--workspace",folder,"--reuse",folder,"--matrix-report",root/"old.json")
    assert "separate" in cli(root,ANALYSIS,*linked,ok=False)
    assert "requires" in cli(root,ANALYSIS,*linked,"--matrix97",ok=False)
    assert not folder.exists()
