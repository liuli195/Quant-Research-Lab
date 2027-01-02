"""Only disposable file remotes, no production profile or network."""
import json
import shutil
import subprocess
import pytest

from test_m09_platform import archive_example
import jq_sync



def offline_remote(root,repo_root,monkeypatch,legacy=False,delayed=False):
    remote=root/"remote"
    rel="joinquant/strategies/strategy-002/backtests/1"
    folder=remote/rel
    folder.mkdir(parents=True)
    archive_example(repo_root,monkeypatch,folder,legacy=legacy,delayed=delayed)
    local=root/"copy"/rel
    shutil.copytree(folder,local)
    def git(*args):
        return subprocess.check_output(["git","-c","core.hooksPath=.git/disabled","-c","commit.gpgSign=false",
            "-c","user.email=test@example.invalid","-c","user.name=test",*args],cwd=remote)
    git("init","-b","main")
    shutil.copyfile(repo_root/".gitattributes",remote/".gitattributes")
    git("add",".")
    git("commit","-m","fixture")
    item=next((folder/"raw").glob("attribution-log-*.jsonl.gz"))
    assert git("show","HEAD:"+item.relative_to(remote).as_posix()).startswith(b"version https://git-lfs")
    from joinquant_sync import backup
    monkeypatch.setattr(backup,"REMOTE",(remote/".git").as_uri())
    return local,git,remote


@pytest.mark.real
@pytest.mark.parametrize("legacy",[True,False])
@pytest.mark.extended_backup
def test_remote(repo_root,tmp_path,monkeypatch,capsys,legacy):
    local,git,remote=offline_remote(tmp_path,repo_root,monkeypatch,legacy)
    cmd=["backup-verify","--object",str(local)]
    assert jq_sync.main(cmd)==0
    evidence=json.loads(capsys.readouterr().out)
    assert evidence["commit"]==git("rev-parse","HEAD").decode().strip()
    assert evidence["bytes"]>0 and evidence["rows"]["results"]==2
    assert evidence["rows"]["orders"]==0
    assert ("audit_orders" in evidence["rows"]) != legacy
    if legacy:
        manifest=local/"manifest.json"
        original=manifest.read_bytes()
        manifest.write_bytes(original+b" ")
        assert jq_sync.main(cmd)!=0
        capsys.readouterr()
        manifest.write_bytes(original)
    else:
        git("rm","--cached","--",local.relative_to(tmp_path/"copy").as_posix()+"/code.py")
        git("commit","-m","missing file")
        assert jq_sync.main(cmd)!=0
        capsys.readouterr()
        git("add",".")
        git("commit","-m","restore file")
    # Remove the test remote's LFS store from view, leaving intact local bytes.
    (remote/".git/lfs").rename(remote/".git/unavailable")
    assert jq_sync.main(cmd)!=0
    assert json.loads(capsys.readouterr().out)["status"]=="blocked"
    assert (local/"manifest.json").is_file()
    remote.rename(tmp_path/"disconnected")
    assert jq_sync.main(cmd)!=0

@pytest.mark.real
@pytest.mark.parametrize("problem",["date","return"])
def test_missing_daily_return(repo_root,tmp_path,monkeypatch,problem):
    from joinquant_sync import backup
    folder=tmp_path/"joinquant/strategies/strategy-001/backtests/1"
    folder.mkdir(parents=True)
    archive_example(repo_root,monkeypatch,folder,legacy=True,missing_return=problem)
    with pytest.raises(ValueError):
        backup.inspect(folder)

@pytest.mark.real
def test_restore_then_reject_missing_code(repo_root, tmp_path, monkeypatch, capsys, direct_git):
    """Daily: restore the real archive and reject a changed incomplete backup."""
    local, git, _ = offline_remote(tmp_path, repo_root, monkeypatch)
    command = ["backup-verify", "--object", str(local)]
    assert jq_sync.main(command) == 0
    proof = json.loads(capsys.readouterr().out)
    assert proof["commit"] == git("rev-parse", "HEAD").decode().strip()
    assert proof["bytes"] > 0 and proof["rows"]["results"] == 2
    assert "audit_orders" in proof["rows"]
    git("rm", "--cached", "--", local.relative_to(tmp_path / "copy").as_posix() + "/code.py")
    git("commit", "-m", "missing code")
    assert jq_sync.main(command) != 0
    assert json.loads(capsys.readouterr().out)["status"] == "blocked"


