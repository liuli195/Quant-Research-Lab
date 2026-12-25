import json
from pathlib import Path
import shutil

import pandas as pd
import pytest

from scripts.research.delivery import daily, deliver, digest, read, safe, validate
from scripts.research.parity import compare


ROOT = Path(__file__).resolve().parents[2]
PROJECT = ROOT / "joinquant/strategies/strategy-001"


@pytest.mark.parametrize("key", ["initial_cash", "start_date", "commission", "parameters"])
def test_condition_is_sensitive(key):
    cfg = read(PROJECT / "research/baseline.json")
    assert digest(cfg) == digest(dict(reversed(list(cfg.items()))))
    assert digest(cfg) != digest(dict(cfg, **{key: None}))


@pytest.mark.real
def test_outside_reference(tmp_path):
    with pytest.raises(ValueError):
        safe(tmp_path, "../manifest.json")


def test_last_observation_and_ambiguous_close():
    frame = pd.DataFrame(dict(time=["2026-07-10 17:00", "2026-07-10 16:00"], returns=[1, 2]))
    assert daily(frame).returns.tolist() == [1]
    with pytest.raises(ValueError):
        daily(pd.concat([frame, frame], ignore_index=True))
    with pytest.raises(ValueError):
        daily(pd.DataFrame(dict(time=["2026-07-10 09:30"])))


def test_injected_failures():
    a = dict(time="2026-07-10", security="x", ordinal=0, amount=700000)
    b = dict(a, security="y", ordinal=1)
    def errors(x, y):
        return [r["errors"] for r in compare(x,y,["time","security"],["ordinal","amount"]) if r["errors"]]
    assert errors([], []) == []
    assert errors([a], [dict(a, time="2026-07-11")]) == [["unmatched"], ["unmatched"]]
    assert errors([a,b], [a]) == [["unmatched"]]
    assert errors([a,b], [dict(b, ordinal=0),dict(a, ordinal=1)]) == [["ordinal"], ["ordinal"]]
    assert errors([a], []) == [["unmatched"]]
    assert errors([a], [dict(a, amount=0)]) == [["amount"]]
    assert errors([a,a], [a]) == [["ambiguous"]]


@pytest.mark.real
def test_move_and_reject_drift(tmp_path):
    source = PROJECT / "backtests/115"
    root = tmp_path / "result"
    before = (source / "manifest.json").read_bytes()
    doc = deliver(source, root, PROJECT / "research/baseline.json")
    assert doc["rows"] == dict(results=1289, balances=1289, positions=2386, orders=378)
    moved = tmp_path / "copy"
    shutil.copytree(root, moved)
    assert validate(moved) == doc
    for version in ("events/2", None):
        body = dict(doc, events_contract=version)
        body.pop("package_sha256")
        (moved / "manifest.json").write_text(json.dumps(dict(body, package_sha256=digest(body))))
        with pytest.raises(ValueError, match="event contract"):
            validate(moved)
    assert before == (source / "manifest.json").read_bytes()
    for field, value in [("schema_version", "unknown"), ("object", {}), ("condition", "")]:
        (moved / "manifest.json").write_text(json.dumps(dict(doc, **{field: value})))
        with pytest.raises(ValueError):
            validate(moved)
    (moved / "manifest.json").write_bytes((root / "manifest.json").read_bytes())
    (moved / "data/orders.parquet").write_bytes(b"corrupted")
    with pytest.raises(ValueError):
        validate(moved)


@pytest.mark.real
def test_snapshot_is_explicit(tmp_path):
    source = PROJECT / "simulations/simulation-001"
    with pytest.raises(ValueError):
        deliver(source, tmp_path / "out", PROJECT / "research/simulation.json", "stale")



def test_history_cutoff_and_weekly_boundary(monkeypatch):
    import importlib
    monkeypatch.syspath_prepend(str(PROJECT / "research"))
    module = importlib.import_module("rotation")
    cfg = read(PROJECT / "research/baseline.json")
    days = pd.to_datetime(["2024-02-07", "2024-02-08", "2024-02-19", "2024-02-20"])
    assert module.weekly(days).tolist() == [1, 3]
    series = pd.DataFrame({f: [1., 2., 3., 4.] for f in ("close","high","low","money")}, index=days)
    frames = {k: series for k in cfg["parameters"]["etf_pool"]}
    before = module.history(frames, days[1], cfg["parameters"])
    series.loc[days[2]:] = 999.
    after = module.history(frames, days[1], cfg["parameters"])
    for key in before:
        pd.testing.assert_frame_equal(before[key], after[key])
    assert module.signal(after, cfg["parameters"])["final_weights"].tolist() == [0.,0.,0.]


