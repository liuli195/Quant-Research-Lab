"""Dynamic funding diagnostics through the two public research commands."""
import pytest

from test_allocation import allocation
from test_gold import LOCAL, cli
from test_guard import ANALYSIS, replace_path, snapshot

pytestmark = [pytest.mark.real, pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)]


def single(root, source, scheme, cost="normal"):
    out = root / f"{scheme}-{cost}.json"
    cli(root, LOCAL, "guard-run", "--snapshot", source, "--start", "2025-01-02",
        "--funding", scheme, "--cost", cost, "--out", out)
    assert cli(root, LOCAL, "guard-verify", "--source", out)["verified"]
    return cli(root, LOCAL, "guard-read", "--source", out)


def test_no_phantom_loan(allocation):
    root, _ = allocation
    replace_path(root, lambda i: .999)
    data = single(root, snapshot(root), "E")
    assert data["summary"]["broker_interest"] == 0
    assert data["summary"]["bank_interest"] == 12000
    assert data["daily"][0]["held"] > 760000
    assert all(d["broker"] == 0 for d in data["daily"])


@pytest.mark.parametrize("scheme", ["D", "E", "F", "G", "fixed-123456"])
def test_credit_cycle(allocation, scheme):
    root, _ = allocation
    replace_path(root, lambda i: 1.004 if i < 55 else .973 if i < 80 else 1.)
    data = single(root, snapshot(root), scheme)
    days = data["daily"]
    assert data["summary"]["bank_interest"] == 12000
    assert days[0]["broker"] == (123456 if scheme.startswith("fixed") else
                                  350000 if scheme in ("D", "F") else 0)
    if scheme.startswith("fixed"):
        assert all(d["broker"] <= 123456.01 for d in days)
        return
    assert max(d["broker"] for d in days) > days[0]["broker"]
    assert days[-1]["broker"] < 1
    assert any(d["repaid"] > 0 for d in days)
    assert all(d["drawn"] <= d["bought"] + .01 for d in days)
    if scheme == "G":
        assert all(d["broker"] == 0 for d in days[:16])
    if scheme == "F":
        assert max(d["target"] for d in days) == 700000


def test_delay_blocked_sale(allocation):
    import pandas as pd
    root, _ = allocation
    replace_path(root, lambda i: .91 if i == 1 else 1.)
    file = root / "prices.csv"
    prices = pd.read_csv(file, float_precision="round_trip")
    date = sorted(set(prices.date[prices.date >= "2025-01-02"]))[3]
    prices.loc[prices.date == date, "low_limit"] = prices.loc[prices.date == date, "open"]
    prices.to_csv(file, index=False)
    data = single(root, snapshot(root), "F", "delay")
    days = data["daily"]
    assert days[0]["held"] == 0 and days[1]["held"] > 0
    assert days[3]["target"] == 0 and days[3]["broker"] > 300000
    assert days[3]["excess_reason"] == "blocked"
    assert data["summary"]["settlement"]["bank_unpaid"] == 0
    assert data["summary"]["settlement"]["broker_unpaid"] == 0
    assert days[4]["broker"] < .01 and days[4]["held"] > 0
    assert days[3]["broker_interest"] > days[2]["broker_interest"]


def test_equity_and_debt_evidence(allocation):
    import json
    import hashlib
    root, _ = allocation
    data = single(root, snapshot(root), "D")
    data["daily"][2]["excess"] += 10000
    data["digest"] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    out = root / "tampered.json"
    out.write_text(json.dumps(data))
    assert "balance" in cli(root, LOCAL, "guard-verify", "--source", out, ok=False)
    data.pop("digest")
    data["daily"][2]["excess"] -= 10000
    data["daily"][0]["excess_reason"] = "other"
    data["digest"] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    out.write_text(json.dumps(data))
    assert "balance" in cli(root, LOCAL, "guard-verify", "--source", out, ok=False)
    data.pop("digest")
    data["daily"][0]["excess_reason"] = None
    data["daily"][2]["broker_interest"] += 10
    data["daily"][2]["equity"] -= 10
    data["digest"] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    out = root / "tampered.json"
    out.write_text(json.dumps(data))
    assert "interest" in cli(root, LOCAL, "guard-verify", "--source", out, ok=False)


