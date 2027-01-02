"""No authenticated browser or user files. Exercise the public cleanup command."""

import json
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
import jq_sync
from joinquant_sync import backup, cleanup, fixed


@pytest.mark.real
def test_incomplete(tmp_path, monkeypatch, capsys):
    folder = tmp_path / "joinquant/strategies/strategy-009/backtests/123"
    folder.mkdir(parents=True)
    proof = tmp_path / "execution.json"
    proof.write_text('{"offline":true}')
    monkeypatch.setattr(cleanup, "connect", lambda *_: pytest.fail("no browser"))
    assert (
        jq_sync.main(
            ["cleanup-preview", "--object", str(folder), "--execution", str(proof)]
        )
        == 1
    )
    assert json.loads(capsys.readouterr().out)["status"] == "blocked"


@pytest.mark.real
def test_exclusive_export(tmp_path, monkeypatch, capsys):
    from joinquant_sync.research_cloud import build_research_export_script
    from unittest.mock import Mock

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    api = Mock()
    for name in (
        "params",
        "status",
        "results",
        "positions",
        "orders",
        "records",
        "risk",
        "period_risks",
        "balances",
    ):
        getattr(api, "get_" + name).return_value = []
    name = "jq_auto_exports/archive_sync_" + 32 * "a" + ".json"
    script = build_research_export_script("sample", name, exclusive=True)
    scope = dict(get_backtest=lambda _: api)
    exec(script, scope)
    raw = Path(name).read_bytes()
    assert json.loads(capsys.readouterr().out.splitlines()[-1])[
        "sha256"
    ] == backup.digest(raw)
    with pytest.raises(FileExistsError):
        exec(script, scope)
    assert raw == Path(name).read_bytes()


@pytest.mark.real
def test_recorded_export(tmp_path):
    from joinquant_sync import space
    from joinquant_sync.sync_pipeline import _research_remote_fingerprint

    token = "jq93" + "d" * 32
    name = "jq_auto_exports/archive_sync_" + 32 * "a" + ".json"
    bundle = dict(status="done", metadata=dict(backtest_id="opaque"))
    raw = json.dumps(bundle).encode()
    facts = _research_remote_fingerprint(dict(bundle=bundle, attribution=b"log"))
    proof = dict(token=token, history=dict(facts=facts), history_binding="history")
    owner = dict(
        path=name,
        size=len(raw),
        sha256=backup.digest(raw),
        ino=44,
        dev=1,
        space="account",
        ctime=4,
    )
    folder = tmp_path / "archive"
    slot = tmp_path / "slot"
    space.keep_export(slot, folder, proof, owner, raw, b"log")
    copy = folder / "exports" / (Path(name).name + ".gz")
    import gzip

    assert gzip.decompress(copy.read_bytes()) == raw
    with pytest.raises(ValueError):
        space.keep_export(slot, folder, proof, owner, raw, b"another")
    with pytest.raises(ValueError):
        space.keep_export(
            slot, folder, proof, dict(owner, path="../../file"), raw, b"log"
        )


@pytest.mark.real
@pytest.mark.parametrize("replace", [False, True])
def test_kernel_single_item(tmp_path, monkeypatch, replace):
    import sys
    from urllib.parse import quote
    from joinquant_sync.trash_kernel import operate

    home = tmp_path.resolve()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    name = "jq93" + "c" * 32 + ".jsonl"
    source = home / name
    source.write_bytes(b"original")
    bin_dir = home / ".local/share/Trash"
    files = bin_dir / "files"
    info = bin_dir / "info"
    for d in (files, info):
        d.mkdir(parents=True)
    neighbor = files / "neighbor"
    neighbor.write_bytes(b"preserve")

    def move(path):
        Path(path).rename(files / name)
        (info / (name + ".trashinfo")).write_text(
            "[Trash Info]\nPath=" + quote(str(source)) + "\n"
        )

    monkeypatch.setitem(sys.modules, "send2trash", SimpleNamespace(send2trash=move))
    live = operate(name, "inspect", None)
    with pytest.raises(ValueError,match="expired"):
        operate(name,"trash",live,until=1)
    assert source.exists()
    trash = operate(name, "trash", live)
    with pytest.raises(ValueError,match="expired"):
        operate(name,"purge",trash,until=1)
    assert operate(name,"inspect",None)==trash
    assert trash["location"] == "trash" and not source.exists()
    source.write_bytes(b"rebuilt")
    with pytest.raises(ValueError):
        operate(name, "purge", trash)
    assert source.read_bytes() == b"rebuilt"
    source.rename(home / "replacement")
    restored = operate(name, "restore", trash)
    assert source.read_bytes() == b"original"
    trash = operate(name, "trash", restored)
    if not replace:
        assert operate(name, "purge", trash) == {"location": "missing"}
        assert (
            neighbor.read_bytes() == b"preserve"
            and not (info / (name + ".trashinfo")).exists()
        )
        return
    (files / name).rename(files / "elsewhere")
    (files / name).write_bytes(b"original")
    with pytest.raises(ValueError):
        operate(name, "purge", trash)
    assert neighbor.read_bytes() == b"preserve"
    with pytest.raises(ValueError):
        operate("../other", "inspect", None)


