"""Opt-in, single-object cleanup of completed fixed runs."""

from contextlib import nullcontext
import gzip
import json
from pathlib import Path
import re

from . import archive, backup, cleanup, fixed


def export_copy(name):
    if not re.fullmatch(r"jq_auto_exports/archive_sync_[a-f0-9]{32}\.json", name):
        raise ValueError("unknown export")
    return "exports/" + Path(name).name + ".gz"


def root(slot, token):
    if not re.fullmatch(r"jq93[a-f0-9]{32}", token):
        raise ValueError("invalid run")
    return slot / "cleanup" / token


def check_export(proof, owner, raw, audit):
    from .sync_pipeline import _research_remote_fingerprint

    if (
        owner.get("dev") is None or not owner.get("ctime") or not owner["ino"]
        or owner["size"] != len(raw)
        or owner["sha256"] != backup.digest(raw)
        or _research_remote_fingerprint(dict(bundle=json.loads(raw), attribution=audit))
        != proof["history"]["facts"]
    ):
        raise ValueError("export does not belong to this run")


def keep_export(slot, folder, proof, owner, raw, audit):
    """Keep the exact original including volatile metadata, outside frozen tables."""
    copy = folder / export_copy(owner["path"])
    journal = root(slot, proof["token"]) / Path(owner["path"]).name
    if copy.resolve() != copy.absolute() or journal.resolve() != journal.absolute():
        raise ValueError("redirected export")
    check_export(proof, owner, raw, audit)
    copy.parent.mkdir(parents=True, exist_ok=True)
    if not copy.exists():
        with copy.open("xb") as stream:
            stream.write(gzip.compress(raw, mtime=0))
    if gzip.decompress(copy.read_bytes()) != raw:
        raise ValueError("export backup changed")
    journal.mkdir(parents=True, exist_ok=True)
    fixed.evidence(
        journal / "owner.json", dict(owner=owner, history=proof["history_binding"])
    )


