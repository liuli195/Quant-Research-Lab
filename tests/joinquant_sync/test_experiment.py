"""The public experiment entry must also work without a browser or account."""
import json
import shutil

import pytest

from test_deploy import ROOT, LOCAL, cli, setup_project


def experiment(home, axis, new=False, *, external=False):
    root = home.parents[3]
    scenario = root / "selection.json"
    cli(root, "expand", "--baseline", home / "baseline.json", "--axis", axis,
        "--select", "case-1", "--out", scenario, entry=LOCAL)
    args = ["backtest", "experiment", "--run", "exercise", "--account", "offline",
            "--study", "compare", "--project", home / "deployment.json",
            "--scenario", scenario, "--target", "【测试】sample"]
    if new:
        args.append("--new-position")
    # Only reuse imports for setup. Both public preparation cases launch the script.
    return cli(root, *args, prepare_experiment=not external)


@pytest.mark.real
def test_prepare_existing(tmp_path):
    home = setup_project(tmp_path)
    result = experiment(home, "parameters.FacilityLimit=[700000]", external=True)
    assert result["offline"] and result["prepared"] == "exercise"
    assert result["delivery"] == "local"
    assert not result["new_position"]
    folder = tmp_path / ".local/backtest-exercise"
    scope = json.loads((folder / "plan.json").read_bytes())["experiment"]
    assert scope["local_archive"] == str(tmp_path.resolve())
    assert not scope["publish"] and not scope["clean"]
    assert not (folder / "upload.json").exists()
    assert json.loads((folder / "plan.json").read_bytes())["scenario"]["parameters"]["Own"] == 500000


def cash_project(root):
    (root / ".local").mkdir()
    home = root / "joinquant/strategies/strategy-900/research"
    shutil.copytree(ROOT / home.relative_to(root), home)
    shutil.copytree(ROOT / "joinquant/libraries", root / "joinquant/libraries")
    cli(root, "study", "question", "--id", "compare", "--strategy", home.parent.name,
        "--text", "compare", entry=LOCAL)
    return home


@pytest.mark.real
def test_prepare_cash(tmp_path):
    home = cash_project(tmp_path)
    result = experiment(home, "parameters.fast=[5]", new=True, external=True)
    assert result["new_position"] and result["offline"]
    assert result["settings"]["capital"] == "100000"
    assert result["checks"]["audit"]["status"] == "pending"
    assert result["checks"]["notice"]["status"] == "verified"
    artifact = tmp_path / ".local/backtest-exercise/strategy.py"
    source = artifact.read_text(encoding="utf8")
    assert "M09" not in source and "FacilityLimit" not in source

@pytest.mark.real
def test_executable_cash_round_trip(tmp_path, monkeypatch):
    """Run the exact packaged file with isolated market and account inputs."""
    import importlib.util
    from datetime import datetime
    from types import SimpleNamespace as Obj
    from joinquant_sync import shared_log, archive
    import pytest

    experiment(cash_project(tmp_path), "parameters.fast=[5]", new=True)
    path = tmp_path / ".local/backtest-exercise/strategy.py"
    monkeypatch.syspath_prepend(str(tmp_path / "joinquant/libraries"))
    spec = importlib.util.spec_from_file_location("cash_test", path)
    strategy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(strategy)
    code, = strategy.SCENARIO["universe"]
    cash = Obj(starting_cash=100000, cash=100000, total_value=100000, positions={})
    params = Obj(type="full_backtest", start_date="2026-07-01", end_date="2026-07-02", frequency="day")
    ctx = Obj(run_params=params, portfolio=cash, previous_date="2026-06-30",
              current_dt=datetime(2026, 7, 1, 9, 0))
    files, orders, trades = {}, {}, {}
    def append(name, line, append=False):
        assert append
        files[name] = files.get(name, "") + line

    def place(symbol, qty):
        assert (symbol, qty) == (code, 100)
        orders[7] = Obj(order_id=7, security=code, status="filled", amount=qty, filled=qty, commission=5, is_buy=True)
        trades[9] = Obj(order_id=7, security=code, trade_id=9, price=4, amount=qty)
        cash.cash -= 405
        cash.total_value -= 5
        cash.positions[code] = Obj(total_amount=100, price=4, closeable_amount=100)
        return orders[7]

    prices = [3.] * 20 + [4.]
    strategy.__dict__.update(g=Obj(), set_option=lambda *a: None, run_daily=lambda *a, **kw: None,
        read_file=lambda p: files.get(p, ""), write_file=append,
        attribute_history=lambda *a, **kw: {"close":prices},
        get_current_data=lambda: {code:Obj(paused=False)}, order=place,
        get_orders=lambda: orders, get_trades=lambda: trades)
    strategy.initialize(ctx)
    for day in (1, 2):
        ctx.current_dt = datetime(2026,7,day,9,30)
        strategy.on_open(ctx)
        ctx.current_dt = datetime(2026,7,day,15,30)
        strategy.on_close(ctx)
        orders.clear()
        trades.clear()
        ctx.previous_date = "2026-07-01"
        prices[:] = [4.] * 21
    strategy.on_strategy_end(ctx)
    source, = files
    writer = archive.detect_attribution_writer(path.read_text("utf8"))
    assert source == writer["path"]
    def replay(raw):
        return shared_log.replay(raw, writer, params.start_date, params.end_date,
                                 {"cash":99595, "total_value":99995})
    tables = replay(files[source].encode())
    assert [row["cash"] for row in tables["balances"]] == [99595,99595]
    assert len(tables["orders"]) == 1 and len(tables["positions"]) == 2
    assert tables["results"][-1]["returns"] == pytest.approx(-5/100000)
    from joinquant_sync.cash_log import reconcile
    platform = dict(
        results=tables["results"], balances=tables["balances"],
        positions=[dict(row, amount=100, side="long") for row in tables["positions"]],
        orders=[dict(time="2026-07-01", security=code, amount=100, filled=100,
                     side="long", action="open", commission=5, price=4)])
    reconcile(tables, platform)
    for key in platform:
        with pytest.raises(ValueError):
            reconcile(tables, dict(platform, **{key: platform[key][1:]}))
    for bad in ("quantity", "filled", "fee"):
        records = [json.loads(x) for x in files[source].splitlines()]
        records[1]["orders" if bad != "quantity" else "positions"][0][bad] += 1
        with pytest.raises(ValueError):
            replay(b"".join(json.dumps(r).encode()+b"\n" for r in records))


@pytest.mark.real
@pytest.mark.extended_sync
def test_saved_experiment_rejects_scope_drift(tmp_path):
    home = cash_project(tmp_path)
    experiment(home, "parameters.fast=[5]", new=True)
    base = ("backtest", "experiment", "--run", "exercise", "--account", "offline",
            "--study", "compare", "--project", home/"deployment.json", "--scenario",
            tmp_path/"selection.json", "--target", "【测试】sample")
    again = cli(tmp_path,*base,"--new-position")
    assert again["prepared"] == "exercise" and again["new_position"]
    assert again["delivery"] == "local"
    assert cli(tmp_path,*base,"--new-position","--repository",tmp_path/"another",status=2)["reason"] == "experiment scope changed"
    assert cli(tmp_path,*base,status=2)["reason"] == "experiment scope changed"
    assert not (tmp_path/".local/backtest-exercise/before.json").exists()