def test_frozen_skips(allocation):
    root, _ = allocation
    replace_path(root, lambda i: .999)
    source = snapshot(root)
    actual = single(root, source, "E")["daily"]
    delayed = single(root, source, "E", "delay")["daily"]
    assert sum(d["scheduled"] for d in delayed) < sum(d["scheduled"] for d in actual)
    assert delayed[1]["scheduled"] and not delayed[0]["scheduled"]


def test_seven(allocation):
    root, _ = allocation
    plan = cli(root, ANALYSIS, "guard-plan", "--funding")
    assert list(plan["cases"]) == list("ABCDEFG")
    assert len(plan["paths"]) == 1000
    assert len(cli(root, ANALYSIS, "guard-plan")["cases"]) == 243
    source = snapshot(root)
    args = ["--snapshot", source, "--start", "2025-01-02", "--seed", "-1"]
    old = root / "old"
    cli(root, ANALYSIS, "guard-batch", *args, "--workspace", old,
        "--case", "0-base", "--case", "35-base", "--case", "70-base")
    folder = root / "seven"
    batch = [*args, "--workspace", folder, "--funding", "--reuse", old]
    import json
    import hashlib
    original = (old / "-1.json").read_text()
    row = json.loads(original)
    row.pop("digest")
    row["rows"]["35-base"]["broker_interest"] += 1
    row["digest"] = hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()
    (old / "-1.json").write_text(json.dumps(row))
    assert "baseline result mismatch" in cli(root, ANALYSIS, "guard-batch", *batch, ok=False)
    assert not (folder / "-1.json").exists()
    (old / "-1.json").write_text(original)
    assert cli(root, ANALYSIS, "guard-batch", *batch)["imported"] == 3
    assert cli(root, ANALYSIS, "guard-batch", *batch)["reused"] == 1
    summary = root / "imported.json"
    cli(root, ANALYSIS, "guard-report", "--workspace", folder,
        "--sample", "--seed", "-1", "--out", summary)
    fixed = json.loads(summary.read_text(encoding="utf8"))["groups"]["all"]["cases"]["B"]
    assert fixed["debt_from_interest"] and fixed["trading_cost"] is None
    for key in ("A", "G"):
        replay = cli(root, ANALYSIS, "guard-replay", "--workspace", folder,
                     "--seed", "-1", "--case", key)
        if key == "G":
            assert replay["daily"] == single(root, source, "G")["daily"]
        else:
            assert replay["broker"] == 0
    assert "mismatch" in cli(root, ANALYSIS, "guard-batch", *batch, "--cost", "delay", ok=False)


def test_paired_stress(allocation):
    import json
    root, _ = allocation
    folder = root / "stress"
    source = snapshot(root)
    args = ["--snapshot", source, "--workspace", folder, "--funding",
            "--start", "2025-01-02", "--cost", "delay", "--seed", "625"]
    assert cli(root, ANALYSIS, "guard-batch", *args)["completed"] == 1
    result = cli(root, ANALYSIS, "guard-batch", *args, "--seed", "1")
    assert result["reused"] == result["completed"] == 1
    assert "duplicate" in cli(root, ANALYSIS, "guard-batch", *args, "--seed", "625", ok=False)
    record = json.loads((folder / "625.json").read_text())
    assert set(record["rows"]) == set("ABCDEFG")
    replay = cli(root, ANALYSIS, "guard-replay", "--workspace", folder,
                 "--case", "F", "--seed", "625")
    assert replay["summary"]["net"] == record["rows"]["F"]["net"]
    assert record["rows"]["F"]["exits"] == 0
    assert record["rows"]["F"]["cash"] is None
    assert record["rows"]["F"]["debt_days"] > 0
    (folder / "625.json").write_text("{}")
    assert "digest" in cli(root, ANALYSIS, "guard-batch", *args, ok=False)


