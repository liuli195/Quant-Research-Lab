"""Continue an authenticated execution through the existing sync, finish and PR tools."""
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from . import backup, fixed, space
from .archive import object_lock
from .rehearsal import read, fingerprint


def git(repo, *args):
    result = subprocess.run(["git", *args], cwd=repo, capture_output=True, check=True,
                            timeout=300, env={k:v for k,v in os.environ.items()
                                             if not k.upper().startswith("GIT_")})
    return result.stdout.decode("utf8").rstrip()


def check_repository(repo):
    if (not (repo/".git").is_file() or Path(git(repo,"rev-parse","--show-toplevel")).resolve()!=repo
            or git(repo, "remote", "get-url", "--all", "origin") != backup.REMOTE
            or git(repo, "remote", "get-url", "--push", "--all", "origin") != backup.REMOTE):
        raise ValueError("dedicated archive worktree required")


def start_branch(job, repo, branch, folder):
    check_repository(repo)
    path = job.out/"archive-base.json"
    if not path.exists():
        if (git(repo,"branch","--show-current") or git(repo,"status","--porcelain")
                or folder.exists()):
            raise ValueError("archive workspace occupied")
        git(repo, "fetch", "origin", "main")
        base = git(repo, "rev-parse", "FETCH_HEAD")
        if base != backup.main_commit():
            raise ValueError("base changed")
        fixed.evidence(path, dict(base=base, branch=branch, repository=str(repo)))
    saved = read(path)
    if (saved["branch"] != branch or saved["repository"] != str(repo)
            or not re.fullmatch("[a-f0-9]{40}", saved["base"])):
        raise ValueError("wrong archive branch")
    if not git(repo,"branch","--show-current") and not (job.out/"sync.json").exists():
        if git(repo,"status","--porcelain") or saved["base"] != backup.main_commit():
            raise ValueError("archive workspace changed")
        git(repo, "switch", "-c", branch, saved["base"])
    if git(repo,"branch","--show-current") != branch:
        raise ValueError("wrong archive workspace")
    return saved["base"]


def publish(job, repo, args, folder, paths, branch, base):
    check_repository(repo)
    rel = backup.relative(folder)
    names = sorted(rel+"/"+p for p in set(paths))
    if any(not re.fullmatch(r"[a-zA-Z0-9_./-]+", p) or ".." in p or
           (repo/p).resolve()!=repo/p or not (repo/p).is_file() for p in names):
        raise ValueError("unsafe backup path")
    snapshot = {p:backup.digest((repo/p).read_bytes()) for p in names}
    fixed.evidence(job.out/"public-files.json", snapshot)
    def guard():
        if (git(repo,"branch","--show-current") != branch or git(repo,"diff","--name-only")
                or git(repo,"ls-files","--others","--exclude-standard")
                or any(backup.digest((repo/p).read_bytes()) != h for p,h in snapshot.items())):
            raise ValueError("archive workspace changed")
    if git(repo,"rev-parse","HEAD") == base:
        git(repo, "add", "--", *names)
        guard()
        if sorted(git(repo,"diff","--cached","--name-only").splitlines()) != names:
            raise ValueError("staged files outside approved archive")
        git(repo, "commit", "-m", "归档已核对的独立回测 " + folder.name)
    guard()
    head = git(repo,"rev-parse","HEAD")
    if (git(repo,"rev-parse","HEAD^") != base or git(repo,"status","--porcelain")
            or sorted(git(repo,"diff","--name-only",base,head).splitlines()) != names
            or sorted(git(repo,"diff","--diff-filter=A","--name-only",base,head).splitlines()) != names):
        raise ValueError("only new files in one completed archive may be published")
    tool = args.pr_flow.resolve()
    scope = read(job.out/"plan.json")["experiment"]
    if tool.name != "pr_flow.py" or fingerprint(tool.read_text("utf8")) != scope["flow_sha"]:
        raise ValueError("PR tool changed")
    fixed.evidence(job.out/"publication.json", dict(branch=branch, head=head))
    git(repo, "push", "--set-upstream", "origin", "refs/heads/"+branch+":refs/heads/"+branch)
    if git(repo, "rev-parse", "@{upstream}") != head:
        raise ValueError("publication tracking changed")
    guard()
    result = subprocess.run([sys.executable, str(tool), "complete", "--project", str(repo),
        "--summary", "归档独立回测 " + folder.name, "--scope", "仅本场归档和临时导出原件 "+rel],
        cwd=repo, capture_output=True, timeout=3600, check=True)
    output = result.stdout.decode("utf8")
    matches = re.findall(r"(?m)^head: ([a-f0-9]{40})\s*$", output)
    if (len(matches)!=1 or "status: merge_complete" not in output
            or "status: cleanup_complete" not in output or git(repo,"rev-parse","HEAD")!=matches[0]
            or matches[0]!=backup.main_commit()):
        raise ValueError("archive merge unconfirmed")
    fixed.evidence(job.out/"merged.json", dict(commit=matches[0], branch=branch, head=head))


