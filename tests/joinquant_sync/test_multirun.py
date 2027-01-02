"""Exercise the command boundary without opening a signed-in browser."""

import json
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
import jq_sync
from joinquant_sync import sync_pipeline as pipeline


@pytest.mark.real
def test_reject_wrong_row_before_downloading(tmp_path, monkeypatch, capsys):
    proof = tmp_path / "proof.json"
    receipt = (
        "https://www.joinquant.com/algorithm/backtest/detail?backtestId=" + "a" * 32
    )
    proof.write_text(
        json.dumps(
            dict(
                ordinal="1",
                receipt=receipt,
                target="sample",
                history=dict(created_at="before", date_range="window"),
            )
        )
    )
    monkeypatch.setattr(
        jq_sync,
        "open_authenticated_context",
        lambda *a, **kw: nullcontext(SimpleNamespace(pages=[None])),
    )
    monkeypatch.setattr(pipeline, "fetch_strategy_default_code", lambda *a: {})
    rows = [
        dict(
            page_ordinal="1",
            created_at="now",
            date_range="window",
            name="sample",
            status="done",
            detail_url=receipt[:-32] + "b" * 32,
        )
    ]
    monkeypatch.setattr(pipeline, "discover_history_targets", lambda *a: rows)

    def download(*args):
        raise AssertionError("wrong row downloaded")

    monkeypatch.setattr(pipeline, "fetch_backtest_browser_evidence", download)
    assert (
        jq_sync.main(
            [
                "sync-backtest",
                "--strategy",
                "sample",
                "--target",
                receipt,
                "--repository",
                str(tmp_path),
                "--execution",
                str(proof),
            ]
        )
        == 3
    )
    assert "history" in json.loads(capsys.readouterr().out)["message"]
    rows.append(dict(rows[0], detail_url=receipt, created_at="other"))
    assert (
        jq_sync.main(
            [
                "sync-backtest",
                "--strategy",
                "sample",
                "--target",
                receipt,
                "--repository",
                str(tmp_path),
            ]
        )
        == 3
    )
    assert "ordinal" in json.loads(capsys.readouterr().out)["message"]


def test_paginated_history_command(monkeypatch, capsys):
    from joinquant_sync import browser

    class Page:
        def goto(self, url, **kwargs):
            self.url = url

        def locator(self, selector):
            i = int(self.url[-1]) if self.url[-1].isdigit() else 0

            def values(script):
                if selector == "tr.algorithm_list":
                    return [
                        dict(
                            name="sample", history_url="/algorithm/backtest/list?page=1"
                        )
                    ]
                if selector == "tr.backtest-tr":
                    return [
                        dict(
                            page_ordinal="1",
                            name="sample",
                            detail_id=str(i),
                            status_text="完成",
                            created_at=str(i),
                            date_range="a b",
                        )
                    ]
                return ["/algorithm/backtest/list?page=" + str(i + 1)] if i < 3 else []

            return SimpleNamespace(
                inner_text=lambda: "共有3个回测", evaluate_all=values
            )

    monkeypatch.setattr(browser, "ensure_authenticated", lambda *_: None)
    monkeypatch.setattr(
        jq_sync,
        "open_authenticated_context",
        lambda *a, **kw: nullcontext(SimpleNamespace(pages=[Page()])),
    )
    assert jq_sync.main(["list-targets", "--strategy", "sample"]) == 0
    assert len(json.loads(capsys.readouterr().out)["targets"]) == 3


@pytest.mark.real
def test_fixed_target_requires_project_and_anchor(tmp_path, monkeypatch, capsys):
    from joinquant_sync import trial

    monkeypatch.setattr(trial.rehearsal, "LOCAL", tmp_path)
    monkeypatch.setattr(trial, "open_authenticated_context", lambda *a, **kw: 1 / 0)
    assert (
        jq_sync.main(
            [
                "backtest",
                "bind",
                "--live",
                "--account",
                "offline",
                "--run",
                "not-prepared",
                "--anchor",
                str(tmp_path / "missing"),
                "--target",
                "【测试】sample",
            ]
        )
        == 2
    )
    assert json.loads(capsys.readouterr().out)["reason"] == "prepare_required"


@pytest.fixture(scope="module")
def prepared_runs(tmp_path_factory, real_module_temp):
    from test_deploy import setup_project, prepare
    from joinquant_sync import trial
    from scripts.research import deployment
    root = tmp_path_factory.mktemp("runs")
    home = setup_project(root)
    forms, writers = {}, {}
    for run in ("old", "first", "second"):
        prepared = json.loads(prepare(root, home, run, 1).read_bytes())
        source, scenario, token = (prepared[k] for k in ("source", "scenario", "token"))
        form = deployment.assemble(source, scenario, token)
        assert form == prepared["form"] == deployment.archived_form(source, scenario, token)
        forms[token] = (source, json.dumps(scenario), form)
        writers[form["code"]] = trial.detect_attribution_writer(form["code"])
    return root, forms, writers


