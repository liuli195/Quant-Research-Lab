"""Exercise local Git boundaries. Do not contact GitHub or the research service."""
import json
import subprocess
import time

import pytest
import jq_sync
from joinquant_sync import backup, fixed


@pytest.fixture
def repo(tmp_path, monkeypatch, direct_git):
    root = tmp_path/"repo"
    root.mkdir()
    monkeypatch.chdir(root)
    monkeypatch.setattr(jq_sync, "_profile_path", lambda *_: tmp_path/"private"/"browser")

    def git(*args):
        return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout.strip()

    git("init","-b","main")
    git("config","user.email","offline@example.org")
    git("config","user.name","offline")
    git("config","commit.gpgsign","false")
    git("commit","--allow-empty","-m","base")
    monkeypatch.setattr(backup,"REMOTE",root.as_uri())
    git("remote","add","origin",backup.REMOTE)
    git("switch","-c","sample")
    return root, git


def run(*args):
    return jq_sync.main(["backtest", *args])


@pytest.mark.real
def test_review_every_commit(repo, capsys):
    from joinquant_sync import pending
    root, git = repo
    (root/"private.txt").write_text("private fixture")
    git("add",".")
    git("commit","-m","hidden")
    git("rm","private.txt")
    (root/"demo.py").write_text("pass")
    git("add",".")
    git("commit","-m","demo")
    args = ["approve-push","--code","demo.py"]
    assert run(*args) == 2
    git("reset","--soft","main")
    git("commit","-m","only demo")
    assert run(*args) == 0
    preview = json.loads(capsys.readouterr().out.splitlines()[-1])
    head = git("rev-parse","HEAD")
    line = f"refs/heads/sample {head} refs/heads/sample {'0'*40}\n"
    profile = jq_sync._profile_path(None)
    with pytest.raises((ValueError,FileNotFoundError)):
        pending.guard(root,profile,backup.REMOTE,line)
    assert run(*args,"--confirm",preview["confirm"]) == 0
    pending.guard(root,profile,backup.REMOTE,line)
    with pytest.raises(ValueError):
        pending.guard(root,profile,backup.REMOTE,f"(delete) {'0'*40} refs/heads/main {head}")
    (root/"demo.py").write_text("sensitive intermediate revision")
    git("commit","-am","intermediate")
    (root/"demo.py").write_text("pass")
    git("commit","-am","restore")
    assert run(*args)==2
    git("commit","--allow-empty","-m","drift")
    assert run(*args,"--confirm",preview["confirm"]) == 2
    with pytest.raises(ValueError):
        pending.guard(root,profile,backup.REMOTE,line)


@pytest.mark.real
def test_no_archive_and_wrong_merge(repo,monkeypatch,capsys):
    from joinquant_sync import pending
    root, git = repo
    git("commit","--allow-empty","-m","sample")
    head = git("rev-parse","HEAD")
    git("switch","main")
    git("merge","--no-ff","sample","-m","merge")
    merge = git("rev-parse","HEAD")
    git("commit","--allow-empty","-m","later")
    monkeypatch.setattr(pending,"pull",lambda n: (merge,head,"sample"))
    args = ["cleanup-pending","--pr","7","--resume"]
    assert run(*args) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "empty"
    monkeypatch.setattr(pending,"pull",lambda n: (merge,merge,"sample"))
    assert run(*args) == 2


