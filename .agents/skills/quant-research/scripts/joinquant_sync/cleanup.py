"""Single-object cleanup. No path-only deletion, even after approval."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from . import backup, archive
from .browser import open_authenticated_context
from .research_cloud import _read_research_file, _research_frame, workspace

OUTCOMES = ("trash","permanent")


def paths(folder):
    rel = backup.relative(folder)
    base = folder.parents[4]/".local"/"joinquant-sync"/"cleanup"/rel
    return base/"intent.json", base/"receipt.json"


def checksum(obj):
    return backup.digest(json.dumps(obj,sort_keys=True,allow_nan=False).encode())


def _record(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    with NamedTemporaryFile(mode="w",dir=path.parent,encoding="utf8",delete_on_close=False) as stream:
        json.dump(dict(data=data,digest=checksum(data)),stream,sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())
        stream.close()
        os.link(stream.name,path)  # atomic publish, never replace an existing claim


def _read(path):
    envelope=json.loads(path.read_bytes())
    if checksum(envelope["data"])!=envelope["digest"]:
        raise ValueError("changed evidence")
    return envelope["data"]


class ResearchFiles:
    """The current contents service lacks exclusive reference and version checks."""
    def __init__(self,frame):
        self.frame=frame

    def inspect(self,source):
        account=workspace(self.frame)
        data=_read_research_file(self.frame,source,remove=False).encode()
        return dict(account=account,sha256=backup.digest(data),size=len(data),
                    references=None,version=None)


@contextmanager
def connect(profile, account=None):
    with open_authenticated_context(profile,headless=True) as context:
        page = context.pages[0]
        if account is not None:
            from .trial import Trial
            from .space import ExclusiveFiles
            Trial.account(None, page, account, hashed=True)
            yield ExclusiveFiles(_research_frame(page))
        else:
            yield ResearchFiles(_research_frame(page))


def require_backup(proof):
    if (proof["status"] != "verified" or proof["repository"] != backup.REMOTE
            or not re.fullmatch("[0-9a-f]{40}", proof["commit"])):
        raise ValueError("unverified backup")


def _validate(plan, proof):
    require_backup(proof)
    snapshot=plan["snapshot"]
    if (plan["backup"]!=proof or not snapshot["account"] or not snapshot["version"]
            or snapshot["size"]!=proof["bytes"] or snapshot["sha256"]!=proof["sha256"]
            or not proof["url"] or snapshot["references"]!=[proof["url"]]
            or plan["confirm"]!=checksum(dict(backup=proof,snapshot=snapshot))):
        raise ValueError("unsafe or changed ownership")


def _receipt(path):
    result=_read(path)
    plan=result["plan"]
    _validate(plan,plan["backup"])
    if result["outcome"] not in OUTCOMES or result["space_confirmed"] is not False:
        raise ValueError("unconfirmed cleanup")
    return result


def recovery(folder,source,url,code,*,slot=None,token=None):
    if slot and token:
        from .space import recover, root
        if (root(slot,token)/"log").exists():
            return recover(folder,slot,token,source,url,code)
    intent,receipt=paths(folder)
    if not receipt.exists():
        if intent.exists():
            raise archive.IntegrityError("unresolved cleanup request")
        return None
    plan=_receipt(receipt)["plan"]
    info,raw,_=backup.inspect(folder)
    proof=plan["backup"]
    if (any(proof[k]!=v for k,v in info.items()) or
            (source,url,code)!=(info["source"],info["url"],info["code"])):
        raise archive.IntegrityError("cleanup evidence mismatch")
    def recover(account,observed):
        if account!=plan["snapshot"]["account"] or observed is not None and observed!=raw:
            raise archive.IntegrityError("conflicting source")
        return raw
    return recover


def handle(folder,store,confirm):
    if confirm is not None and not re.fullmatch("[0-9a-f]{64}",confirm):
        raise ValueError("invalid confirmation")
    intent,receipt=paths(folder)
    if receipt.exists():
        result=_receipt(receipt)
        proof=result["plan"]["backup"]
        recovery(folder,proof["source"],proof["url"],proof["code"])
        if confirm!=result["plan"]["confirm"]:
            raise ValueError("already processed")
        return result
    if intent.exists():
        plan=_read(intent)
        proof=plan["backup"]
        _validate(plan,proof)
        if confirm!=plan["confirm"] or any(proof[k]!=v for k,v in backup.inspect(folder)[0].items()):
            raise ValueError("pending request mismatch")
        # Only a confirmed server operation identifier can settle an ambiguous attempt.
        outcome=store.outcome(confirm)
    else:
        proof=backup.verify(folder)
        source=proof["source"]
        snapshot=store.inspect(source)
        plan=dict(backup=proof,snapshot=snapshot)
        if snapshot["references"] is None or not snapshot["version"] or not hasattr(store,"remove_exact"):
            if confirm is None:
                return dict(plan,status="blocked",reason="no_exclusive_version_or_references")
            raise ValueError("unsafe storage service")
        plan["confirm"]=checksum(plan)
        _validate(plan,proof)
        if confirm is None:
            return plan
        if confirm!=plan["confirm"] or any(proof[k]!=v for k,v in backup.inspect(folder)[0].items()):
            raise ValueError("preview changed")
        _record(intent,plan)
        # Adapter must atomically compare account, version, bytes and exclusive references.
        outcome=store.remove_exact(source,snapshot,confirm)
    if outcome not in OUTCOMES:
        raise ValueError("unknown cleanup result")
    result=dict(plan=plan,outcome=outcome,space_confirmed=False)
    _record(receipt,result)
    return result


def run(args,profile):
    try:
        folder=Path(args.object).resolve()
        backup.relative(folder)
        if args.execution:
            from . import space
            result=space.run(args,profile,folder)
        elif args.export or args.action or getattr(args,"exclusive",False):
            raise ValueError("execution required")
        else:
            with connect(profile) as store:
                result=handle(folder,store,getattr(args,"confirm",None))
    except Exception as exc:
        result=dict(status="blocked",reason=type(exc).__name__)
        if args.execution and type(exc) is ValueError:
            result["detail"]=str(exc).splitlines()[0][:120] if str(exc) else "invalid evidence"
    print(json.dumps(result,sort_keys=True))
    return int(result.get("status")=="blocked")