@pytest.fixture
def completed(tmp_path, monkeypatch, capsys):
    from joinquant_sync import space

    profile = tmp_path / "browser"
    monkeypatch.setattr(jq_sync, "_profile_path", lambda *_: profile)
    token = "jq93" + "d" * 32
    account = fixed.fingerprint("account")
    slot = fixed.slot_path(profile, account, "strategy-009")
    slot.mkdir(parents=True)
    folder = (
        tmp_path
        / "joinquant/strategies/strategy-009/backtests"
        / str(int(token[4:], 16))
    )
    folder.mkdir(parents=True)
    proof = tmp_path / "execution.json"
    target = "【测试】other"
    proof.write_text(
        json.dumps(
            dict(
                offline=False,
                token=token,
                target=target,
                history_binding="bound",
                history=dict(account=account),
                baseline=dict(project_id="strategy-009"),
            )
        )
    )
    name = token + ".jsonl"
    content = b"completed"
    info = dict(
        source=name,
        object=backup.relative(folder),
        sha256=backup.digest(content),
        bytes=len(content),
        url="detail",
        code="code",
    )
    version = dict(
        ino=123,
        dev=1,
        size=len(content),
        sha256=info["sha256"],
        ctime=2,
        mtime=1,
        allocated=4096,
    )
    owner = dict(
        token=token,
        slot=slot.name,
        file=dict(ino=123, dev=1, ctime=1, size=0),
        path=name,
        space=fixed.fingerprint("workspace"),
    )
    fixed.evidence(slot / "state.json", dict(pending=None, name=target))
    fixed.evidence(
        slot / (token + ".json"),
        dict(
            archive=info,
            finished=True,
            account=account,
            history="bound",
            strategy=target,
            ownership=owner,
            seal={k: version[k] for k in ("dev", "ino", "size", "ctime")},
        ),
    )
    fixed.evidence(
        slot / (token + ".submit.json"),
        dict(owner=fixed.fingerprint(owner), slot=slot.name),
    )
    monkeypatch.setattr(backup, "inspect", lambda f: (info, content, []))
    checks = []

    def verify(folder, **kwargs):
        checks.append(folder)
        return dict(info, status="verified", repository=backup.REMOTE, commit="1" * 40)

    monkeypatch.setattr(backup, "verify", verify)
    calls = []
    store = SimpleNamespace(
        account="workspace", result=dict(location="source", file=version), loss=None
    )

    def request(path, op, expected=None):
        assert path == name
        if op != "inspect":
            assert expected == store.result
            calls.append(op)
            store.result = dict(
                trash=dict(
                    location="trash",
                    file=dict(version, ctime=3),
                    info={"ino": 9},
                    name=name,
                ),
                purge=dict(location="missing"),
                restore=dict(location="source", file=dict(version, ctime=4)),
            )[op]
            if store.loss == op:
                raise TimeoutError()
        return store.result

    store.request = request
    store.recheck = lambda: None
    monkeypatch.setattr(cleanup, "connect", lambda *_: nullcontext(store))

    def run(action="clean", confirm=None, ok=True, exclusive=True):
        cmd = [
            "cleanup-" + ("execute" if confirm else "preview"),
            "--object",
            str(folder),
            "--execution",
            str(proof),
            "--action",
            action,
        ]
        if confirm:
            cmd += ["--confirm", confirm]
            if exclusive:
                cmd += ["--exclusive"]
        rc = jq_sync.main(cmd)
        result = json.loads(capsys.readouterr().out)
        assert rc == int(not ok), result
        return result

    return SimpleNamespace(**locals())


@pytest.mark.real
def test_clean(completed):
    c = completed
    approval = c.run()["confirm"]
    assert not c.calls
    c.run(confirm=approval, exclusive=False, ok=False)
    c.run(confirm="0" * 64, ok=False)
    assert not c.calls
    assert c.run(confirm=approval)["status"] == "purged"
    assert c.calls == ["trash", "purge"] and len(c.checks) >= 3
    assert c.run(confirm=approval)["status"] == "purged"
    assert c.calls == ["trash", "purge"]


@pytest.mark.real
def test_lost_trash_reply_and_restore(completed):
    c = completed
    c.store.loss = "trash"
    approval = c.run("trash")["confirm"]
    c.run("trash", approval, ok=False)
    assert c.run("trash")["status"] == "pending"
    assert c.run("trash", approval)["status"] == "isolated"
    c.run("clean", approval, ok=False)
    restore = c.run("restore")["confirm"]
    assert c.run("restore", restore)["status"] == "restored"
    assert c.calls == ["trash", "restore"]


@pytest.mark.real
def test_missing_purge_receipt(completed):
    c = completed
    c.store.loss = "purge"
    approval = c.run()["confirm"]
    c.run(confirm=approval, ok=False)
    c.run(confirm=approval, ok=False)
    assert c.calls == ["trash", "purge"]
    with pytest.raises(Exception, match="unresolved"):
        cleanup.recovery(c.folder, c.name, "detail", "code", slot=c.slot, token=c.token)


@pytest.mark.real
def test_replay(completed):
    c = completed
    c.run(confirm=c.run()["confirm"])
    recovery = cleanup.recovery(
        c.folder, c.name, "detail", "code", slot=c.slot, token=c.token
    )
    assert recovery("workspace", None) == c.content
    for workspace, live in [("other", None), ("workspace", c.content)]:
        with pytest.raises(Exception, match="conflict"):
            recovery(workspace, live)


@pytest.mark.real
def test_drift(completed):
    c = completed
    approval = c.run()["confirm"]
    c.store.result["file"]["ctime"] += 1
    c.run(confirm=approval, ok=False)
    c.store.result["file"]["ino"] += 1
    c.run(ok=False)
    assert c.calls == []


@pytest.mark.real
def test_purge_reply_missing_stays_pending(completed):
    c = completed
    c.store.loss = "purge"
    c.run(confirm=c.run()["confirm"], ok=False)
    assert c.run()["status"] == "pending"


@pytest.mark.real
def test_clean_export(completed, monkeypatch):
    from joinquant_sync import space
    from joinquant_sync.sync_pipeline import _research_remote_fingerprint

    c = completed
    name = "jq_auto_exports/archive_sync_" + 32 * "a" + ".json"
    bundle = dict(status="done", metadata=dict(backtest_id="opaque"))
    raw = json.dumps(bundle).encode()
    proof = fixed.read(c.proof)
    proof["history"]["facts"] = _research_remote_fingerprint(
        dict(bundle=bundle, attribution=c.content)
    )
    c.proof.write_text(json.dumps(proof))
    owner = dict(
        path=name,
        size=len(raw),
        sha256=backup.digest(raw),
        ino=22,
        dev=1,
        space=c.owner["space"],
        ctime=4,
    )
    space.keep_export(c.slot, c.folder, proof, owner, raw, c.content)
    c.version.update(size=len(raw), ino=22, ctime=4, sha256=owner["sha256"])
    original = c.store.request

    def request(path, *args):
        assert path == name
        answer = original(c.name, *args)
        if "name" in answer:
            answer["name"] = Path(name).name
        return answer

    c.store.request = request
    real = jq_sync.main
    monkeypatch.setattr(jq_sync, "main", lambda args: real([*args, "--export", name]))
    c.run(confirm=c.run()["confirm"])
    assert c.calls == ["trash", "purge"]
    assert not (space.root(c.slot, c.token) / "log").exists()


