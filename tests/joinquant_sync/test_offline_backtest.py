import json
import pytest

import jq_sync
from joinquant_sync import rehearsal
from scripts.research.backtest_source import LocalCheckError, prepare_code


def test_reuse_single_assignment_and_isolated_log():
    code = (rehearsal.SOURCE / "code.py").read_text("utf8")
    candidate = prepare_code(code, {"TargetVol": 0.10}, "offline-demo")
    assert "import FeishuRelayTools" in code
    assert "import FeishuRelayTools" not in candidate
    assert "FeishuRelayTools = None" in candidate
    with pytest.raises(LocalCheckError, match="unverified module"):
        prepare_code(code + "\nimport unknown_dependency", {}, "offline-test")
    assert "g.TargetVol = 0.1\n" in candidate
    assert "JQ_AUTO_AUDIT_TOKEN = 'offline-demo'" in candidate
    for name in ("missing_parameter", "audit_path_missing"):
        with pytest.raises(LocalCheckError):
            prepare_code(code, {name: 1}, "offline-test")
    with pytest.raises(LocalCheckError):
        prepare_code(
            code.replace(
                "def set_parameter(context):",
                "def set_parameter(context):\n    g.TopK = 1",
            ),
            {"TopK": 2},
            "offline-test",
        )


@pytest.mark.parametrize("bad", ["../x", "X:/work", "bad.name", "", "a" * 41])
def test_no_external_run_path(bad):
    with pytest.raises(ValueError):
        rehearsal.journal(bad)


@pytest.fixture(autouse=True)
def isolated_pages(request):
    if request.node.get_closest_marker("real"):
        request.getfixturevalue("offline_browser")


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(rehearsal, "LOCAL", tmp_path)

    def call(op, *extra, reason=None):
        code = jq_sync.main(["offline", op, "--run", "single", *extra])
        result = json.loads(capsys.readouterr().out)
        assert result["offline"] and not result["network"]["blocked"]
        assert code == (2 if reason else 0), result
        if reason:
            assert result["reason"] == reason
        return result

    return call


@pytest.mark.real
def test_real_offline_browser_resume(run):
    expected = run("prepare")
    run("preflight", "--fault", "quota", reason="free_time_insufficient")
    run("preflight", "--fault", "no-quota", reason="quota_unconfirmed")
    run("preflight", "--fault", "layout", reason="editor_layout_changed")
    run("preflight")
    assert run("upload")["readback"] == expected["marker"]
    assert run("upload")["uploads"] == 1
    assert (
        run("submit", "--fault", "fee", reason="cost_not_confirmed_free")["submits"]
        == 0
    )
    assert run("submit", "--fault", "timeout", reason="page_timeout")["unresolved"]
    assert run("submit", reason="already_requested_use_recover")["submits"] == 1
    assert run("recover")["receipt"]["marker"] == expected["marker"]
    assert run("download")["gate"] == "pass"
    assert run("verify")["submits"] == 1


@pytest.mark.real
def test_resume_existing_history(run):
    run("status", "--receipt", "sample-115")
    run("download", "--fault", "partial", reason="partial_archive")
    result = run("download")
    assert result["uploads"] == result["submits"] == 0
    assert result["verification"] == "verified"
    assert run("download")["reused"]
    checks = run(
        "coverage",
        "--expect",
        "single",
        "--expect",
        "single",
        "--expect",
        "none",
        "--observed",
        "single",
        "--observed",
        "other",
    )
    assert checks["verified"] == checks["duplicates"] == ["single"]
    assert checks["missing"] == ["none"] and checks["extra"] == ["other"]


def test_running_text_on_current_history_page():
    from joinquant_sync.browser import parse_history_rows

    (item,) = parse_history_rows(
        [
            dict(
                name="sample",
                page_ordinal="1",
                detail_id="sample",
                status_text="进行中",
            )
        ]
    )
    assert item["status"] == "running"