def test_cost_control(allocation):
    import json
    root, _ = allocation
    source = snapshot(root)
    calibration, study = root / "calendar", root / "matched"
    funding = ["--funding", "--snapshot", source]
    cli(root, ANALYSIS, "guard-batch", *funding, "--workspace", calibration,
        "--start", "2024-01-02", "--seed", "-1")
    args = ["--calibration", calibration]
    plan = cli(root, ANALYSIS, "guard-plan", "--funding", *args)
    proof = plan["calibration"]
    assert proof["end_exclusive"] == "2025-01-01"
    assert set(proof["controls"]) == set("DEFG")
    assert len(plan["cases"]) == len({*list("ABCDEFG"), *proof["controls"].values()})
    batch = [*funding, *args, "--start", "2025-01-02", "--workspace", study,
             "--seed", "3", "--seed", "625"]
    cli(root, ANALYSIS, "guard-batch", *batch)
    assert "calibration" in cli(root, ANALYSIS, "guard-batch", *batch,
                                 "--calibration", study, ok=False)
    replay = cli(root, ANALYSIS, "guard-replay", "--workspace", study,
                 "--case", proof["controls"]["D"], "--seed", "3")
    assert replay["broker"] == proof["amounts"]["D"]
    assert json.loads((study / "manifest.json").read_text())["calibration"] == proof
    output = root / "report.json"
    report = ["guard-report", "--workspace", study, "--out", output, *args]
    assert "incomplete" in cli(root, ANALYSIS, *report, ok=False)
    result = cli(root, ANALYSIS, *report, "--sample", "--seed", "3", "--seed", "625")
    assert result["sample"] and result["paths"] == 2
    record = json.loads(output.read_text(encoding="utf8"))
    assert record["groups"]["all"]["cases"]["D"]["paths"] == 2
    assert record["groups"]["extreme"]["cases"]["D"]["paths"] == 1
    assert set(record["fingerprints"]) == {"3", "625"}
    match = record["paired"]["3"]["D"]["matched"]
    assert match["equal_interest"] == pytest.approx(
        match["net"] + match["broker_interest"] + match["bank_interest"])
    assert match["near"] == (abs(match["broker_interest"]) <= 100)
    assert "coverage" in record["groups"]["all"]["matched"]["D"]
    assert record["paired"]["3"]["D"]["estimate"]["status"] in (
        "interpolated", "endpoint", "outside", "unordered")
    assert record["groups"]["all"]["cases"]["D"]["trading_cost"] > 0
    assert record["groups"]["all"]["cases"]["A"]["trading_cost"] > 0
    assert record["groups"]["all"]["cases"]["A"]["debt_from_interest"] is False
    assert "calibration" in cli(root, ANALYSIS, "guard-report", "--workspace", study,
                                "--sample", "--seed", "3", "--out", root/"bad.json", ok=False)
    assert "incomplete" in cli(root, ANALYSIS, "guard-report", "--workspace", calibration,
                               "--out", root/"unapproved.json", ok=False)
    assert cli(root, ANALYSIS, "guard-report", "--workspace", calibration, "--sample",
               "--seed", "-1", "--out", root/"early.json")["stage"] == "history"
    # Force ambiguous endpoints and ensure no synthetic return is reported.
    import hashlib
    path = study / "3.json"
    original = path.read_text()
    def fixture(label, change):
        data = json.loads(original)
        change(data["rows"])
        data.pop("digest")
        data["digest"] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
        path.write_text(json.dumps(data))
        out = root / f"{label}.json"
        call = [*report, "--out", out, "--sample", "--seed", "3"]
        if label in ("missing", "contradiction", "stripped", "unblocked", "net", "excess"):
            assert "mismatch" in cli(root, ANALYSIS, *call, ok=False)
            assert not out.exists()
            return
        cli(root, ANALYSIS, *call)
        return json.loads(out.read_text(encoding="utf8"))["paired"]["3"]["D"]["estimate"]

    def shortfall(rows, key):
        row = rows[key]
        ledger = row["settlement"]
        assert ledger["broker_due"] > 0
        ledger.update(liquid=0, broker_paid=0, bank_paid=0,
                      broker_unpaid=round(ledger["broker_due"], 2),
                      bank_unpaid=round(ledger["bank_due"], 2),
                      unpaid=round(ledger["broker_due"] + ledger["bank_due"], 2))
        row.update(success=False, blocked=True, blocked_sale=True)

    def stripped(rows):
        rows["D"].pop("debt_days")

    def excess(rows):
        rows["D"].update(blocked=True, blocked_sale=True, success=False)
        rows["D"]["settlement"]["liquid"] += 10000000

    def unblocked(rows):
        shortfall(rows, "D")
        rows["D"].update(blocked=False, blocked_sale=False, pending_claim=False)

    fixture("stripped", stripped)
    fixture("unblocked", unblocked)
    fixture("excess", excess)
    fixture("net", lambda rows: rows["D"].update(net=999999))
    fixture("missing", lambda rows: rows.pop("A"))
    fixture("contradiction", lambda rows: rows["D"]["settlement"].update(broker_paid=0))
    assert fixture("unordered", lambda rows: rows.update(B=rows["A"])) == {
        "status": "unordered", "delta": None}
    assert fixture("endpoint", lambda rows: rows.update(D=rows["A"]))["status"] == "endpoint"
    assert fixture("outside", lambda rows: rows.update(C=rows["B"], B=rows["E"],
                                                        D=rows["C"]))["status"] == "outside"
    for key in ("D", "C"):
        assert fixture("unpaid"+key, lambda rows: shortfall(rows, key))["status"] == "unpaid"
    path.write_text(original)
    assert cli(root, ANALYSIS, *report, "--out", root/"fixed.json",
               "--sample", "--seed", "3")["sample"]