def recover_merge(job, repo, folder, branch):
    # The PR tool leaves this dedicated worktree detached on the merged tree.
    publication = read(job.out/"publication.json")
    head = publication["head"]
    rel = backup.relative(folder)
    if (publication["branch"] != branch or not re.fullmatch("[a-f0-9]{40}", head)
            or git(repo, "status", "--porcelain") or git(repo, "branch", "--show-current")
            or git(repo, "rev-parse", head+":"+rel) != git(repo,"rev-parse","HEAD:"+rel)):
        raise ValueError("unconfirmed detached merge")
    git(repo, "fetch", "origin", "main")
    git(repo, "merge-base", "--is-ancestor", "HEAD", "FETCH_HEAD")
    fixed.evidence(job.out/"merged.json", dict(publication, commit=git(repo,"rev-parse","HEAD")))


def sync(job, profile, proof, repo, folder, slot):
    from .sync_pipeline import sync_selected_backtest
    path = job.out/"sync.json"
    if not path.exists():
        marker = job.out/"sync-start.json"
        receipt = slot/(proof["token"]+".sync.json")
        if marker.exists():
            if read(marker) != dict(token=proof["token"]) or not receipt.is_file():
                raise ValueError("unresolved sync exports; inspect original request")
        else:
            with job.connection(profile) as context:
                job.account(context.pages[0], proof["history"]["account"], hashed=True)
                fixed.evidence(marker, dict(token=proof["token"]))
                options = {}
                if proof["history"].get("first_page"):
                    from .experiment import research
                    options["research"] = research(job, context.pages[0])
                    options["remaining"] = job.remaining
                result = sync_selected_backtest(context.pages[0], repo, proof["target"],
                    proof["receipt"], execution=job.out/"execution.json", slot_profile=profile, initial_experiment=True, **options)
            if result["status"] not in ("committed","unchanged"):
                raise ValueError("sync incomplete")
        result = read(receipt)
        if (result["proof"] != fingerprint(proof) or result["folder"] != str(folder)
                or not result["owned_exports"]):
            raise ValueError("sync or export ownership incomplete")
        captured = read(job.out/"research.json")
        if captured["export_owner"]["path"] != captured["export"]:
            raise ValueError("collection ownership mismatch")
        fixed.evidence(path, dict(token=proof["token"], folder=str(folder),
                       exports=[captured["export"], *result["owned_exports"]]))
    saved = read(path)
    if saved["token"] != proof["token"] or saved["folder"] != str(folder):
        raise ValueError("mixed archive")
    return saved["exports"]


def authority_for(job, slot, proof, scope, account):
    from .run_stage import validate_submission
    from types import SimpleNamespace

    token = proof["token"]
    submission = read(job.out/"submit-intent.json")
    permit = read(slot/(token+".experiment.json"))
    if (proof["experiment"] != fingerprint(scope) or permit["report"]["binding"] !=
            fingerprint([proof["target"], token, account, scope])
            or read(slot/(token+".submit.json")) != submission):
        raise ValueError("experiment authority changed")
    validate_submission(SimpleNamespace(slot=slot, token=token, out=job.out,
                        compile_intent=slot/(token+".compile.json")), submission)
    return permit, submission