class ExclusiveFiles:
    def __init__(self, frame):
        self.frame = frame
        self.account = cleanup.workspace(frame)

    def recheck(self):
        if hasattr(self,"batch"):
            self.batch.stats.update(stage="history",file=self.source)
            with self.batch.timer("history_seconds"):
                return self.check_history()
        return self.check_history()

    def check_history(self):
        from . import trial
        from scripts.research import deployment

        page = self.frame.page.context.new_page()
        try:
            proof = self.proof
            name = proof["target"]
            account = proof["history"]["account"]
            job = trial.Trial(self.slot)
            batch = getattr(self, "batch", None)
            quick = bool(batch and batch.scanned)
            options = {}
            if quick:
                options.update(quick=True, account=account, remaining=batch.remaining)
            else:
                job.account(page, account, hashed=True)
            state = fixed.read(self.slot / "state.json")
            if batch:
                options["inventory"] = batch.simulations
            names = {name, (state.get("anchor") or {}).get("target")}
            if any(row["name"] in names for row in trial.discover_active_simulations(page, **options)):
                raise ValueError("active simulation")
            if not quick:
                listing = job.listing(page)
            history = (trial.discover_history_targets(page,name,listed=True, location=batch.location)
                       if batch else trial.discover_history_targets(page,name))
            if batch:
                batch.stats["history_checks"] += 1
            if not quick:
                fixed.editor_row(listing, name, history)
            state = fixed.read(self.slot / "state.json")
            if (
                state["pending"] is not None
                or state["name"] != name
                or fixed.index(history) != fixed.index(state["history"])
            ):
                raise ValueError("changed or in-use history")
            from .sync_pipeline import select_execution

            if hasattr(self,"batch"):
                return self.check_group(page, state, history)
            matched = 0
            for row in history:
                if row["status"] not in ("done", "failed"):
                    raise ValueError("unfinished history")
                code, _ = trial.read_backtest_source(page, row["detail_url"])
                if not code.strip():
                    raise ValueError("history source missing")
                if (
                    self.source != proof["token"] + ".jsonl"
                    and Path(self.source).name in code
                ):
                    raise ValueError("history uses this export")
                if row["created_at"] == proof["history"]["created_at"]:
                    if row["status"] != "done":
                        raise ValueError("unfinished target")
                    original = select_execution(
                        history,
                        proof,
                        name,
                        proof["receipt"],
                        fixed.LinkOwners(self.slot),
                        set(),
                        set(),
                    )
                    deployment.archive_target(
                        proof, original, code.replace("\r\n", "\n")
                    )
                    matched += 1
                elif proof["token"] in code:
                    raise ValueError("another run uses this log")
            if matched != 1:
                raise ValueError("nonunique run")
        finally:
            page.close()

    def check_group(self, page, state, history):
        from . import browser
        from .sync_pipeline import select_execution
        from scripts.research import deployment

        batch = self.batch
        batch.check()
        ids = [row.get("source_id") for row in history]
        if not all(ids) or len(set(ids)) != len(history):
            raise ValueError("missing or duplicate history identity")
        anchor = state.get("anchor")
        for row in history:
            if row["status"] not in ("done","failed"):
                raise ValueError("unfinished history")
            if row["name"] != state["name"] and not (
                    anchor and row["name"] == anchor["target"]
                    and row["created_at"] == anchor["history"]["created_at"]
                    and row["date_range"] == anchor["history"]["date_range"]):
                raise ValueError("wrong strategy history")
        identity = [dict(deployment.history_identity(r), status=r["status"]) for r in history]
        if batch.scanned and batch.identity != identity:
            raise ValueError("history changed")
        selected = {}
        for value in batch.group:
            proof = value["execution"]
            if proof["target"] != state["name"] or proof["history"]["created_at"] in selected:
                raise ValueError("ambiguous slot")
            original = select_execution(history, proof, state["name"], proof["receipt"],
                                        batch.owners, set(), set())
            selected[original["created_at"]] = (proof, original)
        if batch.scanned:
            return
        batch.stats["histories"] += 1
        batch.stats["rows"] += len(history)
        for row, source in zip(history, ids):
            batch.check()
            batch.stats["source_reads"] += 1
            version, = browser.fetch_simulation_code_versions(page, [dict(sourceBacktestId=source)])
            code = version["code"].replace("\r\n", "\n")
            if not code.strip() or version["source_backtest_id"] != source:
                raise ValueError("history source missing")
            for value in batch.group:
                if any(Path(path).name in code for path in value["exports"]):
                    raise ValueError("history uses this export")
                proof = value["execution"]
                if proof["history"]["created_at"] != row["created_at"] and proof["token"] in code:
                    raise ValueError("another run uses this log")
            if row["created_at"] in selected:
                proof, original = selected[row["created_at"]]
                deployment.archive_target(proof, original, code)
        batch.identity, batch.scanned = identity, True

    def quota_display(self):
        # The page may be stale. Record its literal display, never infer a release.
        from playwright.sync_api import Error

        try:
            values = self.frame.locator("#show-disk-usage").all_text_contents()
        except Error:
            return None
        if len(values) != 1:
            return None
        value = values[0].strip()
        if re.fullmatch(r"\d+(?:\.\d+)?\s*[KMG]B?\s*/\s*\d+(?:\.\d+)?\s*[KMG]B?", value):
            return value
        return None

    def request(self, source, action, expected=None):
        from .research_cloud import _EXECUTE_JS

        if cleanup.workspace(self.frame) != self.account:
            raise ValueError("workspace changed")
        program = Path(__file__).with_name("trash_kernel.py").read_text("utf8")
        changing = action != "inspect"
        if hasattr(self,"batch"):
            self.batch.stats.update(stage=action,file=source)
            if changing:
                self.authority()
            program += f"\nprint(json.dumps(operate({source!r},{action!r},{expected!r},until={self.until!r})))"
            return self.batch.request(program)
        display = self.quota_display() if changing else None
        program += f"""
_before = usage({source!r}) if {changing!r} else None
_item = operate({source!r}, {action!r}, {expected!r}, until={getattr(self,"until",None)!r})
print(json.dumps(dict(item=_item, before=_before, after=usage({source!r}) if {changing!r} else None)))
"""
        if changing and hasattr(self, "authority"):
            self.authority()
        result = self.frame.evaluate(_EXECUTE_JS, dict(code=program))
        if not result.get("ok"):
            raise ValueError("unconfirmed research operation")
        reply = json.loads(result["stdout"].strip())
        if changing:
            self.measurement = dict(
                before=reply["before"],
                after=reply["after"],
                display_before=display,
                display_after=self.quota_display(),
            )
        return reply["item"]


