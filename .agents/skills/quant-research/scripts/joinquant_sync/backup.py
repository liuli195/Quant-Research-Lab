"""Restore one completed archive from a fresh main checkout. Never use local object stores."""
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile

from . import archive, query, shared_log

REMOTE = "https://github.com/liuli195/Quant-Research-Lab.git"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def relative(folder):
    name = "/".join(folder.parts[-5:])
    if not re.fullmatch(r"joinquant/strategies/strategy-[0-9]+/backtests/[1-9][0-9]*", name):
        raise ValueError("expected one numbered backtest")
    return name


class CoverageError(ValueError):
    """Preserve the first mismatched date even when verification must stop."""
    def __init__(self,message,field,expected,actual):
        from itertools import zip_longest
        super().__init__(message)
        a,b=next(((a,b) for a,b in zip_longest(expected,actual) if a!=b),(None,None))
        self.difference=dict(day=min(filter(None,(a,b)),default=None),field=field,expected=a,actual=b)


def _daily(connection, counts):
    from datetime import date
    dates = {}
    for name, fields in (("results",("returns",)),("balances",("total_value","cash")),
                         ("positions",("amount","price")),("orders",("amount","filled","price","commission"))):
        dates[name] = []
        if not counts[name]:
            continue
        cursor = connection.execute("select * from "+name)
        keys = [x[0] for x in cursor.description]
        for values in cursor.fetchall():
            row = dict(zip(keys,values,strict=True))
            dates[name].append(date.fromisoformat(str(row["time"])[:10]).isoformat())
            if any(type(row.get(k)) not in (int,float) or not math.isfinite(row[k]) for k in fields):
                raise ValueError("missing replay value in "+name)
            if name in ("positions","orders") and (not row.get("security") or not row.get("side")
                    or row.get("pindex") is None or name=="orders" and not row.get("action")):
                raise ValueError("missing trade identity")
    days = sorted(set(dates["results"]))
    if not days:
        raise ValueError("missing results")
    for name in ("balances","results"):
        if dates[name]!=days:
            raise CoverageError("daily coverage mismatch",name+".time",days,dates[name])
    for name in ("positions","orders"):
        extra=sorted(set(dates[name])-set(days))
        if extra:
            raise CoverageError("daily coverage mismatch",name+".time",[],extra)
    return days


def inspect(folder):
    import duckdb
    manifest = archive.verify_existing_manifest(folder)
    obj = manifest["object"]
    if obj != dict(kind="backtest", local_id=folder.name, status="done"):
        raise ValueError("not a finished backtest")
    writer = archive.detect_attribution_writer((folder/manifest["code"]["path"]).read_text(encoding="utf8"))
    source = writer["path"]
    if not re.fullmatch(r"(?:jq_auto_audit/)?[A-Za-z0-9_-]+\.jsonl", source) or "UNSET" in source:
        raise ValueError("not an independent log")
    dataset = manifest["datasets"]["attribution_log"]
    evidence = dataset["evidence"]
    if not evidence["run_end"] or not evidence["token"] or not evidence["evidence"]["final_balance"]:
        raise ValueError("missing settlement")
    item, = [x for x in dataset["files"] if x["format"]=="jsonl.gz"]
    raw = gzip.decompress((folder/item["path"]).read_bytes())
    if digest(raw)!=evidence["sha256"]:
        raise ValueError("raw digest mismatch")
    with duckdb.connect(":memory:") as connection:
        views = query.open_views(folder/"manifest.json", connection, manifest=manifest)
        counts = {}
        for name in ("results","balances","positions","orders","attribution_log"):
            data = manifest["datasets"][name]
            if data["status"]!="complete" or (name not in views and not data.get("verified_empty")):
                raise ValueError("missing table "+name)
            counts[name] = data["rows"]
        days = _daily(connection,counts)
        final = evidence["evidence"]["final_balance"]
        if not all(math.isfinite(final[k]) for k in ("total_value","cash")):
            raise ValueError("invalid terminal balance")
        if (writer.get("shared") or {}).get("JQ_NATIVE_AUDIT"):
            tables = shared_log.restore_daily(raw)
            setup = [e["simulated"][:10] for e in tables["events"]
                     if e["event"] in ("calendar_wait","prepare")]
            if not tables["results"] or setup + [r["time"] for r in tables["results"]] != days:
                raise CoverageError("strategy and platform dates differ","strategy/platform.time",
                                    setup+[r["time"] for r in tables["results"]],days)
            counts.update({"audit_"+k:len(v) for k,v in tables.items()})
    paths = sorted(set(archive._manifest_references(manifest)) | {"params.json","manifest.json"})
    info = dict(object=relative(folder),source=source,bytes=len(raw),sha256=digest(raw),
                compressed=item["sha256"],manifest=digest((folder/"manifest.json").read_bytes()),
                rows=counts,settlement=final,code=manifest["code"]["sha256"],url=manifest["source"]["url"])
    return info, raw, paths


