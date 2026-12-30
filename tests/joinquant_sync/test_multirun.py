"""Exercise the command boundary without opening a signed-in browser."""

import json
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
import jq_sync
from joinquant_sync import sync_pipeline as pipeline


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


@pytest.mark.parametrize("replace_log, cross_run", [(True, False), (False, True), (False, False)])
def test_existing_strategy_new_run_and_disconnect(
    tmp_path, monkeypatch, capsys, replace_log, cross_run
):
    from test_deploy import setup_project, prepare
    from joinquant_sync import trial, research_cloud
    from scripts.research import deployment
    from unittest.mock import Mock

    home = setup_project(tmp_path)
    monkeypatch.setenv("QUANT_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setattr(trial.rehearsal, "LOCAL", tmp_path / ".local")
    monkeypatch.setattr(jq_sync, "_profile_path", lambda *_: tmp_path / "browser")
    old, first, second = [
        prepare(tmp_path, home, k, 1) for k in ("old", "first", "second")
    ]
    original, plan, other = [json.loads(p.read_bytes()) for p in (old, first, second)]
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
    page.locator.return_value.inner_text.return_value = "已保存"
    probe = Mock()
    probe.locator.return_value.count.return_value = 0
    probe.locator.return_value.inner_text.return_value = "已保存"
    page.context.new_page.return_value = probe
    page.locator.return_value.evaluate_all.return_value = []
    monkeypatch.setattr(
        trial,
        "open_authenticated_context",
        lambda *a, **kw: nullcontext(SimpleNamespace(pages=[page])),
    )
    monkeypatch.setattr(trial.Trial, "account", lambda *a, **kw: 0)
    listing = dict(
        name=prior_name,
        counts=["0", "1"],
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
    monkeypatch.setattr(trial.editor, "quota", lambda *a: {})
    monkeypatch.setattr(trial.editor, "upload", lambda *a: doc.update(plan["form"]))
    monkeypatch.setattr(
        trial.editor, "apply_settings", lambda _, cfg: doc.update(settings=cfg)
    )

    def call(op, run="first", reason=None):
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
        rc = jq_sync.main(args)
        output = capsys.readouterr().out
        assert rc == (2 if reason else 0), output
        if reason:
            assert reason in output, output

    if replace_log:
        call("bind", "old", "run already")
    listing.update(counts=["1", "1"])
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
    reservation.write_text(json.dumps({"token": other["token"]}))
    call("bind", reason="run already")
    reservation.unlink()
    call("bind", reason="rename_required")
    assert json.loads(first.with_name("template.json").read_bytes()) == doc
    assert not first.with_name("binding.json").exists()
    listing["name"] = name
    call("bind")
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
                dict(ok=True, content="")
                if log.exists()
                else dict(ok=False, status=404)
            )
        import io
        import contextlib

        with contextlib.redirect_stdout(io.StringIO()) as output:
            exec(arg["code"], {})
        return dict(ok=True, stdout=output.getvalue())

    frame.evaluate.side_effect = execute
    call("upload", reason="exists")
    assert log.read_bytes() == b"" and not first.with_name("ownership.json").exists()
    log.unlink()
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
    call("upload")
    assert doc == plan["form"]
    doc.update(settings=defaults)
    if replace_log:
        log.rename(fs / "original")
        log.touch()
        call("submit", reason="changed")
        assert not first.with_name("submit-intent.json").exists()
        return
    clicks = []

    def timeout(*args):
        args[-1]()
        clicks.append(True)
        raise TimeoutError("disconnect")

    monkeypatch.setattr(trial.editor, "submit", timeout)
    for label in ("运行回测", "回测需5积分"):
        page.locator.side_effect = lambda selector: (
            Mock(inner_text=lambda: label)
            if selector == "#daily-new-backtest-button"
            else page.locator.return_value
        )
        call("submit", reason="cost_not_confirmed_free")
        assert not clicks
    label = "免费回测"
    with monkeypatch.context() as patch:
        patch.setattr(
            trial.editor,
            "read_form",
            lambda surface, *a: (
                dict(doc, code="changed") if surface is probe else dict(doc)
            ),
        )
        call("submit", reason="concurrent")
        assert not clicks
    row.update(detail_url=receipt[:-32] + "8" * 32, aliases=["8" * 32])
    call("submit", reason="disconnect")
    row.update(detail_url=receipt[:-32] + "7" * 32, aliases=["7" * 32])
    call("submit", reason="already_requested")
    # A copied, pre-click workspace has no local submission file.
    local = first.with_name("submit-intent.json")
    local.rename(first.with_name("first-copy.json"))
    call("submit", reason="already_requested")
    assert len(clicks) == 1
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
            call("collect")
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