def verified_export(slot, proof, folder, export, workspace, audit):
    copy = folder / export_copy(export)
    journal = root(slot, proof["token"]) / Path(export).name
    path = journal / "owner.json"
    if path.resolve() != path or copy.resolve() != copy:
        raise ValueError("redirected export")
    saved = fixed.read(path)
    extra = saved["owner"]
    if (saved["history"] != proof["history_binding"] or extra["path"] != export
            or extra["space"] != workspace):
        raise ValueError("unowned export")
    check_export(proof, extra, gzip.decompress(copy.read_bytes()), audit)
    return journal, extra


def terminal_version(run):
    info, original = run["archive"], run["ownership"]["file"]
    version = dict(original, size=info["bytes"], sha256=info["sha256"])
    seal = run.get("seal")
    if (not seal or not seal.get("ctime") or not original.get("ino")
            or original.get("dev") is None or original["size"] != 0
            or any(seal.get(k) != version[k] for k in ("dev", "ino", "size"))):
        raise ValueError("missing or invalid terminal file stamp")
    return dict(version, ctime=seal["ctime"])


def eligible(slot, proof, folder, export, *, inspected=None):
    token = proof["token"]
    directory = root(slot, token)
    state = fixed.read(slot / "state.json")
    run = fixed.read(slot / (token + ".json"))
    owner = run["ownership"]
    intent = fixed.read(slot / (token + ".submit.json"))
    info, audit, _ = inspected or backup.inspect(folder)
    source = token + ".jsonl"
    if (
        state["pending"] is not None
        or not run["finished"]
        or not proof["target"].startswith("【测试】")
        or run["strategy"] != proof["target"]
        or state["name"] != run["strategy"]
        or run["account"] != proof["history"]["account"]
        or run["history"] != proof["history_binding"]
        or not run["history"]
        or run["archive"] != info
        or info["source"] != source
        or owner["slot"] != slot.name
        or intent["slot"] != slot.name
        or owner["token"] != token
        or owner["path"] != source
        or owner["file"]["size"] != 0
        or not owner["file"]["ino"]
        or intent["owner"] != fixed.fingerprint(owner)
    ):
        raise ValueError("not an exclusive completed test run")
    if any(path.exists() for path in cleanup.paths(folder)):
        raise ValueError("existing legacy cleanup")
    journal = directory / "log"
    extra = None
    if export is None:
        version = terminal_version(run)
    else:
        journal, extra = verified_export(slot, proof, folder, export, owner["space"], audit)
        source, version = export, extra
    if journal.resolve() != journal or journal.is_symlink():
        raise ValueError("unsafe journal")
    return (
        journal,
        dict(
            source=source,
            version=version,
            history=run["history"],
            space=owner["space"],
            account=run["account"],
            archive=info,
        ),
        extra,
    )


def check_item(item, observed, location):
    if observed["location"] != location:
        raise ValueError("unexpected location")
    if location == "missing":
        return
    file = observed["file"]
    if any(file[k] != item["version"][k] for k in ("ino", "dev", "size", "sha256")):
        raise ValueError("file identity changed")
    if location == "trash" and (
        observed["name"] != Path(item["source"]).name or not observed["info"]["ino"]
    ):
        raise ValueError("ambiguous trash item")


def saved(path):
    if path.is_symlink():
        raise ValueError("redirected evidence")
    return cleanup._read(path) if path.exists() else None


def result(stage, plan, after):
    before = plan["before"]["file"]["allocated"]
    return dict(
        status={"trash": "isolated", "purge": "purged", "restore": "restored"}[stage],
        plan=plan,
        after=after,
        allocated_before=before,
        allocated_after=None if stage == "purge" else after["file"]["allocated"],
        space_confirmed=False,
    )