@pytest.mark.real
@pytest.mark.extended_strategy
def test_cleanup(repo_root,tmp_path,monkeypatch,capsys,direct_git):
    from contextlib import nullcontext
    from types import SimpleNamespace as NS
    from joinquant_sync import backup, cleanup, sync_pipeline as pipeline, research_cloud as cloud
    local,git,remote=offline_remote(tmp_path,repo_root,monkeypatch)
    info,raw,_=backup.inspect(local)
    account="offline"
    class Store:
        calls=0
        content=raw
        references=[info["url"]]
        def inspect(self,source):
            assert source==info["source"]
            return dict(account=account,references=self.references,version="1",
                        sha256=backup.digest(self.content),size=len(self.content))
        def remove_exact(self,source,snapshot,token):
            assert self.inspect(source)==snapshot
            self.calls+=1
            self.content=b""
            raise TimeoutError
        def outcome(self,token):
            return "trash" if self.calls else None
    store=Store()
    monkeypatch.setattr(cleanup,"connect",lambda profile:nullcontext(store))
    import gzip
    text=gzip.decompress(next((local/"raw").glob("research-response-*.json.gz")).read_bytes()).decode()
    code=(local/"code.py").read_text(encoding="utf8")
    target=dict(page_ordinal="1",status="done",detail_url=info["url"],date_range="2025-12-29 2025-12-30")
    browser=dict(code=code,official_summary=b"day\n1\n2\n",normal_log=b"",normal_log_rows=0,normal_log_status="complete",source_raw=code.encode(),
                 normal_log_raw_pages=[dict(offset=0,response=dict(data=dict(logArr=[])))])
    local=tmp_path/"synced"/info["object"]
    local.parents[2].mkdir(parents=True)
    (local.parents[2]/"strategy_index.csv").write_text("strategy_id,name\nstrategy-002,offline\n")
    monkeypatch.setattr(pipeline,"fetch_strategy_default_code",lambda *a:dict(code=code,edit_url="offline",name="offline"))
    monkeypatch.setattr(pipeline,"discover_history_targets",lambda *a:[dict(target)])
    monkeypatch.setattr(pipeline,"fetch_backtest_browser_evidence",lambda *a:browser)
    monkeypatch.setattr(jq_sync,"open_authenticated_context",lambda *a,**k:nullcontext(NS(pages=[None])))
    reads=[]
    failure=[0]
    def evaluate(js,request):
        if js==cloud._EXECUTE_JS:
            return dict(ok=True)
        if request["path"]==info["source"]:
            assert not request["remove"]
            reads.append(request["path"])
            if not failure[0]:
                return dict(ok=True,content=raw.decode())
            if failure[0]==404:
                return dict(ok=False,status=404,message="No such file or directory: "+info["source"])
            return dict(ok=False,status=abs(failure[0]),error="404 not evidence")
        return dict(ok=True,content=text)
    monkeypatch.setattr(cloud,"_research_frame",lambda p:NS(url="https://example.invalid/user/offline/tree",evaluate=evaluate))
    command=["sync-backtest","--strategy","offline","--target","1","--repository",str(tmp_path/"synced")]
    assert jq_sync.main(command)==0,capsys.readouterr().out
    capsys.readouterr()
    reads.clear()
    info,raw,_=backup.inspect(local)
    shutil.copytree(local,remote/info["object"],dirs_exist_ok=True)
    git("add",".")
    git("commit","-m","first sync")
    proof=backup.verify(local)
    # Reuse the verified sample for the local conflict checks only.
    def invoke(mode,ok=True,*extra):
        status=jq_sync.main(["cleanup-"+mode,"--object",str(local),*extra])
        result=json.loads(capsys.readouterr().out)
        assert (status==0)==ok,result
        return result
    with monkeypatch.context() as patch:
        patch.setattr(backup, "verify", lambda folder: dict(proof))
        store.references=None
        assert invoke("preview",False)["reason"]=="no_exclusive_version_or_references"
        store.references=[info["url"]]
        store.references.append("active")
        invoke("preview",False)
        store.references.pop()
        plan=invoke("preview")
        assert not store.calls and plan["backup"]==proof
        invoke("execute",False,"--confirm","x")
        token=("--confirm",plan["confirm"])
        store.content=b"changed"
        invoke("execute",False,*token)
        store.content=raw
    git("commit","--allow-empty","-m","changed remote head")
    invoke("execute",False,*token)
    assert not store.calls
    # The renewed preview must reflect the new head before any removal.
    plan=invoke("preview")
    assert plan["backup"]["commit"] == git("rev-parse","HEAD").decode().strip()
    token=("--confirm",plan["confirm"])
    invoke("execute",False,*token)
    with monkeypatch.context() as patch:
        def interrupt(*args,**kwargs):
            args[1].write("{")
            raise OSError
        patch.setattr(cleanup.json,"dump",interrupt)
        invoke("execute",False,*token)
    assert not cleanup.paths(local)[1].exists()
    result=invoke("execute",True,*token)
    assert result["outcome"]=="trash" and not result["space_confirmed"]
    assert invoke("execute",True,*token)==result and store.calls==1
    receipt=cleanup.paths(local)[1]
    assert receipt.is_file()
    restore=cleanup.recovery(local,info["source"],info["url"],info["code"])
    assert restore(account,None)==raw
    with pytest.raises(Exception):
        restore(account,b"changed")
    with pytest.raises(Exception):
        restore("other",None)
    failure[0]=-404
    assert jq_sync.main(command)!=0
    failure[0]=404
    reads.clear()
    assert jq_sync.main(command)==0,capsys.readouterr().out
    assert len(reads)==2
    failure[0]=403
    assert jq_sync.main(command)!=0
    failure[0]=404
    receipt.write_text("{}",encoding="utf8")
    assert jq_sync.main(command)!=0
    with pytest.raises(Exception):
        cleanup.recovery(local,info["source"],info["url"],info["code"])
    assert backup.inspect(local)[1]==raw