@pytest.mark.real
def test_existing_trial_never_reopens_for_submission(tmp_path, monkeypatch):
    from joinquant_sync import trial

    trial = trial.Trial(tmp_path)
    trial.name = "new-test"
    trial.save("before.json", [])
    trial.save("create-intent.json", {})
    trial.save("submit-intent.json", {})
    with pytest.raises(ValueError, match="already_requested"):
        trial.handle(None, "submit", [dict(counts=["0", "0"])])


@pytest.mark.real
def test_generic_backtest_rehearses_changed_settings_without_login(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(rehearsal, "LOCAL", tmp_path)
    monkeypatch.setattr(
        jq_sync, "_profile_path", lambda *_: pytest.fail("unexpected live session")
    )
    config = rehearsal.read(rehearsal.SOURCE.parents[1] / "research/baseline.json")
    config.update(start_date="2022-01-01", initial_cash=125000)
    config["parameters"]["TargetVol"] = 0.10
    scenario = tmp_path / "scenario.json"
    scenario.write_text(json.dumps(config), "utf8")

    def call(op, *extra):
        return jq_sync.main(["backtest", op, "--run", "demo", *extra])

    args = [
        "--archive",
        str(rehearsal.SOURCE),
        "--study",
        "test-study",
        "--scenario",
        str(scenario),
        "--account",
        "demo-account",
    ]
    assert call("prepare", *args) == 2
    (tmp_path / "research-notes.jsonl").write_text(json.dumps(dict(
        op="question", study="test-study", strategy="strategy-001")), "utf8")
    assert call("prepare", *args) == 0
    plan = rehearsal.read(tmp_path / "backtest-demo" / "plan.json")
    assert plan["study"] == "test-study" and "g.TargetVol = 0.1" in plan["form"]["code"]
    assert plan["form"]["settings"]["capital"] == "125000"
    assert plan["form"]["settings"]["start_date"] == "2022-01-01"
    assert call("prepare", *args) == 2
    assert call("preflight", "--account", "demo-account") == 2
    assert call("create", "--account", "wrong", "--live") == 2
    capsys.readouterr()
    assert call("rehearse") == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "done" and result["uploads"] == result["submits"] == 1
    assert result["network"]["blocked"] == 0 and result["marker"] == plan["marker"]


@pytest.mark.real
def test_collect_routes_to_history_only(tmp_path, monkeypatch):
    from joinquant_sync.trial import Trial

    job = Trial(tmp_path)
    job.name = "test"
    job.save("before.json", [])
    job.save("create-intent.json", {})
    monkeypatch.setattr(job, "history", lambda page, op: op)
    assert job.handle(None, "collect", [dict(counts=["0", "1"])]) == "collect"


@pytest.mark.real
def test_verify_reports_page_end_separately_from_full_period(capsys):
    assert jq_sync.main(["verify","--object",str(rehearsal.SOURCE)])==0
    result=json.loads(capsys.readouterr().out)
    assert result["datasets"]["normal_log"]=="complete"
    coverage=result["normal_log_coverage"]
    assert coverage["pages"]==11 and coverage["rows"]==1000
    assert coverage["pagination_end"] and coverage["period"]=="unknown"
    assert coverage["until"]=="2026-04-30"
    assert coverage["last"] < coverage["until"]

@pytest.mark.real
def test_recover_receipt_after_timeout(tmp_path, monkeypatch):
    from unittest.mock import Mock
    from joinquant_sync import trial

    job = trial.Trial(tmp_path)
    job.name = "example"
    job.token = "bt-" + "1" * 32
    job.form = dict(code="example source", settings=dict(start_date="2021-01-01", end_date="2021-05-01"))
    job.save("submit-intent.json", dict(strategy=job.name))
    job.save("plan.json", dict(study="study", run="sample", source="base", baseline={},
                               scenario={}, token=job.token))
    item = dict(name=job.name, page_ordinal="1", status="done", created_at="one",
                detail_url="https://www.joinquant.com/algorithm/backtest/detail?backtestId=example",
                aliases=["example"], date_range="2021-01-01 - 2021-05-01")
    monkeypatch.setattr(trial, "discover_history_targets", lambda *_: [item])
    monkeypatch.setattr(trial, "read_backtest_source", lambda *_: ("wrong", None))
    page = Mock()
    page.locator.return_value.first.inner_text.return_value = "done"
    calls = []
    monkeypatch.setattr(job, "collect", lambda _, ref: calls.append(ref))
    with pytest.raises(ValueError, match="source_mismatch"):
        job.history(page, "collect")
    assert not calls and not (tmp_path / "receipt.json").exists()
    monkeypatch.setattr(trial, "read_backtest_source", lambda *_: ("example source", None))
    job.history(page, "collect")
    job.shared = True
    with pytest.raises(ValueError, match="receipt"):
        job.token = "jq93"+"2"*32
        job.history(page,"status")
    assert calls == ["example"]
    assert rehearsal.read(tmp_path / "receipt.json")["recovered"]
    assert rehearsal.read(tmp_path / "execution.json")["receipt"] == item["detail_url"]


@pytest.mark.real
@pytest.mark.parametrize("fault,reason", [
    ("save-flash", "unexpected_save_dialog"),
    ("save-dialog", "unexpected_save_dialog"),
    ("save-label", "save_timeout"),
    ("save-auto", "automatic_save_detected"),
    ("save-lag", None),
    ("save-reject", "save_rejected"),
    ("save-lost", "save_response_lost"),
    ("save-stuck", "save_timeout"),
    ("save-drift", "saved_content_mismatch"),
])
def test_save_response(run, fault, reason, monkeypatch):
    if fault in ("save-stuck","save-label"):
        from joinquant_sync import backtest_editor
        monkeypatch.setattr(backtest_editor, "SAVE_TIMEOUT_SECONDS", 1)
    expected = run("prepare")
    run("preflight")
    result = run("upload", "--fault", fault, reason=reason)
    assert result["submits"] == 0
    assert result["uploads"] == (0 if fault == "save-reject" else 1)
    if not reason:
        assert result["readback"] == expected["marker"]
    if fault in ("save-lost", "save-stuck"):
        recovered = run("upload")
        assert recovered["reused"] and recovered["uploads"] == 1


@pytest.mark.real
def test_independent_restore_auto_save(tmp_path, monkeypatch):
    from joinquant_sync import offline_page, trial
    job = trial.Trial(tmp_path)
    job.name = offline_page.TARGET
    defaults = dict(start_date="2025-01-01", end_date="2025-02-01",
                    capital="1000", frequency="day", py_version="3")
    saved = dict(code="# sample", settings=defaults)
    job.form = dict(saved, settings=dict(defaults, capital="2000"))
    job.save("template.json", saved)
    job.snapshot = []
    job.listing = lambda page: []
    job.fixed_history = lambda page, name: []
    job.guard = lambda page: None
    monkeypatch.setattr(trial.fixed, "editor_row", lambda *args: dict(counts=["0","0"]))
    job.build_count, job.build_url = 0, None
    job.open_editor = lambda page, row: page.goto(offline_page.ORIGIN + offline_page.EDITOR)
    stats = dict(intercepted=0, blocked=0)
    writes = []
    with offline_page.fixture(dict(saved=saved), "save-auto",
                              lambda event, doc: writes.append(event), stats) as page:
        with pytest.raises(ValueError, match="automatic_save_detected"):
            job.read_slot(page, verify_upload=True)
        assert writes == ["saved"] and not stats["blocked"]
        assert not (tmp_path/"readback.json").exists()


@pytest.mark.real
@pytest.mark.parametrize("recover,early", [(False,False),(True,False),(False,True)])
def test_delayed_extra_save_no_receipt(tmp_path, recover, early, monkeypatch):
    from joinquant_sync import offline_page, trial
    job = trial.Trial(tmp_path)
    job.slot = tmp_path
    monkeypatch.setattr(trial.run_stage, "stage_budget", lambda *a: None)
    monkeypatch.setattr(trial.run_stage, "approved", lambda *a: True)
    monkeypatch.setattr(trial.run_stage, "recheck_credits", lambda *a: None)
    job.guard = lambda page: None
    job.check_logs = lambda *a, **kw: None
    cfg = dict(start_date="2025-01-01",end_date="2025-02-01",capital="1000",
               frequency="day",py_version="3")
    original = dict(code="# original", settings=cfg)
    job.form = dict(original, code="# candidate")
    job.save("template.json", original)
    if recover:
        job.save("upload.json", job.form)
    state = dict(saved=job.form if recover else original, uploads=0)

    def delayed(page, expected=None):
        if (expected is not None) == early:
            page.evaluate("""async()=>{await fetch("/algorithm/index/save",
                           {method:"POST",body:JSON.stringify(values())})}""")

    job.recheck_slot = delayed
    with offline_page.fixture(state, None, lambda k,v: rehearsal.apply(state,k,v),
                              dict(intercepted=0,blocked=0)) as page:
        with pytest.raises(ValueError,match="unexpected_save_request"):
            job.apply_operation(page, "upload", state["saved"])
    assert state["uploads"] == (1 if recover or early else 2)
    if early:
        assert not (tmp_path/"upload.json").exists()
    assert not (tmp_path/"readback.json").exists()


@pytest.mark.real
@pytest.mark.parametrize("recover", [True,False])
def test_old_upload_rejects_unrecorded_settings(tmp_path, recover):
    from unittest.mock import Mock
    from joinquant_sync import trial
    job=trial.Trial(tmp_path)
    job.slot=None
    job.form=dict(code="# sample",settings=dict(capital="100"))
    job.save("template.json",dict(code="# sample",settings=dict(capital="200")))
    if recover:
        job.save("upload.json",job.form)
    doc=dict(code="# sample",settings=dict(capital="300"))
    with pytest.raises(ValueError,match="saved settings changed"):
        job.apply_operation(Mock(), "upload", doc)
    assert not (tmp_path/"readback.json").exists()


@pytest.mark.real
@pytest.mark.parametrize("delayed",[False, True])
def test_dialog_during_fill(delayed):
    from joinquant_sync import offline_page, backtest_editor as editor
    state = dict(uploads=0)
    cfg = dict(start_date="2025-01-01", end_date="2025-02-01",
               capital="1000", frequency="day", py_version="3")
    with offline_page.fixture(state, None, lambda k,v: rehearsal.apply(state,k,v),
                              dict(intercepted=0, blocked=0)) as page:
        saves = []
        page.on("request",lambda r: saves.append(r.url) if r.url.endswith("/algorithm/index/save") else None)
        page.evaluate("""delayed=>el("startTime").addEventListener("change",()=>{
            const button=el("algo-save-button");
            const flash=()=>{
                const alert=document.createElement("div");
                alert.className="modal";
                alert.textContent="停止操作";
                document.body.append(alert);
                alert.remove();
                button.disabled=false;
            };
            if(delayed){button.disabled=true;setTimeout(flash,200);}
            else flash();
        })""",delayed)
        with pytest.raises(ValueError, match="unexpected_save_dialog"):
            editor.upload(page,offline_page.ACCOUNT,offline_page.TARGET,editor.read_form(page),
                          dict(code="# candidate",settings=cfg))
    assert state["uploads"] == 0
    assert saves == []


@pytest.mark.real
@pytest.mark.parametrize("extra", ["", "确认扣费", "second"])
def test_reload_notice(extra):
    from joinquant_sync import offline_page, backtest_editor as editor
    state = dict(uploads=0)
    cfg = dict(start_date="2025-01-01", end_date="2025-02-01",
               capital="1000", frequency="day", py_version="3")
    with offline_page.fixture(state, None, lambda k,v: rehearsal.apply(state,k,v),
                              dict(intercepted=0, blocked=0)) as page:
        notice = """<div class="modal"><button>×</button>提示
为了合理优化资源，在运行编译、回测时，平台将会在回测结束时计算CPU实际占用耗时，超过当前自然日免费时长的部分，每30分钟将消耗2积分。
回测开启后将运行至结束(最长3天)，没必要的运行中回测可在右下角选择关闭，避免耗费积分/免费时长。
积分为负时，回测/克隆功能可能无法正常使用，需要通过签到、分享文章等方式获取积分；
免费回测时间的使用情况，可以在回测页面右上方时钟标志、或右下角的浮标内查看。
<button>不再提示</button><button onclick="this.parentNode.remove()">确定</button></div>"""
        if extra == "second":
            notice += '<div class="modal">未知</div>'
        elif extra:
            notice = notice.replace("提示", "提示" + extra, 1)
        page.add_init_script("addEventListener('DOMContentLoaded',()=>document.body.insertAdjacentHTML('beforeend',"
                             + repr(notice) + "))")
        expected = dict(code="# candidate",settings=cfg)
        args = page,offline_page.ACCOUNT,offline_page.TARGET,editor.read_form(page),expected
        if extra:
            with pytest.raises(ValueError, match="unsaved editor"):
                editor.upload(*args)
            assert page.locator(".modal:visible").count() == (2 if extra == "second" else 1)
        else:
            editor.upload(*args)
            assert editor.read_form(page) == expected
            assert not page.locator(".modal:visible").count()
        assert state["uploads"] == 1


@pytest.mark.real
@pytest.mark.parametrize("recover,changed", [(False, False), (True, False), (False, True)])
def test_slow_log_check_does_not_leave_editor_autosaving(tmp_path, recover, changed, monkeypatch):
    from joinquant_sync import offline_page, trial
    job = trial.Trial(tmp_path)
    job.slot = tmp_path
    monkeypatch.setattr(trial.run_stage, "stage_budget", lambda *a: None)
    monkeypatch.setattr(trial.run_stage, "approved", lambda *a: True)
    monkeypatch.setattr(trial.run_stage, "recheck_credits", lambda *a: None)
    job.guard = lambda page: None
    job.recheck_slot = lambda *args: None
    cfg = dict(start_date="2025-01-01", end_date="2025-02-01", capital="1000",
               frequency="day", py_version="3")
    initial = dict(code="# original", settings=cfg)
    job.form = dict(initial, code="# candidate")
    job.save("template.json", initial)
    if recover:
        job.save("upload.json", job.form)
    state = dict(saved=job.form if recover else initial, uploads=0)
    checks = []

    def slow(page, create=False):
        checks.append(create)
        if changed:
            state["saved"] = dict(initial, code="# concurrent")
        page.wait_for_timeout(500)

    job.check_logs = slow
    with offline_page.fixture(state, None, lambda k,v: rehearsal.apply(state,k,v),
                              dict(intercepted=0, blocked=0)) as page:
        page.evaluate("""() => {setTimeout(()=>fetch("/algorithm/index/save",
            {method:"POST",body:JSON.stringify(values())}),300)}""")
        if changed:
            with pytest.raises(ValueError, match="editor changed"):
                job.apply_operation(page, "upload", state["saved"])
            assert not (tmp_path/"upload.json").exists()
        else:
            job.apply_operation(page, "upload", state["saved"])
            assert rehearsal.read(tmp_path/"readback.json") == job.form
        assert checks == [not recover]
        assert state["uploads"] == int(not recover and not changed)


@pytest.mark.real
def test_independent_build_table_and_clock():
    from types import SimpleNamespace
    from joinquant_sync import offline_page, trial, run_stage, fixed
    name = "【测试】另一策略"
    link = "https://www.joinquant.com/algorithm/backtest/buildList?algorithmId="+"f"*32
    listing = f"""<table><thead><tr><th>历史回测</th><th>名称</th><th>历史编译运行</th></tr></thead>
    <tr class="algorithm_list"><td>7</td><td><a class="file_name">{name}</a></td>
    <td><a href="{link}">2</a></td></tr></table>"""
    table = f"""共有2个编译运行<table><tr><th>状态</th><th>名称</th><th>编译用时</th>
    <th>时间范围</th><th>创建时间</th></tr>
    <tr class="backtest-tr"><td>完成</td><td>{name}</td><td>00分06秒</td>
    <td>2026-03-02 - 2026-04-01</td><td>2026-04-02 10:10:10</td>
    <td><a class="view-code-button" onclick="document.body.appendChild(document.createElement('div')).id='code-view'">代码</a></td></tr>
    <tr class="backtest-tr"><td>完成</td><td>其他策略</td></tr></table>
    <script>window.ace={{edit:()=>({{getValue:()=>"# other code"}})}}</script>"""
    with offline_page.fixture({},None,lambda *_:None,dict(intercepted=0,blocked=0)) as page:
        page.context.route(trial.LIST,lambda route:route.fulfill(content_type="text/html;charset=utf-8",body=listing))
        page.context.route(link,lambda route:route.fulfill(content_type="text/html;charset=utf-8",body=table))
        row, = trial.Trial.listing(None,page)
        assert row["counts"]==["2","7"]
        assert fixed.build_url(dict(counts=["0","1"])) is None
        job=SimpleNamespace(name=name,build_count=2,build_url=fixed.build_url(row),form=dict(code="# other code"))
        intent=dict(builds=1,report=dict(date="2026-04-02",settings=dict(start_date="2026-03-02",end_date="2026-04-01")))
        assert run_stage.build_record(job,page,intent)["seconds"]==6
        table=table.replace("完成","失败")
        assert run_stage.build_record(job,page,intent)["status"]=="失败"
        job.build_count=3
        with pytest.raises(ValueError,match="count"):
            run_stage.build_record(job,page,intent)

        # The completed row can still show a placeholder at DOMContentLoaded.
        from joinquant_sync import browser
        history = trial.BASE+"/algorithm/backtest/list?algorithmId=test"
        job = SimpleNamespace(session=SimpleNamespace(history=dict(url=history)),
                              args=SimpleNamespace(operation="status"), state=dict(history=[]),
                              remaining=lambda: 1)
        html = """共有1个回测<table><tr><th>回测用时</th></tr>
        <tr class="backtest-tr" _idx="13" _backtestid2="detail">
        <td id="elapsed">--</td><td class="backtest-name">test</td>
        <td class="backtest-list__backtest-status">完成</td>
        <td class="backtest-list__td_create-time">today</td><td>start - end</td></tr></table>
        <script>Object.defineProperty(elapsed, "textContent", {get() {
            requestAnimationFrame(() => {this.innerText="00分25秒"; delete this.textContent});
            return "--";
        }, configurable:true});</script>"""
        page.context.route(history, lambda route:route.fulfill(content_type="text/html;charset=utf-8",body=html))
        def current():
            return browser.discover_history_targets(page,"test",**trial.Trial.history_options(job,None))[0]
        assert current()["duration"]=="00分25秒"
        listing = f"""<table><tr class="algorithm_list"><td><a class="file_name">test</a>
            <a href="{history}">1</a></td></tr></table>"""
        job.args.operation="collect"
        assert current()["duration"]=="00分25秒"
        job.args.operation="status"
        html=html.replace("00分25秒","00分51秒")
        assert current()["duration"]=="00分51秒"
        html=html.replace("delete this.textContent","this.closest('tr').setAttribute('_idx','14'); delete this.textContent")
        with pytest.raises(browser.TargetDiscoveryError,match="row changed"):
            current()
        html=html.replace("this.closest('tr').setAttribute('_idx','14'); ", "").replace("00分51秒","")
        with pytest.raises(browser.TargetDiscoveryError,match="duration"):
            current()
        html=html.split("<script>")[0]
        job.remaining=lambda: 0.25
        with pytest.raises(browser.TargetDiscoveryError,match="duration"):
            current()
        html=html.replace("完成","运行中")
        assert current()["status"]=="running"