def validate(plan, item):
    cleanup.require_backup(plan["backup"])
    if (
        plan["item"] != item
        or any(plan["backup"][k] != v for k, v in item["archive"].items())
        or plan["confirm"]
        != cleanup.checksum({k: v for k, v in plan.items() if k != "confirm"})
    ):
        raise ValueError("changed cleanup plan")


def change(store,item,stage,current,destination):
    after = store.request(item["source"], stage, current)
    check_item(item, after, destination)
    if hasattr(store,"batch"):
        if stage=="trash":
            store.batch.isolated[item["source"]] = fixed.fingerprint(after)
        elif stage=="purge":
            store.batch.isolated.pop(item["source"],None)
            store.batch.purged[item["source"]]=current["file"]["allocated"]
    return after


def transition(
    store, folder, journal, item, extra, action, stage, confirm, parent=None
):
    intent = journal / (stage + "-intent.json")
    ack = journal / (stage + "-ack.json")
    receipt = journal / (stage + "-receipt.json")
    pending = saved(intent)
    completed = saved(receipt)
    if (
        pending
        and parent
        and action == "clean"
        and stage == "purge"
        and confirm == parent
    ):
        if pending["parent"] != parent or pending["action"] != action:
            raise ValueError("wrong parent approval")
        confirm = pending["confirm"]
    if completed:
        if (
            not pending
            or pending != completed["plan"]
            or completed["after"] != saved(ack)
        ):
            raise ValueError("missing cleanup evidence")
        validate(pending, item)
        if pending["stage"] != stage or pending["action"] != action:
            raise ValueError("wrong cleanup action")
        if confirm and confirm != pending["confirm"]:
            raise ValueError("already processed")
        return dict(completed, measurement=saved(journal / (stage + "-usage.json")))

    window = getattr(store, "window", None)
    proof = window(item, check_head=not confirm) if window else backup.verify(folder, export=extra)
    cleanup.require_backup(proof)
    store.recheck()
    current = store.request(item["source"], "inspect")
    destination = {"trash": "trash", "purge": "missing", "restore": "source"}[stage]
    if pending:
        validate(pending, item)
        if (
            any(proof[k] != v for k, v in pending["backup"].items() if k != "commit")
            or pending["action"] != action
            or pending["stage"] != stage
            or pending["parent"] != parent
        ):
            raise ValueError("pending approval changed")
        if not confirm:
            return dict(
                status="pending",
                location=current["location"],
                confirm=parent or pending["confirm"],
            )
        if confirm != pending["confirm"]:
            raise ValueError("wrong recovery approval")
        # A newly isolated original can be identified positively. Disappearance cannot.
        if proof != pending["backup"]:
            evidence = journal / (stage + "-recheck-" + proof["commit"] + ".json")
            if not saved(evidence):
                cleanup._record(evidence, proof)
        after = saved(ack)
        if after is None:
            if window and current == pending["before"]:
                check_item(item, current, "source" if stage == "trash" else "trash")
                if window(item) != proof:
                    raise ValueError("changed recovery approval")
                after = change(store,item,stage,current,destination)
                cleanup._record(ack, after)
                if getattr(store, "measurement", None):
                    cleanup._record(journal/(stage+"-usage.json"), store.measurement)
            elif stage != "trash" or current["location"] != "trash":
                raise ValueError("no acknowledgement; preserve and investigate")
            else:
                check_item(item, current, "trash")
                if current["file"]["mtime"] != pending["before"]["file"]["mtime"]:
                    raise ValueError("isolated content changed")
                after = current
                cleanup._record(ack, after)
        plan = pending
    else:
        check_item(item, current, "source" if stage == "trash" else "trash")
        if (
            stage != "trash"
            and current != verified_stage(journal, item, "trash")["after"]
        ):
            raise ValueError("trash item replaced")
        if stage == "trash" and current["file"]["ctime"] != item["version"]["ctime"]:
            raise ValueError("file modified since capture")
        plan = dict(
            action=action,
            stage=stage,
            item=item,
            backup=proof,
            before=current,
            parent=parent,
        )
        plan["confirm"] = cleanup.checksum(plan)
        validate(plan, item)
        if not confirm:
            return dict(status="preview", **plan)
        if confirm != plan["confirm"] and not (
            stage == "purge" and action == "clean" and confirm == parent
        ):
            raise ValueError("preview changed")
        if not window and not eligible_from_disk(folder, item, extra):
            raise ValueError("local backup changed")
        if window and window(item) != proof:
            raise ValueError("backup changed before operation")
        cleanup._record(intent, plan)
        after = change(store,item,stage,current,destination)
        if (
            destination != "missing"
            and after["file"]["mtime"] != current["file"]["mtime"]
        ):
            raise ValueError("object changed during transition")
        cleanup._record(ack, after)
        if getattr(store, "measurement", None):
            try:
                cleanup._record(journal / (stage + "-usage.json"), store.measurement)
            except OSError:
                pass  # Missing observation stays unknown; the response is already durable.
    check_item(item, after, destination)
    if store.request(item["source"], "inspect") != after:
        raise ValueError("unconfirmed final state")
    done = result(stage, plan, after)
    cleanup._record(receipt, done)
    return dict(done, measurement=saved(journal / (stage + "-usage.json")))


