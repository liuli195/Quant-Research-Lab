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
