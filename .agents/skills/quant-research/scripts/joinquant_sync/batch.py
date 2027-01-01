"""One invocation only. Reuse verified bytes, never a previous permission or active status."""
from contextlib import ExitStack, contextmanager
import gzip
import json
from pathlib import Path
import tempfile
import time

from . import archive, backup, cleanup, fixed, research_cloud


def sealed(folder, value):
    """Use ticket 07's verified tables only when every original byte still matches."""
    from .space import export_copy
    info = value["archive"]["archive"]
    if folder.resolve()!=folder or backup.relative(folder)!=info["object"]:
        raise ValueError("wrong archive")
    for name,digest in value["files"].items():
        path = folder/name
        if path.resolve()!=path or not path.is_relative_to(folder) or backup.digest(path.read_bytes())!=digest:
            raise ValueError("changed sealed file")
    manifest = fixed.read(folder/"manifest.json")
    names = set(archive._manifest_references(manifest)) | {"params.json","manifest.json"}
    if (names | {export_copy(n) for n in value["exports"]})!=set(value["files"]):
        raise ValueError("incomplete sealed archive")
    item, = [i for i in manifest["datasets"]["attribution_log"]["files"] if i["format"]=="jsonl.gz"]
    raw = gzip.decompress((folder/item["path"]).read_bytes())
    if (backup.digest(raw)!=info["sha256"] or len(raw)!=info["bytes"]
            or info["manifest"]!=value["files"]["manifest.json"]):
        raise ValueError("sealed archive mismatch")
    return info,raw,sorted(names)


