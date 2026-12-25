import json
from pathlib import Path

import pytest

from scripts.research import actions
from scripts.research.delivery import check_scenario, read
from scripts.research.local_quant_research.cli import main
from scripts.research.parameters import preview, condition
from scripts.research.parity import dimension, compare, records

STRATEGY = Path(__file__).resolve().parents[2] / "joinquant/strategies/strategy-001"
BASE = STRATEGY / "research/baseline.json"
SOURCE = STRATEGY / "backtests/115"


def test_public_plan_preview(repo_root, capsys):
    from analyze_quant_robustness import main as analyze

    plan = repo_root / "joinquant/strategies/strategy-003/research/analysis-plan.json"
    assert analyze(["expand", "--repository", str(repo_root), "--analysis-plan", str(plan)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert len(result["scenarios"]) == 10
    assert result["scenarios"][0]["scenario_id"] == "baseline"


def test_numeric_expansion():
    cfg = read(BASE)
    axes = ["parameters.TargetVol=0.08:0.10:0.02", "parameters.TopK=[2,3]"]
    rows = list(preview(cfg, axes))
    assert len(rows) == 4 and rows[-1]["duplicate_of"] == "case-1"
    assert len(set(r["condition"] for r in rows)) == 3
    assert len(set(r["condition"] for r in preview(cfg, axes, True))) == 4
    assert rows[0]["condition"] == condition(cfg)
    assert rows[1]["condition"] != condition(cfg)
    assert cfg["parameters"]["TargetVol"] == 0.08


@pytest.mark.parametrize(
    "axis",
    [
        "TargetVol=0:1:0",
        "TargetVol=[]",
        "TargetVol=[-1]",
        "TopK=[4]",
        "TopK=[1.1]",
        "TopK=[true]",
        "Missing=[1]",
        "TargetVol=0:1000:0.01",
        "TargetVol=[NaN]",
        "token=[1]",
    ],
)
def test_invalid_preview(axis):
    with pytest.raises(ValueError):
        list(preview(read(BASE), ["parameters." + axis]))


def test_frozen_parameters():
    cfg = read(BASE)
    doc = read(SOURCE / "manifest.json")
    check_scenario(dict(cfg, scenario_id="alias"), doc, SOURCE)
    cfg["parameters"]["TargetVol"] = 0.10
    with pytest.raises(ValueError, match="frozen"):
        check_scenario(cfg, doc, SOURCE)


def test_real_order_sequence():
    import pandas as pd

    orders = pd.read_parquet(SOURCE / "data/orders.parquet")
    reverse = orders.copy()
    reverse.iloc[[177, 178]] = orders.iloc[[178, 177]].to_numpy()
    pairs = compare(records(orders), records(reverse), *dimension("orders"))
    assert [p["errors"] for p in pairs if p["errors"]] == [["ordinal"], ["ordinal"]]
    from scripts.research.parity import order_differences
    reverse.loc[reverse.index[177], "commission"] += 1
    changed = compare(records(orders), records(reverse), *dimension("orders"))
    differences = order_differences([pair for pair in changed if pair["errors"]])
    assert len(differences["order_only"]) == 1
    assert differences["other_differences"] == 1


@pytest.mark.real
def test_append_only_study(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(actions, "ROOT", tmp_path)
    (tmp_path / ".local").mkdir()
    monkeypatch.setattr(
        actions, "identity", lambda root: dict(strategy_id="s", run_id="run")
    )

    def call(*args):
        assert main(["study", *args]) == 0
        return json.loads(capsys.readouterr().out)

    for key in ("a", "b"):
        call("question", "--id", key, "--text", "question", "--strategy", "s")
        call("link", "--id", key, "--package", "pkg")
    assert len(call("find", "--run-id", "run")["links"]) == 2
    args = [
        "note",
        "--id",
        "a",
        "--scope",
        "local",
        "--author",
        "agent",
        "--evidence",
        "orders",
    ]
    first = call(*args, "--text", "first")["record"]
    call(*args, "--text", "update", "--revises", first["record"])
    assert call("show", "--id", "a")["records"][-2] == first


@pytest.mark.real
def test_independent_analysis_from_delivery(tmp_path, capsys):
    from analyze_quant_robustness import main as analyze
    from scripts.research.actions import identity
    from scripts.research.delivery import save

    package = tmp_path / "one"
    other = tmp_path / "two"
    for name, target in (("baseline", package), ("alias", other)):
        config = tmp_path / f"{name}.json"
        save(config, dict(read(BASE), scenario_id=name))
        assert (
            main(
                [
                    "deliver",
                    "--source",
                    str(SOURCE),
                    "--config",
                    str(config),
                    "--out",
                    str(target),
                ]
            )
            == 0
        )
    capsys.readouterr()
    assert (
        main(
            [
                "deliver",
                "--source",
                str(SOURCE),
                "--config",
                str(config),
                "--out",
                str(other),
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["reused"]
    one, two = identity(package), identity(other)
    assert one["run_id"] == two["run_id"]
    assert one["delivery_id"] != two["delivery_id"]
    metric = ["metric", "--package", str(package), "--metric"]
    assert analyze([*metric, "contribution", "--security", "518880.XSHG"]) == 0
    assert json.loads(capsys.readouterr().out)["rows"][0]["net"] == 64630.15802
    assert analyze([*metric, "invested", "--start", "2026-01-01"]) == 0
    assert json.loads(capsys.readouterr().out)["coverage"] == 77
    assert analyze([*metric, "excess"]) == 2
    assert "benchmark" in json.loads(capsys.readouterr().out)["reason"]
    assert (
        analyze(
            [
                "compare",
                "--package",
                str(package),
                "--other",
                str(other),
                "--table",
                "orders",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["equal"] == 378


@pytest.mark.real
def test_isolated_delivery(tmp_path,monkeypatch,capsys):
    import shutil,hashlib
    from scripts.research.delivery import save
    from analyze_quant_robustness import main as analyze
    import pandas as pd
    monkeypatch.syspath_prepend(str(STRATEGY.parents[2]/".agents/skills/quant-research/scripts"))
    from scripts.research.backtest_source import prepare_code
    monkeypatch.setattr(actions,"ROOT",tmp_path)
    (tmp_path/".local").mkdir()
    root=tmp_path/"offline-copy/backtests/1"
    shutil.copytree(SOURCE,root)
    m=read(root/"manifest.json")
    m["object"]["local_id"]="1"
    token="bt-"+"e"*32
    base=read(BASE)
    raw=(SOURCE/"code.py").read_bytes()
    code=prepare_code(raw.decode(),{},token)
    (root/"code.py").write_bytes(code.encode())
    sha=hashlib.sha256(code.encode()).hexdigest()
    m["code"].update(sha256=sha,bytes=len(code.encode()))
    entry=next(x for x in m["datasets"]["attribution_log"]["files"] if x["path"].endswith(".parquet"))
    path=root/entry["path"]
    df=pd.read_parquet(path)
    df["params"]=df["params"].map(lambda x:json.dumps(dict(json.loads(x),audit_token=token,audit_path="jq_auto_audit/"+token+".jsonl")) if isinstance(x,str) else x)
    df.to_parquet(path,index=False)
    entry.update(sha256=hashlib.sha256(path.read_bytes()).hexdigest(),bytes=path.stat().st_size)
    (root/"manifest.json").write_text(json.dumps(m),"utf8")
    record=dict(run="demo",study="sample",token=token,source=raw.decode(),baseline=base,scenario=base,executed_sha256=sha,target="etf_factor_rotation",ordinal="1",receipt="offline-sample",offline=True)
    record["receipt_binding"]=hashlib.sha256(json.dumps([record["receipt"],token,sha]).encode()).hexdigest()
    proof=tmp_path/"execution.json"
    save(proof,record)
    def call(*args):
        assert main(list(map(str,args)))==0
        return json.loads(capsys.readouterr().out)
    call("study","question","--id","sample","--strategy","strategy-001","--text","test")
    def deliver(out):
        return call("deliver","--source",root,"--config",BASE,"--execution",proof,"--out",out)
    package=tmp_path/"one"
    run=deliver(package)["package"]["run_id"]
    ext = read(package / "manifest.json")["extensions"]["events"]
    assert ext["unique_key"] == ["event_id"] and ext["rows"] > 0
    assert deliver(package)["reused"]
    for i in range(2):
        call("study","link","--id","sample","--package",package)
    assert len(call("study","find","--run-id",run)["links"])==1
    m["source"]["url"]=m["source"]["url"].split("=")[0]+"="+"a"*32
    (root/"manifest.json").write_text(json.dumps(m),"utf8")
    assert deliver(tmp_path/"two")["package"]["run_id"]==run
    assert analyze(["compare","--package",str(package),"--other",str(tmp_path/"two"),"--table","orders"])==0
    assert json.loads(capsys.readouterr().out)["equal"]==378
    for field,value in (("target","other"),("receipt","mismatch"),("source",raw.decode()+"\norder()")):
        proof.write_text(json.dumps(dict(record,**{field:value})),"utf8")
        assert main(["deliver","--source",str(root),"--config",str(BASE),"--execution",str(proof),"--out",str(tmp_path/"bad")])==2
        assert not (tmp_path/"bad").exists()


@pytest.mark.real
def test_market_update_and_missing_session(tmp_path,capsys,monkeypatch):
    monkeypatch.setenv("QUANT_PROJECT_ROOT", str(tmp_path))
    import csv
    from scripts.research.market_data.cli import main as market
    from scripts.research.market_data.contracts import SnapshotSelection, MARKET_DATA_FIELDS
    from scripts.research.market_data.storage import create_snapshot,import_batch
    from scripts.research.market_data.query import open_snapshot
    from scripts.research.delivery import save
    root=tmp_path/"data"
    start,end="2026-01-05","2026-01-06"
    common=dict(source={"name":"joinquant","environment":"research"},asset_type="etf",frequency="1d",
        fields=list(MARKET_DATA_FIELDS),price_semantics={"fq":None,"skip_paused":False})
    spec=dict(common,schema_version=1,export_code_sha256="2"*64,
        corporate_actions=dict(source={"name":"joinquant","dataset":"finance.FUND_DIVIDEND"},knowledge_cutoff_date=end,status="verified_empty"))
    source=tmp_path/"input.csv"
    def batch(day):
        with source.open("w",newline="") as handle:
            w=csv.writer(handle)
            w.writerow(MARKET_DATA_FIELDS)
            w.writerow([day,"000001.XSHG",10,11,9,10,10,1000,10000,1,0,12,8])
        return import_batch(root=root,csv_path=source,manifest=spec).batch_id
    first=batch(start)
    assert first==batch(start)
    sel=dict(common,securities=["000001.XSHG"],start_date=start,end_date=start)
    old=create_snapshot(root=root,batch_ids=[first],selection=SnapshotSelection(**sel))
    second=batch(end)
    sel["end_date"]=end
    new=create_snapshot(root=root,batch_ids=[first,second],selection=SnapshotSelection(**sel))
    scene=tmp_path/"scene.json"
    save(scene,dict(scenario_id="demo", start_date=start,end_date=end,universe=[dict(security="000001.XSHG")]))
    cfg=tmp_path/"run.json"
    save(cfg,dict(schema_version=2, project_id="demo", declared_inputs=[],
                  strategy=dict(root="data", module="sample", symbol="MODULE"),
                  snapshot_id=new.snapshot_id, snapshot_requirements=sel, scenario_config=scene.name))
    call=["coverage","--root",str(root),"--config",str(cfg)]
    assert market(call)==0
    assert json.loads(capsys.readouterr().out)["days"]==2
    assert market(["catalog", "--root", str(root), "--security", "000001.XSHG"]) == 0
    assert len(json.loads(capsys.readouterr().out)["snapshots"]) == 2
    assert market(["catalog", "--root", str(root), "--security", "unknown"]) == 0
    assert not json.loads(capsys.readouterr().out)["snapshots"]
    original = read(cfg)
    saved = dict(original, snapshot_id=old.snapshot_id, snapshot_requirements=dict(sel, end_date=start))
    cfg.write_text(json.dumps(saved), "utf8")
    out = tmp_path / "bound.json"
    bind = ["bind", *call[1:], "--out", str(out), "--snapshot"]
    cfg.write_text(json.dumps(dict(saved, strategy={})), "utf8")
    assert market(bind + [new.snapshot_id]) == 2
    cfg.write_text(json.dumps(saved), "utf8")
    assert market(bind + [old.snapshot_id]) == 2
    assert not out.exists()
    assert market(bind + [new.snapshot_id]) == 0
    assert read(out) == original and read(cfg) == saved
    assert market(bind + [new.snapshot_id]) == 2
    assert read(out) == original and read(cfg) == saved
    capsys.readouterr()
    cfg.write_text(json.dumps(original), "utf8")
    scene.write_text(json.dumps(dict(read(scene),universe=[dict(security="missing")])),"utf8")
    assert market(call)==2
    assert len(json.loads(capsys.readouterr().out)["missing"])==2
    source.write_text("bad","utf8")
    from scripts.research.market_data.storage import MarketDataIntegrityError
    with pytest.raises(MarketDataIntegrityError):
        import_batch(root=root,csv_path=source,manifest=spec)
    assert len(open_snapshot(old.snapshot_id,root=root).rows)==1
    assert market(["audit","--root",str(root)])==0
    assert len(json.loads(capsys.readouterr().out)["snapshot_ids"])==2

@pytest.mark.real
def test_portable_study(tmp_path, monkeypatch, capsys):
    (tmp_path / ".local").mkdir()
    monkeypatch.setattr(actions, "ROOT", tmp_path)
    def call(*args, status=0):
        code = main(list(map(str, args)))
        result = json.loads(capsys.readouterr().out)
        assert code == status, result
        return result

    pkg = tmp_path / "run"
    call("deliver", "--source", SOURCE, "--config", BASE, "--out", pkg)
    for name in ("a", "b", "pending"):
        call("study", "question", "--id", name, "--text", "pending", "--strategy", "strategy-001")
        if name != "pending":
            link = call("study", "link", "--id", name, "--package", pkg)["record"]
    out = tmp_path / "export"
    export = ["study", "archive", "--id", "a", "--include", "b", "--include", "pending", "--archive", out]
    assert call(*export)["packages"] == 1
    assert call(*export)["reused"]
    from hashlib import sha256
    source = tmp_path / "report.md"
    source.write_bytes(b"offline")
    bundle = tmp_path / "bundle.json"
    files = [dict(role=r, path=source.name, sha256=sha256(b"offline").hexdigest())
             for r in ("plan", "report", "conclusion", "summary")]
    data = dict(study="a", analysis_id="first", complete=True, run_ids=[], files=files)
    full = tmp_path / "full"
    command = [*export[:-1], full, "--bundle", bundle]
    alternate = tmp_path / "alt"
    alternate.mkdir()
    (alternate / source.name).write_bytes(b"different")
    clash = dict(files[0], path="alt/report.md", sha256=sha256(b"different").hexdigest())
    valid = dict(data, run_ids=[link["run_id"]])
    for invalid in (data, dict(valid, files=files[:-1]), dict(valid, files=files+[clash])):
        bundle.write_text(json.dumps(invalid), "utf8")
        call(*command, status=2)
        assert not full.exists()
    outside = tmp_path / "outside.md"
    outside.write_bytes(b"different")
    nested = alternate / bundle.name
    nested.write_text(json.dumps(dict(valid, complete=False, files=[dict(clash, path="../outside.md")])), "utf8")
    assert "unsafe" in call(*command[:-1], nested, status=2)["reason"]
    assert not full.exists()
    private = tmp_path / "private.json"
    private.write_text(json.dumps({"password": "fake"}), "utf8")
    extra = dict(clash, path=private.name, sha256=sha256(private.read_bytes()).hexdigest())
    bundle.write_text(json.dumps(dict(valid, files=files+[extra])), "utf8")
    call(*command, status=2)
    assert not full.exists()
    bundle.write_text(json.dumps(valid), "utf8")
    assert call(*command)["attachments"] == 1
    assert call(*command)["reused"]
    revision = ["study", "note", "--id", "a", "--text", "new", "--scope", "run",
                "--evidence", "orders", "--author", "agent", "--archive", full]
    call(*revision, "--revises", call(*revision)["record"]["record"])
    only, = (full / "attachments").iterdir()
    only.write_bytes(b"broken")
    call("study", "show", "--id", "a", "--archive", full, status=2)
    moved = tmp_path / "moved"
    out.rename(moved)
    pkg.rename(tmp_path / "unavailable")
    assert "missing" in call(*export, status=2)["reason"]
    assert not out.exists()
    options = ["--archive", moved]
    links = call("study", "find", "--run-id", link["run_id"], *options)["links"]
    assert len(links) == 2
    assert Path(links[0]["reference"]["path"]).is_relative_to(moved)
    assert call("study", "show", "--id", "pending", *options)["executions"] == 0
    args = ["study", "note", "--id", "b", "--text", "new", "--scope", "run",
            "--evidence", "orders", "--author", "agent", *options]
    note = call(*args)["record"]
    call(*args, "--revises", note["record"])
    assert len(call("study", "show", "--id", "b", *options)["records"]) == 4
    (moved / "records.json").write_text("[]", encoding="utf8")
    call("study", "show", "--id", "b", *options, status=2)

@pytest.mark.real
def test_private_file_is_rejected_before_copy(tmp_path):
    from scripts.research.delivery import check_tree
    (tmp_path / "private.dpapi").write_bytes(b"fixture")
    with pytest.raises(ValueError, match="private"):
        check_tree(tmp_path)

def test_common_endpoints_compound_both_series():
    import pandas as pd
    from quant_analysis.slices import common_intervals
    days = pd.date_range("2026-01-01", periods=4)
    left, right = common_intervals(pd.Series([0., .10, .2], index=days[[0,1,3]]),
                                   pd.Series([0., .05, .1], index=days[[0,2,3]]))
    assert left.iloc[0] == pytest.approx(.32)
    assert right.iloc[0] == pytest.approx(.155)
    assert list(left.index) == list(right.index) == [days[-1]]


@pytest.mark.real
def test_dynamic_replay_uses_archived_targets():
    from types import SimpleNamespace
    import hashlib
    import importlib.util
    import pandas as pd

    root = STRATEGY.parent / "strategy-002"
    research = root / "research"
    project = read(research / "project-run.json")
    scene = read(research / "replay.json")
    assert scene["parameters"]["source"] in project["declared_inputs"]
    archive = root / "backtests/12"
    assert hashlib.sha256((archive / "code.py").read_bytes()).hexdigest() == scene["logic_sha256"]
    spec = importlib.util.spec_from_file_location("replay", research / "replay.py")
    replay = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(replay)
    days = pd.date_range(scene["start_date"], scene["end_date"])
    rows = [dict(date=day.date(), security=asset["security"], open=1., close=1., paused=False)
            for day in days for asset in scene["universe"]]
    prepared = replay.MODULE.prepare(SimpleNamespace(rows=rows), scene)
    log = pd.read_parquet(next((archive / "data").glob("attribution_log-*.parquet")))
    first = log.loc[log.event == "rebalance_signals"].iloc[0]
    assert list(prepared.ledger_input.symbols) == json.loads(first.pool)
    targets = prepared.primary_program.inputs[0]
    assert targets[0].tolist() == json.loads(first.final_weights)
    assert pd.isna(targets[1:]).all()
    with pytest.raises(ValueError, match="coverage"):
        replay.MODULE.prepare(SimpleNamespace(rows=rows[1:]), scene)
    with pytest.raises(ValueError, match="unexpected replay input"):
        replay.MODULE.prepare(SimpleNamespace(rows=rows), dict(scene, parameters={"source": "../wrong"}))


@pytest.mark.real
def test_saved_targets_are_not_remote_inventory(tmp_path, monkeypatch, capsys):
    import io
    import shutil
    import zipfile
    from joinquant_sync.rehearsal import bundle

    project = tmp_path / "joinquant/strategies" / STRATEGY.name
    page = project / "backtests/115"
    page.mkdir(parents=True)
    shutil.copy2(STRATEGY / "manifest.json", project)
    with zipfile.ZipFile(io.BytesIO(bundle(True))) as sample:
        sample.extractall(page)
    monkeypatch.setattr(actions, "ROOT", tmp_path)
    targets = tmp_path / "targets.json"

    def call(*numbers, expected=0):
        targets.write_text(json.dumps(dict(status="complete",
            strategy=read(project / "manifest.json")["object"]["name"],
            targets=[dict(page_ordinal=n) for n in numbers])))
        assert main(["coverage", "--strategy", STRATEGY.name, "--targets", str(targets)]) == expected
        return json.loads(capsys.readouterr().out)

    report = call("115", "116", "117", "117")
    assert report["scope"] == "provided_targets_only"
    assert report["totals"]["partial"] == report["totals"]["missing"] == report["totals"]["conflict"] == 1
    assert call("116")["pages"]["115"]["state"] == "extra"
    (page / "code.py").unlink()
    assert call("115")["totals"]["damaged"] == 1
    call("all", expected=2)
    call("latest", expected=2)
    call(expected=2)
