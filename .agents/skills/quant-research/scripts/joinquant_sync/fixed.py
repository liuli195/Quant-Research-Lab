"""One approved project test slot, shared by all local worktrees on this machine."""

import json
import os
import re
import uuid

from .archive import IntegrityError, object_lock
from .rehearsal import fingerprint, read


def evidence(path, value):
    """Append-only checkpoint. Never adopt an unexpected object."""
    if not path.exists():
        with path.open("x", encoding="utf8") as stream:
            json.dump(value, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
    if read(path) != value:
        raise ValueError("checkpoint changed: " + path.name)


def index(rows):
    result = {}
    for row in rows:
        key = row["created_at"]
        if not key or not row["date_range"] or key in result:
            raise ValueError("unconfirmed_history")
        result[key] = (row["date_range"], row["status"])
    return result


def new_row(before, rows):
    old, now = index(before), index(rows)
    added = now.keys() - old.keys()
    if len(added) != 1 or not old.items() <= now.items():
        raise ValueError("unconfirmed_history")
    return next(row for row in rows if row["created_at"] in added)


def aliases(rows):
    return {
        value
        for row in rows
        for value in [row["detail_url"].split("=")[-1], *row["aliases"]]
    }


def remember(job, rows, *receipts):
    return sorted(
        set((job.state or {}).get("known_ids", []))
        | aliases(rows)
        | {url.split("=")[-1] for url in receipts}
    )


class LinkOwners:
    """Veto cross-run reuse, never establish execution identity from a link."""

    def __init__(self, slot):
        self.path = slot / "link-owners.json"
        self.links = read(self.path) if self.path.exists() else {}

    def claim(self, row, ids):
        owner = [row["created_at"], row["date_range"]]
        for value in ids:
            if self.links.setdefault(value, owner) != owner:
                raise IntegrityError("conflicting history alias: receipt_mismatch")

    def observe(self, rows):
        for row in rows:
            self.claim(row, aliases([row]))

    def save(self):
        if not self.path.exists() or read(self.path) != self.links:
            atomic_save(self.path, self.links)


def observe(job, rows):
    # Remember even a poll where the submitted run hasn't appeared yet.
    prior = index(job.state["history"]) if job.state else index(rows)
    old = [
        row
        for row in rows
        if prior.get(row["created_at"]) == (row["date_range"], row["status"])
    ]
    owners = LinkOwners(job.slot)
    anchor = job.state["anchor"] if job.state else job.anchor
    if anchor:
        owners.claim(anchor["history"], [anchor["receipt"].split("=")[-1]])
    owners.observe(old)
    owners.save()
    if not job.state:
        job.initial_ids = sorted(set(getattr(job, "initial_ids", [])) | aliases(old))
        return
    known = remember(job, old)
    if known != job.state["known_ids"]:
        checkpoint(job, dict(job.state, known_ids=known))


def current_row(job, intent, rows):
    item = new_row(intent["before"], rows)
    old = [row for row in rows if row["created_at"] != item["created_at"]]
    excluded = remember(job, [*intent["before"], *old])
    local = job.out / "receipt.json"
    if job.shared_receipt.exists():
        evidence(local, read(job.shared_receipt))
    elif local.exists():
        raise ValueError("receipt_mismatch")
    check_links(job, item, excluded=excluded)
    return item


def check_links(job, item, extra=(), excluded=()):
    incoming = aliases([item]) | set(job.state.get("current_ids", [])) | set(extra)
    if job.shared_receipt.exists():
        incoming.add(read(job.shared_receipt)["url"].split("=")[-1])
    if incoming.intersection(job.state.get("known_ids", [])) or incoming.intersection(excluded):
        raise ValueError("receipt_mismatch")
    owners = LinkOwners(job.slot)
    owners.claim(item, incoming)
    return owners, sorted(incoming)


def confirm(job, item, extra=()):
    owners, incoming = check_links(job, item, extra)
    owners.save()
    checkpoint(job, dict(job.state, current_ids=incoming))


def build_url(row):
    if row["counts"][0] == "0":
        return None  # The empty compilation column has no link.
    url = row.get("builds") or ""
    if not re.fullmatch(
        r"https://www[.]joinquant[.]com/algorithm/backtest/buildList\?algorithmId=[a-fA-F0-9]{32}",
        url,
    ):
        raise ValueError("unexpected compile history link")
    return url


def editor_row(rows, name, history):
    matches = [r for r in rows if r["name"] == name]
    if len(matches) != 1 or len(matches[0]["counts"]) != 2 or not (
        matches[0]["counts"][0].isdecimal() and matches[0]["counts"][1] == str(len(history))
    ):
        raise ValueError("slot missing or changed")
    url = matches[0]["url"]
    if not re.fullmatch(
        r"https://www[.]joinquant[.]com/algorithm/index/edit[?]algorithmId=[a-fA-F0-9]{32}&backtest="
        + str(len(history)),
        url,
    ):
        raise ValueError("unexpected editor")
    return matches[0]


def log_file(job, frame, create, *, short=False, completed=False, sample=None):
    """Run in the existing research workspace. Exclusive create or read-only stat."""
    from .research_cloud import workspace, _EXECUTE_JS, _FILE_JS
    from scripts.project_paths import project_root

    if sample is not None and (short or create or not completed):
        raise ValueError("unexpected formal log sample")
    library = frame.evaluate(_FILE_JS, dict(path="JQAuditLog.py", remove=False))
    if not library.get("ok") or library["content"].replace("\r\n", "\n") != (
        project_root() / "joinquant/libraries/JQAuditLog.py"
    ).read_text("utf8"):
        raise ValueError("unverified audit library")
    path = job.short_path if short else job.path
    prefix = "compile-" if short else ""
    token = path[:-6]
    if not re.fullmatch(r"jq93[a-f0-9]{32}[.]jsonl", path):
        raise ValueError("invalid log name")
    owner = job.out / (prefix+"ownership.json")
    space = fingerprint(workspace(frame))
    create = create and not owner.exists()
    if create:
        prior = frame.evaluate(_FILE_JS, dict(path=path, remove=False))
        if prior.get("ok") or prior.get("status") != 404:
            raise ValueError("log exists or absence not verified")
        job.save(
            prefix+"creation-intent.json", dict(path=path, space=space, token=token)
        )
    elif not owner.exists():
        raise ValueError("missing log ownership")
    code = f"""import os,json,stat,hashlib
p={path!r}
with open(p,{"'xb'" if create else "'rb'"}) as f:
    s=os.fstat(f.fileno())
    if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or os.path.islink(p) or not os.path.samestat(s,os.lstat(p)):
        raise ValueError("unsafe file")
    item=dict(dev=s.st_dev,ino=s.st_ino,ctime=s.st_ctime_ns,size=s.st_size)
    if {completed!r}:
        item["digest"]=hashlib.sha256(f.read()).hexdigest()
        if os.fstat(f.fileno()).st_ctime_ns != s.st_ctime_ns or not os.path.samestat(s,os.lstat(p)):
            raise ValueError("log changed while reading")
    print(json.dumps(item))"""
    request = getattr(job,"research_request",None)
    result = (dict(ok=True,stdout=request(code)) if request else
              frame.evaluate(_EXECUTE_JS, dict(code=code)))
    if not result.get("ok"):
        raise ValueError("exclusive log operation failed")
    file = json.loads(result["stdout"])
    digest = file.pop("digest", None)
    if (
        set(file) != {"dev", "ino", "ctime", "size"}
        or not file["ino"]
        or (not completed and file["size"] != 0)
    ):
        raise ValueError("empty log changed")
    doc = dict(
        space=space, path=path, file=file, token=token, slot=job.slot.name
    )
    if sample is None:
        current = frame.evaluate(_FILE_JS, dict(path=path, remove=False))
    if completed:
        original = read(owner)
        import hashlib
        # The fresh export already downloaded the body. Always verify it against
        # the live file descriptor, full digest and ownership checked above.
        if sample is None:
            sample = current["content"].encode() if current.get("ok") else None
        if (sample is None or len(sample) != file["size"]
                or hashlib.sha256(sample).hexdigest() != digest
                or dict(doc, file=original["file"]) != original
                or any(file[key] != original["file"][key] for key in ("dev", "ino"))):
            raise ValueError("log ownership changed")
        if not short:
            job.log_seal = file
        return sample
    if not current.get("ok") or current.get("content") != "":
        raise ValueError("log readback changed")
    evidence(owner, doc)
    job.log(exclusive=path)


def submission(job):
    intent = read(job.out / "submit-intent.json")
    if (
        read(job.shared_intent) != intent
        or intent["owner"] != fingerprint(read(job.out / "ownership.json"))
        or intent["binding"] != job.submission_binding()
        or intent["strategy"] != job.name
        or intent["slot"] != job.slot.name
        or intent["count"] != len(intent["before"])
        or index(intent["before"]) != index(job.state["history"])
    ):
        raise ValueError("submission evidence changed")
    return intent


def observations_root(repository):
    root = repository.resolve() / ".local" / "joinquant-sync" / "observations"
    if root.resolve() != root or (root / ".sync.lock").is_symlink():
        raise IntegrityError("unsafe observation path")
    return root


def observation_path(repository, folder):
    path = observations_root(repository) / folder.name / "aliases.jsonl"
    if path.resolve() != path:
        raise IntegrityError("unsafe observation path")
    return path


def recorded_aliases(repository, folder, source):
    # All callers hold the same repository lock through their final write.
    ids = {a["remote_id"] for a in source.get("aliases", [])}
    ids.add(source["url"].split("=")[-1])
    if not source.get("history_binding"):
        return ids
    path = observation_path(repository, folder)
    if path.exists():
        with path.open(encoding="utf8") as stream:
            for line in stream:
                saved = json.loads(line)
                if saved["history"] != source["history_binding"]:
                    raise IntegrityError("conflicting observation")
                ids.update(a["remote_id"] for a in saved["aliases"])
    return ids


def other_aliases(repository, folder):
    ids = set()
    for path in folder.parent.glob("*/manifest.json"):
        if path.parent == folder:
            continue
        if path.resolve() != path.absolute():
            raise IntegrityError("unsafe archive path")
        source = read(path)["source"]
        ids.update(recorded_aliases(repository, path.parent, source))
    return ids


def append_aliases(repository, folder, binding, ids, observed_at):
    if not ids:
        return
    path = observation_path(repository, folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf8") as stream:
        print(
            json.dumps(
                dict(
                    observed_at=observed_at,
                    history=binding,
                    aliases=[dict(remote_id=value) for value in sorted(ids)],
                )
            ),
            file=stream,
        )
        stream.flush()
        os.fsync(stream.fileno())


def save_completion(job, record):
    seal = job.out / "log-seal.json"
    if seal.exists():
        record["seal"] = read(seal)
    if "local_archive" in (read(job.out / "plan.json").get("experiment") or {}):
        from .space import terminal_version
        terminal_version(record)
    evidence(job.out / "archived.json", record)
    evidence(job.slot / (job.token + ".json"), record)


def finish(job, repository):
    from scripts.research import deployment
    from .backup import inspect

    proof = read(job.out / "execution.json")
    if proof["token"] != job.token or proof["target"] != job.name:
        raise ValueError("wrong execution")
    project = proof["baseline"]["project_id"]
    folder = (
        repository.resolve()
        / "joinquant"
        / "strategies"
        / project
        / "backtests"
        / deployment.folder_id(job.token)
    )
    if (
        folder.resolve() != folder
        or project != read(job.out / "plan.json")["baseline"]["project_id"]
    ):
        raise ValueError("wrong project")
    job.inspected = inspect(folder)
    info, raw, _ = job.inspected
    manifest = read(folder / "manifest.json")
    deployment.verify_archived(proof, proof["scenario"], manifest, folder)
    if raw != (job.out / "audit.jsonl").read_bytes():
        raise ValueError("archive log changed")
    owner = read(job.out / "ownership.json")
    creation = read(job.out / "creation-intent.json")
    intent = submission(job)
    if "report" in intent:
        from .run_stage import check_pair
        check_pair(job, intent, (job.out/"compile-audit.jsonl").read_bytes())
    history = read(job.out / "submitted-history.json")
    current = current_row(job, intent, history)
    archived_ids = recorded_aliases(repository, folder, manifest["source"])
    conflicting = set(remember(job, intent["before"])) | other_aliases(repository, folder)
    if (archived_ids | aliases([current]) | set(job.state.get("current_ids", []))).intersection(conflicting):
        raise ValueError("receipt_mismatch")
    receipt = read(job.shared_receipt)
    if (
        receipt["url"] != proof["receipt"]
        or receipt["binding"] != proof["receipt_binding"]
    ):
        raise ValueError("receipt_mismatch")
    if (
        creation != dict(token=job.token, space=owner["space"], path=job.path)
        or deployment.history_identity(current)
        != deployment.history_identity(proof["history"])
        or current["status"] != "done"
        or proof["history"]["account"]
        != fingerprint(read(job.out / "plan.json")["account"])
        or owner["token"] != job.token
        or owner["slot"] != job.slot.name
        or owner["path"] != info["source"]
    ):
        raise ValueError("ownership changed")
    confirm(job, current, archived_ids)
    from datetime import datetime, timezone

    append_aliases(
        repository,
        folder,
        proof["history_binding"],
        set(job.state["current_ids"]) - archived_ids,
        datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
    )
    record = dict(
        ownership=owner,
        archive=info,
        history=proof["history_binding"],
        account=proof["history"]["account"],
        strategy=job.name,
        finished=True,
    )
    capture = job.out / "research.json"
    if capture.exists() and (export := read(capture).get("export_owner")):
        from .space import keep_export
        if export["path"] != read(capture)["export"] or export["space"] != owner["space"]:
            raise ValueError("collection export mismatch")
        keep_export(job.slot, folder, proof, export, (job.out/"facts.json").read_bytes(), raw)
    save_completion(job, record)
    # Keep the last verified source and history for the next use.
    return dict(
        anchor=job.state["anchor"] or proof,
        name=job.name,
        previous=proof, defaults=job.state.get("defaults"),
        closed_failures=job.state.get("closed_failures", []),
        known_ids=sorted(
            set(remember(job, history, proof["receipt"]))
            | set(job.state["current_ids"])
            | archived_ids
        ),
        history=history,
        pending=None,
    )


def atomic_save(path, state):
    tmp = path.parent / (uuid.uuid4().hex + ".tmp")
    evidence(tmp, state)
    os.replace(tmp, path)


def checkpoint(job, state):
    atomic_save(job.slot / "state.json", state)
    job.state = state


def slot_path(profile, account, project):
    slot = profile.parent / "joinquant-fixed" / fingerprint([account, project])
    if slot.resolve() != slot.absolute():
        raise ValueError("unsafe slot")
    return slot


def dispatch(job, args, plan, profile):
    if (
        not job.shared
        or not args.target.startswith("【测试】")
        or not args.target[4:].strip()
    ):
        raise ValueError("explicit project test target required")
    job.name = args.target
    account = fingerprint(plan["account"])
    job.slot = slot_path(profile, account, plan["baseline"]["project_id"])
    with object_lock(job.slot):
        path = job.slot / "state.json"
        job.state = read(path) if path.exists() else None
        if job.state and (
            job.state["name"] != job.name
            or job.state["pending"] not in (None, job.token)
        ):
            raise ValueError("pending or different fixed strategy")
        job.shared_receipt = job.slot / (job.token + ".receipt.json")
        job.shared_intent = job.slot / (job.token + ".submit.json")
        job.compile_intent = job.slot / (job.token + ".compile.json")
        if job.compile_intent.exists() and args.operation in ("bind", "upload", "compile"):
            raise ValueError("already_requested_use_status")
        if job.shared_intent.exists():
            if args.operation in ("bind", "upload", "submit", "compile", "compile-status", "compile-close"):
                raise ValueError("already_requested_use_status")
            if args.operation in ("status", "collect"):
                evidence(job.out / "submit-intent.json", read(job.shared_intent))
        job.reservation = job.slot / "runs" / (args.run + ".json")
        if job.reservation.exists() and read(job.reservation) != dict(token=job.token):
            raise ValueError("run already registered; check original status")
        if args.operation == "bootstrap":
            scope = plan.get("experiment", {})
            if (not scope.get("new_position") or scope["name"] != job.name
                    or (job.state and job.state["pending"] != job.token)
                    or ((job.state or job.reservation.exists()) and not (job.slot/"created.json").exists())
                    or (job.out / "binding.json").exists()):
                raise ValueError("new project required")
        elif args.operation == "bind":
            anchor = read(args.anchor) if args.anchor else (job.state or {}).get("anchor")
            if not anchor:
                if (not job.state or args.anchor or not job.state.get("failed_form")
                        or job.state["previous"] or (job.out / "upload.json").exists()):
                    raise ValueError("fixed anchor required")
                job.anchor = None
                return job.remote(args, profile)
            if anchor["run"] == args.run or (
                job.state
                and not job.state["pending"]
                and (job.state["previous"] or {}).get("run") == args.run
            ):
                raise ValueError("run already registered; check original status")
            if (
                anchor["history"]["account"] != account
                or anchor["baseline"]["project_id"] != plan["baseline"]["project_id"]
                or anchor["offline"] is not False
                or anchor["ordinal"] != "1"
                or (job.state and job.state["anchor"] != anchor)
            ):
                raise ValueError("wrong fixed anchor")
            if (job.out / "upload.json").exists() or (
                job.out / "create-intent.json"
            ).exists():
                raise ValueError("already bound")
            job.anchor = anchor
        elif not job.state or job.state["pending"] != job.token:
            raise ValueError("no matching reservation")
        if args.operation == "finish":
            with object_lock(observations_root(args.repository)):
                state = finish(job, args.repository)
                scope = plan.get("experiment")
                if scope or read(job.out / "execution.json").get("experiment"):
                    from .publication import seal_local
                    job.local_object = seal_local(job, plan, args.repository)
                if getattr(job,"session",None):
                    job.remaining()
                checkpoint(job, state)
            job.log(archived=True)
            return
        job.remote(args, profile)