class Window(ExitStack):
    def __init__(self,profile,commit,record,selected,previous=()):
        super().__init__()
        self.profile,self.commit,self.record = profile,commit,record
        self.selected = {rel:value for rel,_,value in selected}
        self.stats = dict(checkouts=0,restores=0,replays=0,connections=0,starts=0,stops=0,
                          disk_walks=0,requests=0,histories=0,rows=0,source_reads=0,source_reused=0)
        self.store = self.root = None
        self.previous = previous
        self.purged = {}
        self.isolated = {}
        self.completed = {}
        self.resumed = {}
        self.receipts = {}
        self.stats["runs"]={}
        self.slot = None
        self.deadline = None
        self.scanned = False
        self.identities = set()
        self.stats.update(history_checks=0, slots=0)
        self.names = [name for value in self.selected.values()
                      for name in [value["execution"]["token"]+".jsonl",*value["exports"]]]
        if len(set(self.names))!=len(self.names):
            raise ValueError("shared cleanup source")

    def check(self):
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise TimeoutError("cleanup time limit exceeded")
        if self.slot:
            lock = self.slot/".sync.lock"
            if lock.is_symlink() or not lock.is_file() or not lock.stat().st_ino == self.lock_id:
                raise ValueError("lost cleanup lock")

    def remaining(self):
        self.check()
        seconds = self.deadline - time.monotonic()
        if seconds < 0.001:
            raise TimeoutError("cleanup time limit exceeded")
        return seconds

    def groups(self, remaining):
        groups = {}
        for rel, token, value in remaining:
            proof = value["execution"]
            slot = fixed.slot_path(self.profile, proof["history"]["account"], proof["baseline"]["project_id"])
            groups.setdefault(slot, []).append((rel, token, value))
        for slot, rows in groups.items():
            if not slot.is_dir() or (slot/".sync.lock").is_symlink():
                raise ValueError("missing fixed slot")
            self.enter_context(archive.object_lock(slot))
            self.slot, self.group = slot, [value for _,_,value in rows]
            self.lock_id = (slot/".sync.lock").stat().st_ino
            self.scanned = False
            self.location = {}
            self.simulations = {}
            self.owners = fixed.LinkOwners(slot)
            self.stats["slots"] += 1
            self.check()
            yield rows

    @contextmanager
    def timer(self,key):
        start = time.monotonic()
        try:
            yield
        finally:
            self.stats[key] = self.stats.get(key,0)+time.monotonic()-start

    @contextmanager
    def run(self,rel):
        started = time.monotonic()
        before = {k:v for k,v in self.stats.items() if isinstance(v,(int,float))}
        self.stats["stage"]="checking run"
        try:
            yield
        except Exception:
            self.stats["failed_run"]=rel
            raise
        finally:
            counts={k:v-before.get(k,0) for k,v in self.stats.items() if isinstance(v,(int,float))}
            counts["seconds"] = time.monotonic()-started
            run = self.stats["runs"].setdefault(rel,{})
            for key, value in counts.items():
                run[key] = run.get(key,0) + value

    def verify(self,folder,value):
        self.check()
        if self.root is None:
            self.root = Path(self.enter_context(tempfile.TemporaryDirectory(prefix="jq-verified-"))).resolve()
            self.stats["checkouts"]+=1
        info = value["archive"]["archive"]
        self.stats["stage"]="restore"
        with self.timer("restore_seconds"):
            commit, copy = backup._restore(self.root, info["object"], value["files"])
            if commit!=self.commit or backup.relative(folder)!=info["object"]:
                raise ValueError("backup version changed")
            files = {}
            for name,sha in value["files"].items():
                local,remote = folder/name,copy/name
                if (local.resolve()!=local or remote.resolve()!=remote
                        or not local.is_relative_to(folder) or not remote.is_relative_to(copy)):
                    raise ValueError("redirected file")
                data = remote.read_bytes()
                if backup.digest(data)!=sha or local.read_bytes()!=data:
                    raise ValueError("remote content mismatch")
                files[name]=dict(size=len(data),sha256=sha)
            self.stats["restores"]+=1
            return dict(info,repository=backup.REMOTE,commit=commit,status="verified",files=files)

    @contextmanager
    def connection(self,account):
        if any(v["execution"]["history"]["account"]!=account for v in self.selected.values()):
            raise ValueError("mixed accounts")
        if self.store is None:
            with self.timer("startup_seconds"):
                self.store = self.enter_context(cleanup.connect(self.profile,account))
                self.stats["connections"]+=1
                self.execute = self.enter_context(self.kernel())
                self.store.batch = self
            self.binding = fixed.fingerprint([account,self.store.account,sorted(self.names)])
            self.segments = []
            for attempt in self.previous:
                part = attempt.get("capacity", {})
                # Before the first purge the existing move-only recovery needs no offset.
                if part.get("purged") or (self.segments and part.get("isolated")):
                    self.segments.append(part)
            self.before = self.measure()
        if cleanup.workspace(self.store.frame)!=self.store.account:
            raise ValueError("workspace changed")
        yield self.store

    @contextmanager
    def kernel(self):
        with ExitStack() as engine:
            marker = self.record.with_suffix(".kernel")
            self.check()
            options = dict(remaining=self.remaining) if self.deadline is not None else {}
            execute = engine.enter_context(research_cloud.research_session(self.store.frame,marker,**options))
            self.stats["starts"]+=1
            try:
                yield execute
            except Exception as exc:
                self.stats["operation_error"]=type(exc).__name__
                self.stats["timeout"]="timeout" in (type(exc).__name__+str(exc)).lower()
                raise
            finally:
                with self.timer("shutdown_seconds"):
                    try:
                        engine.close()
                    except Exception as exc:
                        self.stats["shutdown_error"]=type(exc).__name__
                        raise
                    self.stats["stops"]+=1

    def request(self,program):
        self.check()
        if cleanup.workspace(self.store.frame)!=self.store.account:
            raise ValueError("workspace changed")
        with self.timer("research_seconds"):
            self.stats["requests"]+=1
            return json.loads(self.execute(program))

    def measure(self):
        self.stats["disk_walks"]+=1
        program = Path(__file__).with_name("trash_kernel.py").read_text("utf8")
        reading = self.request(program+f"\nprint(json.dumps(usage({self.names!r})))")
        if not reading or reading.get("allocated") is None or not reading.get("neighbors"):
            raise ValueError("disk usage unavailable")
        return dict(reading,display=self.store.quota_display())

    def segment(self):
        measured = dict(before=self.before,after=self.measure(),binding=self.binding,
                        purged=dict(self.purged))
        resumed = {name:stamp for name,stamp in self.resumed.items() if name in self.purged}
        if resumed:
            measured["resumed"] = resumed
        if self.isolated:
            measured["isolated"] = dict(self.isolated)
        self.stats["capacity"]=measured
        return measured

    def __exit__(self,kind,error,tb):
        if error is not None:
            self.stats.setdefault("operation_error",type(error).__name__)
            self.stats.setdefault("timeout","timeout" in (type(error).__name__+str(error)).lower())
        if kind and (self.purged or self.isolated) and "capacity" not in self.stats:
            try:
                self.segment()
            except Exception:
                self.stats["measurement_failed"]=True
        return super().__exit__(kind,error,tb)

    def check_resume(self):
        if not self.segments and not self.completed:
            return
        if not segments_ok(self.segments,self.binding,self.completed,self.receipts,self.resumed):
            raise ValueError("unconfirmed prior cleanup measurements")

    def finish(self,results):
        if self.store is None:
            return
        files = [item for rel in self.selected for item in results[rel]["files"]]
        if sorted(item["source"] for item in files)!=sorted(self.names):
            raise ValueError("unexpected batch receipts")
        self.stats["stage"]="final capacity"
        last = self.segment()
        evidence = dict(segments=self.segments+[last],expected={f["source"]:f["allocated"] for f in files})
        if self.segments:
            evidence["receipts"] = self.receipts
        for rel in self.selected:
            results[rel].update(capacity=evidence,confirmed=capacity_ok(evidence))