@pytest.mark.real
def test_pending_and_invalid_remote(completed, monkeypatch):
    from joinquant_sync import archive

    c = completed
    with archive.object_lock(c.slot):
        c.run(ok=False)
    state = c.slot / "state.json"
    state.write_text(json.dumps(dict(name=c.target, pending="other")))
    c.run(ok=False)
    state.write_text(json.dumps(dict(name=c.target, pending=None)))

    def missing(*args, **kwargs):
        raise ValueError("unavailable")

    monkeypatch.setattr(backup, "verify", missing)
    c.run(ok=False)
    assert not c.calls


@pytest.mark.real
def test_missing_terminal_stamp(completed):
    c = completed
    record = c.slot / (c.token + ".json")
    doc = fixed.read(record)
    doc.pop("seal")
    record.write_text(json.dumps(doc))
    c.run(ok=False)


@pytest.mark.real
def test_live_change_after_isolation(completed):
    c = completed

    def recheck():
        if c.calls:
            raise ValueError("changed history")

    c.store.recheck = recheck
    c.run(confirm=c.run()["confirm"], ok=False)
    assert c.calls == ["trash"]


@pytest.mark.real
def test_changed_mtime_pending(completed):
    c = completed
    c.store.loss = "trash"
    confirm = c.run()["confirm"]
    c.run(confirm=confirm, ok=False)
    c.store.result["file"]["mtime"] += 1
    c.run(confirm=confirm, ok=False)
    assert c.calls == ["trash"]


@pytest.mark.real
def test_pending_new_head(completed, monkeypatch):
    c = completed
    c.store.loss = "trash"
    key = c.run("trash")["confirm"]
    c.run("trash", key, ok=False)
    monkeypatch.setattr(
        backup, "verify", lambda *a, **kw: dict(c.verify(*a, **kw), commit="2" * 40)
    )
    assert c.run("trash", key)["status"] == "isolated"
    assert c.calls == ["trash"]


@pytest.mark.real
def test_permissions(tmp_path, monkeypatch):
    from joinquant_sync import trash_kernel

    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    real = trash_kernel.os.lstat
    name = "jq93" + "a" * 32 + ".jsonl"

    def denied(path, *args, **kwargs):
        if str(path) == str(tmp_path / name):
            raise PermissionError()
        return real(path, *args, **kwargs)

    monkeypatch.setattr(trash_kernel.os, "lstat", denied)
    with pytest.raises(PermissionError):
        trash_kernel.operate(name, "inspect", None)


@pytest.mark.real
def test_workspace_observation(tmp_path, monkeypatch):
    from joinquant_sync import trash_kernel

    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "unrelated").write_bytes(b"x")
    scan = trash_kernel.usage()
    assert scan["count"] == 1 and scan["bytes"] == 1
    assert scan["allocated"] is None or scan["allocated"] > 0


@pytest.mark.real
def test_reference_conflict(tmp_path, monkeypatch):
    from joinquant_sync import space, trial
    from unittest.mock import Mock

    frame = Mock()
    monkeypatch.setattr(cleanup, "workspace", lambda f: "workspace")
    store = space.ExclusiveFiles(frame)
    store.slot = tmp_path
    store.source = "jq_auto_exports/archive_sync_" + "1" * 32 + ".json"
    store.proof = dict(
        target="【测试】other",
        history=dict(account="acct", created_at="2020"),
        token="unique",
    )
    history = [
        dict(created_at="2021", date_range="window", status="done", detail_url="other")
    ]
    fixed.evidence(
        tmp_path / "state.json",
        dict(history=history, pending=None, name=store.proof["target"]),
    )
    monkeypatch.setattr(trial.Trial, "listing", lambda *_: [])
    monkeypatch.setattr(trial.Trial, "account", lambda *a, **kw: 0)
    monkeypatch.setattr(fixed, "editor_row", lambda *_: None)
    monkeypatch.setattr(trial, "discover_active_simulations", lambda *_: [])
    monkeypatch.setattr(trial, "discover_history_targets", lambda *_: history)
    monkeypatch.setattr(trial, "read_backtest_source", lambda *_: ("unique", None))
    with pytest.raises(ValueError, match="another run"):
        store.recheck()
    monkeypatch.setattr(
        trial, "read_backtest_source", lambda *_: (Path(store.source).name, None)
    )
    with pytest.raises(ValueError, match="uses"):
        store.recheck()
    monkeypatch.setattr(
        trial,
        "discover_active_simulations",
        lambda *_: [dict(name=store.proof["target"])],
    )
    with pytest.raises(ValueError, match="active simulation"):
        store.recheck()


@pytest.mark.real
def test_observation_failure(completed, monkeypatch):
    c = completed
    c.store.measurement = {"before": None, "after": None}
    real = cleanup._record

    def write(path, value):
        if path.name.endswith("-usage.json"):
            raise OSError("usage not writable")
        real(path, value)

    monkeypatch.setattr(cleanup, "_record", write)
    key = c.run()["confirm"]
    assert c.run(confirm=key)["status"] == "purged"
    assert c.calls == ["trash", "purge"]


@pytest.mark.real
def test_ordinal_rotation(tmp_path):
    from joinquant_sync.sync_pipeline import select_execution

    row = dict(
        created_at="then",
        date_range="dates",
        name="test",
        aliases=["new"],
        detail_url="url=new",
        page_ordinal="4",
        status="done",
    )
    proof = dict(
        history=dict(created_at="then", date_range="dates"),
        receipt="url=old",
        target="test",
        ordinal="1",
    )
    actual = select_execution(
        [row], proof, "test", "url=old", fixed.LinkOwners(tmp_path), set(), set()
    )
    assert actual["page_ordinal"] == "1" and actual["detail_url"] == "url=new"
    assert row["page_ordinal"] == "4"