def eligible_from_disk(folder, item, extra):
    if backup.inspect(folder)[0] != item["archive"]:
        return False
    if extra:
        raw = gzip.decompress((folder / export_copy(extra["path"])).read_bytes())
        return backup.digest(raw) == extra["sha256"]
    return True


def run(args, profile, folder):
    proof = fixed.read(args.execution)
    if proof.get("offline") is not False:
        raise ValueError("live execution required")
    account = proof["history"]["account"]
    slot = fixed.slot_path(profile, account, proof["baseline"]["project_id"])
    action = args.action or "trash"
    confirm = getattr(args, "confirm", None)
    if args.command == "cleanup-execute" and (
        not args.exclusive or not re.fullmatch("[0-9a-f]{64}", confirm or "")
    ):
        raise ValueError("explicit exclusive window and confirmation required")
    if not slot.is_dir() or (slot / ".sync.lock").is_symlink():
        raise ValueError("missing fixed slot")
    with archive.object_lock(slot):
        journal, item, extra = eligible(slot, proof, folder, args.export)
        with cleanup.connect(profile, account) as store:
            store.slot, store.proof, store.source = slot, proof, item["source"]
            if fixed.fingerprint(store.account) != item["space"]:
                raise ValueError("wrong workspace")
            for stage in ("purge", "restore"):
                if (journal / (stage + "-intent.json")).exists() and not (
                    action == stage or (stage == "purge" and action == "clean")
                ):
                    raise ValueError("conflicting final operation")
            if action in ("restore", "purge"):
                if not saved(journal / "trash-receipt.json"):
                    raise ValueError("verified isolation required")
                return transition(
                    store, folder, journal, item, extra, action, action, confirm
                )
            moved = transition(
                store, folder, journal, item, extra, action, "trash", confirm
            )
            if (
                action == "clean"
                and not confirm
                and (journal / "purge-intent.json").exists()
            ):
                return transition(
                    store,
                    folder,
                    journal,
                    item,
                    extra,
                    action,
                    "purge",
                    None,
                    moved["plan"]["confirm"],
                )
            if action != "clean" or moved["status"] != "isolated" or not confirm:
                return moved
            if moved["plan"]["action"] != "clean":
                raise ValueError("separate purge approval required")
            return transition(
                store, folder, journal, item, extra, action, "purge", confirm, confirm
            )


def verified_stage(journal, item, stage):
    pending = saved(journal / (stage + "-intent.json"))
    reply = saved(journal / (stage + "-ack.json"))
    receipt = saved(journal / (stage + "-receipt.json"))
    if not pending or reply is None or not receipt:
        raise archive.IntegrityError("unresolved cleanup request")
    validate(pending, item)
    check_item(
        item, reply, {"trash": "trash", "purge": "missing", "restore": "source"}[stage]
    )
    if pending["stage"] != stage or receipt != result(stage, pending, reply):
        raise archive.IntegrityError("conflicting cleanup receipt")
    return receipt