@pytest.mark.real
def test_first_position_preview_then_create_once(tmp_path, monkeypatch, capsys):
    import jq_sync
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import Mock
    from joinquant_sync import trial

    home = cash_project(tmp_path)
    experiment(home, "parameters.fast=[5]", new=True)
    monkeypatch.setenv("QUANT_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setattr(trial.rehearsal, "LOCAL", tmp_path/".local")
    monkeypatch.setattr(jq_sync, "_profile_path", lambda *_: tmp_path/"browser")
    page = Mock()
    page.context.new_page.return_value = page
    context = SimpleNamespace(pages=[page])
    monkeypatch.setattr(trial, "open_authenticated_context", lambda *a, **kw: nullcontext(context))
    monkeypatch.setattr(trial.Trial, "account", lambda *a: 100)
    monkeypatch.setattr(trial, "discover_active_simulations", lambda p: [])
    history = trial.BASE + "/algorithm/backtest/buildList?algorithmId=" + "e"*32
    probe = Mock(url=history)
    page.context.new_page.return_value = probe
    page.locator.return_value.count.return_value = 0
    page.locator.return_value.all_text_contents.return_value = []
    probe.locator.return_value.all_text_contents.return_value = [
        "今日已运行时长：5分钟；免费可用时长：60分钟"]
    rows = [dict(name="other",counts=["1","2"],url="prior", builds=history)]
    monkeypatch.setattr(trial.Trial,"listing",lambda *a:list(rows))
    choice = page.get_by_text.return_value.filter.return_value
    choice.count.return_value = 1

    def disconnected():
        rows.append(dict(name="template", counts=["0","0"],
                         url=trial.BASE + "/algorithm/index/edit?algorithmId="+"f"*32+"&backtest=0"))
        raise TimeoutError("after creation")
    choice.click.side_effect = disconnected
    def run(*extra):
        result = jq_sync.main(["backtest","experiment","--run","exercise","--account","offline",
            "--study","compare","--project",str(home/"deployment.json"),"--scenario",
            str(tmp_path/"selection.json"),"--target","【测试】sample","--new-position",
            "--live","--basis","previous","--compile-minutes",".2","--estimate-minutes","1",*extra])
        return result,[json.loads(x) for x in capsys.readouterr().out.splitlines()]
    rc, events = run()
    assert rc == 0, events
    quote, = [e for e in events if "approval" in e]
    assert quote["estimated_points"] == 0 and quote["remaining"] == 55
    probe.goto.assert_called_once_with(history, wait_until="networkidle")
    probe.close.assert_called_once()
    assert run("--approve","wrong")[0] == 2
    assert choice.click.call_count == 0
    rc,events = run("--approve",quote["approval"])
    assert rc == 2 and "after creation" in events[-1]["reason"], events
    rc,events = run("--approve",quote["approval"])
    assert rc == 2 and "creation" in events[-1]["reason"]
    assert choice.click.call_count == 1


@pytest.mark.real
@pytest.mark.parametrize("approval_seconds",[5.928, 0])
def test_experiment_reuses_connection_but_rechecks_account(tmp_path, monkeypatch, approval_seconds):
    import jq_sync
    from contextlib import contextmanager
    from types import SimpleNamespace
    from unittest.mock import Mock
    from joinquant_sync import trial, experiment as flow, fixed

    monkeypatch.setenv("QUANT_PROJECT_ROOT", str(tmp_path))
    home = cash_project(tmp_path)
    experiment(home, "parameters.fast=[5]", new=True)
    monkeypatch.setattr(trial.rehearsal, "LOCAL", tmp_path/".local")
    monkeypatch.setattr(jq_sync, "_profile_path", lambda *_: tmp_path/"browser")
    events = []

    @contextmanager
    def offline(*args, **kwargs):
        events.append("open")
        try:
            yield SimpleNamespace(pages=[Mock(), Mock()])
        finally:
            events.append("close")

    def bind(job, page, rows):
        job.session.context.pages.extend([
            Mock(close=lambda: events.append("editor")),
            Mock(close=lambda: events.append("list")),
        ])
        fixed.checkpoint(job, dict(pending=job.token, name=job.name))
        fixed.evidence(job.out/"binding.json", dict(name=job.name, fixed=True,
                       identity=fixed.fingerprint([job.token,job.name])))

    monkeypatch.setattr(trial, "open_authenticated_context", offline)
    monkeypatch.setattr(trial.Trial, "account", lambda self, page, name: events.append(name) or 0)
    monkeypatch.setattr(trial.Trial, "listing", lambda self, page: [])
    monkeypatch.setattr(trial, "discover_active_simulations", lambda page: [])
    monkeypatch.setattr(flow, "bootstrap", bind)
    monkeypatch.setattr(trial.Trial, "fixed_editor", lambda *args: events.append("preview"))
    args = ["backtest","experiment","--run","exercise","--account","offline",
            "--study","compare","--project",str(home/"deployment.json"),"--scenario",
            str(tmp_path/"selection.json"),"--target","【测试】sample","--new-position","--live"]
    assert jq_sync.main(args) == 0
    assert events == ["open","offline","editor","list","offline","preview","close"]
    events.clear()
    assert jq_sync.main(args) == 0
    assert events == ["open","offline","preview","close"]
    events.clear()
    timing = tmp_path/".local/backtest-exercise/timing.json"
    lost = timing.with_suffix(".lost")
    timing.rename(lost)
    assert jq_sync.main(args)==2 and not events and not timing.exists()
    lost.rename(timing)
    saved = fixed.read(timing)
    now = saved["start"] + 181.597
    if approval_seconds:
        saved["pending"] = dict(kind="approve", key="ok", start=now-approval_seconds)
        fixed.atomic_save(timing, saved)
        args.extend(["--approve","ok"])
    monkeypatch.setattr(flow.time, "time", lambda: now)
    assert jq_sync.main(args) == 2
    assert events == []
    clock = fixed.read(timing)
    assert clock["natural"] == pytest.approx(181.597, abs=1e-5)
    assert clock["elapsed"] == pytest.approx(181.597-approval_seconds, abs=1e-5)
    assert clock["limit_failure"]["reason"] == "experiment exceeded 180 seconds"
    assert jq_sync.main(args) == 2


@pytest.mark.real
def test_platform_limit_before_collection(tmp_path, monkeypatch):
    import jq_sync
    from joinquant_sync import trial, fixed

    home = cash_project(tmp_path)
    experiment(home, "parameters.fast=[5]", new=True)
    monkeypatch.setenv("QUANT_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setattr(trial.rehearsal, "LOCAL", tmp_path/".local")
    profile = tmp_path/"browser"
    monkeypatch.setattr(jq_sync, "_profile_path", lambda *_: profile)
    out = tmp_path/".local/backtest-exercise"
    plan = fixed.read(out/"plan.json")
    slot = fixed.slot_path(profile, fixed.fingerprint("offline"), plan["baseline"]["project_id"])
    slot.mkdir(parents=True)
    fixed.evidence(slot/(plan["token"]+".submit.json"), {})
    fixed.evidence(out/"binding.json", {})
    seen = []
    def status(job, request, profile):
        seen.append(request.operation)
        job.completed = True
        job.status_row = dict(created_at="today", duration="00分51秒")
    monkeypatch.setattr(trial.Trial, "execute", status)
    args = ["backtest","experiment","--run","exercise","--account","offline",
            "--study","compare","--project",str(home/"deployment.json"),"--scenario",
            str(tmp_path/"selection.json"),"--target","【测试】sample","--new-position","--live"]
    assert jq_sync.main(args) == 2
    assert seen == ["status","status"]
    stopped = fixed.read(out/"timing.json")
    assert stopped["platform_seconds"] == 51
    assert stopped["first_failure"]["reason"]=="formal run exceeded 50 seconds"
    assert jq_sync.main(args) == 2 and seen == ["status"]*3
    assert fixed.read(out/"timing.json")["first_failure"]==stopped["first_failure"]
    seen.clear()
    # A different timed-out attempt with an outstanding formal request may only query it.
    timing = fixed.read(out/"timing.json")
    del timing["platform_seconds"], timing["limit_failure"]
    timing["start"] -= 181
    fixed.atomic_save(out/"timing.json", timing)
    assert jq_sync.main(args)==2
    assert seen==["status"]
    expired = fixed.read(out/"timing.json")
    assert expired["limit_failure"]["reason"]=="experiment exceeded 180 seconds"
    # A completed row whose collection timed out still permits only an original-run check.
    expired["platform_seconds"] = 25
    fixed.atomic_save(out/"timing.json", expired)
    assert jq_sync.main(args)==2 and seen==["status"]*2
    after = fixed.read(out/"timing.json")
    assert after["first_failure"]==expired["first_failure"] and after["limit_failure"]==expired["limit_failure"]
    assert after["platform_seconds"]==25 and not (out/"collect-intent.json").exists()


@pytest.mark.real
def test_local_receipt_before_release(tmp_path, monkeypatch, capsys):
    """Offline stage boundary: a sealed execution resumes without opening any browser."""
    import jq_sync
    from joinquant_sync import trial, fixed, space, backup, publication
    from joinquant_sync.sync_pipeline import _research_remote_fingerprint
    from scripts.research import deployment

    home = cash_project(tmp_path)
    experiment(home, "parameters.fast=[5]", new=True)
    monkeypatch.setenv("QUANT_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setattr(trial.rehearsal, "LOCAL", tmp_path/".local")
    profile = tmp_path/"isolated"/"browser"
    monkeypatch.setattr(jq_sync, "_profile_path", lambda *_: profile)
    monkeypatch.setattr(trial, "open_authenticated_context", lambda *a, **k: pytest.fail("network"))
    monkeypatch.setattr(publication, "publish", lambda *a: pytest.fail("publish"))
    monkeypatch.setattr(space, "clean_run", lambda *a, **k: pytest.fail("clean"))
    out = tmp_path/".local/backtest-exercise"
    plan = fixed.read(out/"plan.json")
    scope, token = plan["experiment"], plan["token"]
    name = scope["name"]
    account = fixed.fingerprint(plan["account"])
    project = plan["baseline"]["project_id"]
    folder = tmp_path/"joinquant"/"strategies"/project/"backtests"/deployment.folder_id(token)
    folder.mkdir(parents=True)
    slot = fixed.slot_path(profile, account, project)
    slot.mkdir(parents=True)
    audit, data = b"test-log", b'{"metadata":{}}'
    history = dict(account=account, facts=_research_remote_fingerprint(
        dict(bundle=json.loads(data), attribution=audit)))
    proof = dict(token=token, history=history, baseline=plan["baseline"], offline=False,
                 history_binding="binding", target=name, experiment=fixed.fingerprint(scope), run=plan["run"])
    permit = dict(report=dict(binding=fixed.fingerprint([name, token, plan["account"], scope]),
                              target=name,run=plan["run"]))
    compile_request = dict(approval=fixed.fingerprint(permit),report=dict(stage="compile"),builds=[])
    result = dict(errors=[],running=False)
    checked = dict(sha256="short",intent=fixed.fingerprint(compile_request),result=fixed.fingerprint(result))
    intent = dict(approval=fixed.fingerprint(permit), report=dict(review=dict(check=fixed.fingerprint(checked))), builds=[])
    fixed.evidence(slot/(token+".checked.json"),checked)
    for suffix, value in [("experiment",permit),("preview",permit),("submit",intent),
                          ("compile",compile_request),("result",result),("collected",fixed.fingerprint(proof))]:
        fixed.evidence(slot/(token+"."+suffix+".json"),value)
    fixed.evidence(out/"compile-intent.json",compile_request)
    fixed.evidence(out/"submit-intent.json",intent)
    fixed.evidence(out/"binding.json",dict(identity=fixed.fingerprint([token,name]),name=name,fixed=True))
    fixed.evidence(out/"execution.json",proof)
    (out/"audit.jsonl").write_bytes(audit)
    fixed.evidence(slot/"state.json",dict(name=name,pending=token))
    exports = ["jq_auto_exports/archive_sync_"+c*32+".json" for c in "ab"]
    for index, path in enumerate(exports):
        owner = dict(dev=1,ctime=4,ino=index+1,path=path,space="test",size=len(data),sha256=backup.digest(data))
        space.keep_export(slot,folder,proof,owner,data,audit)
        if not index:
            fixed.evidence(out/"research.json",dict(export=path,export_owner=owner))
    fixed.evidence(slot/(token+".sync.json"),dict(proof=fixed.fingerprint(proof),folder=str(folder),
                                                 owned_exports=exports[1:]))
    fixed.evidence(out/"sync.json",dict(token=token,folder=str(folder),exports=exports))
    (folder/"manifest.json").write_bytes(b"{}")
    info = dict(object=backup.relative(folder),source=token+".jsonl",manifest=backup.digest(b"{}"),
                bytes=len(audit),sha256=backup.digest(audit))
    monkeypatch.setattr(backup, "inspect", lambda _: (info,audit,["manifest.json"]))

    def finished(job, repository):
        record = dict(archive=info,history="binding",finished=True,
                      ownership=dict(space="test",file=dict(dev=1,ino=8,size=0)),
                      account=account,strategy=name)
        fixed.save_completion(job, record)
        return dict(name=name,pending=None)

    monkeypatch.setattr(fixed, "finish", finished)
    args = ["backtest","experiment","--run","exercise","--account","offline","--study","compare",
            "--project",str(home/"deployment.json"),"--scenario",str(tmp_path/"selection.json"),
            "--target",name,"--new-position","--live"]
    receipt = slot/(token+".local.json")
    for stamp in [None, dict(dev=1,ino=9,size=len(audit),ctime=1)]:
        if stamp:
            fixed.atomic_save(out/"log-seal.json",stamp)
        assert jq_sync.main(args) == 2
        assert not (out/"archived.json").exists() and not receipt.exists()
        assert fixed.read(slot/"state.json")["pending"] == token
    fixed.atomic_save(out/"log-seal.json",dict(dev=1,ino=8,size=len(audit),ctime=1))
    receipt.mkdir()
    assert jq_sync.main(args) == 2
    assert fixed.read(slot/"state.json")["pending"] == token
    receipt.rmdir()
    original = folder/space.export_copy(exports[1])
    saved = original.read_bytes()
    original.write_bytes(b"damaged")
    assert jq_sync.main(args) == 2 and not receipt.exists()
    assert fixed.read(slot/"state.json")["pending"] == token
    original.write_bytes(saved)
    from contextlib import nullcontext
    from unittest.mock import Mock
    from joinquant_sync import research_cloud
    page = Mock()
    monkeypatch.setattr(trial,"open_authenticated_context",lambda *a,**kw:nullcontext(Mock(pages=[page])))
    monkeypatch.setattr(trial.Trial,"account",lambda *a,**kw:0)
    frame = Mock(url="https://www.joinquant.com/user/test/tree")
    monkeypatch.setattr(research_cloud,"_research_frame",lambda *_:frame)
    marker = out/"research.kernel"
    fixed.evidence(marker,dict(workspace=fixed.fingerprint(frame.url),owned="previous"))
    frame.evaluate.return_value = dict(ok=False)
    assert jq_sync.main(args)==2 and fixed.read(slot/"state.json")["pending"]==token
    frame.evaluate.return_value = dict(ok=True)
    assert jq_sync.main(args) == 0
    assert [c.args[1]["lifecycle"] for c in frame.evaluate.call_args_list]==["absent","absent"]
    assert fixed.read(marker)["owned"] is None
    assert fixed.read(slot/"state.json")["pending"] is None
    retained = fixed.read(receipt)
    from joinquant_sync import pending
    assert pending.receipt(profile,token) == retained
    fixed.atomic_save(slot/(token+".compile.json"),dict(compile_request,report={}))
    with pytest.raises(ValueError):
        pending.receipt(profile,token)
    fixed.atomic_save(slot/(token+".compile.json"),compile_request)
    (slot/(token+".result.json")).rename(slot/"lost.json")
    with pytest.raises(FileNotFoundError):
        pending.receipt(profile,token)
    (slot/"lost.json").rename(slot/(token+".result.json"))
    fixed.atomic_save(slot/(token+".checked.json"),dict(failure=True))
    with pytest.raises(ValueError):
        pending.receipt(profile,token)
    fixed.atomic_save(slot/(token+".checked.json"),checked)
    assert retained["execution"] == proof and retained["approval"] == permit
    assert retained["exports"] == exports and retained["files"]["manifest.json"] == info["manifest"]
    assert jq_sync.main(args) == 0 and fixed.read(receipt) == retained
    assert '"delivery": "local_complete"' in capsys.readouterr().out
    receipt.write_text("{}")
    assert jq_sync.main(args) == 2


@pytest.mark.real
def test_resume_experiment_preserves_stage_identity(tmp_path, monkeypatch):
    from argparse import Namespace
    from joinquant_sync import experiment as flow, fixed
    from joinquant_sync.rehearsal import fingerprint
    from types import SimpleNamespace

    plan = dict(account="owner", token="once", experiment={}, baseline=dict(project_id="example"))
    fixed.evidence(tmp_path/"plan.json", plan)
    args = Namespace(review=None, run="example", target="sample")
    profile = lambda: tmp_path/"browser"
    slot = fixed.slot_path(profile(), fingerprint("owner"), "example")
    slot.mkdir(parents=True)
    seen = []
    def stage(job, args, profile, op):
        seen.append(op)
        if op == "upload":
            fixed.evidence(tmp_path/"readback.json", {})
        elif op in ("compile", "submit"):
            (slot/("once." + op + ".json")).touch(exist_ok=False)
        elif op == "compile-status":
            fixed.evidence(tmp_path/"compile-checked.json", dict(decision="review",performance={}))
        elif op == "collect":
            proof = dict(token="once", run="example", target="sample", offline=False, experiment=fingerprint({}))
            fixed.evidence(tmp_path/"execution.json", proof)
            fixed.evidence(slot/"once.collected.json", fingerprint(proof))
        return SimpleNamespace(completed=True)
    monkeypatch.setattr(flow, "stage", stage)
    job = SimpleNamespace(out=tmp_path, log=lambda **kwargs: None)
    flow.advance(job, args, profile)
    assert seen == ["upload", "compile", "compile-status"]
    args.review = "approved"
    flow.advance(job, args, profile)
    flow.advance(job, args, profile)
    assert seen == ["upload", "compile", "compile-status", "submit", "status", "collect"]
    import pytest
    (tmp_path/"execution.json").write_bytes(b"")
    with pytest.raises(ValueError):
        flow.advance(job, args, profile)


@pytest.mark.real
@pytest.mark.parametrize("rolling", [True, False])
def test_first_editor_binding_checks_original_and_new_name(tmp_path, monkeypatch, rolling):
    from unittest.mock import Mock
    from joinquant_sync import experiment as flow, fixed, trial
    from joinquant_sync.rehearsal import read

    job = trial.Trial(tmp_path)
    job.slot = tmp_path/"slot"
    job.slot.mkdir()
    job.reservation = job.slot/"runs"/"r.json"
    job.active_names = set()
    job.name, job.requested, job.token = "template", "【测试】demo", "token"
    prior = dict(name="other", counts=["1","3"])
    fixed.evidence(tmp_path/"before.json", [prior])
    page = Mock()
    page.get_by_text.return_value.filter.return_value.count.return_value = 1
    page.locator.return_value.count.return_value = 1
    page.locator.return_value.input_value.return_value = job.name
    template = dict(code="sample", settings={"frequency":"day"})
    url = trial.BASE + "/algorithm/index/edit?algorithmId="+"f"*32+"&backtest=0"
    added = dict(name=job.name, url=url, counts=["0","0"])
    monkeypatch.setattr(job, "listing", lambda probe:[prior,dict(added,name=job.requested)])
    monkeypatch.setattr(job, "guard", lambda p:None)
    monkeypatch.setattr(job, "open_editor", lambda *a:None)
    monkeypatch.setattr(flow.editor, "stable_editor", lambda p:None)
    from datetime import date
    from joinquant_sync import run_stage
    monkeypatch.setattr(run_stage, "today", lambda: date(2027,1,1))
    fresh = template
    if rolling:
        template["settings"].update(start_date="2019-01-01", end_date="2019-06-30")
        fresh = dict(template, settings=dict(template["settings"], start_date="2026-06-01", end_date="2026-12-01"))
    forms = iter([template])
    monkeypatch.setattr(flow.editor, "read_form", lambda p:next(forms, fresh))
    dismiss = Mock()
    monkeypatch.setattr(flow.editor, "dismiss_quota_notice", dismiss)
    flow.bind_created(job, page, [prior, added])
    dismiss.assert_called_once_with(page)
    page.locator.return_value.press.assert_called_once_with("Tab")
    assert read(job.slot/"created.json")["row"] == added
    assert read(tmp_path/"binding.json")["name"] == job.requested
    assert read(tmp_path/"template.json") == template
    assert job.editor_template() == fresh
    assert job.state["history"] == [] and job.state["anchor"] is None
    fixed.evidence(job.slot/"creation.json", dict(token="token", target=job.name,
                   before=fixed.fingerprint([prior]), time=1))
    fixed.evidence(job.out/"create-intent.json", dict(time=1))
    (tmp_path/"binding.json").unlink()
    flow.recover_creation(job, page, job.listing(page))
    assert read(tmp_path/"binding.json")["name"] == job.requested
    assert page.locator.return_value.press.call_count == 1
    from joinquant_sync import run_stage
    from types import SimpleNamespace
    job.state = None
    job.reservation.unlink()
    (tmp_path/"binding.json").unlink()
    job.args, job.form = SimpleNamespace(), template
    page.locator.return_value.count.return_value = 1
    monkeypatch.setattr(run_stage, "estimate", lambda *a, **kw:{})
    monkeypatch.setattr(run_stage, "approved", lambda *a:False)
    assert flow.recover_creation(job, page, [prior, added]) is None
    assert page.locator.return_value.press.call_count == 1
    monkeypatch.setattr(run_stage, "approved", lambda *a:True)
    import pytest
    job.active_names = {"template"}
    with pytest.raises(ValueError, match="active simulation"):
        flow.recover_creation(job, page, [prior, added])
    job.active_names = set()
    page.locator.return_value.input_value.return_value = "template"
    flow.recover_creation(job, page, [prior, added])
    assert page.locator.return_value.press.call_count == 2
    assert read(tmp_path/"binding.json")["name"] == job.requested
    assert job.editor_template() == fresh
    if rolling:
        forms = iter([template])
        with pytest.raises(ValueError, match="across rename"):
            flow.confirm_created(job, page, [prior], template, fresh)
        job.state["defaults"] = {}
        with pytest.raises(ValueError, match="wrong reopened"):
            job.editor_template()
        forms = iter([fresh, template])
        with pytest.raises(ValueError, match="unstable"):
            flow.reopen_created(job, page, added, template)
    for path in [job.slot/"created.json", tmp_path/"template.json",tmp_path/"binding.json",job.reservation]:
        path.unlink()
    job.state = None
    with pytest.raises(ValueError, match="cannot prove original"):
        flow.recover_creation(job, page, [prior, added])
    assert page.locator.return_value.press.call_count == 2


@pytest.mark.real
def test_no_recovery_without_intents(tmp_path):
    import pytest
    from unittest.mock import Mock
    from joinquant_sync import experiment as flow
    job = Mock(out=tmp_path, slot=tmp_path)
    (tmp_path/"before.json").write_text("[]")
    with pytest.raises(ValueError, match="creation pending"):
        flow.bootstrap(job, Mock(), [])
    job.create.assert_not_called()


@pytest.mark.real
def test_original_slot_after_confirmed_first_failure(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from joinquant_sync import fixed, trial
    import pytest

    name = "【测试】new"
    job = trial.Trial(tmp_path)
    job.token, job.shared, job.requested = "second", True, name
    profile = tmp_path/"profile"
    slot = fixed.slot_path(profile, fixed.fingerprint("user"), "strategy-999")
    slot.mkdir(parents=True)
    form = dict(code="old", settings={})
    closed = dict(failure="compile error")
    creation = dict(target=name, token="first")
    for file in ("creation", "created"):
        fixed.evidence(slot/(file+".json"), creation)
    fixed.evidence(slot/"first.closed.json", closed)
    fixed.evidence(slot/"state.json", dict(name=name, history=[], pending=None, anchor=None,
        previous=None, failed_token="first", failed_form=form, known_ids=[], defaults={},
        failure_digest=fixed.fingerprint([closed, form])))
    args = SimpleNamespace(target=name, run="retry", operation="bind", anchor=None)
    job.args = args
    plan = dict(account="user", baseline=dict(project_id="strategy-999"))
    row = dict(name=name, counts=["0","0"],
               url=trial.BASE+"/algorithm/index/edit?algorithmId="+"b"*32+"&backtest=0")
    monkeypatch.setattr(job, "listing", lambda p:[row])
    monkeypatch.setattr(job, "open_editor", lambda *a:None)
    monkeypatch.setattr(job, "guard", lambda p:None)
    monkeypatch.setattr(job, "recheck_slot", lambda *a:None)
    monkeypatch.setattr(trial.editor, "stable_editor", lambda p:None)
    monkeypatch.setattr(trial.editor, "read_form", lambda p:form)
    monkeypatch.setattr(job, "remote", lambda *a:job.fixed_editor(Mock(), [row], "bind"))
    fixed.dispatch(job, args, plan, profile)
    assert fixed.read(slot/"state.json")["pending"] == "second"
    assert fixed.read(tmp_path/"binding.json")["name"] == name
    fixed.atomic_save(slot/"first.closed.json", dict(failure="changed"))
    with pytest.raises(ValueError, match="failed compile proof"):
        job.fixed_history(Mock(), name)


@pytest.mark.real
def test_expired_approval_covers_remaining_operations(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from joinquant_sync import fixed, run_stage as stage
    import pytest

    now = [1000]
    monkeypatch.setattr(stage.time, "time", lambda:now[0])
    monkeypatch.setattr(stage.editor, "short_settings", lambda *a:{"mode":"short"})
    monkeypatch.setattr(stage.editor, "compile_control", lambda p:None)
    usage = dict(remaining=30, used=30, limit=60)
    monkeypatch.setattr(stage.editor, "quota", lambda p:usage)
    monkeypatch.setattr(stage.editor, "confirm_free", lambda p:dict(quota=usage))
    monkeypatch.setattr(stage.editor, "overrun_rate", lambda p:[1,2])
    for start, supplement in (("upload",False),("compile",False),("upload",True)):
        usage.update(remaining=30, used=30)
        tmp_path = tmp_path/"next"
        tmp_path.mkdir()
        logs = []
        args = SimpleNamespace(operation="upload", run=start, allow_paid=False,
            estimate_minutes=1, compile_minutes=.1, basis="real", max_seconds=5, approve=None)
        job = SimpleNamespace(slot=tmp_path, token=start, name="test", args=args,
            credits=0, form=dict(settings={"mode":"full"}), build_count=0,
            compile_intent=tmp_path/(start+".compile"), submission_binding=lambda:"bind",
            log=lambda **kw:logs.append(kw))
        assert not stage.authorize_upload(job, None)
        args.approve = logs[-1]["approval"]
        assert stage.authorize_upload(job, None)
        original = args.approve
        now[0] += 610
        def perform(operation):
            args.operation = operation
            args.estimate_minutes = .1 if operation == "compile" else 1
            cfg = {"mode":"short" if operation=="compile" else "full"}
            report = stage.stage_budget(job, None, cfg)
            if not stage.approved(job, report):
                return None
            stage.recheck_budget(job, None, report)
            return report
        assert perform(start) is None
        key = args.approve = logs[-1]["approval"]
        assert logs[-1]["remaining_stages"][-1] == "submit"
        approved = perform(start)
        assert approved["additional_approval"] == key
        del job.quote_key
        args.approve = key
        if supplement:
            usage.update(remaining=0, used=60)
            args.allow_paid = True
            args.approve = None
            assert perform("compile") is None
            args.approve = logs[-1]["approval"]
        compiled = perform("compile") if start == "upload" else approved
        if supplement:
            del job.quote_key
            args.allow_paid = False
        job.out = tmp_path
        for file in (job.compile_intent, tmp_path/"compile-intent.json"):
            fixed.evidence(file, dict(report=compiled, approval=original, builds=0))
        job.build_count = 1
        args.approve = None
        formal = perform("submit")
        assert formal["renewed_from"] == key
        stage.validate_submission(job, dict(report=formal, approval=original))
        (tmp_path/(start+"."+key+".renewed.json")).unlink()
        now[0] += 620
        with pytest.raises(ValueError, match="renewal|supplement"):
            perform("submit")


@pytest.mark.real
def test_experiment_backup_authority_is_explicit(tmp_path):
    home = cash_project(tmp_path)
    experiment(home, "parameters.fast=[5]", new=True)
    result = cli(tmp_path, "backtest", "experiment", "--run", "exercise", "--account", "offline",
            "--study", "compare", "--project", home/"deployment.json", "--scenario",
            tmp_path/"selection.json", "--target", "【测试】sample", "--new-position",
            "--exclusive-clean", status=2)
    assert "public backup" in result["reason"]


def test_initial_dates_only_on_new_template():
    import pytest
    from datetime import date
    from joinquant_sync.experiment import created_form
    old = dict(code="original", settings=dict(start_date="2019-01-01", end_date="2019-06-30",
               capital="100000", frequency="day", py_version="3"))
    for day, start, end in [(date(2027,1,1),"2026-06-01","2026-12-01"),
                            (date(2026,12,31),"2026-05-01","2026-11-01")]:
        fresh = dict(old, settings=dict(old["settings"], start_date=start, end_date=end))
        assert created_form(old, fresh, day) == fresh
        assert created_form(old, old, day) == old
        for change in [dict(start_date="2026-04-01"),dict(end_date="2026-12-02"),
                       dict(capital="50000"),dict(frequency="minute"),dict(py_version="2")]:
            with pytest.raises(ValueError, match="content changed"):
                created_form(old, dict(fresh, settings=dict(fresh["settings"], **change)), day)
        with pytest.raises(ValueError, match="content changed"):
            created_form(old, dict(fresh, code="different"), day)
        with pytest.raises(ValueError, match="content changed"):
            created_form(fresh, old, day)


STATUS_CASES = ("transient", "persistent", "no-receipt", "wrong-row", "failed", "cancelled",
                "late-unknown", "poll-failed", "poll-cancelled", "poll-conflict")


@pytest.fixture(scope="module")
def prepared_cash(tmp_path_factory, real_module_temp):
    root = tmp_path_factory.mktemp("cash")
    experiment(cash_project(root), "parameters.fast=[5]")
    return root


@pytest.mark.real
@pytest.mark.parametrize("failure",[True, False, "archive", "formal-log", "formal-owner", "sync-log", "final-source", "drift", "expired", "click", "empty",
                                    "cap-null", "cap-403", "transient-archive", "over-source", "duration-drift", "identity-drift", "anchor", "anchor-changed",
                                    "anchor-missing", "anchor-duplicate", "anchor-empty", "anchor-lost", "anchor-time-list", "anchor-time-history",
                                    *STATUS_CASES])
def test_existing_preview_and_approval(tmp_path, monkeypatch, capsys, failure, prepared_cash):
    import jq_sync
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import Mock
    from joinquant_sync import trial, fixed, research_cloud
    shutil.copytree(prepared_cash, tmp_path, dirs_exist_ok=True)
    home = tmp_path / "joinquant/strategies/strategy-900/research"
    # The local delivery directory belongs to this copy only.
    path = tmp_path / ".local/backtest-exercise/plan.json"
    prepared = json.loads(path.read_bytes())
    assert prepared["experiment"]["local_archive"] == str(prepared_cash.resolve())
    prepared["experiment"]["local_archive"] = str(tmp_path.resolve())
    path.write_text(json.dumps(prepared), encoding="utf8")
    monkeypatch.setenv("QUANT_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setattr(trial.rehearsal,"LOCAL",tmp_path/".local")
    profile = tmp_path/"browser"
    monkeypatch.setattr(jq_sync,"_profile_path",lambda *_:profile)
    out = tmp_path/".local/backtest-exercise"
    plan = fixed.read(out/"plan.json")
    slot = fixed.slot_path(profile, fixed.fingerprint("offline"), plan["baseline"]["project_id"])
    slot.mkdir(parents=True)
    name = "【测试】sample"
    doc = dict(code="template",settings=plan["form"]["settings"])
    for key in ("creation","created"):
        fixed.evidence(slot/(key+".json"), dict(token="prior",target=name))
    closed = dict(failure="compile error")
    fixed.evidence(slot/"prior.closed.json",closed)
    fixed.evidence(slot/"state.json",dict(name=name, pending=None,history=[],anchor=None,
        previous=None, failed_token="prior",failed_form=doc,known_ids=[],defaults=doc["settings"],
        failure_digest=fixed.fingerprint([closed,doc])))
    page = Mock()
    page.context.new_page.return_value = page
    page.locator.return_value.count.return_value = 0
    monkeypatch.setattr(trial,"open_authenticated_context",lambda *a,**kw:nullcontext(SimpleNamespace(pages=[page])))
    anchored = str(failure).startswith("anchor")
    lists = []
    row = dict(name=name, counts=["0","0"],url=trial.BASE+"/algorithm/index/edit?algorithmId="+"a"*32+"&backtest=0")
    if not anchored:
        page.goto.side_effect = lambda url,**kw:setattr(page,"url",url)
        monkeypatch.setattr(trial.Trial,"account",lambda *a,**kw:10)
        monkeypatch.setattr(trial,"discover_active_simulations",lambda p,**kw:[])
        monkeypatch.setattr(trial.Trial,"listing",lambda *a:lists.append(1) or [row])
    monkeypatch.setattr(trial.Trial,"guard",lambda *a:None)
    monkeypatch.setattr(trial.editor,"stable_editor",lambda *a:None)
    monkeypatch.setattr(trial.editor,"dismiss_quota_notice",lambda *a:None)
    monkeypatch.setattr(trial.editor,"read_form",lambda *a:dict(doc))
    monkeypatch.setattr(trial.editor,"inspect",lambda *a:dict(doc))
    quota = dict(used=1.,limit=60.,remaining=59.)
    monkeypatch.setattr(trial.editor,"quota",lambda *a:quota)
    monkeypatch.setattr(trial.editor,"confirm_free",lambda *a:dict(quota=quota))
    args = ["backtest","experiment","--run","exercise","--account","offline",
            "--study","compare","--project",str(home/"deployment.json"),"--scenario",
            str(tmp_path/"selection.json"),"--target",name,"--live","--basis","prior",
            "--compile-minutes","0.1","--estimate-minutes","1"]
    if anchored:
        from scripts.research import deployment
        prior = deployment.identity(plan["baseline"],plan["scenario"],"prior",plan["study"])
        doc.update(deployment.archived_form(plan["source"],plan["scenario"],prior))
        code = doc["code"]
        digest = deployment.digest(code.strip())
        receipt = trial.BASE+"/algorithm/backtest/detail?backtestId="+"b"*32
        dates = doc["settings"]
        anchor = {k:plan[k] for k in ("source","scenario","study","baseline")}
        old = dict(name="before rename", page_ordinal="1", created_at="prior",status="done",
                   date_range=dates["start_date"]+" "+dates["end_date"],detail_url=receipt,aliases=["b"*32])
        anchor.update(token=prior,run="prior",ordinal="1",target=old["name"],offline=False,
                      receipt=receipt,receipt_binding=fixed.fingerprint([receipt,prior,digest]),
                      executed_sha256=digest, history=dict(deployment.history_identity(old),
                      account=fixed.fingerprint("offline"),audit="a"*64,facts="b"*64))
        anchor["history_binding"] = deployment.history_signature(anchor)
        history = [old]+[dict(old,name=name,page_ordinal=str(i),created_at=str(i),
                             detail_url=receipt[:-32]+format(i,"032x"),aliases=[format(i,"032x")])
                         for i in range(2,12)]
        fixed.atomic_save(slot/"state.json",dict(name=name,pending=None,history=history,anchor=anchor,
                          previous=anchor,known_ids=[],defaults=dates))
        row.update(counts=["0","11"],url=row["url"][:-1]+"11")
        reads, sources = [], []
        def prior_history(*a,**kw):
            reads.append(1)
            rows = [dict(r,source_id=f"src{len(reads)}-{i}") for i,r in enumerate(history)]
            if failure=="anchor-missing":
                rows[0].pop("source_id")
            if failure=="anchor-duplicate":
                rows[1]["source_id"]=rows[0]["source_id"]
            return rows
        def source(script,arg):
            sources.append(arg["url"].split("=")[-1])
            altered = failure=="anchor-changed" and len(reads)==2
            return dict(ok=True,value=dict(data=dict(source=code+"# altered" if altered else code)))
        navigation = []
        def visit(url,**kw):
            page.url = url
            navigation.append((url,kw.get("wait_until")))
        def locate(selector):
            el = Mock()
            el.count.return_value = 0
            el.evaluate_all.return_value = []
            if selector=="body":
                el.inner_text.return_value = "offline\n可用积分：10\n共有11个回测"
            if selector=="tr.algorithm_list":
                def listing(script):
                    if "history_url" in script:
                        return [dict(name=name,history_url="/algorithm/backtest/list?algorithmId=test")]
                    lists.append(1)
                    return [dict(row)]
                el.evaluate_all.side_effect = listing
            if selector=="tr.backtest-tr":
                el.evaluate_all.side_effect = lambda script:[dict(r,detail_id=r["aliases"][0],status_text="完成")
                                                            for r in prior_history()]
            if selector==".nav-user-header-name h3":
                el.all_text_contents.return_value=["offline"]
            if (selector.startswith("tr[_status]") and failure!="anchor-empty"
                    and not (failure=="anchor-lost" and reads)):
                el.evaluate_all.return_value=[dict(name="unrelated",status="1",page_space_id="1",
                                                   detail_url="/algorithm/live/index?backtestId=1")]
            return el
        page.goto.side_effect = visit
        page.locator.side_effect = locate
        monkeypatch.setattr(trial,"read_backtest_source",lambda *a:pytest.fail("opened anchor detail"))
        page.evaluate.side_effect = source
    assert jq_sync.main(args)==0
    output = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    key, = [event["approval"] for event in output if "approval" in event]
    assert len(lists)==1 and not (out/"binding.json").exists()
    assert not (out/"ownership.json").exists()

    lifecycle = []
    frame = Mock(url="https://www.joinquant.com/user/test/tree")
    monkeypatch.setattr(research_cloud,"_research_frame",lambda *_:frame)
    logs, downloads = {}, []
    def evaluate(script, arg):
        if script==research_cloud._FILE_JS:
            if arg["path"]==plan["token"]+".jsonl" and logs.get(arg["path"]):
                downloads.append(arg["path"])
            if arg["path"]=="JQAuditLog.py":
                return dict(ok=True,content=(tmp_path/"joinquant/libraries/JQAuditLog.py").read_text("utf8"))
            return (dict(ok=True,content=logs[arg["path"]]) if arg["path"] in logs else dict(ok=False,status=404))
        action = arg.get("lifecycle","once")
        lifecycle.append(action)
        if action=="start":
            return dict(ok=True,kernel="owned")
        if action=="stop":
            return dict(ok=True,status=204)
        import contextlib, io
        with contextlib.redirect_stdout(io.StringIO()) as output:
            exec(arg["code"],{})
        logs.update({p.name:p.read_text("utf8") for p in tmp_path.glob("*.jsonl")})
        return dict(ok=True,stdout=output.getvalue())
    frame.evaluate.side_effect=evaluate
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(trial.editor,"upload",lambda *a,**kw:doc.update(plan["form"]))
    monkeypatch.setattr(trial.editor,"compile_control",lambda p:None)
    monkeypatch.setattr(trial.editor,"compile_state",lambda p:dict(running=False))
    monkeypatch.setattr(trial.editor,"apply_settings",lambda p,cfg:doc.update(settings=cfg))
    def compile_once(page,persist,**kw):
        persist()
        if failure is True:
            return dict(errors="ValueError",log="",running=False)
        row.update(counts=["1",row["counts"][1]],builds=trial.BASE+"/algorithm/backtest/buildList?algorithmId="+"a"*32)
        short, = [p for p in tmp_path.glob("*.jsonl") if p.stem!=plan["token"]]
        short.write_text("test")
        return dict(errors="",log="compile-complete "+short.name,running=False)
    monkeypatch.setattr(trial.editor,"compile_once",compile_once)
    checks = []
    monkeypatch.setattr(trial.run_stage,"performance",lambda *a:dict(seconds=1.,timings={"sample":[1,1.]}))
    monkeypatch.setattr(trial.run_stage,"build_record",lambda *a:checks.append(1) or dict(status="完成",seconds=2))
    now = trial.time.time()
    monkeypatch.setattr(trial.time,"time",lambda:now+5)
    if str(failure).startswith("anchor-time"):
        navigation.clear()
        page.reset_mock()
        start = fixed.read(out/"timing.json")["start"]
        monkeypatch.setattr(trial.time,"time",lambda:start+179.75)
        def late(*a,**kw):
            if failure=="anchor-time-list" or "共有" in a[0]:
                monkeypatch.setattr(trial.time,"time",lambda:now+390)
        page.wait_for_selector.side_effect=late
        page.wait_for_function.side_effect=late
    rc=jq_sync.main([*args,"--approve",key])
    output = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    if anchored:
        if failure in ("anchor","anchor-empty"):
            assert rc==0 and (out/"compile-checked.json").exists(),output[-1]
            assert len(reads)==8 and sources==[f"src{i}-0" for i in range(1,9)]
            assert len(lists)==9
            pages = [wait for url,wait in navigation if url==trial.LIST or "/backtest/list?" in url]
            assert len(pages)==17 and "networkidle" not in pages
            assert sum("creditsdesc" in url for url,_ in navigation)==7
            page.wait_for_load_state.assert_not_called()
            simulation_waits = [wait for url,wait in navigation if "/trade/list" in url]
            assert simulation_waits==(["networkidle"]*5 if failure=="anchor-empty" else
                                      ["networkidle","networkidle","load","load","load"])
            editor_visits = [wait for url,wait in navigation if "/index/edit?" in url]
            assert editor_visits==["load"]*10
            assert sum("readEffectiveBacktestParams()" in call.args[0]
                       and "ide-container" in call.args[0] for call in page.wait_for_function.call_args_list)==10
        elif failure.startswith("anchor-time"):
            assert rc==2 and "exceeded 180" in output[-1]["reason"],output[-1]
            assert not sources and not reads and not lifecycle
            assert sum("/backtest/list?" in url for url,_ in navigation)==int(failure=="anchor-time-history")
            for call in [*page.goto.call_args_list,*page.wait_for_selector.call_args_list,
                         *page.wait_for_function.call_args_list]:
                assert 0 < call.kwargs["timeout"] <= 250
        elif failure=="anchor-lost":
            assert rc==2 and "simulation inventory" in output[-1]["reason"] and not lifecycle
            assert not (out/"upload.json").exists()
        else:
            assert rc==2 and not (out/"binding.json").exists() and not lifecycle
            assert ("wrong project execution" if failure=="anchor-changed" else "history source") in output[-1]["reason"]
        return
    if failure is not True:
        assert rc==0,output[-1]
        review, = [r["review"] for r in output if r.get("paused")=="compile-review"]
        assert len(checks)==1 and lifecycle==["start"]+["use"]*6+["stop"]
        checks.clear()
        lifecycle.clear()
        page.locator.return_value.evaluate_all.return_value=[]
        direct = failure in ("transient-archive","over-source")
        submissions = []
        def submit(page, account, guard, expected, persist, **kw):
            if failure=="expired":
                monkeypatch.setattr(trial.time,"time",lambda:now+390)
            persist()
            submissions.append(1)
            if direct:
                page.url = trial.BASE+"/algorithm/backtest/detail?backtestId="+"c"*32
                row.update(counts=["1","1"], url=row["url"][:-1]+"1")
                log.write_text("audit")
                return
            raise TimeoutError("lost after click")
        if failure=="click":
            button = Mock()
            button.count.return_value=1
            normal = page.locator.return_value
            page.locator.side_effect=lambda selector:button if selector=="#daily-new-backtest-button" else normal
            save = trial.Trial.save
            def slow_save(job,key,value):
                save(job,key,value)
                if key=="submit-intent.json":
                    monkeypatch.setattr(trial.time,"time",lambda:now+390)
            monkeypatch.setattr(trial.Trial,"save",slow_save)
        else:
            monkeypatch.setattr(trial.editor,"submit",submit)
        reviewed = [*args,"--review",review,"--assessment","pass"]
        if not direct:
            assert jq_sync.main(reviewed)==2
            if failure=="click":
                assert (out/"submit-intent.json").exists()
                button.click.assert_not_called()
                assert "exceeded 180" in capsys.readouterr().out
                return
            if failure=="expired":
                assert not (out/"submit-intent.json").exists()
                assert "exceeded 180" in capsys.readouterr().out
                timing = fixed.read(out/"timing.json")
                assert timing["commands"][-1]["steps"][-1]["stage"]=="submit"
                return
            assert "lost after click" in capsys.readouterr().out
            assert len(checks)==1 and lifecycle==["start","use","use","stop"]
            metrics = fixed.read(out/"timing.json")
            assert metrics["starts"]==metrics["stops"]==2
            assert metrics["requests"]==8 and metrics["connections"]==3
            lists.clear()
            row.update(counts=["1","1"], url=row["url"][:-1]+"1")
        polls, waits = [], []
        if failure in STATUS_CASES and failure != "no-receipt":
            import hashlib
            url = trial.BASE+"/algorithm/backtest/detail?backtestId="+"c"*32
            executed = hashlib.sha256(plan["form"]["code"].replace("\r\n","\n").strip().encode()).hexdigest()
            fixed.evidence(slot/(plan["token"]+".receipt.json"),
                           dict(url=url,binding=fixed.fingerprint([url,plan["token"],executed])))
        def history(page,name,**kw):
            polls.append(kw)
            if "location" in kw:
                kw["location"]["url"] = "history"
            dates = plan["form"]["settings"]
            if failure in STATUS_CASES or direct:
                from joinquant_sync import browser
                if failure=="poll-conflict" and len(polls)==2:
                    raise browser.TargetDiscoveryError("conflicting history page ordinal")
                label = {"failed":"失败","cancelled":"已取消"}.get(failure.removeprefix("poll-"))
                if failure.startswith("poll-") and len(polls)==1:
                    label = "运行中"
                ordinal = "2" if failure=="wrong-row" and len(polls)>1 else "1"
                if not label:
                    label = "synthetic-private" if len(polls)==1 or failure=="persistent" else "完成"
                return browser.parse_history_rows([dict(name=name,page_ordinal=ordinal,created_at="today",
                    date_range=dates["start_date"]+" "+dates["end_date"],
                    detail_id=format(len(polls),"032x") if direct else "d"*32, source_id=f"src{len(polls)}",
                    status_text=label,duration="00分04秒" if failure=="transient-archive" else "00分51秒")], evidence=True)
            if failure=="identity-drift":
                return [dict(name=name,page_ordinal="1",created_at="today" if len(polls)==1 else "other",
                             date_range=dates["start_date"]+" "+dates["end_date"],status="done",
                             duration="00分25秒",aliases=["a"*32],
                             detail_url=trial.BASE+"/algorithm/backtest/detail?backtestId="+"a"*32)]
            return [dict(name=name,page_ordinal="1",created_at="today",
                         date_range=dates["start_date"]+" "+dates["end_date"],
                         status="running" if len(polls)<3 else "done",
                         duration="00分51秒" if failure is False or (
                             failure=="duration-drift" and len(polls)>3) else "00分50秒",
                         aliases=[format(len(polls),"032x"),f"src{len(polls)}"],source_id=f"src{len(polls)}",
                         detail_url=trial.BASE+"/algorithm/backtest/detail?backtestId="+format(len(polls),"032x"))]
        monkeypatch.setattr(trial,"discover_history_targets",history)
        source_reads = []
        def current_source(*a):
            source_reads.append(1)
            if failure=="over-source":
                assert lifecycle[-1]=="stop"
                assert fixed.read(out/"timing.json")["first_failure"]["reason"]=="formal run exceeded 50 seconds"
                return "wrong",None
            return plan["form"]["code"],None
        monkeypatch.setattr(trial,"read_backtest_source",current_source)
        versions = []
        def version(script,arg):
            versions.append(arg["url"].split("=")[-1])
            code = plan["form"]["code"] + ("# changed" if failure=="final-source" else "")
            return dict(ok=True,value=dict(data=dict(source=code)))
        page.evaluate.side_effect = version
        def sleep(seconds):
            if direct:
                assert len(polls)==1 and fixed.read(out/"target.json")["status"]=="unknown"
            waits.append(seconds)
            if failure=="late-unknown":
                monkeypatch.setattr(trial.time,"time",lambda:now+390)
        monkeypatch.setattr(trial.time,"sleep",sleep)
        if failure in STATUS_CASES:
            assert jq_sync.main(args)==2
            output = capsys.readouterr().out
            expected = {"poll-conflict":"conflicting history page ordinal",
                        "transient":"formal run exceeded", "wrong-row":"receipt_mismatch",
                        "late-unknown":"exceeded 180"}.get(failure, "trial failed or unknown")
            assert expected in output, output.splitlines()[-1]
            immediate = failure in ("failed","cancelled","no-receipt")
            if failure=="transient":
                assert len(polls)==3 and source_reads==[1] and '"timeout_check": "status"' in output
            else:
                assert len(polls)==(1 if immediate or failure=="late-unknown" else 2)
            assert waits==([] if immediate else [3])
            assert "synthetic-private" not in output
            events = [json.loads(line) for line in output.splitlines() if json.loads(line).get("status")=="unknown"]
            if failure not in ("failed","cancelled") and not failure.startswith("poll-"):
                assert len(events)==(2 if failure=="persistent" else 1)
                assert events[0]["ordinal"]=="1" and events[0]["status_evidence"]["length"]==17
                assert "detail_url" not in events[0] and "aliases" not in events[0]
            latest = fixed.read(out/"timing.json")
            assert latest["first_failure"]==metrics["first_failure"]
            stages = [step["stage"] for step in latest["commands"][-1]["steps"]]
            assert stages==["status"]*(len(polls)-int(failure=="transient"))
            assert not (out/"collect-intent.json").exists()
            return
        if failure:
            from joinquant_sync import browser, sync_pipeline as pipeline, backup, shared_log, cash_log
            samples, pages = [], []
            log = tmp_path/(plan["token"]+".jsonl")
            if not direct:
                log.write_text("audit")
            def evidence(p,url):
                pages.append(url)
                if failure in ("cap-null","cap-403"):
                    response = None if failure=="cap-null" else dict(code="403")
                    return dict(code=plan["form"]["code"],normal_log=b"{}\n"*1000,normal_log_rows=1000,
                        normal_log_status="capped_free",normal_log_error=None,official_summary=b"summary",
                        normal_log_raw_pages=[dict(offset=0,response=dict(data=dict(logArr=["x"]*1000))),
                                              dict(offset=1000,response=response,blocked_free=True)])
                failed = failure=="empty" and len(pages)==1
                return dict(code=plan["form"]["code"],normal_log=b"", normal_log_rows=0,
                    normal_log_status="failed" if failed else "complete",
                    normal_log_error=dict(type="FreeLogIncomplete") if failed else None,
                    normal_log_raw_pages=[] if failed else [dict(offset=0,response=dict(data=dict(logArr=[],state=2)))],
                    official_summary=(
                    b"changed" if failure=="drift" and len(pages)>1 else b"summary"))
            def sample(p,identity,**kw):
                samples.append(identity)
                settings = plan["form"]["settings"]
                bundle = dict(params=dict(settings,name=name,initial_cash=settings["capital"]),
                              metadata=dict(backtest_id=identity),status="done",balances=[{}])
                raw = json.dumps(bundle).encode()
                path = "jq_auto_exports/archive_sync_"+format(len(samples),"032x")+".json"
                owner = dict(path=path,space=fixed.fingerprint("test"),dev=1,ino=200+len(samples),
                             ctime=1,sha256=backup.digest(raw),size=len(raw))
                if failure=="sync-log" and len(samples)==2:
                    log.write_text("other")
                logs[log.name] = log.read_text()
                audit = research_cloud._read_research_file(frame, kw["attribution_path"], remove=False).encode()
                if failure=="formal-log" and len(samples)==1:
                    log.write_text("other")
                if failure=="formal-owner" and len(samples)==1:
                    log.rename(log.with_suffix(".old"))
                    log.write_bytes(audit)
                return dict(bundle=bundle,raw=raw,attribution=audit,export_path=path,export_owner=owner)
            monkeypatch.setattr(research_cloud,"fetch_research_backtest",sample)
            monkeypatch.setattr(pipeline,"fetch_research_backtest",sample)
            monkeypatch.setattr(browser,"fetch_backtest_browser_evidence",evidence)
            monkeypatch.setattr(pipeline,"fetch_backtest_browser_evidence",evidence)
            monkeypatch.setattr(pipeline,"discover_history_targets",history)
            monkeypatch.setattr(shared_log,"replay",lambda *a:dict(results=[1]))
            monkeypatch.setattr(cash_log,"reconcile",lambda *a:None)
            def halt(*a):
                raise ValueError("reached archive")
            monkeypatch.setattr(pipeline,"_build_backtest_batch",halt)
            assert jq_sync.main(reviewed if direct else args)==2
            output = capsys.readouterr().out.splitlines()
            error = json.loads(output[-1])
            if failure=="over-source":
                assert source_reads==submissions==[1] and len(polls)==3 and not samples and not pages
                assert error["reason"]=="formal run exceeded 50 seconds"
                assert any(json.loads(line).get("timeout_check")=="unconfirmed" for line in output)
                assert not (out/"collect-intent.json").exists() and not (out/"execution.json").exists()
                return
            if failure=="identity-drift":
                assert "receipt_mismatch" in error["reason"] and not pages and not samples,error
                assert fixed.read(out/"target.json")["created_at"]=="today"
                return
            if failure=="duration-drift":
                assert "duration changed" in error["reason"] and not pages and not samples,error
                assert not (out/"collect-intent.json").exists()
                return
            if failure in ("empty","cap-null"):
                assert "incomplete normal log" in error["reason"],error
                assert not samples and len(pages)==1 and not (out/"sync-start.json").exists()
                return
            assert not source_reads and versions==["src4" if direct else "src5"]
            if failure=="final-source":
                assert "history changed during collection" in error["reason"],error
                assert len(samples)==1 and not (out/"execution.json").exists()
                return
            if failure=="sync-log":
                assert "research data changed" in error["reason"] and len(samples)==2,error
                assert downloads==[log.name]*2 and not (out/"archived.json").exists()
                return
            if failure in ("formal-log","formal-owner"):
                assert "log ownership changed" in error["reason"] and len(samples)==1,error
                assert downloads==[log.name] and not (out/"execution.json").exists()
                return
            expected_archive = direct or failure in ("archive","cap-403")
            assert ("reached archive" if expected_archive else "browser evidence changed") in error["reason"],error
            assert len(pages)==2 and len(set(pages))==2
            assert len(samples)==(2 if expected_archive else 1) and len(set(samples))==len(samples)
            assert downloads==[log.name]*len(samples)
            assert fixed.read(slot/"state.json")["pending"]==plan["token"]
            if failure=="archive":
                # Initial status, collection, independent post-export check (no prior anchor).
                assert len(lists)==3 and len(polls)==8
                assert all(options.get("quick") for options in polls[-3:])
                assert all(callable(options.get("remaining")) for options in polls)
            if direct:
                latest = fixed.read(out/"timing.json")
                assert submissions==[1] and waits==[3] and latest["platform_seconds"]==4
                assert [s["stage"] for s in latest["commands"][-1]["steps"]]==[
                    "submit","status","status","collect"]
                proof = fixed.read(out/"execution.json")
                assert proof["token"]==plan["token"] and proof["receipt"]==page.url
                assert proof["history"]["created_at"]=="today" and proof["ordinal"]=="1"
                assert fixed.read(slot/(plan["token"]+".collected.json"))==fixed.fingerprint(proof)
                assert fixed.read(out/"sync-start.json")==dict(token=plan["token"])
                return
            assert jq_sync.main(args)==2 and len(pages)==2
            return
        assert jq_sync.main(args)==2
        assert "formal run exceeded" in capsys.readouterr().out
        assert len(lists)==3 and len(polls)==4 and source_reads==[1]
        assert submissions==[1]
        assert not (out/"collect-intent.json").exists()
        return
    assert rc==2 and "compile error" in output[-1]["reason"], output[-1]
    assert len(logs)==2 and (out/"readback.json").exists()
    assert lifecycle==["start","use","use","use","use","stop"]
    assert fixed.read(out/"timing.json")["elapsed"]<180