def test_uncertain_missing():
    from types import SimpleNamespace
    from joinquant_sync import research_cloud as cloud
    for message in ("not found","No such file or directory: another.jsonl"):
        frame=SimpleNamespace(evaluate=lambda *_:dict(ok=False,status=404,message=message))
        with pytest.raises(cloud.ResearchCloudError) as exc:
            cloud._read_research_file(frame,"original.jsonl",remove=False)
        assert not isinstance(exc.value,cloud.ResearchFileMissing)

@pytest.mark.real
@pytest.mark.extended_backup
def test_delayed_backup(repo_root,tmp_path,monkeypatch,capsys):
    local,_,_=offline_remote(tmp_path,repo_root,monkeypatch,delayed=True)
    assert jq_sync.main(["backup-verify","--object",str(local)])==0
    rows=json.loads(capsys.readouterr().out)["rows"]
    assert rows["results"]==3 and rows["audit_results"]==1

@pytest.mark.real
@pytest.mark.extended_backup
def test_retained_export_backup(tmp_path,repo_root,monkeypatch):
    """Use the same disposable main and restore as the ordinary raw-log test."""
    import gzip
    from joinquant_sync import backup, space
    local,git,remote=offline_remote(tmp_path,repo_root,monkeypatch)
    source="jq_auto_exports/archive_sync_"+"a"*32+".json"
    raw=b'{"metadata":{"generated_at":"test"}}'
    owner=dict(path=source,sha256=backup.digest(raw))
    copy=local/space.export_copy(source)
    copy.parent.mkdir()
    copy.write_bytes(gzip.compress(raw,mtime=0))
    with pytest.raises(ValueError,match="missing regular objects"):
        backup.verify(local,export=owner)
    dest=remote/backup.relative(local)/space.export_copy(source)
    dest.parent.mkdir()
    shutil.copyfile(copy,dest)
    git("add","-f",dest.relative_to(remote).as_posix())
    git("commit","-m","backup retained export")
    assert backup.verify(local,export=owner)["status"]=="verified"
    copy.write_bytes(gzip.compress(raw,mtime=1))
    with pytest.raises(ValueError,match="export mismatch"):
        backup.verify(local,export=owner)
