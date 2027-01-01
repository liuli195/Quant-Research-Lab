"""Build a reviewable receiver. Registration stays separate from packaging."""
import hashlib
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import zipfile


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare(repo, output, python):
    from . import publication
    if (Path(publication.git(repo,"rev-parse","--show-toplevel")).resolve()!=repo
            or output.resolve().is_relative_to(repo) or not python.is_absolute()
            or not python.is_file()):
        raise ValueError("stable checkout and external destination required")
    output = output.resolve()
    output.mkdir(parents=True,exist_ok=False)
    bundle = output/"receiver.pyz"
    tools = [Path(shutil.which(tool)).resolve(strict=True) for tool in ("git","gh")]
    config = dict(root=str(repo),python=str(python),sha=digest(python),
                  tools={str(t):digest(t) for t in tools})
    scripts = Path(__file__).resolve().parents[1]
    with zipfile.ZipFile(bundle,"x",zipfile.ZIP_DEFLATED) as z:
        for path in sorted(scripts.rglob("*.py")):
            if path.resolve()!=path:
                raise ValueError("redirected module")
            z.write(path,path.relative_to(scripts.parent).as_posix())
        z.writestr("__main__.py",Path(__file__).read_text("utf8")+
                   "\nraise SystemExit(receive(**"+repr(config)+"))\n")
    # Process-scoped hooks directory. Only the reviewed push inherits it.
    base = Path(sys._base_executable).resolve()
    invoke = shlex.join([base.as_posix(),"-I","-S","-B",bundle.as_posix(),"guard"])
    hook = output/"pre-push"
    hook.write_text('#!/bin/sh\n'+invoke+' "$@" || { echo "push blocked" >&2; exit 1; }\n',
                    encoding="utf8",newline="\n")
    hook.chmod(0o700)
    return dict(sha256=digest(bundle),python=str(base),pythonSha256=digest(base),
                guard=digest(hook),tools=config["tools"])


def receive(root,python,sha,tools):
    """This entry is executed by the isolated base interpreter, with no project imports."""
    pushing = len(sys.argv)>1
    if (digest(Path(python))!=sha or any(digest(Path(p))!=v for p,v in tools.items())):
        raise ValueError("approved external tool changed")
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith(("GIT_","PYTHON","QUANT_"))}
    env["PATH"] = os.pathsep.join([str(Path(p).parent) for p in tools]+
                                 [str(Path(os.environ.get("SystemRoot","C:/Windows"))/"System32")])
    env["PYTHONUTF8"]="1"
    env["QUANT_PROJECT_ROOT"]=root
    data = sys.stdin.buffer.read()
    with tempfile.TemporaryDirectory(prefix="jq-approved-") as tmp:
        with zipfile.ZipFile(sys.argv[0]) as bundle:
            bundle.extractall(tmp)
        code = "import sys;sys.path.insert(0,sys.argv[1]);import jq_sync;"
        if pushing:
            if len(sys.argv)!=4 or sys.argv[1]!="guard" or sys.argv[2]!="origin":
                raise ValueError("unexpected push")
            code += ("from joinquant_sync.pending import guard,Path;"
                     "guard(Path.cwd(),jq_sync._profile_path(None),sys.argv[2],sys.stdin.buffer.read().decode())")
        else:
            code += 'sys.exit(jq_sync.main(["backtest","cleanup-pending","--event","--resume"]))'
        result = subprocess.run([python,"-I","-B","-X","utf8","-c",code,str(Path(tmp)/"scripts"),
                                 sys.argv[-1]],env=env,cwd=Path.cwd() if pushing else root,input=data)
    if pushing and result.returncode==0:
        return subprocess.run(["git","lfs","pre-push",*sys.argv[2:]],input=data).returncode
    return result.returncode