def recover(folder, slot, token, source, url, code):
    journal = root(slot, token) / "log"
    if not journal.exists():
        return None
    plan = saved(journal / "trash-intent.json")
    if not plan or journal.resolve() != journal:
        raise archive.IntegrityError("unresolved cleanup request")
    item = plan["item"]
    move = verified_stage(journal, item, "trash")
    info, raw, _ = backup.inspect(folder)
    record = fixed.read(slot / (token + ".json"))
    if (
        info != item["archive"]
        or info != record["archive"]
        or record["ownership"]["space"] != item["space"]
        or record["history"] != item["history"]
        or not record["finished"]
        or source != token + ".jsonl"
        or source != item["source"]
        or (source, url, code) != (info["source"], info["url"], info["code"])
    ):
        raise archive.IntegrityError("cleanup evidence mismatch")
    for stage in ("restore", "purge"):
        if any(journal.glob(stage + "-*.json")):
            final = verified_stage(journal, item, stage)
            if final["plan"]["before"] != move["after"]:
                raise archive.IntegrityError("conflicting isolation receipt")
            if stage == "restore":
                return None

    def read_backup(account, observed):
        if fixed.fingerprint(account) != item["space"] or observed is not None:
            raise archive.IntegrityError("conflicting source")
        return raw

    return read_backup


def owned_exports(slot, folder, proof):
    directory = root(slot, proof["token"])
    if directory.resolve() != directory:
        raise ValueError("redirected run directory")
    names = []
    for child in directory.iterdir() if directory.exists() else ():
        if child.name == "log":
            continue
        if child.resolve() != child or not child.is_dir():
            raise ValueError("unexpected ownership record")
        path = fixed.read(child/"owner.json")["owner"]["path"]
        if child.name != Path(path).name:
            raise ValueError("export name mismatch")
        names.append(path)
    copies = folder/"exports"
    expected = sorted(export_copy(name) for name in names)
    if copies.resolve() != copies or (copies.exists() and
            sorted("exports/"+p.name for p in copies.iterdir()) != expected) or (expected and not copies.exists()):
        raise ValueError("export inventory changed")
    return sorted(names)


def completed_summary(profile, folder, value, prior):
    """Reuse a terminal report only after checking every original pair of receipts."""
    if not prior or not prior.get("confirmed"):
        return None
    proof = value["execution"]
    slot = fixed.slot_path(profile, proof["history"]["account"], proof["baseline"]["project_id"])
    with archive.object_lock(slot):
        from .batch import sealed,capacity_ok
        inspected = sealed(folder,value) if "capacity" in prior else backup.inspect(folder)
        items = [eligible(slot,proof,folder,name,inspected=inspected)
                 for name in [None,*value["exports"]]]
        if any(any(journal.glob("restore-*")) for journal,_,_ in items):
            raise ValueError("restore requested")
        records = prior.get("capacity",{}).get("receipts")
        details = {} if records is not None else None
        current = summary(items,None,prior["commit"],batched="capacity" in prior,details=details)
        if details is not None and any(records.get(k)!=v for k,v in details.items()):
            raise ValueError("changed isolation evidence")
        confirmed = capacity_ok(prior["capacity"]) if "capacity" in prior else current["confirmed"]
        if "capacity" in prior and any(prior["capacity"]["expected"].get(f["source"])!=f["allocated"]
                                       for f in current["files"]):
            raise ValueError("changed capacity evidence")
        if not confirmed or current["files"]!=prior["files"]:
            raise ValueError("completed report changed")
    return prior