@pytest.mark.real
def test_batch_intersection_and_resume(repo,monkeypatch,capsys):
    from joinquant_sync import pending, space
    root, git = repo
    tokens = ["jq93"+format(i,"032x") for i in (1,2)]
    values = {}
    for i,token in enumerate(tokens,1):
        rel = f"joinquant/strategies/strategy-979/backtests/{i}"
        folder = root/rel
        folder.mkdir(parents=True)
        (folder/"manifest.json").write_bytes(b"{}")
        values[token] = dict(files={"manifest.json":backup.digest(b"{}")},
            archive=dict(archive=dict(object=rel)),exports=[],
            execution=dict(token=token,history=dict(account="account"),baseline=dict(project_id="strategy-979")))
    fixed.slot_path(jq_sync._profile_path(None),"account","strategy-979").mkdir(parents=True)
    monkeypatch.setattr(pending,"receipt",lambda p,t:values[t])
    git("add",".")
    git("commit","-m","data")
    head = git("rev-parse","HEAD")
    args = ["approve-push","--public",tokens[0],"--exclusive",tokens[0],
            "--until",str(int(time.time())+600)]
    assert run(*args)==2
    args.extend(["--public",tokens[1]])
    assert run(*args)==0
    preview = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert run(*args,"--confirm",preview["confirm"])==0
    git("switch","main")
    git("merge","--no-ff","sample","-m","merged")
    merge = git("rev-parse","HEAD")
    monkeypatch.setattr(pending,"pull",lambda n:(merge,head,"sample"))
    calls = []
    def clean(profile,folder,proof,exports,commit,*,authority,until,batch):
        authority()
        calls.append(proof["token"])
        if len(calls)==1:
            raise OSError("disconnected")
        return lambda:dict(confirmed=True)
    monkeypatch.setattr(space,"clean_run",clean)
    args = ["cleanup-pending","--pr","17"]
    lookups = []
    original = pending.git

    def track(repo, *args):
        if args[0] == "rev-parse" and ":" in args[1]:
            lookups.append(args[1])
        return original(repo, *args)

    monkeypatch.setattr(pending, "git", track)
    assert run(*args)==0 and not calls
    args.append("--resume")
    assert run(*args)==2 and calls==tokens[:1]
    report = pending.directory(jq_sync._profile_path(None))/"result-17.json"
    failure=fixed.read(report)["attempts"][-1]
    assert failure["error"]=="OSError" and len(failure["runs"])==1
    from types import SimpleNamespace
    now = int(time.time())+1000
    monkeypatch.setattr(pending,"time",SimpleNamespace(time=lambda:now,monotonic=time.monotonic))
    assert run(*args)==2 and calls==tokens[:1]
    renewal = [*args[:-1],"--renew-until",str(now+300)]
    assert run(*renewal)==0
    renewal_id = json.loads(capsys.readouterr().out.splitlines()[-1])["confirm"]
    assert run(*renewal,"--confirm",renewal_id)==0 and calls==tokens[:1]
    assert run(*args)==0 and calls==tokens[:1]*2
    assert fixed.read(report)["attempts"][0]==failure and len(fixed.read(report)["attempts"])==2
    fixed.atomic_save(report,dict(fixed.read(report),status="pending"))
    monkeypatch.setattr(pending,"time",SimpleNamespace(time=lambda:now+500,monotonic=time.monotonic))
    monkeypatch.setattr(space,"completed_summary",lambda *args:dict(confirmed=True))
    assert run(*args)==0 and len(calls)==2
    assert fixed.read(report)["status"]=="complete"
    same_commit = len(lookups)
    lookups.clear()
    with monkeypatch.context() as other:
        other.setitem(values[tokens[0]]["execution"]["history"], "account", "other")
        assert run(*args)==2 and len(calls)==2
        assert "wrong approved run" in capsys.readouterr().out
    assert not lookups
    (folder/"manifest.json").write_text("changed")
    git("commit","-am","drift")
    assert run(*args)==2 and len(calls)==2
    assert merge + ":" + rel in lookups
    assert git("rev-parse", "HEAD") + ":" + rel in lookups
    assert same_commit == 0


@pytest.mark.real
def test_packaged_receiver_is_standalone(repo,tmp_path):
    import sys
    import zipfile
    root, git = repo
    output = tmp_path/"approved"
    assert run("prepare-hooks","--output",str(output),"--python",sys.executable)==0
    bundle = output/"receiver.pyz"
    with zipfile.ZipFile(bundle) as z:
        assert "scripts/joinquant_sync/pending.py" in z.namelist()
        assert all(p.endswith(".py") for p in z.namelist())
    # The isolated receiver must reach the real command and reject the wrong origin offline.
    test = subprocess.run([sys._base_executable,"-I","-S","-B",str(bundle)],
                          input='{"pr":2}',capture_output=True,text=True,cwd=tmp_path)
    assert test.returncode==2 and "wrong project or remote" in test.stdout
    target = tmp_path/"target.git"
    git("init","--bare",str(target))
    git("remote","set-url","origin",target.as_uri())
    git("switch","-c","protected")
    git("commit","--allow-empty","-m","not approved")
    refused = subprocess.run(["git","-c","core.hooksPath="+str(output),"push","origin","protected"],
                             capture_output=True,text=True)
    assert refused.returncode and "push blocked" in refused.stderr
    assert not git("ls-remote","origin","refs/heads/protected")
