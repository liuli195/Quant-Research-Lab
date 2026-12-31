"""Offline checks of the bounded cleanup window and exact version reuse."""
from contextlib import contextmanager
import json
from types import SimpleNamespace

import pytest
from joinquant_sync import backup, cleanup, space, trial, trash_kernel


def test_history_source_requires_fresh_proof(monkeypatch):
    from joinquant_sync.batch import Sources
    reads = []
    url = "https://www.joinquant.com/algorithm/backtest/source?backtestId=abc"
    row = dict(detail_url="detail",aliases=["abc"],created_at="today")
    def read(page, detail):
        reads.append(detail)
        return "example",SimpleNamespace(request=SimpleNamespace(method="GET"),url=url,
                                           headers={"etag":'"strong"'})
    monkeypatch.setattr(trial,"read_backtest_source",read)
    response = SimpleNamespace(status=304,headers={"etag":'"strong"'},url=url,
                               dispose=lambda:None)
    def get(target,**kwargs):
        assert kwargs["headers"]["If-None-Match"]=='"strong"' and not kwargs["max_redirects"]
        return response
    page = SimpleNamespace(request=SimpleNamespace(get=get))
    cache = Sources({})
    assert cache.read(page,"slot",row)==cache.read(page,"slot",row)=="example"
    assert reads==["detail"]
    response.headers["etag"]='W/"strong"'
    with pytest.raises(ValueError):
        cache.read(page,"slot",row)
    assert Sources({}).read(page,"slot",row)=="example"
    assert len(reads)==2


def test_unknown_version_reads_again(monkeypatch):
    from joinquant_sync.batch import Sources
    codes = iter(["original","original","changed"])
    monkeypatch.setattr(trial,"read_backtest_source",lambda *a:(next(codes),None))
    row = dict(detail_url="link",created_at="time",aliases=[])
    cache = Sources({})
    assert cache.read(None,"slot",row)==cache.read(None,"slot",row)
    with pytest.raises(ValueError):
        cache.read(None,"slot",row)


def test_capacity_skips_only_approved_names(tmp_path,monkeypatch):
    monkeypatch.setenv("USERPROFILE",str(tmp_path))
    monkeypatch.setenv("HOME",str(tmp_path))
    (tmp_path/"jq_auto_exports").mkdir()
    files = ["a.jsonl","jq_auto_exports/b.json"]
    for name in files:
        (tmp_path/name).write_bytes(b"data")
    first = trash_kernel.usage(files)
    (tmp_path/files[0]).rename(tmp_path/(files[1]+".extra"))
    assert trash_kernel.usage(files)["neighbors"]!=first["neighbors"]
    (tmp_path/(files[1]+".extra")).unlink()
    assert trash_kernel.usage(files)["neighbors"]==first["neighbors"]


def test_kernel_owned_for_one_window(monkeypatch):
    from joinquant_sync.research_cloud import research_session
    calls=[]
    class Frame:
        url="https://www.joinquant.com/user/test/tree"
        def evaluate(self,script,args):
            calls.append(args)
            return dict(ok=True,kernel="owned",stdout="done",status=204)
    frame=Frame()
    with pytest.raises(TimeoutError):
        with research_session(frame) as execute:
            assert execute("one")=="done"
            assert execute("two")=="done"
            raise TimeoutError()
    assert [a.get("lifecycle") for a in calls]==["start","use","use","stop"]
    assert all(a.get("owned")=="owned" for a in calls[1:])


def test_one_backup_checkout_and_frozen_bytes(tmp_path,monkeypatch):
    import subprocess
    from joinquant_sync import batch
    repo=tmp_path/"repo"
    repo.mkdir()
    def git(*args):
        return subprocess.run(["git",*args],cwd=repo,capture_output=True,check=True,text=True).stdout.strip()
    git("init","-b","main")
    (repo/".gitattributes").write_text("* -text\n")
    folders=[]
    for i in (1,2):
        folder=repo/f"joinquant/strategies/strategy-100/backtests/{i}"
        folder.mkdir(parents=True)
        (folder/"manifest.json").write_bytes(b"{}")
        folders.append(folder)
    git("add",".")
    git("-c","user.name=test","-c","user.email=offline@example.org",
        "-c","commit.gpgsign=false","commit","-m","sample")
    monkeypatch.setattr(backup,"REMOTE",repo.as_uri())
    version=git("rev-parse","HEAD")
    with batch.Window(tmp_path/"profile",version,tmp_path/"record",[]) as scope:
        for folder in folders:
            value=dict(files={"manifest.json":backup.digest(b"{}")},archive=dict(archive=dict(
                object=backup.relative(folder))))
            assert scope.verify(folder,value)["commit"]==version
        assert scope.stats["checkouts"]==1
        (folders[-1]/"manifest.json").write_bytes(b"[]")
        with pytest.raises(ValueError):
            scope.verify(folders[-1],value)