@pytest.mark.parametrize(
    "values, expected",
    [
        ([" 281M/2.0G "], "281M/2.0G"),
        (["12.5 MB / 2 GB"], "12.5 MB / 2 GB"),
        ([], None),
        (["1M/2G", "3M/2G"], None),
        (["unknown 1M/2G"], None),
    ],
)
def test_disk_usage_ignores_visible_memory(monkeypatch, values, expected):
    from unittest.mock import Mock
    from joinquant_sync import space

    monkeypatch.setattr(cleanup, "workspace", lambda frame: "workspace")
    frame = Mock()
    frame.locator.return_value.inner_text.return_value = "419M/1.0G"
    frame.locator.return_value.all_text_contents.return_value = values
    assert space.ExclusiveFiles(frame).quota_display() == expected
    frame.locator.assert_called_once_with("#show-disk-usage")


@pytest.mark.real
def test_batch_receipts_do_not_repeat_actions(completed,monkeypatch):
    from joinquant_sync import batch,space
    c=completed
    version="1"*40
    proof=fixed.read(c.proof)
    rel=backup.relative(c.folder)
    value=dict(execution=proof,exports=[])
    c.store.frame=object()
    c.store.quota_display=lambda:None
    monkeypatch.setattr(backup,"main_commit",lambda:version)
    monkeypatch.setattr(batch,"sealed",lambda folder,value:backup.inspect(folder))
    monkeypatch.setattr(batch.Window,"verify",lambda self,f,v:dict(c.verify(f),files={}))
    monkeypatch.setattr(cleanup,"workspace",lambda f:c.store.account)
    values=iter([8192,4096])
    monkeypatch.setattr(batch.research_cloud,"research_session",
        lambda frame,marker:nullcontext(lambda code:json.dumps(dict(allocated=next(values),neighbors="ok",remaining=0))))
    with batch.Window(c.profile,version,c.tmp_path/"report.json",[(rel,c.token,value)]) as window:
        report=space.clean_run(c.profile,c.folder,proof,[],version,authority=lambda:None,batch=window)
        assert not report["confirmed"]
        window.finish({rel:report})
    assert report["confirmed"] and window.stats["disk_walks"]==2
    assert space.completed_summary(c.profile,c.folder,value,report)==report
    assert c.calls==["trash","purge"] and len(c.checks)==1


@pytest.mark.real
def test_one_restore_for_entire_experiment(completed, monkeypatch):
    from joinquant_sync import space
    c = completed
    monkeypatch.setattr(backup, "main_commit", lambda:"1"*40)
    monkeypatch.setattr(backup, "verify", lambda f, **kw:dict(c.verify(f, **kw), files={}))
    def execute():
        return space.clean_run(c.profile, c.folder, fixed.read(c.proof), [], "1"*40, authority=lambda:None)
    c.store.measurement = dict(before=dict(allocated=8192,neighbors="same"),
                               after=dict(allocated=0,neighbors="same"))
    result = execute()
    value = dict(execution=fixed.read(c.proof),exports=[])
    assert result["confirmed"]
    assert space.completed_summary(c.profile,c.folder,value,result)==result
    with pytest.raises(ValueError):
        space.completed_summary(c.profile,c.folder,value,dict(result,files=[]))
    assert c.calls == ["trash", "purge"] and len(c.checks) == 1
    assert result["files"][0]["status"] == "purged"
    execute()
    assert len(c.checks) == 1 and c.calls == ["trash", "purge"]
    c.store.result = dict(location="source", file=c.version)
    with pytest.raises(ValueError):
        execute()
    assert c.calls == ["trash", "purge"]


@pytest.mark.real
@pytest.mark.parametrize("failure", ["changed", "interrupted", "unknown", "unlisted"])
def test_frozen_cleanup_honors_inventory_and_recovery(completed, monkeypatch, failure):
    from joinquant_sync import space
    c = completed
    commit = "1"*40
    monkeypatch.setattr(backup, "verify", lambda f, **kw:dict(c.verify(f, **kw), files={}))
    monkeypatch.setattr(backup, "main_commit", lambda:commit)
    def run():
        return space.clean_run(c.profile, c.folder, fixed.read(c.proof), [], commit, authority=lambda:None)
    if failure == "changed":
        monkeypatch.setattr(backup, "main_commit", lambda:"2"*40)
    elif failure == "unlisted":
        (c.folder/"exports").mkdir()
        (c.folder/"exports"/"stray").touch()
    else:
        c.store.loss = "trash" if failure == "interrupted" else "purge"
    with pytest.raises((ValueError, TimeoutError)):
        run()
    if failure == "interrupted":
        assert c.calls == ["trash"]
        c.store.loss = None
        assert run()["files"][0]["status"] == "purged"
        assert c.calls == ["trash", "purge"] and len(c.checks)==2
    elif failure == "unknown":
        with pytest.raises(ValueError, match="unconfirmed purge"):
            run()
        assert c.calls == ["trash", "purge"]
    else:
        assert not c.calls


def test_reuse_across_imports_and_reject_changed_log(monkeypatch):
    from joinquant_sync import shared_log
    from scripts.joinquant_sync import shared_log as other, run_cache
    def rebuild(*args):
        return {"orders":[1]}
    monkeypatch.setattr(shared_log, "_restore_daily", rebuild)
    payload = b'{"audit_token":"only","run_type":"full_backtest"}'
    with run_cache.one_run("only") as stats:
        shared_log.restore_daily(payload)["orders"].clear()
        assert other.restore_daily(payload)["orders"] == [1]
        with pytest.raises(ValueError, match="changed"):
            other.restore_daily(payload+b" ")
        assert stats["count"] == stats["hits"] == 1