def _restore(root, rel, paths):
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
               GIT_LFS_SKIP_SMUDGE="0", GIT_ALLOW_PROTOCOL="file" if REMOTE.startswith("file:") else "https")

    def git(*args):
        result = subprocess.run(["git","-c","core.longpaths=true","-c","core.autocrlf=false","-c","credential.helper=manager",
            "-c","filter.lfs.process=git-lfs filter-process","-c","filter.lfs.required=true",
            *args],
            cwd=root,env=env,capture_output=True,timeout=300,check=True)
        return result.stdout.decode().strip()

    if not (root/"copy").exists():
        git("clone","--no-local","--no-checkout","--depth=1","--filter=blob:none",
            "--single-branch","--branch","main",REMOTE,"copy")
    commit = git("-C","copy","rev-parse","refs/remotes/origin/main")
    names = [rel+"/"+name for name in paths]
    entries = git("-C","copy","ls-tree","-r","-z",commit,"--",rel).rstrip("\0").split("\0")
    regular = {x.split("\t",1)[1] for x in entries if x.startswith(("100644 blob ","100755 blob "))}
    if not set(names)<=regular or any(not re.fullmatch(r"[a-zA-Z0-9_./-]+",n) or ".." in n for n in names):
        raise ValueError("missing regular objects")
    if git("-C","copy","ls-tree",commit,"--",".lfsconfig"):
        raise ValueError("unexpected external storage redirect")
    git("-C","copy","checkout",commit,"--",".gitattributes",*names)
    return commit, root/"copy"/rel


def main_commit():
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    result = subprocess.run(["git", "ls-remote", "--exit-code", REMOTE, "refs/heads/main"],
                            check=True, capture_output=True, timeout=60, env=env)
    value, ref = result.stdout.decode().split()
    if ref != "refs/heads/main" or not re.fullmatch("[0-9a-f]{40}", value):
        raise ValueError("unconfirmed main")
    return value


def verify(folder, *, export=None, exports=None):
    local, _, paths = inspect(folder)
    from .space import export_copy
    extras = [(export_copy(item["path"]), item) for item in ([export] if export else exports or ())]
    paths.extend(name for name, _ in extras)
    with tempfile.TemporaryDirectory(prefix="jq-backup-") as tmp:
        commit, restored = _restore(Path(tmp),local["object"],paths)
        remote, _, _ = inspect(restored)
        if local!=remote or any((restored/p).stat().st_size!=(folder/p).stat().st_size for p in paths):
            raise ValueError("remote content mismatch")
        for extra, item in extras:
            if ((folder/extra).resolve() != (folder/extra).absolute()
                    or (restored/extra).read_bytes() != (folder/extra).read_bytes()
                    or digest(gzip.decompress((restored/extra).read_bytes())) != item["sha256"]):
                raise ValueError("remote export mismatch")
        if inspect(folder)[0]!=local:
            raise ValueError("local archive changed")
        result = dict(remote,repository=REMOTE,commit=commit,status="verified")
        if exports is not None:
            result["files"] = {p: dict(size=(restored/p).stat().st_size,
                                      sha256=digest((restored/p).read_bytes())) for p in paths}
            if any(digest((folder/p).read_bytes()) != record["sha256"]
                   for p, record in result["files"].items()):
                raise ValueError("backup bytes changed")
        return result


def run(args):
    try:
        result = verify(Path(args.object).resolve())
    except Exception as exc:
        print(json.dumps(dict(status="blocked",reason=type(exc).__name__)))
        return 1
    print(json.dumps(result,sort_keys=True))
    return 0