def test_actual_split_observations():
    for project, number, expected in [("strategy-001","24",[18800,18800,18800]),
                                      ("strategy-002","8",[21400,21400,107000])]:
        path = PROJECT.parent / project / "backtests" / number / "data/positions.parquet"
        positions = pd.read_parquet(path)
        sample = positions[(positions.security == "513100.XSHG")
                           & positions.time.str[:10].between("2022-01-12","2022-01-14")]
        assert sample.amount.tolist() == expected


def test_real_cash_adjustment():
    folder = PROJECT / "simulations/simulation-001"
    files = read(folder / "manifest.json")["datasets"]["attribution_log"]["files"]
    paths = [item["path"] for item in files if item["format"] == "parquet"]
    assert len(paths) == 1, paths
    log = pd.read_parquet(safe(folder, paths[0]))
    flows = log[log.event == "cash_adjustment"][["current_dt","amount"]].to_dict("records")
    assert flows == [dict(current_dt="2026-07-10T08:00:00", amount=700000)]
    result = compare(flows, [], ["current_dt"], ["amount"])
    assert result[0]["errors"] == ["unmatched"]


def test_unverified_flows_and_missing_logs():
    from scripts.research.delivery import flow_evidence
    from quant_analysis.package_source import _attribution_capability

    assert flow_evidence("snapshot", [])["status"] == "unverified"
    assert flow_evidence("snapshot", [{"time":"2026-07-10"}])["status"] == "unverified"
    assert _attribution_capability(ROOT, {"extensions": {}})["status"] == "missing_at_source"


def test_empty_and_partial_orders():
    from scripts.research.parity import realized

    assert not list(realized(pd.DataFrame(), net=True))
    common = dict(time="2026-01-05", security="test", pindex=0, side="long")
    trades = pd.DataFrame([dict(common, action="open", filled=200, commission=2., gains=0.),
                           dict(common, action="close", filled=100, commission=1., gains=8.)])
    sale, = realized(trades, net=True)
    assert sale["gross_gain"] == 10.


@pytest.mark.real
def test_wrong_archive_fee_and_missing_field(tmp_path):
    from scripts.research.delivery import check_scenario

    root = PROJECT / "backtests/115"
    doc = read(root / "manifest.json")
    cfg = read(PROJECT / "research/baseline.json")
    with pytest.raises(ValueError):
        check_scenario(dict(cfg, commission=0.0002), doc, root)
    cfg.pop("commission")
    with pytest.raises(ValueError):
        check_scenario(cfg, doc, root)


def sim_command(project, tmp_path):
    source = project / "simulations/simulation-001"
    doc = read(source / "manifest.json")
    cfg = read(PROJECT / "research/simulation.json")
    if project != PROJECT:
        cfg.pop("initial_cash")
    snap = doc["streams"]["data"]["cursor"]
    cfg.update(project_id=project.name, snapshot=snap, logic_sha256=doc["code"]["sha256"],
               history=doc["code"]["history_versions"], start_date=read(source / "params.json")["start_date"],
               end_date=doc["streams"]["data"]["cursors"]["results"][:10])
    from scripts.research.delivery import save
    path = tmp_path / "input.json"
    save(path, cfg)
    return ["deliver", "--source", str(source), "--snapshot", snap,
            "--config", str(path), "--out", str(tmp_path / "result")]


@pytest.mark.real
def test_simulation_delivery_keeps_raw_and_closes_once(tmp_path, capsys):
    from scripts.research.local_quant_research.cli import main
    command = sim_command(PROJECT, tmp_path)
    assert main(command) == 0
    receipt = json.loads(capsys.readouterr().out)
    out = Path(command[-1])
    doc = read(out / "manifest.json")
    assert receipt["package"]["coverage"] == doc["coverage"]
    raw = pd.read_parquet(next((out / "source").rglob("results.parquet")))
    closed = raw.time[raw.time.str[11:13] >= "15"].str[:10]
    assert doc["coverage"]["end"] == closed.max()
    assert doc["coverage"]["excluded"] == sorted(set(raw.time.str[:10]) - set(closed))
    assert doc["rows"]["results"] == doc["rows"]["balances"] == closed.nunique()
    assert not doc["coverage"]["missing"]["positions"]
    assert doc["cash_flow"]["events"][0]["amount"] == 700000
    assert main(["verify", "--source", str(out)]) == 0
    capsys.readouterr()
    assert main(command) == 0
    assert json.loads(capsys.readouterr().out)["reused"]

    from scripts.research.delivery import inventory

    def reseal():
        doc.pop("package_sha256")
        doc["files"] = inventory(out)
        doc["package_sha256"] = digest(doc)
        (out / "manifest.json").write_text(json.dumps(doc), encoding="utf8")

    event = doc["extensions"]["events"]
    files = event["files"]
    event["files"] = [dict(path="data/results.parquet", sha256=doc["files"]["data/results.parquet"])]
    reseal()
    with pytest.raises(ValueError, match="events"):
        validate(out)
    event["files"] = files
    doc["schema_version"] = "research-delivery/1"
    del doc["coverage"]
    reseal()
    if receipt["package"]["coverage"]["excluded"]:
        with pytest.raises(ValueError, match="missing close"):
            validate(out)
    doc["schema_version"] = "research-delivery/2"
    doc["coverage"] = dict(receipt["package"]["coverage"])
    doc["coverage"]["end"] = "1900-01-01"
    reseal()
    with pytest.raises(ValueError, match="coverage"):
        validate(out)
    doc["coverage"] = receipt["package"]["coverage"]
    raw.loc[0, "returns"] += 1
    raw.to_parquet(out / "data/results.parquet", index=False)
    doc["rows"]["results"] = len(raw)
    reseal()
    with pytest.raises(ValueError, match="facts"):
        validate(out)


