"""One market per path, one immutable checkpoint per completed path."""
import time
from datetime import date
from math import floor, fsum
from .continuous_checks import metrics, validate, protection_history, exit_totals, recovery_examples, PRINCIPAL

from .guard_cli import diagnostic, digest, save, verified
from .guard_batch import identity, policies
from .continuous_paths import END, SOURCE, fingerprint, generate, scenario


FIXED = {0:"A",350000:"B",700000:"C"}


# The original ten-year manifest binds the old sources, price snapshot and full case map.
ORIGINAL = "017d01a4015e0d8248a40c7347a72d7434059e89d1a34d2664451061d3695694"
BASE = "capacity:C"
WAITS = {"B":[20,20],"C":[20,0],"D":[0,20],"E":[0,0]}
PROTECTED = {"A":BASE, **{key:key for key in WAITS}}


def protection_plan():
    from .continuous_paths import design
    info = design()
    count = len(info["paths"]["10"])
    return dict(logical=count*len(PROTECTED), references=count, new=count*len(WAITS), imported=count,
                cases=PROTECTED, waits=WAITS, rule=6, line=8, original=ORIGINAL,
                paths=info["paths"]["10"], sources=identity(), recovery_examples=recovery_examples(),
                **{k:info[k] for k in ("source","shapes","calendar","events","blocks","periods","costs")})


def prior_header(folder, header):
    old = verified(folder/"manifest.json")
    if (not old.get("multiyear") or old.get("protected") or old["calibrate"]
            or old["cases"].get(BASE)!=BASE or old["years"]!=10 or old["cost"]!="normal"
            or any(old[k]!=header[k] for k in ("sample","start","snapshot","years","cost"))
            or (old["sources"]!=identity() if old["sample"] else digest(old)!=ORIGINAL)):
        raise ValueError("wrong continuous baseline")
    return old


def baseline(header, seed):
    from pathlib import Path
    folder = Path(header["prior"])
    old = prior_header(folder,header)
    if (digest(old)!=header["origin"] or header["cases"]!=PROTECTED or header["waits"]!=WAITS
            or header["calibrate"] or header["start"]!="2024-01-02" or header["sources"]!=identity()):
        raise ValueError("protection source mismatch")
    return load(folder,old,seed)["rows"][BASE]


