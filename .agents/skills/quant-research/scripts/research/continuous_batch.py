"""One market per path, one immutable checkpoint per completed path."""
import time

from .guard_cli import diagnostic, digest, save, verified
from .guard_batch import identity, policies
from .continuous_paths import END, SOURCE, fingerprint, generate, scenario


def worker(request,strategy):
    from sys import platform
    source = strategy.market(request["snapshot"],request["start"],END)
    results = {}
    for path in request["paths"]:
        market = generate(source,path,strategy)
        evidence = fingerprint(market)
        rows = {}
        for key in sorted(set(request["cases"].values())):
            env, rule = key.split(":")
            result = strategy.continuous(market,rule,env,request["cost"])
            if fingerprint(market)!=evidence:
                raise ValueError("market changed during execution")
            summary = dict(result["summary"],market=digest(evidence),ledger=digest(result["daily"]),
                           kind=result["kind"],years=path["years"],key=key)
            rows[key] = dict(summary,proof=digest(summary))
        results[str(path["seed"])] = dict(path=path,market=evidence,rows=rows)
        if request.get("stream"):
            import json
            print(json.dumps(dict(checkpoint=results.pop(str(path["seed"]))),allow_nan=False),flush=True)
    if platform=="win32":
        import ctypes
        counters = (ctypes.c_size_t*12)()
        size = ctypes.sizeof(counters)
        if not ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(-1),counters,size):
            raise OSError("cannot measure worker memory")
        peak = counters[8//ctypes.sizeof(ctypes.c_size_t)]
    else:
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*(1 if platform=="darwin" else 1024)
    return dict(results=results,peak_bytes=peak,
                daily=result["daily"] if request.get("detail") else None)


def calculate(header,paths,detail=False, checkpoint=None):
    result = diagnostic(dict(header,paths=paths,detail=detail),timeout=1800,checkpoint=checkpoint,worker="scripts.research.guard_batch")
    if header["sources"]!=identity() or any(header["sources"][k]!=v for k,v in result["sources"].items()):
        raise ValueError("source mismatch")
    return result


def check(row,header,path):
    if (set(row)!={"batch","path","rows","market"} or row["batch"]!=digest(header)
            or row["path"]!=path or set(row["rows"])!=set(header["cases"].values())
            or set(row["market"])!={"dates","prices","events","units","weights","sessions"}
            or any(r["market"]!=digest(row["market"]) for r in row["rows"].values())):
        raise ValueError("continuous result mismatch")
    for key,item in row["rows"].items():
        if (item.get("kind")!="M09-continuous/1" or item.get("key")!=key or item.get("years")!=header["years"]
                or not {"liquidation","net","warning","risk","min_ratio","constrained"}<=item.keys()
                or len(item.get("ledger",""))!=64
                or item.get("proof")!=digest({k:v for k,v in item.items() if k!="proof"})):
            raise ValueError("continuous ledger mismatch")


def load(folder,header,seed):
    row = verified(folder/f"{seed}.json")
    check(row,header,scenario(header["years"],seed))
    return row


def reproduce(args,header):
    record = load(args.workspace,header,args.seed)
    key = header["cases"][args.case]
    result = calculate(dict(header,cases={args.case:key}),[record["path"]],True)
    expected = dict(record,rows={key:record["rows"][key]})
    del expected["batch"]
    if result["results"][str(args.seed)]!=expected:
        raise ValueError("continuous replay mismatch")
    return dict(daily=result["daily"],evidence=expected)


def run(args):
    seeds, folder = args.seed,args.workspace
    if (args.funding or args.reuse or args.calibration or args.start!="2024-01-02"
            or args.years is None or (args.years and args.cost!="normal")
            or not args.sample and (args.snapshot!=SOURCE or args.case)):
        raise ValueError("invalid continuous mode")
    cases = policies()
    keys = args.case or list(cases)
    if len(set(seeds))!=len(seeds) or len(set(keys))!=len(keys):
        raise ValueError("duplicate seed or case")
    paths = [scenario(args.years,s) for s in seeds]
    header = dict(multiyear=True,start=args.start,snapshot=args.snapshot,cost=args.cost,
                  years=args.years,sample=args.sample,sources=identity(),cases={k:cases[k] for k in keys})
    folder.mkdir(parents=True,exist_ok=True)
    manifest = folder/"manifest.json"
    if manifest.exists():
        if verified(manifest)!=header:
            raise ValueError("batch mismatch")
    else:
        save(manifest,header)
    todo = []
    for path in paths:
        seed = path["seed"]
        if (folder/f"{seed}.json").exists():
            load(folder,header,seed)
        else:
            todo.append(path)
    started,peak = time.monotonic(),0
    for i in range(0,len(todo),8):
        chunk = todo[i:i+8]
        pending = iter(chunk)
        def checkpoint(record,sources):
            path = next(pending)
            if header["sources"]!=identity() or any(header["sources"][k]!=v for k,v in sources.items()):
                raise ValueError("source mismatch")
            row = dict(record,batch=digest(header))
            check(row,header,path)
            save(folder/f"{path['seed']}.json",row)
        response = calculate(header,chunk,checkpoint=checkpoint)
        if next(pending,None) is not None:
            raise ValueError("incomplete worker")
        peak = max(peak,response["peak_bytes"])
    return dict(completed=len(todo),reused=len(paths)-len(todo),executions=len(todo)*len(set(header["cases"].values())),
                peak_bytes=peak,elapsed=time.monotonic()-started,bytes=sum(f.stat().st_size for f in folder.glob("*.json")))