def test_close_projection_and_restored_tail():
    from scripts.research.delivery import simulation_tables
    dates = ["2026-01-05 15:00", "2026-01-06 08:00"]
    frames = dict(results=pd.DataFrame(dict(time=dates)),
                  balances=pd.DataFrame(dict(time=dates, cash=[1, 2], total_value=[2, 2])),
                  positions=pd.DataFrame(dict(time=["2026-01-05 09:00", dates[0], dates[0]],
                                              security=["x", "y", "z"], side="long", pindex=0)),
                  orders=pd.DataFrame(dict(time=["2026-01-05 09:30", dates[1]])))
    params = dict(start_date="2026-01-05", end_date="2026-01-06")
    tables, scope = simulation_tables(frames, params)
    assert tables["positions"].security.tolist() == ["y", "z"]
    assert len(tables["orders"]) == 1 and scope["excluded"] == ["2026-01-06"]
    frames["balances"].loc[1, "time"] = "2026-01-06 16:00"
    with pytest.raises(ValueError, match="missing return close"):
        simulation_tables(frames, params)
    for name in ("results", "balances"):
        frames[name].loc[1, "time"] = "2026-01-06 16:00"
    tables, scope = simulation_tables(frames, params)
    assert len(tables["orders"]) == 2 and not scope["missing"]["positions"]
    frames["results"].loc[0, "time"] = "2026-01-05 08:00"
    with pytest.raises(ValueError, match="missing close"):
        simulation_tables(frames, params)


@pytest.mark.real
def test_publish_failure_is_retryable(tmp_path, monkeypatch):
    from scripts.research.market_data import storage
    command = sim_command(PROJECT, tmp_path)
    out = Path(command[-1])
    def publish():
        return deliver(Path(command[2]), out, Path(command[6]), command[4])
    def fail(*args):
        raise OSError("interrupted")
    with monkeypatch.context() as patch:
        patch.setattr(storage, "publish_directory", fail)
        with pytest.raises(OSError, match="interrupted"):
            publish()
    assert not out.exists()
    assert publish()["delivery_id"] == validate(out)["delivery_id"]


def close_copy(command, tmp_path, dates):
    from scripts.research.delivery import sha
    raw = tmp_path / "synthetic" / Path(*Path(command[2]).parts[-3:])
    shutil.copytree(command[2], raw)
    command[2] = str(raw)
    doc = read(raw / "manifest.json")
    for name in ("results", "balances", "positions"):
        ref, = [r for r in doc["datasets"][name]["files"] if r["path"].endswith(".parquet")]
        path = raw / ref["path"]
        frame = pd.read_parquet(path)
        mask = frame.time.str[:10].isin(dates) & (frame.time.str[11:13] < "15")
        if mask.any():
            frame.loc[mask, "time"] = frame.loc[mask, "time"].str[:10] + " 16:00:00"
            frame.to_parquet(path, index=False)
            ref.update(sha256=sha(path), bytes=path.stat().st_size)
    (raw / "manifest.json").write_text(json.dumps(doc), encoding="utf8")


@pytest.mark.real
def test_closed_legacy_funding_must_match(tmp_path):
    command = sim_command(PROJECT, tmp_path)
    close_copy(command, tmp_path, [read(Path(command[6]))["end_date"]])
    root = Path(command[-1])
    doc = deliver(Path(command[2]), root, Path(command[6]), command[4])
    assert not doc.pop("coverage")["excluded"]
    doc["schema_version"] = "research-delivery/1"
    from scripts.research.delivery import inventory
    for name in ("positions", "orders"):
        path = root / "data" / (name + ".parquet")
        shutil.copyfile(next((root / "source").rglob(path.name)), path)
    doc["files"] = inventory(root)
    def write():
        doc.pop("package_sha256")
        doc["package_sha256"] = digest(doc)
        (root / "manifest.json").write_text(json.dumps(doc), encoding="utf8")
    write()
    validate(root)
    from analyze_quant_robustness import main as analyze
    assert analyze(["metric", "--package", str(root), "--metric", "invested"]) == 2
    assert analyze(["compare", "--package", str(root), "--other", str(root),
                    "--table", "balances"]) == 2
    doc["cash_flow"]["events"][0]["amount"] = 0
    write()
    with pytest.raises(ValueError, match="account evidence"):
        validate(root)