def worker(request,strategy):
    from sys import platform
    protected = request.get("protected",False)
    source = strategy.market(request["snapshot"],request["start"],END,protected)
    results = {}
    for path in request["paths"]:
        market = generate(source,path,strategy)
        evidence = fingerprint(market)
        rows, audit = {}, {}
        keys = sorted(set(request["cases"].values()))
        if protected:
            keys = [BASE] + [k for k in keys if k!=BASE]
        for key in keys:
            if protected and key!=BASE:
                result = strategy.protected(market, shadow, WAITS[key])
            else:
                env, rule = key.split(":")
                result = strategy.continuous(market,rule,env,request["cost"])
            if fingerprint(market)!=evidence:
                raise ValueError("market changed during execution")
            summary = dict(result["summary"],market=digest(evidence),ledger=digest(result["daily"]),
                           kind=result["kind"],years=path["years"],key=key)
            summary.update(metrics(result,not path["years"],request["calibrate"]))
            item = dict(summary,proof=digest(summary))
            if protected and key==BASE:
                if item["proof"]!=request["expected"][str(path["seed"])]:
                    raise ValueError("reference market or ledger mismatch")
                shadow = strategy.shadow(market,result)
                if BASE not in request["cases"].values():
                    continue
            if protected:
                stats = protection_history(result["daily"],shadow)
                audit[key] = dict(stats,proof=digest([item["ledger"],stats]))
            rows[key] = item
        results[str(path["seed"])] = dict(path=path,market=evidence,rows=rows)
        if protected:
            results[str(path["seed"])]["audit"] = audit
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
    fields = {"batch","path","rows","market"}
    if header.get("protected"):
        fields.add("audit")
        if set(row.get("audit",{}))!=set(row["rows"]):
            raise ValueError("protection audit mismatch")
    if (set(row)!=fields or row["batch"]!=digest(header)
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
        validate(item)
        if header.get("protected"):
            audit = row["audit"][key]
            stats = {k:v for k,v in audit.items() if k!="proof"}
            periods = item["checks"]["years"]
            dates = [stats["first_cut"]] + [e[k] for e in stats["episodes"]
                                            for k in ("exit","cash","loan","complete")]
            try:
                start, end = date.fromisoformat(periods[0]["start"]), date.fromisoformat(periods[-1]["until"])
                for value in dates:
                    if value is not None:
                        day = date.fromisoformat(value)
                        if day.isoformat()!=value or not start<=day<=end:
                            raise ValueError("invalid date")
            except (ValueError,TypeError) as exc:
                raise ValueError("episode date mismatch") from exc
            totals = exit_totals(stats["episodes"],stats["first_cut"],stats["closing"])
            if (audit["proof"]!=digest([item["ledger"],stats])
                    or any(stats[k]!=v for k,v in totals.items())
                    or stats["triggered"]!=(stats["first_cut"] is not None)
                    or item["insolvent"]!=(item["minimum"]<=0)
                    or item["minimum"]>min(item["net"],PRINCIPAL)):
                raise ValueError("protection detail mismatch")


def load(folder,header,seed):
    row = verified(folder/f"{seed}.json")
    check(row,header,scenario(header["years"],seed,header["calibrate"]))
    if header.get("protected") and row["rows"][BASE]!=baseline(header,seed):
        raise ValueError("imported reference mismatch")
    return row


def reproduce(args,header):
    record = load(args.workspace,header,args.seed)
    key = header["cases"][args.case]
    request = dict(header,cases={args.case:key})
    if header.get("protected"):
        request["expected"] = {str(args.seed):record["rows"][BASE]["proof"]}
    result = calculate(request,[record["path"]],True)
    expected = dict(record,rows={key:record["rows"][key]})
    if header.get("protected"):
        expected["audit"] = {key:record["audit"][key]}
    del expected["batch"]
    if result["results"][str(args.seed)]!=expected:
        raise ValueError("continuous replay mismatch")
    return dict(daily=result["daily"],evidence=expected)


def calibration(folder,header):
    source = verified(folder/"manifest.json")
    if (not source.get("calibrate") or not header["years"] or source["cases"]!={
            k:k for k in header["cases"] if k.split(":")[1] in tuple("DEFGHIJK")}
            or any(source[k]!=header[k] for k in ("sample","years","snapshot","start","cost","sources","multiyear"))):
        raise ValueError("calibration mismatch")
    seeds = sorted(int(p.stem) for p in folder.glob("*.json") if p.stem!="manifest")
    if not seeds or (not source["sample"] and seeds!=list(range(50))):
        raise ValueError("incomplete calibration")
    balances = {k:[] for k in source["cases"]}
    stamps = {}
    for seed in seeds:
        record = load(folder,source,seed)
        stamps[str(seed)] = digest(record)
        for key,r in record["rows"].items():
            log = r["debt_log"]
            if (len(log)!=record["market"]["sessions"] or sum(d for _,_,d in log)!=r["days"]
                    or abs(fsum(b*d for _,b,d in log)-r["debt_days"])>.005):
                raise ValueError("daily debt mismatch")
            balances[key].append((r["debt_days"],r["days"]))
    amounts,controls = {},{}
    for key,values in balances.items():
        amount = floor(fsum(v for v,_ in values)/sum(d for _,d in values)+.5)
        amounts[key] = amount
        rule = FIXED.get(amount,f"fixed-{amount}")
        controls[key] = key.split(":")[0]+":"+rule
    return dict(amounts=amounts,controls=controls,source=digest(source),paths=stamps)


def run(args):
    seeds, folder = args.seed,args.workspace
    if args.protected and (not args.reuse or args.years!=10 or args.case or args.calibrate
                           or args.calibration or folder.resolve().is_relative_to(args.reuse.resolve())
                           or args.reuse.resolve().is_relative_to(folder.resolve())):
        raise ValueError("protected mode needs separate ten-year baseline")
    if (args.funding or (args.reuse and not args.protected) or (args.calibrate and (not args.years or args.calibration)) or args.start!="2024-01-02"
            or args.years is None or (args.years and args.cost!="normal")
            or not args.sample and (args.snapshot!=SOURCE or args.case)):
        raise ValueError("invalid continuous mode")
    cases = policies()
    if args.calibrate:
        cases = {k:k for k in cases if k[-1] in "DEFGHIJK"}
    keys = args.case or list(cases)
    if len(set(seeds))!=len(seeds) or len(set(keys))!=len(keys):
        raise ValueError("duplicate seed or case")
    paths = [scenario(args.years,s,args.calibrate) for s in seeds]
    header = dict(multiyear=True,calibrate=args.calibrate,start=args.start,snapshot=args.snapshot,cost=args.cost,
                  years=args.years,sample=args.sample,sources=identity(),cases={k:cases[k] for k in keys})
    if args.protected:
        prior = prior_header(args.reuse, header)
        header.update(protected=True,prior=str(args.reuse.resolve()),origin=digest(prior),
                      cases=PROTECTED,waits=WAITS)
    elif args.calibration:
        proof = calibration(args.calibration,header)
        header["calibration"] = proof
        for key in proof["controls"].values():
            header["cases"][key] = key
    elif args.years and not args.sample and not args.calibrate:
        raise ValueError("missing calibration")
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
        request = header
        if args.protected:
            originals = {str(p["seed"]):baseline(header,p["seed"]) for p in chunk}
            request = dict(header,expected={k:v["proof"] for k,v in originals.items()})
        def checkpoint(record,sources):
            path = next(pending)
            if header["sources"]!=identity() or any(header["sources"][k]!=v for k,v in sources.items()):
                raise ValueError("source mismatch")
            row = dict(record,batch=digest(header))
            check(row,header,path)
            if args.protected:
                original = originals[str(path["seed"])]
                if row["rows"][BASE]!=original:
                    raise ValueError("reference mismatch")
                row["rows"][BASE] = original
            save(folder/f"{path['seed']}.json",row)
        response = calculate(request,chunk,checkpoint=checkpoint)
        if next(pending,None) is not None:
            raise ValueError("incomplete worker")
        peak = max(peak,response["peak_bytes"])
    counts = dict(references=len(todo),new=len(WAITS)*len(todo),imported=len(todo)) if args.protected else {}
    return dict(**counts,completed=len(todo),reused=len(paths)-len(todo),executions=len(todo)*len(set(header["cases"].values())),
                peak_bytes=peak,elapsed=time.monotonic()-started,bytes=sum(f.stat().st_size for f in folder.glob("*.json")))