def clean_run(profile, folder, proof, exports, commit, *, authority, until=None, batch=None):
    """Caller supplies the frozen sync+collection list and the approved merge commit."""
    account = proof["history"]["account"]
    slot = fixed.slot_path(profile, account, proof["baseline"]["project_id"])
    if (proof.get("offline") is not False or not slot.is_dir() or (slot/".sync.lock").is_symlink()
            or not re.fullmatch("[0-9a-f]{40}", commit)):
        raise ValueError("exclusive completed run required")
    connection = batch.connection(account) if batch else cleanup.connect(profile, account)
    grouped = batch is not None and batch.slot is not None
    if grouped and batch.slot != slot:
        raise ValueError("wrong locked slot")
    with (nullcontext() if grouped else archive.object_lock(slot)), connection as store:
        def inventory():
            authority()
            if sorted(exports) != owned_exports(slot, folder, proof) or any(p.exists() for p in cleanup.paths(folder)):
                raise ValueError("unconfirmed export set")
            token = proof["token"]
            paths = [slot/name for name in ("state.json", token+".json", token+".submit.json")]
            paths.extend(root(slot,token)/Path(name).name/"owner.json" for name in exports)
            if any(p.resolve() != p for p in paths):
                raise ValueError("redirected evidence")
            return [backup.digest(path.read_bytes()) for path in paths]

        frozen = inventory()
        if batch:
            from .batch import sealed
            value = batch.selected[backup.relative(folder)]
            if value["execution"]!=proof or value["exports"]!=exports or commit!=batch.commit:
                raise ValueError("cleanup window changed")
            inspected = sealed(folder,value)
        else:
            inspected = backup.inspect(folder)
        items = [eligible(slot, proof, folder, source, inspected=inspected) for source in [None, *exports]]
        if len({(item["version"]["dev"], item["version"]["ino"]) for _, item, _ in items}) != len(items):
            raise ValueError("duplicate physical object")
        if grouped:
            for _, item, _ in items:
                physical = item["version"]["dev"], item["version"]["ino"]
                if physical in batch.identities:
                    raise ValueError("duplicate physical object")
                batch.identities.add(physical)
        store.slot, store.proof = slot, proof
        store.authority = authority
        store.until = until
        space = fixed.fingerprint(store.account)
        def observe(item):
            if grouped:
                batch.check()
            if space != item["space"] or account != item["account"]:
                raise ValueError("workspace changed")
            store.source = item["source"]
            if not grouped or not batch.scanned:
                store.recheck()
            return store.request(store.source, "inspect")

        completed = {}
        for journal, item, extra in items:
            current = observe(item)
            if any(journal.glob("restore-*")):
                raise ValueError("restore already requested")
            if batch and batch.segments and current["location"]=="trash":
                moved = verified_stage(journal,item,"trash")
                if (current != moved["after"] or not current["info"].get("allocated")
                        or not current["info"].get("size")):
                    raise ValueError("trash item replaced")
                batch.receipts[item["source"]] = isolation_details(current)
                batch.resumed[item["source"]] = batch.receipts[item["source"]]["stamp"]
            if (journal/"purge-receipt.json").exists():
                moved = verified_stage(journal, item, "trash")
                done = verified_stage(journal, item, "purge")
                if done["plan"]["before"] != moved["after"]:
                    raise ValueError("isolation receipt mismatch")
                if batch:
                    batch.completed[item["source"]] = done["allocated_before"]
                    batch.receipts[item["source"]] = isolation_details(moved["after"])
                if current != done["after"]:
                    raise ValueError("removed name reused")
                completed[item["source"]] = done
            elif not (journal/"trash-intent.json").exists():
                check_item(item, current, "source")
                if current["file"]["ctime"] != item["version"]["ctime"]:
                    raise ValueError("changed original")
                if any(journal.glob("purge-*")) or any(journal.glob("trash-*")):
                    raise ValueError("partial evidence")
            else:
                intent = saved(journal/"trash-intent.json")
                validate(intent, item)
                if intent["action"] != "clean":
                    raise ValueError("different cleanup approval")
                if (journal/"purge-intent.json").exists():
                    verified_stage(journal, item, "trash")
                    ack = saved(journal/"purge-ack.json")
                    purge = saved(journal/"purge-intent.json")
                    validate(purge, item)
                    if (purge["stage"] != "purge" or purge["parent"] != intent["confirm"] or purge["action"] != "clean"
                            or purge["before"] != saved(journal/"trash-ack.json")
                            or (current != purge["before"] if ack is None else
                                current != ack or current["location"] != "missing")):
                        raise ValueError("unconfirmed purge")
                    if batch and ack is not None:
                        # A confirmed removal counts even before its final receipt is written.
                        batch.completed[item["source"]] = purge["before"]["file"]["allocated"]
                        batch.receipts[item["source"]] = isolation_details(purge["before"])
                elif current == intent["before"] and not saved(journal/"trash-ack.json"):
                    check_item(item, current, "source")
                    if current["file"]["ctime"] != item["version"]["ctime"]:
                        raise ValueError("original changed after intent")
                else:
                    check_item(item, current, "trash")
                    if current["file"]["mtime"] != intent["before"]["file"]["mtime"]:
                        raise ValueError("trash item changed")
                    if saved(journal/"trash-ack.json") not in (None, current):
                        raise ValueError("trash item replaced")

        verified = window = None
        pending = []
        if len(completed) < len(items):
            verified = (batch.verify(folder,value) if batch else
                        backup.verify(folder, exports=[e for _, _, e in items if e]))
            cleanup.require_backup(verified)
            if verified["commit"] != commit:
                raise ValueError("merge revision changed")
            def window(item, *, check_head=True):
                if (inventory() != frozen or (check_head and backup.main_commit() != commit)
                        or not any(approved == item for _, approved, _ in items)
                        or any((folder/name).resolve() != folder/name
                               or backup.digest((folder/name).read_bytes()) != meta["sha256"]
                               for name, meta in verified["files"].items())):
                    raise ValueError("backup or ownership changed")
                return verified
            store.window = window
            for journal, item, extra in items:
                if item["source"] in completed:
                    continue
                store.source = item["source"]
                args = (store, folder, journal, item, extra, "clean")
                preview = transition(*args, "trash", None)
                confirm = preview.get("confirm") or preview["plan"]["confirm"]
                pending.append((args, confirm))
        def execute():
            store.slot, store.proof, store.window = slot, proof, window
            store.authority, store.until = authority, until
            if batch and pending:
                batch.check_resume()
            for args, confirm in pending:
                _, _, journal, item, _, _ = args
                store.source = item["source"]
                moved = transition(*args, "trash", confirm)
                if moved["status"] != "isolated" or moved["plan"]["action"] != "clean":
                    raise ValueError("unconfirmed move")
                transition(*args, "purge", confirm, confirm)

            if inventory() != frozen:
                raise ValueError("cleanup records changed")
            return summary(items,verified,commit,observe,batched=batch is not None,
                           details=batch.receipts if batch and batch.segments else None)
        return execute if grouped else execute()


