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