def seal_local(job, plan, repository, *, resume=False):
    """Freeze local evidence before releasing the slot. This grants no publication or deletion rights."""
    from scripts.research import deployment

    scope = plan.get("experiment")
    proof = read(job.out/"execution.json")
    if not scope or proof.get("experiment") != fingerprint(scope):
        raise ValueError("experiment scope changed")
    if "local_archive" not in scope:
        return
    slot, token = job.slot, plan["token"]
    repo = repository.resolve()
    if (str(repo) != scope["local_archive"] or scope["publish"] or scope["clean"]
            or proof["token"] != token or proof["offline"] is not False
            or proof["target"] != scope["name"] or proof["run"] != plan["run"]
            or proof["history"]["account"] != fingerprint(plan["account"])):
        raise ValueError("local archive scope changed")
    folder = repo/"joinquant"/"strategies"/plan["baseline"]["project_id"]/"backtests"/deployment.folder_id(token)
    permit, submission = authority_for(job, slot, proof, scope, plan["account"])
    synced = read(slot/(token+".sync.json"))
    capture = read(job.out/"research.json")
    exports = [capture["export"], *synced["owned_exports"]]
    record = read(slot/(token+".json"))
    space.terminal_version(record)
    if (folder.resolve() != folder or synced["folder"] != str(folder)
            or not synced["owned_exports"] or synced["proof"] != fingerprint(proof)
            or read(slot/(token+".collected.json")) != synced["proof"]
            or permit != read(slot/(token+".preview.json"))
            or fingerprint(permit) != submission["approval"]
            or read(job.out/"sync.json") != dict(token=token, folder=str(folder), exports=exports)
            or sorted(exports) != space.owned_exports(slot, folder, proof)):
        raise ValueError("local sync evidence changed")
    info, raw, paths = getattr(job, "inspected", None) or backup.inspect(folder)
    if (record != read(job.out/"archived.json") or record["archive"] != info
            or record["history"] != proof["history_binding"] or not record["finished"]
            or raw != (job.out/"audit.jsonl").read_bytes()):
        raise ValueError("archive incomplete")
    owners = [space.verified_export(slot, proof, folder, name, record["ownership"]["space"], raw)[1]
              for name in exports]
    if owners[0] != capture["export_owner"]:
        raise ValueError("collection owner changed")
    files = {}
    for name in paths + [space.export_copy(item) for item in exports]:
        path = folder/name
        if path.resolve() != path or not path.is_relative_to(folder):
            raise ValueError("redirected archive file")
        files[name] = backup.digest(path.read_bytes())
    value = dict(execution=proof, approval=permit, scope=scope, archive=record,
                 submission=submission, exports=exports, owners=owners, files=files)
    receipt = slot/(token+".local.json")
    if receipt.resolve() != receipt or receipt.is_symlink():
        raise ValueError("redirected local receipt")
    if not resume and not receipt.exists():
        fixed.atomic_save(receipt, value)
    if read(receipt) != value:
        raise ValueError("local receipt changed")
    return info["object"]