def isolation_details(isolated):
    info = isolated["info"]
    return dict(size=isolated["file"]["size"], stamp=fixed.fingerprint(isolated),
                info_size=info.get("size"), info_allocated=info.get("allocated"))


def summary(items, verified, commit, observe=None, *, batched=False, details=None):
    results = []
    for journal, item, _ in items:
        move_receipt = verified_stage(journal, item, "trash")
        receipt = verified_stage(journal, item, "purge")
        if receipt["plan"]["before"] != move_receipt["after"]:
            raise ValueError("isolation receipt mismatch")
        if observe and observe(item) != receipt["after"]:
            raise ValueError("unconfirmed removal")
        if details is not None:
            details[item["source"]] = isolation_details(move_receipt["after"])
        if batched:
            results.append(dict(source=item["source"],status=receipt["status"],
                                allocated=receipt["allocated_before"],capacity_scope="batch"))
            continue
        usage = saved(journal/"purge-usage.json") or {}
        before, after = usage.get("before") or {}, usage.get("after") or {}
        delta = (before["allocated"] - after["allocated"] if before.get("allocated") is not None
                 and after.get("allocated") is not None else None)
        move = saved(journal/"trash-usage.json") or {}
        hashes = [(m.get(side) or {}).get("neighbors") for m in (move, usage) for side in ("before","after")]
        size = receipt["allocated_before"]
        results.append(dict(source=item["source"], status=receipt["status"],
                            neighbors=bool(all(hashes) and len(set(hashes))==1),
                            released=bool(size and delta is not None and delta >= size),
                            display_changed=(usage["display_before"] != usage["display_after"]
                                if usage.get("display_before") and usage.get("display_after") else None),
                            observed_delta=delta,
                            allocated=receipt["allocated_before"],
                            trash=saved(journal/"trash-usage.json"),
                            purge=saved(journal/"purge-usage.json")))
    return dict(files=results, downloads=int(verified is not None), commit=commit,
                confirmed=not batched and all(r["neighbors"] and r["released"] for r in results),
                bytes=sum(x["size"] for x in verified["files"].values()) if verified else 0)