@pytest.mark.real
@pytest.mark.parametrize("replace_log, cross_run", [(True, False), (False, True), (False, False), (False, None), ("error", False), ("error", True), ("error", None), ("noend", False), ("noclock", False)])
def test_existing_strategy_new_run_and_disconnect(
    tmp_path, monkeypatch, capsys, replace_log, cross_run, prepared_runs
):
    import shutil
    from joinquant_sync import trial, research_cloud
    from scripts.research import deployment
    from unittest.mock import Mock

    template, forms, writers = prepared_runs
    shutil.copytree(template, tmp_path, dirs_exist_ok=True)
    monkeypatch.setenv("QUANT_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setattr(trial.rehearsal, "LOCAL", tmp_path / ".local")
    monkeypatch.setattr(jq_sync, "_profile_path", lambda *_: tmp_path / "browser")
    old, first, second = [
        tmp_path / ".local" / ("backtest-" + k) / "plan.json" for k in ("old", "first", "second")
    ]
    original, plan, other = [json.loads(p.read_bytes()) for p in (old, first, second)]
    # Reuse only immutable preparation inputs. Every command still validates
    # its files, token, settings, receipts and state in its own workspace.
    from copy import deepcopy
    detect = trial.detect_attribution_writer

    def prepared_form(render):
        def lookup(source, scenario, token):
            if token in forms and forms[token][:2] == (source, json.dumps(scenario)):
                return deepcopy(forms[token][2])
            return render(source, scenario, token)
        return lookup

    def prepared_writer(code):
        return deepcopy(writers[code]) if code in writers else detect(code)

    monkeypatch.setattr(deployment, "assemble", prepared_form(deployment.assemble))
    monkeypatch.setattr(deployment, "archived_form", prepared_form(deployment.archived_form))
    monkeypatch.setattr(trial, "detect_attribution_writer", prepared_writer)
    assert len({original["token"], plan["token"], other["token"]}) == 3
    name = "【测试】sample"
    base = "https://www.joinquant.com/algorithm/"
    receipt = base + "backtest/detail?backtestId=" + "1" * 32
    dates = original["form"]["settings"]
    prior_name = "original"
    row = dict(
        name=prior_name,
        page_ordinal="1",
        created_at="2026-12-30 18:35:56",
        status="done",
        date_range=dates["start_date"] + " " + dates["end_date"],
        detail_url=receipt,
        aliases=["1" * 32],
    )
    row.update(detail_url=receipt[:-32] + "9" * 32, aliases=["9" * 32])
    history = [row]
    anchor = old.with_name("execution.json")
    proof = {
        k: original[k]
        for k in ("study", "run", "source", "baseline", "scenario", "token")
    }
    sha = deployment.digest(original["form"]["code"].strip())
    proof.update(
        target=prior_name,
        ordinal="1",
        receipt=receipt,
        offline=False,
        executed_sha256=sha,
        receipt_binding=trial.fingerprint([receipt, proof["token"], sha]),
        history=dict(
            deployment.history_identity(row),
            account=trial.fingerprint("offline"),
            audit="a" * 64,
            facts="b" * 64,
        ),
    )
    proof["history_binding"] = deployment.history_signature(proof)
    anchor.write_text(json.dumps(proof))
    page = Mock()
    page.locator.return_value.count.return_value = 0
    page.locator.return_value.inner_text.return_value = "保 存"
    probe = Mock()
    probe.locator.return_value.count.return_value = 0
    probe.locator.return_value.inner_text.return_value = "保 存"
    page.context.new_page.return_value = probe
    page.locator.return_value.evaluate_all.return_value = []
    monkeypatch.setattr(
        trial,
        "open_authenticated_context",
        lambda *a, **kw: nullcontext(SimpleNamespace(pages=[page])),
    )
    monkeypatch.setattr(trial.Trial, "account", lambda *a, **kw: 0)
    monkeypatch.setattr(trial,"discover_active_simulations",lambda p: [])
    monkeypatch.setattr(trial.run_stage,"build_record",lambda *a: dict(seconds=4, status="完成"))
    listing = dict(
        name=prior_name,
        counts=["0", "1"],
        builds=base+"backtest/buildList?algorithmId="+"b"*32,
        url=base + "index/edit?algorithmId=" + "a" * 32 + "&backtest=1",
    )
    monkeypatch.setattr(trial.Trial, "listing", lambda *a: [listing])
    monkeypatch.setattr(trial.Trial, "guard", lambda *a: None)
    monkeypatch.setattr(trial, "discover_history_targets", lambda *a: history)
    monkeypatch.setattr(
        trial,
        "read_backtest_source",
        lambda p, url: (
            original["form"]["code"]
            if url == row["detail_url"]
            else plan["form"]["code"],
            None,
        ),
    )
    defaults = dict(dates, capital="100000", start_date="2019-01-01")
    doc = dict(original["form"], settings=defaults)
    monkeypatch.setattr(trial.editor, "read_form", lambda *a: dict(doc))
    usage = dict(used=1., limit=60., remaining=59.)
    monkeypatch.setattr(trial.editor, "quota", lambda *a: dict(usage))
    monkeypatch.setattr(trial.editor, "upload", lambda *a: doc.update(plan["form"]))
    monkeypatch.setattr(
        trial.editor, "apply_settings", lambda _, cfg: doc.update(settings=cfg)
    )

    def call(op, run="first", reason=None, extra=()):
        args = [
            "backtest",
            op,
            "--live",
            "--account",
            "offline",
            "--target",
            name,
            "--run",
            run,
        ]
        if op == "bind":
            args.extend(["--anchor", str(anchor)])
        rc = jq_sync.main(args + list(extra))
        output = capsys.readouterr().out
        assert rc == (2 if reason else 0), output
        if reason:
            assert reason in output, output
        return [json.loads(line) for line in output.splitlines()]

    full_path = replace_log is False and cross_run is True
    if full_path:
        call("bind", "old", "run already")
        listing.update(counts=["1", "1"])
        with monkeypatch.context() as patch:
            patch.setattr(trial, "discover_active_simulations", lambda p: [dict(name=prior_name)])
            call("bind", reason="simulation")
        listing.update(counts=["0", "1"])
    reservation = (
        tmp_path
        / "joinquant-fixed"
        / trial.fingerprint([proof["history"]["account"], "strategy-004"])
        / "runs"
        / "first.json"
    )
    reservation.parent.mkdir(parents=True, exist_ok=True)
    if full_path:
        reservation.write_text(json.dumps({"token": other["token"]}))
        call("bind", reason="run already")
        reservation.unlink()
    call("bind", reason="rename_required")
    assert json.loads(first.with_name("template.json").read_bytes()) == doc
    assert not first.with_name("binding.json").exists()
    listing["name"] = name
    call("bind")
    if full_path:
        call("bind", "second", "pending")
        call("submit", reason="upload")
    frame = Mock(url="https://example.test/user/unit/tree")
    monkeypatch.setattr(research_cloud, "_research_frame", lambda *_: frame)
    # A pre-existing empty file is not an ownership credential.
    fs = tmp_path / "space"
    fs.mkdir()
    monkeypatch.chdir(fs)
    log = fs / (plan["token"] + ".jsonl")
    log.touch()

    def execute(script, arg):
        if script == research_cloud._FILE_JS:
            if arg["path"] == "JQAuditLog.py":
                return dict(
                    ok=True,
                    content=(tmp_path / "joinquant/libraries/JQAuditLog.py").read_text(
                        "utf8"
                    ),
                )
            return (
                dict(ok=True, content=(fs / arg["path"]).read_text("utf8"))
                if (fs / arg["path"]).exists()
                else dict(ok=False, status=404)
            )
        import io
        import contextlib

        with contextlib.redirect_stdout(io.StringIO()) as output:
            exec(arg["code"], {})
        return dict(ok=True, stdout=output.getvalue())

    frame.evaluate.side_effect = execute
    real_free = trial.editor.confirm_free
    monkeypatch.setattr(trial.editor, "confirm_free", lambda p: dict(quota=dict(usage)))
    dry = ["--estimate-minutes","2","--compile-minutes","0.1","--basis","previous comparable run",
           "--max-seconds","3" if replace_log else "5"]
    if full_path:
        call("upload", reason="estimate")
    monkeypatch.setattr(trial.editor, "overrun_rate", lambda page: [30,2])
    if full_path:
        expensive=[*dry,"--estimate-minutes","62"]
        forecast=next(r for r in call("upload",extra=expensive) if "approval" in r)
        assert not forecast["allow_paid"] and forecast["estimated_points"]==2
        call("upload",reason="insufficient",extra=[*expensive,"--approve",forecast["approval"]])
        call("upload",reason="approval",extra=[*expensive,"--allow-paid","--approve",forecast["approval"]])
    report = next(r for r in call("upload",extra=dry) if "approval" in r)
    assert report["after"]==56.9 and not first.with_name("upload.json").exists()
    approve = [*dry,"--approve",report["approval"]]
    usage.update(used=1.5,remaining=58.5)
    if full_path:
        call("upload",reason="approval",extra=[*approve,"--approve","wrong"])
        call("upload",reason="approval",extra=[*approve,"--estimate-minutes","3"])
        call("upload",reason="approval",extra=[*approve,"--compile-minutes","0.2"])
    call("upload", reason="exists",extra=approve)
    assert log.read_bytes() == b"" and not first.with_name("ownership.json").exists()
    log.unlink()
    from joinquant_sync import run_stage
    if full_path:
        with monkeypatch.context() as patch:
            later = run_stage.time.time() + 601
            patch.setattr(run_stage.time, "time", lambda: later)
            assert any(e.get("expired") and "approval" in e for e in call("upload"))
    row.update(detail_url=receipt[:-32] + "6" * 32, aliases=["6" * 32])
    with monkeypatch.context() as patch:
        patch.setattr(
            trial.editor,
            "read_form",
            lambda surface, *a: (
                dict(doc, code="changed") if surface is probe else dict(doc)
            ),
        )
        call("upload", reason="concurrent")
        assert doc["code"] == original["form"]["code"]
    if replace_log is True:
        def lost(*args):
            doc.update(plan["form"])
            raise ValueError("save_response_lost")
        with monkeypatch.context() as patch:
            patch.setattr(trial.editor, "upload", lost)
            events = call("upload", reason="save_response_lost")
            assert any(e.get("server_matches") is True for e in events)
            assert not first.with_name("readback.json").exists()
            patch.setattr(trial.editor, "read_form", lambda surface, *a:
                          dict(doc, code="changed") if surface is probe else dict(doc))
            call("upload", reason="concurrent")
            assert not first.with_name("readback.json").exists()
            patch.setattr(trial.editor, "read_form", lambda surface, *a:
                          dict(doc, settings=defaults) if surface is probe else dict(doc))
            call("upload", reason="independent settings")
            assert not first.with_name("readback.json").exists()
    call("upload")
    assert doc == plan["form"]
    doc.update(settings=defaults)
    call("submit", reason="compile required")
    short = next(path for path in fs.glob("*.jsonl") if path != log)
    assert not short.read_bytes() and not log.read_bytes()
    clicks = []
    monkeypatch.setattr(trial.editor, "compile_control", lambda p: None)
    monkeypatch.setattr(trial.editor,"compile_state",lambda p:dict(running=False))
    def do_compile(p, persist):
        persist()
        clicks.append("compile")
        assert doc["settings"]["start_date"] != dates["start_date"]
        from joinquant_sync.archive import detect_attribution_writer
        meta = detect_attribution_writer(doc["code"])["shared"]
        records = [dict(seq=i+1, event=event, audit_token=short.stem,
                        current_dt=doc["settings"][date_key], schema=meta["JQ_NATIVE_AUDIT"],
                        run_type="simple_backtest", log_release=meta["JQ_LOG_RELEASE"],
                        library_sha256=meta["JQ_LIBRARY_SHA"])
                   for i,(event,date_key) in enumerate([("run_start","start_date"),("run_end","end_date")])]
        records[0].update(config_json=json.dumps(plan["scenario"]), source_sha256=plan["baseline"]["logic_sha256"])
        records[-1]["performance"] = dict(seconds=4., timings={"example":[2,3.]},settings={k:v for k,v in doc["settings"].items() if k!="py_version"})
        if replace_log == "noclock":
            records[-1]["performance"].pop("seconds")
        if replace_log == "noend":
            records.pop()
        short.write_bytes(b"".join(json.dumps(row).encode()+b"\n" for row in records))
        listing.update(counts=["1","1"])
        return dict(running=False, errors="ValueError" if replace_log=="error" else "", log="" if (replace_log=="error" and not cross_run) or replace_log=="noend" else "compile-complete "+short.name)
    monkeypatch.setattr(trial.editor, "compile_once", do_compile)
    from joinquant_sync import shared_log
    monkeypatch.setattr(shared_log, "restore_daily", lambda *a, **kw: dict(results=[1]))
    budget = []
    approved = []
    if full_path:
        call("compile", reason="approval",extra=["--estimate-minutes","62"])
        call("compile", reason="approval",extra=["--max-seconds","6"])
        usage.update(used=60.,remaining=0.)
        preview=next(r for r in call("compile") if "approval" in r)
        assert preview["estimated_points"]==2 and not preview["allow_paid"]
        usage.update(used=1.,remaining=59.)
        assert not clicks
        with monkeypatch.context() as patch:
            changed = dict(listing, counts=["2", "1"])
            observed = iter([[listing], [changed]])
            patch.setattr(trial.Trial, "listing", lambda *a: next(observed))
            call("compile",reason="compile history changed",extra=approved)
            assert not clicks
    doc.update(settings=defaults)
    if cross_run is None:
        usage.update(used=60.,remaining=0.)
        offer=next(r for r in call("compile",extra=["--allow-paid"]) if "approval" in r)
        approved=["--allow-paid","--approve",offer["approval"]]
        supplement=reservation.parents[1] / (plan["token"] + ".remaining-preview.json")
        proof=supplement.read_bytes()
    if replace_log=="error":
        call("compile",reason="compile error",extra=approved)
        previous_digest="wrong"
        if cross_run:
            pristine=short.read_bytes()
            short.write_bytes(pristine.replace(plan["baseline"]["logic_sha256"].encode(),b"wrong"))
            call("compile-status",reason="executed configuration or source changed")
            short.write_bytes(pristine)
            early=call("compile-status",reason="compile error")
            previous_digest=next(item["review"] for item in early if "review" in item)
        else:
            call("compile-status",reason="termination unconfirmed")
        if cross_run is None:
            monkeypatch.setattr(trial.run_stage,"build_record",lambda *a: dict(seconds=1,status="失败"))
            failed = call("compile-status",reason="compile error")
            key = next(item["review"] for item in failed if "review" in item)
            monkeypatch.setattr(trial.editor,"quota",lambda *a: pytest.fail("unexpected meter"))
            supplement.unlink()
            call("compile-close",reason="supplement",extra=["--confirm-failure",key])
            supplement.write_bytes(b"{}")
            call("compile-close",reason="supplement",extra=["--confirm-failure",key])
            supplement.write_bytes(proof)
            call("compile-close",extra=["--confirm-failure",key])
            assert clicks == ["compile"] and len(history)==1
            return
        assert not first.with_name("compile-checked.json").exists()
        short_cfg=doc["settings"]
        history.insert(0,dict(row, status="failed",name=name,created_at="2026-12-31 10:00:00",
            date_range=short_cfg["start_date"]+" "+short_cfg["end_date"],
            detail_url=receipt[:-32]+"c"*32,aliases=["c"*32]))
        listing.update(counts=["0","2"],url=listing["url"][:-1]+"2")
        from joinquant_sync import run_stage
        monkeypatch.setattr(run_stage,"read_backtest_source",trial.read_backtest_source)
        if not cross_run:
            head = short.read_bytes().splitlines(keepends=True)[0]
            short.write_bytes(head.replace(plan["baseline"]["logic_sha256"].encode(), b"wrong"))
            call("compile-status",reason="executed configuration or source changed")
            short.write_bytes(head)
        rejected = call("compile-status",reason="compile error")
        digest = next(item["review"] for item in rejected if "review" in item)
        call("submit",reason="slot history changed")
        call("compile-close",reason="confirmed failed compile only",extra=["--confirm-failure",previous_digest])
        if cross_run:
            late = history.pop(0)
            listing.update(counts=["0","1"],url=listing["url"][:-1]+"1")
            call("compile-close",reason="compile history disappeared",extra=["--confirm-failure",previous_digest])
            history.insert(0,late)
            listing.update(counts=["0","2"],url=listing["url"][:-1]+"2")
        monkeypatch.setattr(trial.editor, "compile_state", lambda p: dict(running=False))
        call("compile-close",extra=["--confirm-failure",digest])
        assert clicks==["compile"]
        return
    with monkeypatch.context() as patch:
        patch.setattr(trial.editor,"compile_state",lambda p:dict(running=True))
        before=dict(doc)
        call("compile",reason="already running",extra=approved)
        assert before==doc and not clicks
    with monkeypatch.context() as patch:
        credits = iter([0,1])
        patch.setattr(trial.Trial,"account",lambda *a,**kw: next(credits))
        call("compile",extra=approved)
    call("compile",reason="already_requested",extra=approved)
    assert clicks == ["compile"] and not log.read_bytes()
    if replace_log in ("noend", "noclock"):
        reason = "missing compile " + ("completion marker" if replace_log=="noend" else "performance evidence")
        with monkeypatch.context() as patch:
            def unknown(*args):
                raise ValueError("matching compile history missing")
            patch.setattr(trial.run_stage,"build_record",unknown)
            call("compile-status",reason="matching compile history missing")
        events = call("compile-status", reason=reason)
        key = next(x["review"] for x in events if x.get("failure") == reason)
        assert not first.with_name("compile-checked.json").exists()
        call("submit",reason="compile required")
        call("compile-close",reason="confirmed failed compile only",extra=["--confirm-failure","wrong"])
        call("compile-close",extra=["--confirm-failure",key])
        assert clicks==["compile"] and not log.read_bytes()
        return
    if replace_log:
        call("compile-status", reason="performance")
        call("submit",reason="compile required")
        log.rename(fs / "original")
        log.touch()
        call("compile-status", reason="changed")
        return
    saved_result = first.with_name("compile-result.json")
    shared_result = reservation.parents[1] / (plan["token"] + ".result.json")
    shared_result.rename(shared_result.with_suffix(".bak"))
    call("compile-status", reason="missing compile result")
    shared_result.with_suffix(".bak").rename(shared_result)
    saved_result.unlink()
    original_result=shared_result.read_bytes()
    shared_result.write_text(json.dumps(dict(running=False,errors="",log="old result")))
    events = call("compile-status",reason="missing compile completion marker")
    assert any(x.get("failure") == "missing compile completion marker" for x in events)
    assert not first.with_name("compile-checked.json").exists()
    saved_result.unlink()
    shared_result.write_bytes(original_result)
    original_log=short.read_bytes()
    short.write_bytes(original_log.splitlines(keepends=True)[0])
    call("compile-status", reason="run_end is missing")
    assert not first.with_name("compile-checked.json").exists()
    for key,value in (("source_sha256","wrong"),("config_json","{}")):
        start,rest=original_log.split(b"\n",1)
        changed=json.loads(start)
        changed[key]=value
        short.write_bytes(json.dumps(changed).encode()+b"\n"+rest)
        call("compile-status",reason="executed configuration or source changed")
    short.write_bytes(original_log.replace(b'"frequency": "day"',b'"frequency": "minute"'))
    call("compile-status",reason="runtime settings changed")
    short.write_bytes(original_log)
    checked = next(r for r in call("compile-status") if "review" in r)
    assert checked["performance"]["seconds"] == 4
    if not cross_run:
        saved = first.with_name("compile-checked.json")
        shared_checked = reservation.parents[1] / (plan["token"] + ".checked.json")
        legacy = dict(json.loads(saved.read_bytes()),usage=dict(usage),credits=0,charged_seconds=0)
        for f in (saved, shared_checked):
            f.write_text(json.dumps(legacy))
        checked = next(r for r in call("compile-status") if "review" in r)
    assert checked["platform_seconds"] == 4 and "charged_seconds" not in checked
    assert checked["decision"] == "investigate" and checked["slowest"] == "example"
    call("submit",reason="review",extra=budget)
    formal = [*budget,"--review",checked["review"],"--assessment","pass"]
    call("submit", reason="review", extra=[*formal[:-1],"problem"])
    call("submit", reason="diagnosis", extra=formal)
    formal += ["--diagnosis","example: 2 calls took 3s total, normal for this reference"]
    clicks = []

    def timeout(*args):
        args[-1]()
        clicks.append(True)
        raise TimeoutError("disconnect")

    monkeypatch.setattr(trial.editor, "submit", timeout)
    monkeypatch.setattr(trial.editor,"confirm_free",real_free)
    for label in ("回测需5积分",):
        page.locator.side_effect = lambda selector: (
            Mock(inner_text=lambda: label)
            if selector == "#daily-new-backtest-button"
            else page.locator.return_value
        )
        call("submit", reason="cost_not_confirmed_free", extra=formal)
        assert not clicks
    label = "运行回测"
    call("submit",reason="approval",extra=[*formal,"--approve","other-run"])
    call("submit",reason="approval",extra=[*formal,"--estimate-minutes","3"])
    assert not clicks
    proceed = formal
    with monkeypatch.context() as patch:
        patch.setattr(
            trial.editor,
            "read_form",
            lambda surface, *a: (
                dict(doc, code="changed") if surface is probe else dict(doc)
            ),
        )
        call("submit", reason="concurrent",extra=proceed)
        assert not clicks
    row.update(detail_url=receipt[:-32] + "8" * 32, aliases=["8" * 32])
    if cross_run:
        usage.update(used=60.,remaining=0.)
        before=next(r for r in call("submit",extra=formal) if "approval" in r)
        assert before["estimated_points"]==2 and not clicks
        pay=[*formal,"--allow-paid"]
        paid=next(r for r in call("submit",extra=pay) if "approval" in r)
        assert paid["allow_paid"] and not clicks
        proceed=[*pay,"--approve",paid["approval"]]
        usage.update(used=1.,remaining=59.)
    if cross_run is None:
        supplement.unlink()
        call("submit",reason="supplement",extra=proceed)
        supplement.write_bytes(proof)
        assert not clicks
    if cross_run is False:
        with monkeypatch.context() as patch:
            later = run_stage.time.time() + 601
            patch.setattr(run_stage.time, "time", lambda: later)
            renewed = next(e for e in call("submit", extra=proceed) if "approval" in e)
            assert renewed["expired"] and not clicks
            call("submit", reason="disconnect",extra=[*proceed, "--approve", renewed["approval"]])
    else:
        call("submit", reason="disconnect",extra=proceed)
    row.update(detail_url=receipt[:-32] + "7" * 32, aliases=["7" * 32])
    call("submit", reason="already_requested")
    # A copied, pre-click workspace has no local submission file.
    local = first.with_name("submit-intent.json")
    local.rename(first.with_name("first-copy.json"))
    call("submit", reason="already_requested")
    assert len(clicks) == 1
    usage.update(used=2.,remaining=58.)
    log.write_bytes(b"offline")
    call("status", reason="unconfirmed")
    row.update(detail_url=receipt[:-32] + "5" * 32, aliases=["5" * 32])
    new = dict(
        row,
        name=name,
        detail_url=receipt[:-32] + "2" * 32,
        created_at="2026-12-31 12:00:00",
        aliases=["2" * 32],
    )
    row.update(page_ordinal="2")
    history.insert(0, new)
    listing.update(counts=["0", "2"], url=listing["url"][:-1] + "2")
    history.append(dict(new, created_at="other"))
    listing.update(counts=["0", "3"], url=listing["url"][:-1] + "3")
    call("status", reason="unconfirmed")
    history.pop()
    listing.update(counts=["0", "2"], url=listing["url"][:-1] + "2")
    with monkeypatch.context() as patch:
        patch.setattr(
            trial, "read_backtest_source", lambda *a: (original["form"]["code"], None)
        )
        patch.setitem(new, "detail_url", receipt[:-32] + "3" * 32)
        patch.setitem(new, "aliases", ["3" * 32])
        call("status", reason="executed_source_mismatch")
    state = reservation.parents[1] / "state.json"
    assert "3" * 32 not in json.loads(state.read_bytes()).get("current_ids", [])
    assert "3" * 32 not in json.loads(state.with_name("link-owners.json").read_bytes())
    with monkeypatch.context() as patch:
        patch.setitem(new, "detail_url", receipt[:-32] + "8" * 32)
        patch.setitem(new, "aliases", ["8" * 32])
        call("status", reason="receipt_mismatch")
    for retired in ("6" * 32, "7" * 32):
        with monkeypatch.context() as patch:
            patch.setitem(new, "detail_url", receipt[:-32] + retired)
            patch.setitem(new, "aliases", [retired])
            call("status", reason="receipt_mismatch")
    wrong = first.with_name("receipt.json")
    wrong.write_text(
        json.dumps(
            dict(
                url=receipt,
                binding=trial.fingerprint(
                    [
                        receipt,
                        plan["token"],
                        deployment.digest(plan["form"]["code"].strip()),
                    ]
                ),
            )
        )
    )
    call("status", reason="receipt_mismatch")
    shared = reservation.parents[1] / (plan["token"] + ".receipt.json")
    shared.write_bytes(wrong.read_bytes())
    wrong.unlink()
    call("status", reason="receipt_mismatch")
    shared.unlink()
    wrong.unlink(missing_ok=True)
    usage.update(used=3.5,remaining=56.5)
    permit = reservation.parents[1] / (plan["token"] + ".experiment.json")
    backup = permit.read_bytes()
    permit.unlink()
    call("status",reason="experiment approval")
    assert not first.with_name("settlement.json").exists()
    permit.write_bytes(b"{}")
    call("status",reason="experiment approval")
    assert not first.with_name("settlement.json").exists()
    permit.write_bytes(backup)
    if cross_run:
        supplement = reservation.parents[1] / (plan["token"] + ".remaining-preview.json")
        proof = supplement.read_bytes()
        supplement.unlink()
        call("status",reason="supplement")
        supplement.write_bytes(b"{}")
        call("status",reason="supplement")
        supplement.write_bytes(proof)
    monkeypatch.setattr(trial.editor, "quota", lambda *a: pytest.fail("meter after execution"))
    usage.update(used=60. if cross_run else 1.,remaining=0. if cross_run else 59.)
    call("status")
    assert not first.with_name("settlement.json").exists()
    usage.update(used=2.,remaining=58.)
    call("status")
    assert (
        json.loads(first.with_name("target.json").read_bytes())["created_at"]
        == new["created_at"]
    )

    assert "2" * 32 in json.loads(state.read_bytes())["current_ids"]

    def rotate(target, digit):
        target.update(detail_url=receipt[:-32] + digit * 32, aliases=[digit * 32])

    # The receipt stays valid, but an old row takes the first collection URL.
    shared.write_text(json.dumps(dict(
        url=new["detail_url"], binding=trial.fingerprint([
            new["detail_url"], plan["token"], deployment.digest(plan["form"]["code"].strip())
        ])
    )))
    rotate(new, "4")
    with monkeypatch.context() as patch:
        from joinquant_sync import shared_log

        def cross_links(page, backtest_id, **kwargs):
            assert backtest_id == "4" * 32
            if cross_run:
                rotate(row, "4")
            rotate(new, "a")
            bundle = dict(
                metadata=dict(backtest_id=backtest_id), status="done", balances=[{}],
                params=dict(name=name, start_date=dates["start_date"], end_date=dates["end_date"],
                            initial_cash=dates["capital"], frequency=dates["frequency"]),
            )
            return dict(raw=json.dumps(bundle).encode(), attribution=b"offline", export_path="fixture")

        # Browser reads return independent snapshots.
        patch.setattr(trial, "discover_history_targets", lambda *a: [dict(r) for r in history])
        patch.setattr(research_cloud, "fetch_research_backtest", cross_links)
        patch.setattr(shared_log, "replay", lambda *args: dict(results=[]))
        if not cross_run:
            log.write_bytes(b"wrong")
            call("collect", reason="formal log changed")
            log.write_bytes(b"offline")
            call("collect")
            assert not first.with_name("settlement.json").exists()
            cached = first.with_name("facts.json")
            proof_file = first.with_name("execution.json")
            proof_bytes = proof_file.read_bytes()
            assert set(json.loads(proof_bytes)["history"]["observed_ids"]) >= {"4"*32, "a"*32}
            rotate(new, "e")
            call("collect")
            assert proof_file.read_bytes() == proof_bytes
            data = json.loads(cached.read_bytes())
            data["metadata"]["backtest_id"] = "5"*32
            cached.write_text(json.dumps(data))
            call("collect", reason="receipt_mismatch")
            assert proof_file.read_bytes() == proof_bytes
            return
        call("collect", reason="receipt_mismatch")
        cached = first.with_name("facts.json")
        original_cache = cached.read_bytes()
        assert json.loads(original_cache)["metadata"]["backtest_id"] == "4" * 32
        call("collect", reason="receipt_mismatch")
        assert cached.read_bytes() == original_cache
    assert not first.with_name("submitted-history.json").exists()
    assert not first.with_name("execution.json").exists()
    call("status")
    assert "a" * 32 in json.loads(state.read_bytes())["current_ids"]
    assert "4" * 32 not in json.loads(state.read_bytes())["current_ids"]
    monkeypatch.setattr(jq_sync, "open_authenticated_context", trial.open_authenticated_context)
    monkeypatch.setattr(pipeline, "discover_history_targets", lambda *a: history)
    monkeypatch.setattr(pipeline, "fetch_backtest_browser_evidence",
                        lambda *a: pytest.fail("crossed history downloaded"))
    # A third run is waiting. Only one poll sees link b on the second run.
    pending = SimpleNamespace(slot=state.parent, state=dict(
        json.loads(state.read_bytes()), history=history, pending="third",
    ))
    rotate(new, "b")
    trial.fixed.observe(pending, history)
    rotate(new, "c")
    trial.fixed.observe(pending, history)
    third = dict(new, created_at="2026-12-31 13:00:00", page_ordinal="3")
    rotate(third, "d")
    history.append(third)
    rotate(row, "b")
    assert json.loads(state.with_name("link-owners.json").read_bytes())["b" * 32][0] == new["created_at"]
    assert jq_sync.main([
        "sync-backtest", "--strategy", name, "--target", receipt,
        "--repository", str(tmp_path), "--execution", str(anchor),
    ]) == 3
    assert "alias" in json.loads(capsys.readouterr().out)["message"]


@pytest.mark.real
def test_ordinary_archive_collision(tmp_path, monkeypatch, capsys):
    from joinquant_sync import rehearsal
    import shutil

    obj = tmp_path / "joinquant/strategies/strategy-001/backtests/115"
    shutil.copytree(rehearsal.SOURCE, obj)
    manifest = (obj / "manifest.json").read_bytes()
    url = "https://www.joinquant.com/algorithm/backtest/detail?backtestId=" + "a" * 32
    name = "sample"
    monkeypatch.setattr(
        jq_sync,
        "open_authenticated_context",
        lambda *a, **kw: nullcontext(SimpleNamespace(pages=[None])),
    )
    monkeypatch.setattr(
        pipeline,
        "fetch_strategy_default_code",
        lambda *a: dict(
            code="old",
            edit_url="https://www.joinquant.com/algorithm/index/edit",
            name=name,
            page_ordinal="1",
        ),
    )
    monkeypatch.setattr(
        pipeline,
        "discover_history_targets",
        lambda *a: [
            dict(
                name=name,
                page_ordinal="115",
                created_at="new",
                date_range="other",
                status="done",
                detail_url=url,
                aliases=[url.split("=")[-1]],
            )
        ],
    )
    monkeypatch.setattr(
        pipeline, "fetch_backtest_browser_evidence", lambda *a: dict(code="new")
    )
    assert (
        jq_sync.main(
            [
                "sync-backtest",
                "--strategy",
                name,
                "--target",
                url,
                "--repository",
                str(tmp_path),
            ]
        )
        == 3
    )
    assert "legacy archive identity" in capsys.readouterr().out
    assert (obj / "manifest.json").read_bytes() == manifest
    assert not (obj.parents[1] / "manifest.json").exists()
    assert not (obj.parents[2] / "strategy_index.csv").exists()
    # Even an observed URL can be recycled. It must not authorize an overwrite.
    url = json.loads(manifest)["source"]["url"]
    monkeypatch.setattr(
        pipeline,
        "fetch_backtest_browser_evidence",
        lambda *a: dict(code="new", normal_log=b"", official_summary=b"day"),
    )
    monkeypatch.setattr(
        pipeline,
        "fetch_research_backtest",
        lambda *a, **kw: dict(bundle={}, attribution=b""),
    )
    assert (
        jq_sync.main(
            [
                "sync-backtest",
                "--strategy",
                name,
                "--target",
                url,
                "--repository",
                str(tmp_path),
            ]
        )
        == 3
    )
    assert "legacy archive fingerprint" in capsys.readouterr().out
    assert not (obj.parents[1] / "manifest.json").exists()
    assert not (obj.parents[2] / "strategy_index.csv").exists()
    assert (obj / "manifest.json").read_bytes() == manifest


@pytest.mark.parametrize("seconds,charged,decision", [
    (3, 3, "review"), (3.001, 2, "investigate"), (5, 3, "investigate"),
    (5.001, 2, "stop"), (1, 4, "investigate"), (1, 6, "stop"),
])
def test_compile_clock(seconds, charged, decision):
    from joinquant_sync.run_stage import assess
    perf = dict(seconds=seconds, timings={"load": [10, .1], "run": [1, .9]})
    result = assess(perf, 5, charged)
    assert result["decision"] == decision and result["slowest"] == "run"


def test_slow_operation_blocks_compile():
    from joinquant_sync.run_stage import assess
    assert assess(dict(seconds=2,timings={"slow":[1,6]}), 5, 1)["decision"]=="stop"


@pytest.mark.parametrize("message,failed", [
    ("INFO - order StockOrder(comment= error=) trade price: 2", False),
    ("INFO - 订单已委托：StockOrder(comment= error=)", False),
    ("INFO - StockOrder(error=余额不足)", True),
    ("ERROR - StockOrder(error=)", True),
    ("Traceback (most recent call last)", True),
    ("ERROR", True),
])
def test_compile_errors(message,failed):
    from joinquant_sync.run_stage import errors
    assert errors(dict(errors="",log=message)) is failed
    assert errors(dict(errors="exception",log=message))

@pytest.mark.parametrize("used,remaining", [(0,60),(58,2),(60,0),(61,0)])
def test_live_quota_display(used, remaining):
    from unittest.mock import Mock
    from joinquant_sync import backtest_editor as editor
    page = Mock()
    display = page.locator.return_value.all_text_contents
    display.return_value = [f"今日已运行时长：{used}分钟；免费可用时长：60分钟"
                            "回测结束计算时长，超出部分每30分钟需消耗2积分"]
    assert editor.quota(page)["remaining"] == remaining
    assert editor.overrun_rate(page) == [30,2]
    display.return_value = []
    assert editor.overrun_rate(page) is None
    with pytest.raises(ValueError, match="quota_unconfirmed"):
        editor.quota(page)


def test_exact_budget_and_meter_independent_read(monkeypatch):
    from types import SimpleNamespace as NS
    from unittest.mock import Mock
    from joinquant_sync import run_stage as stage
    page=Mock()
    page.locator.return_value.all_text_contents.return_value=[
        "今日已运行时长：59.7分钟；免费可用时长：60分钟 超出部分每30分钟需消耗2积分"]
    monkeypatch.setattr(stage.editor,"confirm_free",lambda p: {"quota":stage.editor.quota(p)})
    args=NS(operation="upload",run="other",basis="actual",compile_minutes=.1,
            estimate_minutes=.2,max_seconds=None)
    job=NS(args=args,form={},name="sample",credits=None,build_count=0,submission_binding=lambda:"sample")
    report=stage.estimate(job,page,dict(start_date="2024-01-01",end_date="2025-01-01"))
    assert report["enough"] and report["estimated_points"]==0
    monkeypatch.setattr(stage.editor,"read_form",lambda p: "done")
    page.locator.return_value.all_text_contents.return_value=[]
    assert stage.editor.inspect(page,None,lambda p:None)=="done"


def test_quota_is_not_compile_clock():
    from joinquant_sync.run_stage import assess
    result = assess(dict(seconds=1,timings={"step":[1,.4]}), 5, 2)
    assert result["decision"] == "review" and "charged_seconds" not in result