def segment_ok(evidence, receipts=None, incoming=None, outgoing=None):
    before,after = evidence["before"],evidence["after"]
    purged = evidence["purged"]
    if (not all(type(v) is int and v>0 for v in purged.values()) or not before.get("neighbors")
            or before["neighbors"] != after["neighbors"]):
        return False
    released = before["allocated"]-after["allocated"]
    if not receipts and not incoming and not outgoing:
        return released >= sum(purged.values())
    # A move adds one trash descriptor. Charge it here and require its exact
    # removal in the next measured segment, never across the idle interval.
    count = len(purged)
    allocated = sum(purged.values())
    if not receipts or any(name not in receipts for name in purged):
        return False
    size = sum(receipts[name]["size"] for name in purged)
    for sign, carried in ((1,incoming),(-1,outgoing)):
        for name, stamp in (carried or {}).items():
            record = receipts.get(name)
            if (not record or not stamp or record.get("stamp") != stamp
                    or not all(type(record.get(k)) is int and record[k]>0 for k in ("info_size","info_allocated"))
                    or (name in purged) != (sign == 1)):
                return False
            count += sign
            size += sign*record["info_size"]
            allocated += sign*record["info_allocated"]
    return (released == allocated and before["bytes"]-after["bytes"] == size
            and before["remaining"]-after["remaining"] == count
            and before["count"]-after["count"] == count)


def segments_ok(segments, binding, expected, records, isolated=None):
    observed = {}
    if not segments or not binding or segments[0].get("resumed"):
        return False
    for i,part in enumerate(segments):
        incoming = part.get("resumed")
        outgoing = segments[i+1].get("resumed") if i+1 < len(segments) else isolated
        if (part["binding"]!=binding or observed.keys() & part["purged"].keys()
                or ("isolated" in part and part["isolated"] != outgoing)
                or not segment_ok(part, records, incoming, outgoing)):
            return False
        observed.update(part["purged"])
    return bool(observed and observed==expected)


def capacity_ok(evidence):
    segments = evidence["segments"]
    return bool(segments and segments[-1]["after"].get("remaining")==0
                and segments_ok(segments,segments[-1].get("binding"),evidence["expected"],
                                evidence.get("receipts", {})))
