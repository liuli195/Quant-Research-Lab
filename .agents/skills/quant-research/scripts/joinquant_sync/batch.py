"""One invocation only. Reuse verified bytes, never a previous permission or active status."""
from contextlib import ExitStack, contextmanager
import gzip
import json
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import parse_qs, urlsplit

from . import archive, backup, cleanup, fixed, research_cloud


class Sources:
    def __init__(self, stats):
        self.stats = stats
        self.cache = {}

    def read(self, page, slot, row):
        from . import trial

        key = slot,row["created_at"]
        prior = self.cache.get(key)
        code = None
        if prior:
            old, detail, url, tag = prior
            if url and row["detail_url"]==detail and self.valid(url,row):
                headers = {"Cache-Control":"no-cache"}
                if tag:
                    headers["If-None-Match"] = tag
                response = page.request.get(url,headers=headers,max_redirects=0)
                try:
                    if response.url!=url:
                        raise ValueError("source redirect")
                    if response.status==304 and tag and response.headers.get("etag")==tag:
                        self.stats["source_reused"] = self.stats.get("source_reused",0)+1
                        return old
                    if response.status!=200:
                        raise ValueError("source revision unconfirmed")
                    code = response.json()["data"]["source"]
                    if not isinstance(code,str):
                        raise ValueError("invalid history code")
                finally:
                    response.dispose()
        if code is None:
            code, response = trial.read_backtest_source(page,row["detail_url"])
            url = response.url if (response and response.request.method=="GET"
                                   and self.valid(response.url,row)) else None
        self.stats["source_reads"] = self.stats.get("source_reads",0)+1
        if prior and code!=prior[0]:
            raise ValueError("history source changed")
        tag = response.headers.get("etag","") if url else ""
        self.cache[key] = (code,row["detail_url"],url,tag if re.fullmatch(r'"[^"\r\n]+"',tag) else None)
        return code

    @staticmethod
    def valid(url,row):
        parts = urlsplit(url)
        ids = parse_qs(parts.query).get("backtestId",[])
        return (parts.scheme=="https" and parts.netloc=="www.joinquant.com"
                and parts.path=="/algorithm/backtest/source" and len(ids)==1 and ids[0] in row["aliases"])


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
        self.stats["runs"]={}
        self.sources = Sources(self.stats)
        self.names = [name for value in self.selected.values()
                      for name in [value["execution"]["token"]+".jsonl",*value["exports"]]]
        if len(set(self.names))!=len(self.names):
            raise ValueError("shared cleanup source")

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
            self.stats["runs"][rel]=dict(counts,seconds=time.monotonic()-started)

    def verify(self,folder,value):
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
            self.before = self.measure()
        if cleanup.workspace(self.store.frame)!=self.store.account:
            raise ValueError("workspace changed")
        yield self.store

    @contextmanager
    def kernel(self):
        with ExitStack() as engine:
            marker = self.record.with_suffix(".kernel")
            execute = engine.enter_context(research_cloud.research_session(self.store.frame,marker))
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
        self.stats["capacity"]=measured
        return measured

    def __exit__(self,kind,error,tb):
        if error is not None:
            self.stats.setdefault("operation_error",type(error).__name__)
            self.stats.setdefault("timeout","timeout" in (type(error).__name__+str(error)).lower())
        if kind and self.purged and "capacity" not in self.stats:
            try:
                self.segment()
            except Exception:
                self.stats["measurement_failed"]=True
        return super().__exit__(kind,error,tb)

    def finish(self,results):
        if self.store is None:
            return
        files = [item for rel in self.selected for item in results[rel]["files"]]
        if sorted(item["source"] for item in files)!=sorted(self.names):
            raise ValueError("unexpected batch receipts")
        self.stats["stage"]="final capacity"
        last = self.segment()
        segments = [p["capacity"] for p in self.previous if p.get("capacity",{}).get("purged")
                    and p["capacity"]["binding"]==self.binding]
        evidence = dict(segments=segments+[last],expected={f["source"]:f["allocated"] for f in files})
        for rel in self.selected:
            results[rel].update(capacity=evidence,confirmed=capacity_ok(evidence))


def segment_ok(evidence):
    before,after = evidence["before"],evidence["after"]
    sizes = evidence["purged"].values()
    return bool(all(sizes) and before.get("neighbors") and before["neighbors"]==after["neighbors"]
                and before["allocated"]-after["allocated"]>=sum(sizes))


def capacity_ok(evidence):
    segments = evidence["segments"]
    observed = {}
    for part in segments:
        if (not segment_ok(part) or part["binding"]!=segments[-1]["binding"]
                or observed.keys() & part["purged"].keys()):
            return False
        observed.update(part["purged"])
    return bool(observed and observed==evidence["expected"] and segments[-1]["after"].get("remaining")==0)
