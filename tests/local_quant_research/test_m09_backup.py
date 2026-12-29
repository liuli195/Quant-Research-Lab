"""Only disposable file remotes, no production profile or network."""
import json
import shutil
import subprocess
import pytest

from test_m09_platform import archive_example
import jq_sync

pytestmark=pytest.mark.real


def offline_remote(root,repo_root,monkeypatch,legacy=False):
    remote=root/"remote"
    rel="joinquant/strategies/strategy-002/backtests/1"
    folder=remote/rel
    folder.mkdir(parents=True)
    archive_example(repo_root,monkeypatch,folder,legacy=legacy)
    local=root/"copy"/rel
    shutil.copytree(folder,local)
    def git(*args):
        return subprocess.check_output(["git","-c","core.hooksPath=disabled","-c","commit.gpgSign=false",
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


@pytest.mark.parametrize("legacy",[True,False])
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

@pytest.mark.parametrize("problem",["date","return"])
def test_missing_daily_return(repo_root,tmp_path,monkeypatch,problem):
    from joinquant_sync import backup
    folder=tmp_path/"joinquant/strategies/strategy-001/backtests/1"
    folder.mkdir(parents=True)
    archive_example(repo_root,monkeypatch,folder,legacy=True,missing_return=problem)
    with pytest.raises(ValueError):
        backup.inspect(folder)

def test_cleanup(repo_root,tmp_path,monkeypatch,capsys):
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
    original=backup.verify
    proof=original(local)
    monkeypatch.setattr(backup,"verify",lambda folder:proof)
    def invoke(mode,ok=True,*extra):
        status=jq_sync.main(["cleanup-"+mode,"--object",str(local),*extra])
        result=json.loads(capsys.readouterr().out)
        assert (status==0)==ok,result
        return result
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
    assert not store.calls
    invoke("execute",False,*token)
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
    import gzip
    text=gzip.decompress(next((local/"raw").glob("research-response-*.json.gz")).read_bytes()).decode()
    code=(local/"code.py").read_text(encoding="utf8")
    target=dict(page_ordinal="1",status="done",detail_url=info["url"],date_range="2025-12-29 2025-12-30")
    browser=dict(code=code,official_summary=b"day\n1\n2\n",normal_log=b"")
    (local.parents[2]/"strategy_index.csv").write_text("strategy_id,name\nstrategy-002,offline\n")
    monkeypatch.setattr(pipeline,"fetch_strategy_default_code",lambda *a:dict(code=code,edit_url="offline",name="offline"))
    monkeypatch.setattr(pipeline,"discover_history_targets",lambda *a:[dict(target)])
    monkeypatch.setattr(pipeline,"fetch_backtest_browser_evidence",lambda *a:browser)
    monkeypatch.setattr(jq_sync,"open_authenticated_context",lambda *a,**k:nullcontext(NS(pages=[None])))
    reads=[]
    failure=[404]
    def evaluate(js,request):
        if js==cloud._EXECUTE_JS:
            return dict(ok=True)
        if request["path"]==info["source"]:
            assert not request["remove"]
            reads.append(request["path"])
            return dict(ok=False,status=failure[0],error="404 not evidence")
        return dict(ok=True,content=text)
    monkeypatch.setattr(cloud,"_research_frame",lambda p:NS(url="https://example.invalid/user/offline/tree",evaluate=evaluate))
    command=["sync-backtest","--strategy","offline","--target","1","--repository",str(tmp_path/"copy")]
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