def archive_run(job, args, profile, proof):
    from scripts.research import deployment
    from .experiment import stage
    from . import rehearsal
    from .run_stage import validate_submission
    from types import SimpleNamespace

    started = time.monotonic()
    plan = read(job.out/"plan.json")
    scope = plan["experiment"]
    repo = (args.repository or (rehearsal.LOCAL.parent if "local_archive" in scope else Path.cwd())).resolve()
    token, project = proof["token"], proof["baseline"]["project_id"]
    if not re.fullmatch("strategy-[0-9]{3,}", project):
        raise ValueError("wrong project directory")
    slot = fixed.slot_path(profile(), proof["history"]["account"], project)
    permit, submission = authority_for(job, slot, proof, scope, args.account)
    args.repository = repo
    folder = repo/"joinquant"/"strategies"/project/"backtests"/deployment.folder_id(token)
    if folder.resolve() != folder:
        raise ValueError("redirected archive")
    branch = "archive/"+token
    merged = job.out/"merged.json"
    with object_lock(repo/".local"/"joinquant-sync"/"publication"):
        if (args.public_backup and not merged.exists() and (job.out/"publication.json").exists()
                and not git(repo,"branch","--show-current")):
            recover_merge(job, repo, folder, branch)
        if args.public_backup and not merged.exists():
            base = start_branch(job, repo, branch, folder)
        exports = sync(job, profile(), proof, repo, folder, slot)
        # Publication and space management must never compete for the browser profile.
        if job.session:
            job.session.stack.close()
        state = read(slot/"state.json")
        if state["pending"] == token:
            step = stage(job, args, profile, "finish")
        if job.session and hasattr(job.session, "clock"):
            clock = job.session.clock
            clock.check()
            clock.data.setdefault("end", clock.data["last"])
            clock.save()
        if "local_archive" in scope:
            if state["pending"] == token:
                result = step.local_object
            else:
                job.slot = slot
                result = seal_local(job, plan, repo, resume=True)
            job.log(archive=result, delivery="local_complete", seconds=time.monotonic()-started)
            return
        info, raw, paths = backup.inspect(folder)
        record = read(slot/(token+".json"))
        if (record != read(job.out/"archived.json") or record["archive"] != info
                or record["history"] != proof["history_binding"] or not record["finished"]
                or raw != (job.out/"audit.jsonl").read_bytes()
                or sorted(exports) != space.owned_exports(slot, folder, proof)):
            raise ValueError("archive incomplete")
        job.log(archive=info["object"], seconds=time.monotonic()-started)
        if not args.public_backup:
            job.log(paused="public backup not authorized")
            return
        started = time.monotonic()
        if not merged.exists():
            publish(job, repo, args, folder, paths+[space.export_copy(p) for p in exports], branch, base)
        published = read(merged)
        if published != dict(read(job.out/"publication.json"), commit=published["commit"]):
            raise ValueError("publication record changed")
        job.log(merged=published["commit"], seconds=time.monotonic()-started)
        inputs = [job.out/name for name in ("plan.json", "public-files.json", "merged.json",
                  "publication.json", "archived.json", "execution.json", "sync.json", "research.json",
                  "submit-intent.json", "compile-intent.json")]
        inputs.extend(slot/(token+"."+name+".json") for name in (
            "submit", "compile", "preview", "experiment", "sync", "collected"))
        def stamps():
            return [backup.digest(file.read_bytes()) for file in inputs]
        frozen = stamps()
        def authority():
            if (stamps() != frozen or read(slot/(token+".preview.json")) != permit
                    or read(slot/(token+".experiment.json")) != permit
                    or read(slot/(token+".sync.json"))["proof"] != fingerprint(proof)
                    or read(slot/(token+".collected.json")) != fingerprint(proof)
                    or sorted(exports) != sorted([read(job.out/"research.json")["export"],
                       *read(slot/(token+".sync.json"))["owned_exports"]])):
                raise ValueError("authorization or records changed")
            validate_submission(SimpleNamespace(slot=slot, token=token, out=job.out,
                                compile_intent=slot/(token+".compile.json")), submission)
        authority()
        current = backup.main_commit()
        if current != published["commit"]:
            job.log(rechecking=current, reason="main advanced since publication")
        if not args.exclusive_clean:
            owners = [space.eligible(slot, proof, folder, name)[2] for name in exports]
            verified = backup.verify(folder, exports=owners)
            if verified["commit"] != current:
                raise ValueError("main changed during restore")
            job.log(verified=current, downloads=1, paused="exclusive cleanup not authorized")
            return
        started = time.monotonic()
        summary = space.clean_run(profile(), folder, proof, exports, current, authority=authority)
        job.log(cleanup=summary, seconds=time.monotonic()-started)
        if not summary["confirmed"]:
            raise ValueError("file receipts complete, capacity or neighbor evidence incomplete")
