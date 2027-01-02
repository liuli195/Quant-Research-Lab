"""Bind a reviewed push to immutable local run receipts, then resume only a verified merge."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from uuid import uuid4

from . import archive, backup, fixed, publication, space
from .rehearsal import fingerprint, read

REPO = "liuli195/Quant-Research-Lab"
OID = r"[0-9a-f]{40}"


def options(sub):
    package = sub.add_parser("prepare-hooks", help="仅生成待审核的本机接收包和推送检查，不安装")
    package.add_argument("--output", type=Path, required=True)
    package.add_argument("--python", type=Path, required=True, help="另行核准的稳定量化环境")
    push = sub.add_parser("approve-push", help="预览并绑定本批全部提交及逐场授权")
    push.add_argument("--code", action="append", default=[], help="明确批准的非归档路径")
    push.add_argument("--prior", action="append", default=[], help="另行核准的历史提交号及路径，用冒号隔开")
    push.add_argument("--public", action="append", default=[], help="允许公开的场次编号")
    push.add_argument("--exclusive", action="append", default=[], help="独占清理的场次编号")
    push.add_argument("--until", type=int, help="独占截止时间戳")
    push.add_argument("--confirm")
    clean = sub.add_parser("cleanup-pending", help="核实合并与授权，默认只预览")
    source = clean.add_mutually_exclusive_group(required=True)
    source.add_argument("--pr", type=int)
    source.add_argument("--event", action="store_true", help="从标准输入接收合并通知")
    clean.add_argument("--resume", action="store_true", help="按本机已有授权续办")
    clean.add_argument("--renew-until",type=int,help="仅重新核准原范围的独占截止时间戳")
    clean.add_argument("--confirm")


def directory(profile):
    path = profile.parent/"joinquant-fixed"/"after-merge"
    if path.resolve() != path:
        raise ValueError("redirected approvals")
    return path


def git(repo, *args):
    return publication.git(repo, "--no-replace-objects", *args)


def main(repo):
    if (Path(git(repo,"rev-parse","--show-toplevel")).resolve() != repo
            or git(repo,"remote","get-url","--all","origin") != backup.REMOTE
            or git(repo,"remote","get-url","--push","--all","origin") != backup.REMOTE):
        raise ValueError("wrong project or remote")
    return backup.main_commit()


def changes(repo, base, head):
    raw = git(repo,"diff","--no-renames","--raw","--no-abbrev","-z",base,head,"--")
    fields = raw.split("\0")
    result = {}
    for meta, path in zip(fields[::2],fields[1::2]):
        _, mode, _, oid, op = meta.split()
        if mode not in ("100644","100755","000000") or "\\" in path:
            raise ValueError("unexpected file type")
        result[path] = [op,mode,oid]
    return result


def group(diff):
    runs = {}
    for path, entry in diff.items():
        if not re.match(r"(?i)^joinquant/strategies/[^/]+/backtests/", path):
            continue
        parts = path.split("/")
        rel = backup.relative(Path(*parts[:5]))
        if (entry[0] != "A" or len(parts)<6 or not re.fullmatch(r"[a-zA-Z0-9_./-]+",path)
                or ".." in path or path != rel+"/"+"/".join(parts[5:])):
            raise ValueError("only new archive files allowed")
        runs.setdefault(rel,{})["/".join(parts[5:])] = entry
    return runs


def receipt(profile, token):
    from scripts.research.deployment import folder_id
    from types import SimpleNamespace
    from .run_stage import validate_stage_records
    number = folder_id(token)
    paths = list((profile.parent/"joinquant-fixed").glob("*/"+token+".local.json"))
    if len(paths)!=1 or paths[0].resolve()!=paths[0]:
        raise ValueError("missing or ambiguous local receipt")
    path = paths[0]
    value = read(path)
    proof, record, permit = value["execution"], value["archive"], value["approval"]
    slot = path.parent
    project = proof["baseline"]["project_id"]
    account = proof["history"]["account"]
    scope = value["scope"]
    checked = read(slot/(token+".checked.json"))
    compile_intent = read(slot/(token+".compile.json"))
    validate_stage_records(SimpleNamespace(slot=slot,token=token),value["submission"],compile_intent)
    if (not scope.get("local_archive") or scope["publish"] or scope["clean"]
            or proof["token"]!=token or proof["offline"] is not False
            or proof["experiment"]!=fingerprint(scope) or scope["name"]!=proof["target"]
            or permit["report"]["run"]!=proof["run"] or permit["report"]["target"]!=proof["target"]
            or slot!=fixed.slot_path(profile,account,project)
            or record["archive"]["object"]!=f"joinquant/strategies/{project}/backtests/{number}"
            or record["archive"]["source"]!=token+".jsonl"
            or fingerprint(permit)!=value["submission"]["approval"]
            or "builds" not in compile_intent or permit!=read(slot/(token+".preview.json"))
            or checked.get("intent")!=fingerprint(compile_intent)
            or checked.get("result")!=fingerprint(read(slot/(token+".result.json")))
            or checked.get("failure") or fingerprint(checked)!=value["submission"]["report"]["review"]["check"]
            or record!=read(slot/(token+".json"))
            or permit!=read(slot/(token+".experiment.json"))
            or value["submission"]!=read(slot/(token+".submit.json"))
            or fingerprint(proof)!=read(slot/(token+".collected.json"))):
        raise ValueError("inconsistent local run evidence")
    sync = read(slot/(token+".sync.json"))
    exports = value["exports"]
    if (sync["proof"]!=fingerprint(proof) or len(exports)<2 or len(set(exports))!=len(exports)
            or sync["owned_exports"]!=exports[1:] or len(exports)!=len(value["owners"])):
        raise ValueError("changed export set")
    for name, owner in zip(exports,value["owners"]):
        saved = read(space.root(slot,token)/Path(name).name/"owner.json")
        if (owner["path"]!=name or space.export_copy(name) not in value["files"]
                or saved!=dict(owner=owner,history=proof["history_binding"])):
            raise ValueError("changed owner")
    space.terminal_version(record)
    return value


def check_files(repo, rel, entries, value):
    folder = repo/rel
    if folder.resolve()!=folder or set(entries)!=set(value["files"]):
        raise ValueError("incomplete local archive")
    for name, (_,mode,oid) in entries.items():
        path = folder/name
        if path.resolve()!=path or mode!="100644":
            raise ValueError("unsafe archive")
        data = path.read_bytes()
        digest = backup.digest(data)
        pointer = f"version https://git-lfs.github.com/spec/v1\noid sha256:{digest}\nsize {len(data)}\n".encode()
        if digest!=value["files"][name] or not any(
                hashlib.sha1(b"blob %d\0"%len(b)+b).hexdigest()==oid for b in (data,pointer)):
            raise ValueError("unapproved committed archive bytes")


def review(repo, profile, args):
    base = main(repo)
    head = git(repo,"rev-parse","HEAD")
    branch = git(repo,"branch","--show-current")
    if not branch or branch=="main" or git(repo,"status","--porcelain"):
        raise ValueError("clean feature branch required")
    diff = changes(repo,git(repo,"merge-base",base,head),head)
    runs = group(diff)
    public = {}
    for token in args.public:
        value = receipt(profile,token)
        rel = value["archive"]["archive"]["object"]
        if rel not in runs or rel in public:
            raise ValueError("wrong run")
        check_files(repo,rel,runs[rel],value)
        if git(repo,"ls-tree",base,"--",rel):
            raise ValueError("existing archive")
        public[rel] = dict(token=token,receipt=fingerprint(value),
                           account=value["execution"]["history"]["account"])
    if set(public)!=set(runs) or not set(args.exclusive)<=set(args.public):
        raise ValueError("unapproved public archive or cleanup")
    if args.exclusive and (not args.until or args.until<=time.time()):
        raise ValueError("exclusive window required")
    commits = git(repo,"rev-list",head,"--not",base).splitlines()
    history = {}
    for commit in commits:
        files = changes(repo,commit+"^1",commit)
        for name, entry in files.items():
            if name in diff and entry==diff[name] and any(name.startswith(rel+"/") for rel in runs):
                continue
            if (name not in args.code or re.match(r"(?i)^joinquant/strategies/[^/]+/backtests/",name)
                    or re.search(r"(?i)(^|/)(\.env(\..*)?|\.local|.*\.local\.json|credentials\.json)(/|$)",name)):
                raise ValueError("unapproved history path: "+name)
            if entry!=diff.get(name) and commit+":"+name not in args.prior:
                raise ValueError("review intermediate version: git show --format=fuller "+commit)
        history[commit]=dict(files=files,review="git show --format=fuller --no-ext-diff --no-textconv "+commit)
    if not history:
        raise ValueError("no commits to push")
    return dict(base=base,head=head,branch=branch,history=history,public=public,
                exclusive=args.exclusive,until=args.until)


def approved(profile, head):
    if not re.fullmatch(OID,head):
        raise ValueError("invalid revision")
    path = directory(profile)/(head+".json")
    if path.resolve()!=path:
        raise ValueError("redirected approval")
    doc = read(path)
    if doc["plan"]["head"]!=head or doc["confirm"]!=fingerprint(doc["plan"]):
        raise ValueError("invalid approval")
    return doc["plan"]


def guard(repo, profile, remote, updates):
    for line in updates.splitlines():
        ref, head, target, old = line.split()
        if head=="0"*40:
            if remote!=backup.REMOTE or not target.startswith("refs/heads/") or target=="refs/heads/main":
                raise ValueError("invalid source cleanup")
            plan = approved(profile,old)
            if target!="refs/heads/"+plan["branch"]:
                raise ValueError("unapproved branch deletion")
            git(repo,"merge-base","--is-ancestor",old,main(repo))
            continue
        if remote!=backup.REMOTE or head!=git(repo,"rev-parse","HEAD"):
            raise ValueError("unapproved remote or commit")
        plan = approved(profile,head)
        if (ref!=target or ref!="refs/heads/"+plan["branch"] or main(repo)!=plan["base"]
                or git(repo,"branch","--show-current")!=plan["branch"]):
            raise ValueError("approval changed")
        for grant in plan["public"].values():
            if fingerprint(receipt(profile,grant["token"]))!=grant["receipt"]:
                raise ValueError("run approval changed before push")


def pull(number):
    result = subprocess.run(["gh","api",f"repos/{REPO}/pulls/{number}"],
                            check=True,capture_output=True,timeout=60)
    row = json.loads(result.stdout)
    if (row["number"]!=number or row["merged"] is not True or row["base"]["ref"]!="main"
            or any(row[k]["repo"]["full_name"]!=REPO for k in ("base","head"))):
        raise ValueError("wrong pull request")
    return row["merge_commit_sha"],row["head"]["sha"],row["head"]["ref"]


def merged(repo, number, event):
    current = main(repo)
    merge, head, branch = pull(number)
    if not all(re.fullmatch(OID,s) for s in (merge,head,current)):
        raise ValueError("invalid commit")
    if event is not None and (event["mergeCommit"]!=merge or event["repository"]!=REPO
                  or event["branch"]!="main" or not re.fullmatch(OID,event["head"])):
        raise ValueError("wrong event")
    git(repo,"fetch","--no-tags","origin","main")
    git(repo,"merge-base","--is-ancestor",merge,current)
    if event:
        git(repo,"merge-base","--is-ancestor",merge,event["head"])
        git(repo,"merge-base","--is-ancestor",event["head"],current)
    parents = git(repo,"show","-s","--format=%P",merge).split()
    if len(parents)!=2 or parents[1]!=head:
        raise ValueError("unconfirmed merge boundary")
    runs = group(changes(repo,parents[0],merge))
    source = group(changes(repo,git(repo,"merge-base",parents[0],head),head))
    if source!=runs:
        raise ValueError("pull request archive mismatch")
    for rel in runs:
        if git(repo,"ls-tree",parents[0],"--",rel):
            raise ValueError("old or changed archive")
        # The merge diff already establishes this directory at the exact same commit.
        if merge != current and git(repo,"rev-parse",merge+":"+rel) != git(repo,"rev-parse",current+":"+rel):
            raise ValueError("old or changed archive")
    return current, merge, head, branch, runs


def cleanup(repo, profile, number, event, resume, renew, confirm):
    started=time.monotonic()
    if type(number)!=int or number<1:
        raise ValueError("invalid pull request")
    current, merge, head, branch, runs = merged(repo,number,event)
    result = dict(pr=number,merged=merge,status="empty",runs={})
    if not runs:
        return result
    if not (directory(profile)/(head+".json")).exists():
        # No deferred permission. Legacy immediate publication owns its cleanup.
        result.update(status="retained",runs={rel:"no deferred approval" for rel in runs})
        return result
    plan = approved(profile,head)
    if plan["branch"]!=branch or set(plan["public"])!=set(runs):
        raise ValueError("approval does not match merged batch")
    selected = []
    for rel, entries in runs.items():
        grant = plan["public"][rel]
        token = grant["token"]
        value = receipt(profile,token)
        if (fingerprint(value)!=grant["receipt"] or value["archive"]["archive"]["object"]!=rel
                or grant["account"]!=value["execution"]["history"]["account"]):
            raise ValueError("wrong approved run")
        check_files(repo,rel,entries,value)
        if token in plan["exclusive"]:
            selected.append((rel, token, value))
            result["runs"][rel]="pending"
        else:
            result["runs"][rel]="retained"
    result["status"]="preview" if not resume else "complete"
    result["until"]=plan["until"]
    report = directory(profile)/("result-"+str(number)+".json")
    prior = None
    if selected and report.exists():
        prior = read(report)
        if prior["pr"]!=number or prior["merged"]!=merge:
            raise ValueError("different merged run")
    elif selected:
        # An existing per-file operation must never be mistaken for a first run.
        for _, token, value in selected:
            proof = value["execution"]
            slot = fixed.slot_path(profile,proof["history"]["account"],proof["baseline"]["project_id"])
            if "interruption" in plan or any(space.root(slot,token).glob("*/trash-intent.json")):
                raise ValueError("missing interrupted cleanup report")
    if renew is not None or confirm:
        if event is not None or resume or not selected or not renew or renew<=time.time():
            raise ValueError("separate renewal review required")
        renewed = dict(plan,until=renew)
        if prior is not None:
            renewed["interruption"] = fingerprint(prior)
        result.update(until=renew,public=plan["public"],confirm=fingerprint(renewed))
        if confirm:
            if confirm!=result["confirm"]:
                raise ValueError("wrong renewal review")
            fixed.atomic_save(directory(profile)/(head+".json"),dict(plan=renewed,confirm=confirm))
            result["status"]="renewed"
        return result
    if resume and selected:
        from .batch import Window
        if prior is not None:
            if "metrics" in prior:
                result["metrics"]=prior["metrics"]
            if "attempts" in prior:
                result["attempts"]=prior["attempts"]
            for rel, _, value in selected:
                saved = prior["runs"].get(rel)
                if isinstance(saved,dict) and saved.get("confirmed"):
                    result["runs"][rel]=space.completed_summary(profile,repo/rel,value,saved)
            if all(isinstance(result["runs"][rel],dict) for rel,_,_ in selected):
                result["status"]="complete"
                if prior["status"]!="complete":
                    fixed.atomic_save(report,result)
                return result
            if plan.get("interruption")!=fingerprint(prior):
                raise ValueError("interrupted cleanup requires renewed exclusive approval")
        result["status"]="pending"
        # Consume this approval even if the process dies before saving any progress.
        result["attempt"]=uuid4().hex
        fixed.atomic_save(report,result)
        remaining = [row for row in selected if result["runs"][row[0]]=="pending"]
        attempts = result.setdefault("attempts",[])
        window = Window(profile,current,report,remaining,list(attempts))
        window.deadline = started + 60 * len(selected)
        attempts.append(window.stats)
        window.stats["preflight_seconds"]=time.monotonic()-started
        finished = False
        try:
            with window.timer("window_seconds"),window:
                for rows in window.groups(remaining):
                    prepared = {}
                    for rel, token, value in rows:
                        with window.run(rel):
                            prepared[rel] = clean_one(repo/rel,window,head,plan,token,value)
                    for rel, execute in prepared.items():
                        window.check()
                        with window.run(rel):
                            result["runs"][rel] = execute()
                        fixed.atomic_save(report,result)
                window.finish(result["runs"])
                window.stats["stage"]="shutdown"
            window.check()
            finished = True
            window.stats["stage"]="closed"
        except Exception as exc:
            window.stats["error"]=type(exc).__name__
            window.stats["timeout"]=window.stats.get("timeout",False) or "timeout" in (type(exc).__name__+str(exc)).lower()
            raise
        finally:
            window.stats["elapsed_seconds"]=time.monotonic()-started
            if not finished:
                for rel,_,_ in remaining:
                    if isinstance(result["runs"][rel],dict):
                        result["runs"][rel]["confirmed"]=False
            result["metrics"]=window.stats
            fixed.atomic_save(report,result)
        if all(result["runs"][rel]["confirmed"] for rel,_,_ in selected):
            result["status"]="complete"
            fixed.atomic_save(report,result)
    return result


def clean_one(folder,window,head,plan,token,value):
    profile = window.profile
    def authority():
        window.check()
        if (time.time()>=plan["until"] or approved(profile,head)!=plan
                or receipt(profile,token)!=value):
            raise ValueError("expired or changed cleanup authorization")
    authority()
    return space.clean_run(profile,folder,value["execution"],value["exports"],
                           window.commit,authority=authority,until=plan["until"],batch=window)


def run(args, profile):
    repo = Path.cwd().resolve()
    if args.operation=="prepare-hooks":
        from .receiver import prepare
        print(json.dumps(prepare(repo,args.output,args.python)))
        return 0
    root = directory(profile)
    if args.operation=="approve-push":
        plan = review(repo,profile,args)
        result = dict(plan=plan,confirm=fingerprint(plan))
        if args.confirm:
            if args.confirm!=result["confirm"]:
                raise ValueError("review changed")
            with archive.object_lock(root):
                fixed.atomic_save(root/(plan["head"]+".json"),result)
    else:
        event = json.load(sys.stdin) if args.event else None
        number = event["pr"] if args.event else args.pr
        with archive.object_lock(root):
            result = cleanup(repo,profile,number,event,args.resume,args.renew_until,args.confirm)
    print(json.dumps(result,ensure_ascii=False))
    return 2 if result.get("status")=="pending" else 0