@pytest.mark.real
@pytest.mark.parametrize("stage", ["trash","purge"])
def test_before_action_disconnect_and_new_commit(completed, monkeypatch, stage):
    from joinquant_sync import space
    c = completed
    head = "1"*40
    monkeypatch.setattr(backup, "main_commit", lambda:head)
    monkeypatch.setattr(backup, "verify", lambda f, **kw:dict(c.verify(f, **kw), files={},commit=head))
    original = c.store.request
    def request(source, action, expected=None):
        if action == stage:
            raise TimeoutError()
        return original(source, action, expected)
    c.store.request = request
    def run():
        return space.clean_run(c.profile,c.folder,fixed.read(c.proof),[],head,authority=lambda:None)
    with pytest.raises(TimeoutError):
        run()
    head = "2"*40
    c.store.request = original
    assert run()["files"][0]["status"] == "purged"
    assert c.calls == ["trash","purge"]
    assert len(c.checks)==2


@pytest.mark.real
def test_whole_set_and_authority_loss(completed, monkeypatch):
    from joinquant_sync import space, publication
    from joinquant_sync.sync_pipeline import _research_remote_fingerprint
    c = completed
    proof = fixed.read(c.proof)
    bundle = dict(status="done", metadata=dict(backtest_id="opaque"))
    proof["history"]["facts"] = _research_remote_fingerprint(dict(bundle=bundle, attribution=c.content))
    raw = json.dumps(bundle).encode()
    sources = [c.name]
    states = {c.name:c.store.result}
    for n in range(2):
        name = "jq_auto_exports/archive_sync_"+str(n)*32+".json"
        owner = dict(path=name,size=len(raw),sha256=backup.digest(raw),ino=25+n,
                     dev=1,space=c.owner["space"],ctime=4,mtime=2,allocated=4096)
        space.keep_export(c.slot,c.folder,proof,owner,raw,c.content)
        states[name] = dict(location="source",file=owner)
        sources.append(name)
    job = SimpleNamespace(out=c.tmp_path)
    fixed.evidence(job.out/"sync-start.json",dict(token=c.token))
    fixed.evidence(job.out/"research.json",dict(export=sources[1],export_owner=dict(path=sources[1])))
    fixed.evidence(c.slot/(c.token+".sync.json"),dict(folder=str(c.folder),
                   owned_exports=sources[2:],proof=fixed.fingerprint(proof)))
    exports = publication.sync(job,c.profile,proof,c.tmp_path,c.folder,c.slot)
    assert exports == sources[1:]
    current = "1"*40
    granted = True
    monkeypatch.setattr(backup,"main_commit",lambda:current)
    def verify(folder, exports):
        assert [x["path"] for x in exports] == sources[1:]
        return dict(c.verify(folder), files={space.export_copy(k):dict(
                    sha256=backup.digest((folder/space.export_copy(k)).read_bytes()),size=1)
                    for k in sources[1:]})
    monkeypatch.setattr(backup,"verify",verify)
    def request(source, op, expected=None):
        nonlocal granted
        if op != "inspect":
            assert states[source] == expected
            c.calls.append((source,op))
            states[source] = dict(location="missing") if op=="purge" else dict(
                location="trash",file=expected["file"],name=Path(source).name,info=dict(ino=4))
            if len(c.calls)==2:
                granted = False
        return states[source]
    c.store.request = request
    def authority():
        if not granted:
            raise ValueError("revoked")
    def clean():
        return space.clean_run(c.profile,c.folder,proof,exports,current,authority=authority)
    with pytest.raises(ValueError, match="revoked"):
        clean()
    assert len(c.calls)==2
    granted = True
    assert not clean()["confirmed"]
    assert c.calls == [(source,op) for source in sources for op in ("trash","purge")]
    assert len(c.checks)==2


@pytest.mark.real
def test_resync_preserves_first_export_set(completed, monkeypatch):
    from joinquant_sync import space, sync_pipeline as pipeline
    c = completed
    proof = fixed.read(c.proof)
    bundle = dict(status="done", metadata=dict(backtest_id="opaque"))
    proof["history"]["facts"] = pipeline._research_remote_fingerprint(dict(bundle=bundle, attribution=c.content))
    proof["experiment"] = "bound"
    fixed.atomic_save(c.proof,proof)
    names = []
    def fetch(*args):
        raw = json.dumps(bundle).encode()
        name = "jq_auto_exports/archive_sync_"+str(len(names))*32+".json"
        names.append(name)
        owner = dict(path=name,size=len(raw),sha256=backup.digest(raw),ino=25+len(names),
                     dev=1,space=c.owner["space"],ctime=4,mtime=2,allocated=4096)
        args[-1].append(dict(export_owner=owner,raw=raw,attribution=c.content))
        return dict(status="unchanged",strategy_id="strategy-009",backtest_id=c.folder.name)
    monkeypatch.setattr(pipeline,"_sync_backtest",fetch)
    for first in (True,False,False):
        pipeline.sync_selected_backtest(None,c.tmp_path,c.target,"1",execution=c.proof,
                    slot_profile=c.profile,initial_experiment=first)
        assert space.owned_exports(c.slot,c.folder,proof)==names[:1]
        assert fixed.read(c.slot/(c.token+".sync.json"))["owned_exports"]==names[:1]
    assert len(list((c.slot/"resync"/c.token).rglob("owner.json")))==2


@pytest.mark.real
@pytest.mark.parametrize("change", ["none","changed","duplicate","occupied","second backup","rotate","conflict","old","reference","cross","timeout","lost lock","slow","partial","blank","fresh","disk","queue","queue-use","broken","pagination",
                                     "resume-first","resume-legacy","resume-split","resume-info","resume-missing","resume-no-segment","resume-no-both",
                                     "resume-binding","resume-neighbor","resume-byte","resume-block","resume-three","resume-purge-byte","resume-ack","resume-ack-lost","unused","unused-duplicate","unused-blank","unused-changed","account-late",
                                     "account-missing","account-blank","account-wrong","account-many",
                                     "account-redirect","account-expired"])