def test_window_reuses_private_session_and_measures_batch(monkeypatch,tmp_path):
    from joinquant_sync import batch
    events=[]
    @contextmanager
    def connect(profile,account):
        events.append("open")
        yield SimpleNamespace(account="workspace",frame=object(),quota_display=lambda:None)
        events.append("closed")
    @contextmanager
    def kernel(frame,marker):
        events.append("start")
        values=iter([100,60])
        def execute(code):
            events.append("usage")
            return json.dumps(dict(allocated=next(values),neighbors="fixed",remaining=0))
        yield execute
        events.append("stop")
    monkeypatch.setattr(cleanup,"connect",connect)
    monkeypatch.setattr(batch.research_cloud,"research_session",kernel)
    monkeypatch.setattr(cleanup,"workspace",lambda frame:"workspace")
    selected=[(n,n,dict(execution=dict(token=n,history=dict(account="account")),exports=[]))
              for n in ("first","second")]
    with batch.Window(tmp_path,"version",tmp_path/"result.json",selected) as window:
        with window.connection("account") as first, window.connection("account") as second:
            assert first is second
        results={n:dict(files=[dict(source=n+".jsonl",allocated=20)]) for n,_,_ in selected}
        window.purged={n+".jsonl":20 for n,_,_ in selected}
        window.finish(results)
        assert all(r["confirmed"] for r in results.values())
    assert events==["open","start","usage","usage","stop","closed"]
    assert window.stats["stops"]==1 and window.stats["disk_walks"]==2
    with batch.Window(tmp_path,"version",tmp_path/"result.json",selected) as retry:
        with retry.connection("account"):
            assert retry.stats["disk_walks"]==1
    assert not batch.segment_ok(dict(before=dict(neighbors="x",allocated=90),
                                     after=dict(neighbors="y",allocated=50),purged={"x":40}))


def test_shutdown_failure_is_not_success(tmp_path,monkeypatch):
    from joinquant_sync import batch
    store=SimpleNamespace(frame=object(),account="account",quota_display=lambda:None)
    @contextmanager
    def kernel(frame,marker):
        yield lambda program: json.dumps(dict(allocated=100,neighbors="same"))
        raise TimeoutError("not closed")
    from contextlib import nullcontext
    monkeypatch.setattr(cleanup,"connect",lambda *args:nullcontext(store))
    monkeypatch.setattr(cleanup,"workspace",lambda f:store.account)
    monkeypatch.setattr(batch.research_cloud,"research_session",kernel)
    with pytest.raises(TimeoutError):
        with batch.Window(tmp_path,"head",tmp_path/"scope.json",[]) as window:
            with window.connection("account"):
                pass
    assert window.stats["starts"]==1 and window.stats["stops"]==0


def test_batch_conflicts_and_replaced_context(tmp_path,monkeypatch):
    from joinquant_sync.batch import Window
    value=dict(execution=dict(token="x",history=dict(account="account")),exports=[])
    with Window(tmp_path,"revision",tmp_path/"report",[("x","x",value)]) as window:
        with pytest.raises(ValueError,match="mixed accounts"):
            with window.connection("different"):
                pytest.fail("should not connect")
    with pytest.raises(ValueError,match="shared"):
        Window(tmp_path,"revision",tmp_path/"report",[("x","x",value),("y","y",value)])