def test_calibration_cutoff(allocation):
    from datetime import date
    root, _ = allocation
    def calibrate(name):
        folder = root/name
        cli(root, ANALYSIS, "guard-batch", "--funding", "--workspace", folder,
            "--snapshot", snapshot(root), "--start", "2024-01-02", "--seed", "-1")
        return cli(root, ANALYSIS, "guard-plan", "--funding", "--calibration", folder)["calibration"]

    before = calibrate("initial")
    daily = cli(root, ANALYSIS, "guard-replay", "--workspace", root/"initial",
                "--seed", "-1", "--case", "D")["daily"]
    total = sum(d["broker"] * (min(date.fromisoformat(d["through"]), date(2025,1,1))
                               - date.fromisoformat(d["day"])).days
                for d in daily if d["day"] < "2025-01-01")
    assert before["amounts"]["D"] == int(total/365+.5)
    replace_path(root, lambda i: .96 if i < 10 else 1.)
    (root / ".local/market-data").rename(root / ".local/initial-data")
    after = calibrate("future")
    assert before["snapshot"] != after["snapshot"]
    assert before["amounts"] == after["amounts"]
    assert before["evidence"] == after["evidence"]



def test_blocked_cost(allocation):
    import pandas as pd
    root, _ = allocation
    file = root / "prices.csv"
    frame = pd.read_csv(file, float_precision="round_trip")
    last = frame.loc[frame.date <= "2026-01-02", "date"].max()
    frame.loc[frame.date == last, "low_limit"] = frame.loc[frame.date == last, "close"]
    frame.loc[frame.date == last, "low"] = frame.loc[frame.date == last, "close"]
    frame.loc[frame.date == last, "open"] = frame.loc[frame.date == last, "close"]
    frame.to_csv(file, index=False)
    data = single(root, snapshot(root), "fixed-0")
    summary = data["summary"]
    assert summary["blocked_sale"] and not summary["success"]
    assert summary["blocked_exit_estimate"] == pytest.approx(summary["exit_cost"])
    assert summary["trading_cost"] > 0