def test_same_slot_batch_before_first_move(completed, monkeypatch, change, capsys):
    from io import StringIO
    from unittest.mock import patch
    from unittest.mock import Mock
    from joinquant_sync import batch, pending, trial, space, archive
    from scripts.research import deployment
    c = completed
    monkeypatch.chdir(c.tmp_path)
    runs, values, history, files = {}, {}, [], {}
    profile = c.profile
    version = "1"*40
    reads, changes, restores = [], [], []
    page = Mock()
    page.context.new_page.return_value = page
    monkeypatch.setattr(cleanup, "workspace", lambda frame:"workspace")
    store = space.ExclusiveFiles(SimpleNamespace(page=page))
    monkeypatch.setattr(cleanup, "connect", lambda *_:nullcontext(store))
    if change not in ("slow","disk","queue","queue-use"):
        monkeypatch.setattr(batch.Window, "kernel", lambda self:nullcontext(None))
    monkeypatch.setattr(batch.Window, "measure", lambda self:dict(
        neighbors="fixed", allocated=sum(4096 for v in files.values() if v["location"]!="missing"),
        remaining=sum(v["location"]!="missing" for v in files.values())))
    resumed = change.startswith("resume-")
    stop = {"resume-first":1, "resume-split":1, "resume-legacy":1, "resume-three":2, "resume-purge-byte":2, "resume-ack":2, "resume-ack-lost":2}.get(change,3)
    if resumed:
        def measure(window):
            entries = [v[k] for v in files.values() for k in ("file","info") if k in v]
            # The idle gap is deliberately unrelated to either measured operation.
            idle = 100000 if window.previous else 0
            return dict(neighbors="fixed", count=99+len(entries), remaining=len(entries),
                        allocated=65351680+sum(v["allocated"] for v in entries)-idle,
                        bytes=65193506+sum(v["size"] for v in entries)-idle)
        monkeypatch.setattr(batch.Window,"measure",measure)
    for i, letter in enumerate("e" if resumed else "de",1):
        token = "jq93"+letter*32
        name = token+".jsonl"
        folder = c.folder.parent/str(int(token[4:],16))
        folder.mkdir(exist_ok=True)
        rel = backup.relative(folder)
        runs[rel] = {}
        info = dict(c.info, object=rel, source=name)
        owner = dict(c.owner, token=token, path=name, file=dict(c.owner["file"], ino=122+i))
        ver = dict(c.version, ino=122+i)
        if resumed:
            info.update(bytes=87059)
            ver.update(size=87059,allocated=90112)
        files[name] = dict(location="source",file=ver)
        fixed.evidence(c.slot/(token+".json"),dict(fixed.read(c.slot/(c.token+".json")),
            archive=info,ownership=owner,seal={k:ver[k] for k in ("dev","ino","size","ctime")}))
        fixed.evidence(c.slot/(token+".submit.json"),dict(owner=fixed.fingerprint(owner),slot=c.slot.name))
        row = dict(created_at=letter,name=c.target,page_ordinal=str(i),status="done",
                   aliases=[letter,"src"+letter],source_id="src"+letter,date_range="day",detail_url=letter)
        history.append(row)
        proof = dict(fixed.read(c.proof),token=token,receipt=letter,ordinal=str(i),
                     history=dict(account=c.account,created_at=letter,date_range="day"))
        values[token] = dict(execution=proof,archive=dict(archive=info),exports=[],files={})
        if resumed or change in ("old","reference","rotate","slow"):
            import gzip
            from joinquant_sync.sync_pipeline import _research_remote_fingerprint
            proof["history"]["facts"] = _research_remote_fingerprint(dict(bundle={},attribution=b""))
            (folder/"exports").mkdir()
            for n in range(3 if change=="old" else 2):
                path = "jq_auto_exports/archive_sync_"+letter*31+str(n)+".json"
                raw = b"{}"
                extra = dict(dev=1,ino=200+i*10+n,path=path,space=c.owner["space"],ctime=1,
                             size=len(raw),sha256=backup.digest(raw))
                journal = space.root(c.slot,token)/Path(path).name
                journal.mkdir(parents=True)
                fixed.evidence(journal/"owner.json",dict(owner=extra,history="bound"))
                (folder/space.export_copy(path)).write_bytes(gzip.compress(raw))
                values[token]["exports"].append(path)
                files[path] = dict(location="source",file=dict(extra,allocated=45056 if resumed else 4096,mtime=2))
    fixed.atomic_save(c.slot/"state.json",dict(pending=None,name=c.target,history=history))
    plan = dict(head=version,branch="test",exclusive=list(values),until=10**11, public={
        value["archive"]["archive"]["object"]:dict(account=c.account,token=token,
            receipt=fixed.fingerprint(value)) for token,value in values.items()})
    pending.directory(profile).mkdir(parents=True)
    fixed.evidence(pending.directory(profile)/(version+".json"),dict(plan=plan,confirm=fixed.fingerprint(plan)))
    monkeypatch.setattr(pending,"merged",lambda *a:(version,version,version,"test",runs))
    monkeypatch.setattr(pending,"receipt",lambda p,t:values[t])
    monkeypatch.setattr(pending,"check_files",lambda *a:None)
    monkeypatch.setattr(backup,"main_commit",lambda:version)
    monkeypatch.setattr(batch,"sealed",lambda folder,value:(value["archive"]["archive"],b"",[]))
    def verify(window,folder,value):
        restores.append(folder)
        if len(restores)==2 and change=="second backup":
            raise ValueError("second backup")
        return dict(value["archive"]["archive"],status="verified",repository=backup.REMOTE,
                    commit=version,files={})
    monkeypatch.setattr(batch.Window,"verify",verify)
    credit_checks, headers = [], []
    def account(*a,**kw):
        credit_checks.append(1)
        if change=="account-late" and kw.get("quick"):
            raise ValueError("account_not_verified")
        return 0
    monkeypatch.setattr(trial.Trial,"account",account)
    lists = []
    monkeypatch.setattr(trial.Trial,"listing",lambda *a:lists.append("read") or [])
    monkeypatch.setattr(fixed,"editor_row",lambda *a:None)
    if change in ("partial","blank","fresh","broken","pagination") or change.startswith(("unused","account-")):
        def simulations(script):
            rows = [dict(name="other",page_space_id=str(i),status="2",
                         detail_url="/algorithm/live/index?backtestId="+str(i)) for i in (1,2)]
            if change.startswith("unused"):
                for row in rows:
                    row["status"]="1"
                space_id = {"unused-duplicate":"1","unused-blank":""}.get(change,"3")
                label = "" if change=="unused-changed" and reads else "您尚未使用的模拟位"
                rows.append(dict(name="",page_space_id=space_id,status="nulltrade",detail_url="",empty_label=label))
            if change=="blank":
                return []
            return rows[:1] if reads and change=="partial" else rows
        def locate(selector):
            element = Mock()
            element.evaluate_all.side_effect = simulations
            if selector==".nav-user-header-name h3":
                def names():
                    headers.append(1)
                    if change=="account-redirect":
                        page.url="https://example.invalid/"
                    if change=="account-expired":
                        monkeypatch.setattr(batch.time,"monotonic",lambda:10**11)
                    if change=="account-late" and len(headers)==1:
                        return [""]
                    return {"account-missing":[], "account-blank":["  "], "account-wrong":["other"],
                            "account-many":["account","account"]}.get(change,[" account "])
                element.all_text_contents.side_effect = names
            elif "li.next" in selector:
                element.count.return_value = int(change=="pagination" and bool(reads))
            elif change=="broken" and reads and "data-backtestspaceid" in selector:
                element.evaluate_all.side_effect = lambda script: simulations(script)+[dict(page_space_id="3")]
            return element
        page.locator.side_effect = locate
        page.goto.side_effect = lambda url,**kw:setattr(page,"url",url)
    else:
        monkeypatch.setattr(trial,"discover_active_simulations",lambda *a,**kw:
                            [dict(name=c.target)] if change=="occupied" and reads else [])
    def listing(*a,**kw):
        rows = [dict(row) for row in history]
        if reads and change=="changed":
            rows[1]["status"]="running"
        if change=="duplicate":
            rows[1]["source_id"]=rows[0]["source_id"]
        if reads and change=="rotate":
            for r in rows:
                r.update(detail_url=r["detail_url"]+"new", aliases=[r["source_id"],r["detail_url"]+"new"])
        if reads and change=="conflict":
            rows[1]["aliases"]=["srcd"]
        if reads and change=="lost lock":
            store.batch.lock_id = 0
        if reads and change=="timeout":
            monkeypatch.setattr(batch.time,"monotonic",lambda:10**11)
        return rows
    monkeypatch.setattr(trial,"discover_history_targets",listing)
    page.url = "https://www.joinquant.com/algorithm/backtest/list?algorithmId=1"
    def source(script, args):
        reads.append(args["url"].split("=")[-1])
        code = "jq93"+reads[-1][-1]*32
        if change=="reference":
            code += next(reversed(values.values()))["exports"][-1]
        if change=="cross":
            code += "jq93"+"e"*32
        return dict(ok=True,value=dict(data=dict(source=code)))
    page.evaluate.side_effect=source
    monkeypatch.setattr(trial,"read_backtest_source",lambda p,url:("jq93"+url*32,None))
    def match(proof,row,code):
        assert proof["token"]==code
    monkeypatch.setattr(deployment,"archive_target",match)
    def request(path,action,expected=None):
        with pytest.raises(archive.ObjectLocked), archive.object_lock(c.slot):
            pass
        if action!="inspect":
            if change in ("resume-three","resume-split"):
                first = 1 if change=="resume-split" else 2
                assert len(restores)==(1 if len(changes)<first else 2 if len(changes)==first else 3)
            else:
                assert len(restores)==(1 if resumed and len(changes)<stop else 2)
            changes.append(action)
            assert files[path]==expected
            files[path]=(dict(location="trash",file=dict(expected["file"],ctime=3),
                              info=dict(ino=9,size=131,allocated=4096),name=Path(path).name) if action=="trash" else dict(location="missing"))
        return files[path]
    if change in ("slow","disk","queue","queue-use"):
        calls = []
        marker = pending.directory(profile)/"result-9.kernel"
        if change=="disk":
            original_save = fixed.atomic_save
            def save(path,value):
                original_save(path,value)
                if path==marker and value["owned"]=="":
                    monkeypatch.setattr(batch.time,"monotonic",lambda:10**11)
            monkeypatch.setattr(fixed,"atomic_save",save)
        store.frame.url = "https://www.joinquant.com/user/test/tree"
        def execute(script, arg):
            calls.append(arg)
            if change=="queue" and arg["lifecycle"]=="start":
                return dict(ok=False,unsent=True,error="research execution timeout")
            if arg["lifecycle"]=="start":
                return dict(ok=True,kernel="owned")
            if arg["lifecycle"]=="stop":
                return dict(ok=True,status=204)
            monkeypatch.setattr(batch.time,"monotonic",lambda:10**11)
            return dict(ok=True,stdout=json.dumps(files[c.name]))
        store.frame.evaluate = execute
    else:
        store.request=request
    args=["backtest","cleanup-pending","--pr","9","--resume"]
    if resumed:
        old = space.transition
        def interrupt(*args):
            result = old(*args)
            if len(changes)==stop and result["status"]==("purged" if stop==2 else "isolated"):
                raise RuntimeError("interrupted after operation")
            return result
        monkeypatch.setattr(space,"transition",interrupt)
        assert jq_sync.main(args)==2 and changes==["trash","purge","trash"][:stop]
        path = pending.directory(profile)/"result-9.json"
        interrupted = fixed.read(path)
        renewal = [*args[:-1],"--renew-until",str(plan["until"])]
        def renew(previous=None):
            assert jq_sync.main(renewal)==0
            code = json.loads(capsys.readouterr().out.splitlines()[-1])["confirm"]
            if previous:
                assert jq_sync.main([*renewal,"--confirm",previous])==2
            assert jq_sync.main([*renewal,"--confirm",code])==0
            return code

        def replay(event):
            before = list(changes)
            monkeypatch.setattr("sys.stdin",StringIO(json.dumps(dict(pr=9))))
            with patch.object(fixed,"atomic_save",wraps=fixed.atomic_save) as writes:
                rc = jq_sync.main([*args[:2],"--event","--resume"] if event else args)
                assert (writes.call_count,changes) == (0,before)
                return rc
        if change in ("resume-info","resume-first"):
            monkeypatch.setattr(space,"transition",old)
        if change=="resume-first":
            held = path.rename(path.with_suffix(".held"))
            assert replay(True)==2
            assert replay(False)==2
            held.rename(path)
        if change in ("resume-info","resume-first"):
            assert replay(change=="resume-info")==2
        original = interrupted["attempts"][0]["capacity"]
        if change=="resume-info":
            # Existing interrupted attempts predate the explicit isolation stamp.
            original.pop("isolated")
            fixed.atomic_save(path, interrupted)
        if change=="resume-legacy":
            del interrupted["attempts"][0]["capacity"]
            fixed.atomic_save(path, interrupted)
        if change in ("resume-split","resume-three"):
            previous = renew()
        if change=="resume-split":
            stop=2
            assert jq_sync.main(args)==2 and changes==["trash","purge"]
            second = fixed.read(path)["attempts"][1]
            assert second["capacity"]["before"]["allocated"]-second["capacity"]["after"]["allocated"]==94208
        if change=="resume-three":
            stop=3
            assert jq_sync.main(args)==2 and changes==["trash","purge","trash"]
            second = fixed.read(path)["attempts"][1]
            assert second["capacity"]["purged"]=={}
            assert second["capacity"]["after"]["allocated"]-second["capacity"]["before"]["allocated"]==4096
        monkeypatch.setattr(space,"transition",old)
        if change in ("resume-ack","resume-ack-lost"):
            journal = space.root(c.slot,token)/"log"
            (journal/"purge-receipt.json").rename(journal/"held.json")
        if change not in ("resume-info","resume-first","resume-legacy","resume-split","resume-three","resume-ack"):
            report = fixed.read(path)
            segment = report["attempts"][0]["capacity"]
            if change in ("resume-missing","resume-no-both"):
                journal = space.root(c.slot,token)/Path(values[token]["exports"][0]).name
                (journal/"trash-receipt.json").rename(journal/"held.json")
            if change in ("resume-no-segment","resume-no-both","resume-ack-lost"):
                del report["attempts"][0]["capacity"]
            elif change=="resume-binding":
                segment["binding"]="changed"
            elif change=="resume-neighbor":
                segment["after"]["neighbors"]="changed"
            elif change in ("resume-byte","resume-purge-byte","resume-block"):
                segment["after"]["allocated" if change=="resume-block" else "bytes"]+=1
            fixed.atomic_save(path,report)
            renew()
            assert jq_sync.main(args)==2 and changes==["trash","purge","trash"][:stop]
            return
        if change in ("resume-split","resume-three"):
            assert replay(True)==2
            renew(previous)
        else:
            renew()
        assert jq_sync.main(args)==0
        assert changes==["trash","purge"]*3
        assert replay(True)==0
        report = fixed.read(path)
        if change in ("resume-three","resume-split"):
            parts = next(iter(report["runs"].values()))["capacity"]["segments"]
            assert len(parts)==3 and parts[:2]==[original,second["capacity"]]
            assert parts[0]["before"]["allocated"]-parts[0]["after"]["allocated"]==(90112 if change=="resume-three" else -4096)
            return
        if change=="resume-ack":
            assert (journal/"purge-receipt.json").is_file()
            return
        if stop==1:
            assert original["purged"]=={} and original["isolated"]
            assert ("resumed" in report["metrics"]["capacity"]) == (change=="resume-first")
            return
        assert (original["before"]["allocated"],original["after"]["allocated"])==(65531904,65445888)
        assert report["attempts"][0]["capacity"]==original
        capacity = next(iter(report["runs"].values()))["capacity"]
        from copy import deepcopy
        first,last = capacity["segments"]
        assert first==original and last["before"]["allocated"]==first["after"]["allocated"]-100000
        source, = last["resumed"]
        for key in ("allocated","bytes","remaining","count"):
            for i in (0,1):
                altered = deepcopy(capacity)
                altered["segments"][i]["after"][key] += 1
                assert not batch.capacity_ok(altered)
        for key in ("neighbors","binding","stamp","info_allocated","missing","duplicate","masked"):
            altered = deepcopy(capacity)
            a,b = altered["segments"]
            if key=="neighbors":
                a["after"]["neighbors"]="other"
            elif key=="binding":
                b["binding"]="other"
            elif key=="missing":
                del altered["receipts"][source]
            elif key=="duplicate":
                b["purged"].update(a["purged"])
            elif key=="masked":
                a["after"]["allocated"]+=1
                b["after"]["allocated"]-=1
            else:
                altered["receipts"][source][key]=None
            assert not batch.capacity_ok(altered)
        # Re-reading a completed result must bind the saved stamp to the verified receipts.
        capacity["receipts"][source]["stamp"] = last["resumed"][source] = "changed"
        fixed.atomic_save(path,report)
        assert jq_sync.main(args)==2 and len(changes)==6
        return
    rc = jq_sync.main(args)
    if change in ("none","old","rotate","fresh","unused","account-late"):
        assert rc==0
        if change=="account-late":
            assert len(credit_checks)==1 and len(headers)==1+len(files)*3
            assert page.wait_for_function.call_count==1
            assert page.goto.call_args.kwargs["timeout"]==30000
            assert 0 < page.wait_for_function.call_args.kwargs["timeout"] <= 1000
        assert lists==["read"]
        metrics=fixed.read(pending.directory(profile)/"result-9.json")["metrics"]
        assert metrics["histories"]==1 and metrics["source_reads"]==2
        assert reads==["srcd","srce"] and changes==["trash","purge"]*len(files)
    else:
        assert rc==2 and not changes
        if change.startswith("account-"):
            assert len(credit_checks)==1 and headers
            assert page.wait_for_function.call_count==int(change in ("account-missing","account-blank"))
        if change=="queue":
            assert len(calls)==1 and fixed.read(marker)["owned"] is None
            assert calls[0]["deadline"]>0
        if change=="queue-use":
            assert [arg["lifecycle"] for arg in calls]==["start","use","stop"]
            assert calls[0]["deadline"]==calls[1]["deadline"] and "deadline" not in calls[2]
        if change=="disk":
            assert not calls and fixed.read(marker)["owned"] is None
        if change=="slow":
            assert [arg["lifecycle"] for arg in calls]==["start","use","stop"]
            assert 0 < calls[1]["timeout"] <= 120000
            assert not restores