@pytest.mark.real
def test_historical_gaps_keep_returns(tmp_path, capsys):
    from scripts.research.local_quant_research.cli import main
    command = sim_command(PROJECT.parent / "strategy-002", tmp_path)
    assert main(command) == 0
    receipt = json.loads(capsys.readouterr().out)
    scope = receipt["package"]["coverage"]
    gaps = ["2026-06-01", "2026-06-09"]
    assert scope["missing"] == dict(balances=gaps, positions=gaps)
    root = Path(command[-1])
    assert not validate(root)["opening_verified"]
    def dates(name):
        return set(pd.read_parquet(root / "data" / (name + ".parquet")).time.str[:10])
    assert set(gaps) <= dates("results")
    assert gaps[0] in dates("orders")
    assert not set(gaps) & (dates("positions") | dates("balances"))

    from analyze_quant_robustness import main as analyze
    metric = ["metric", "--package", str(root), "--metric"]
    assert analyze(metric + ["invested"]) == 2
    reason = json.loads(capsys.readouterr().out)["reason"]
    assert "balances" in reason and all(date in reason for date in gaps)
    assert analyze(metric + ["invested", "--start", "2026-06-10"]) == 0
    assert analyze(metric + ["cumulative_return"]) == 0
    assert analyze(metric + ["max_drawdown"]) == 0
    assert analyze(["compare", "--package", str(root), "--other", str(root),
                    "--table", "positions"]) == 2
    assert analyze(metric + ["invested", "--end", "2026-05-29"]) == 0

    assert analyze(metric + ["max_drawdown", "--start", scope["start"]]) == 2
    assert analyze(metric + ["max_drawdown", "--end", "2099-01-01"]) == 2
    from quant_analysis.package_source import open_package_source
    assert open_package_source(root).capabilities["official_risk"]["status"] != "available"
    with pytest.raises(ValueError, match="balances.*positions"):
        analyze(["run", "--repository", str(ROOT), "--package", str(root),
                 "--analysis-plan", "unused", "--benchmark-manifest", "unused"])

    close_copy(command, tmp_path, gaps)
    command[-1] = str(tmp_path / "restored")
    assert main(command) == 0
    restored = validate(Path(command[-1]))
    assert restored["coverage"]["missing"] == {"balances": [], "positions": []}
    assert analyze(["metric", "--package", command[-1], "--metric", "invested"]) == 0

    doc = read(root / "manifest.json")
    doc["coverage"]["missing"]["balances"].clear()
    doc.pop("package_sha256")
    (root / "manifest.json").write_text(json.dumps(dict(doc, package_sha256=digest(doc))), encoding="utf8")
    with pytest.raises(ValueError, match="coverage"):
        validate(root)
    complete = Path(command[-1])
    next((complete / "source").rglob("balances.parquet")).unlink()
    with pytest.raises(ValueError, match="missing"):
        validate(complete)


@pytest.mark.real
def test_events_and_cash_follow_return_period(tmp_path):
    from scripts.research.delivery import _events
    events = pd.DataFrame(dict(event=["cash_adjustment"] * 3, amount=[1, 2, 3],
                              current_dt=["2026-01-02T13:00", "2026-01-05T09:30", "2026-01-06T08:00"]))
    events.to_parquet(tmp_path / "log.parquet")
    log = dict(status="complete", rows=3, files=[dict(path="log.parquet")])
    doc = dict(datasets=dict(attribution_log=log))
    table, flows = _events(tmp_path, doc, pd.DataFrame(dict(time=["2026-01-05 16:00"])))
    assert table.event_id.tolist() == ["1"]
    assert flows == [dict(time="2026-01-05T09:30", amount=2)]


def test_partial_stress_period_is_not_a_verdict():
    from quant_analysis.unified_analysis import _historical_stress
    returns = pd.Series([0.02, -0.01], index=pd.to_datetime(["2026-12-23", "2026-12-24"]))
    scope = dict(start="2026-12-23", end="2026-12-24", missing={})
    period = dict(id="partial", start=scope["start"], end="2026-12-25", max_drawdown_abs_max=0.2)
    rows, evidence = _historical_stress(returns, [period], scope)
    assert rows[0]["status"] == "evidence_insufficient"
    assert not evidence[0].metrics