def test_drift_after_first_history_check(tmp_path,monkeypatch):
    from unittest.mock import Mock
    from joinquant_sync import batch, fixed
    from scripts.research import deployment
    from joinquant_sync import sync_pipeline
    monkeypatch.setattr(cleanup,"workspace",lambda frame:"workspace")
    store = space.ExclusiveFiles(Mock())
    store.slot, store.source = tmp_path,"example.jsonl"
    store.proof=dict(token="example",target="sample",receipt="url",history=dict(created_at="a",account="a"))
    history=[dict(created_at="a",date_range="day",status="done",detail_url="url",aliases=[])]
    fixed.evidence(tmp_path/"state.json",dict(pending=None,name="sample",history=history))
    monkeypatch.setattr(trial.Trial,"account",lambda *args,**kw:0)
    monkeypatch.setattr(trial.Trial,"listing",lambda *a:[])
    monkeypatch.setattr(fixed,"editor_row",lambda *a:None)
    monkeypatch.setattr(trial,"discover_active_simulations",lambda *a:[])
    monkeypatch.setattr(trial,"discover_history_targets",lambda *a,**kw:history)
    monkeypatch.setattr(trial,"read_backtest_source",lambda *a:("code",None))
    monkeypatch.setattr(sync_pipeline,"select_execution",lambda *a:history[0])
    monkeypatch.setattr(deployment,"archive_target",lambda *a:None)
    with batch.Window(tmp_path,"version",tmp_path/"report",[]) as window:
        store.batch=window
        store.recheck()
        history.append(dict(history[0],created_at="b"))
        with pytest.raises(ValueError,match="changed"):
            store.recheck()
        assert window.stats["histories"]==2 and window.stats["rows"]==3


def test_use_only_fresh_listing():
    from unittest.mock import Mock
    from joinquant_sync import browser
    page = Mock(url=trial.LIST)
    page.locator.return_value.evaluate_all.return_value=[]
    with pytest.raises(browser.TargetDiscoveryError):
        browser.discover_history_targets(page,"missing",listed=True)
    page.goto.assert_not_called()
    with pytest.raises(browser.TargetDiscoveryError):
        browser.discover_history_targets(page,"missing")
    page.goto.assert_called_once()


def test_denied_kernel_close_and_timeout():
    from joinquant_sync.research_cloud import research_session,ResearchCloudError
    class Frame:
        url="https://www.joinquant.com/user/example/tree"
        def evaluate(self,script,args):
            if args["lifecycle"]=="start":
                return dict(ok=True,kernel="mine")
            if args["lifecycle"]=="use":
                return dict(ok=False,error="research execution timeout")
            return dict(ok=True,status=200)
    with pytest.raises(ResearchCloudError,match="stop"):
        with research_session(Frame()) as execute:
            with pytest.raises(ResearchCloudError,match="timeout"):
                execute("check")


def test_resumed_capacity_ignores_idle_interval():
    from joinquant_sync.batch import capacity_ok
    def segment(before,after,source):
        return dict(binding="batch",before=dict(allocated=before,neighbors="same"),
                    after=dict(allocated=after,remaining=0,neighbors="same"),purged={source:20})
    evidence=dict(expected={"one":20,"two":20},segments=[segment(1000,980,"one"),segment(200,180,"two")])
    assert capacity_ok(evidence)
    evidence["segments"][-1]["after"]["allocated"]=195
    assert not capacity_ok(evidence)
    evidence["segments"]=[segment(200,180,"two")]
    assert not capacity_ok(evidence)


def test_unresolved_kernel_blocks_next_window_and_preserves_timeout(tmp_path):
    from joinquant_sync import batch,research_cloud
    events=[]
    class Frame:
        url="https://www.joinquant.com/user/one/tree"
        closed=False
        def evaluate(self,script,args):
            action=args["lifecycle"]
            events.append(action)
            if action=="absent":
                assert args["owned"]=="original"
                return dict(ok=self.closed)
            if action=="start":
                return dict(ok=True,kernel="new" if self.closed else "original")
            if action=="use":
                return dict(ok=False,error="research execution timeout")
            return dict(ok=self.closed,status=204 if self.closed else 200)
    frame=Frame()
    def open_window():
        window=batch.Window(tmp_path,"version",tmp_path/"report.json",[])
        window.store=SimpleNamespace(frame=frame)
        return window
    first=open_window()
    with pytest.raises(research_cloud.ResearchCloudError):
        with first,first.kernel() as execute:
            execute("check")
    assert first.stats["timeout"] and first.stats["shutdown_error"]
    with pytest.raises(research_cloud.ResearchCloudError):
        with open_window().kernel():
            pytest.fail("unverified old session")
    assert events==["start","use","stop","absent"]
    frame.closed=True
    with open_window().kernel():
        pass
    assert events[-3:]==["absent","start","stop"]
