"""One market per path, one immutable checkpoint per completed path."""
import time
from datetime import date
from pathlib import Path
from math import floor, fsum
from . import continuous_validation as validation
from . import continuous_first_cut as decline
from .continuous_checks import metrics, validate, protection_history, exit_totals, recovery_examples, PRINCIPAL

from .guard_cli import diagnostic, digest, save, verified
from .guard_batch import identity, matrix, policies
from .continuous_paths import END, SOURCE, MA, GRID, fingerprint, generate, scenario, validation_path


FIXED = {0:"A",350000:"B",700000:"C"}


# The original ten-year manifest binds the old sources, price snapshot and full case map.
ORIGINAL = "017d01a4015e0d8248a40c7347a72d7434059e89d1a34d2664451061d3695694"
BASE = "capacity:C"
# Only the exact previously delivered 03 manifest may be replayed across this upgrade.
PRIOR_CUT = "430161113062539bcc4f487ceb16ce9d9129643a97a814a292ffd05f621654c3"


PRIOR_MA = {
    "A":"1a16a233a5346946c8883956be9e9f1e98ae344e7a9b463ca606eeb69f43418f",
    "B":"5dea3ab873a67f2ee1873fd4afb2b8391303b77fb40691f6cd18097b2617748c",
    "C":"50432d9d22637ff8f20fa99be91b6e64c908594ac38803308743f502c185cf51",
}


def prior_cut(header):
    expected = PRIOR_CUT if header.get("first_cut") else PRIOR_MA.get(header.get("ma_stage"))
    return expected is not None and digest(header)==expected


WAITS = {"B":[20,20],"C":[20,0],"D":[0,20],"E":[0,0]}
PROTECTED = {"A":BASE, **{key:key for key in WAITS}}


FIVE_REPORT = "8a63041fbd1d7fc22b47157e03153202d86346a436394340aba072bbb3f233b3"


def protection_matrix():
    aliases = {(6,8,*waits):key for key,waits in WAITS.items()}
    aliases[(0,0,0,0)] = "A"
    return {aliases.get(tuple(p[1:]),name):p[1:] for name,p in matrix()[0].items() if p[0]==700000}


MATRIX = protection_matrix()
EXPANDED = {key:PROTECTED.get(key,key) for key in MATRIX}
EXTRA = {key:value for key,value in EXPANDED.items() if key not in PROTECTED}


MATRIX_REPORT = "0ab06151c1ea478e7fd38b6733c0cf87bb398f6e972b9774972b60bfbe565d2b"
MATRIX_MANIFEST = "afb2de518259b7b0d79dc555b9e4aff13bdb91116463d46095ae14f6d6a47673"
MATRIX_STAMPS = "aa61d8d2a9af4d2c94c646b5311551d3259e9ed1a288492b64fba538033f7007"
REENTRY = {"A":BASE,"01":"70-2-8-0-0","02":"70-2-8-20-0","03":"R2-10","04":"R2-20",
           "05":"E","06":"C","07":"R6-10","08":"R6-20"}
CONFIRM = {f"R{rule}-{days}":[rule,8,0,0,days] for rule in (2,6) for days in (10,20)}
IMPORTED = set(REENTRY.values())-CONFIRM.keys()


THRESHOLDS = dict(A=.08,B=.07,C=.06,D=.06,E=.06,F=.05)
CUT_CASES = {"base":BASE, **{k:"cut:"+k for k in THRESHOLDS}}
FIRST = {CUT_CASES[k]:[k] for k in THRESHOLDS}


GRID_REUSE = {"G20-60":"C5","G20-120":"C6","G60-120":"C7"}
GRID_REPORT = "040214c8045434bdea2664bb646f076dbe89b1d0c8d46fd6f577aa1ce10f1479"
GRID_STAMPS = "259b4b0dda2f4a18b1b8b60643e070a0acd2eb7445b3911aee5d92ec7bc7250f"


def ma_cases(stage):
    if stage=="grid":
        return {"base":BASE, **{k:GRID_REUSE.get(k,k) for k in GRID}}
    if stage not in ("A","B","C"):
        raise ValueError("invalid ma stage")
    return {"base":BASE, **{k:k for k in MA if k.startswith(stage)}}


def protection_plan(expanded=False,reentry=False,first_cut=False,stage=None):
    from .continuous_paths import design
    info = design()
    count = len(info["paths"]["10"])
    if stage=="grid":
        extra = len(GRID)-len(GRID_REUSE)
        return dict(logical=len(GRID)*count, references=count, cases=ma_cases(stage),
                    original=len(GRID_REUSE)*count, equivalent=extra*260, new=extra*(count-260),
                    policies=GRID, stage=stage, paths=info["paths"]["10"],
                    matrix_report=GRID_REPORT, sources=identity())
    if stage:
        cases = ma_cases(stage)
        return dict(logical=(len(cases)-1)*count, references=count, cases=cases,
                    policies={k:MA[k] for k in cases if k in MA}, stage=stage,
                    paths=info["paths"]["10"], matrix_report=MATRIX_REPORT, sources=identity())
    if first_cut:
        return dict(logical=len(FIRST)*count, references=count, max_new=len(FIRST)*count,
                    cases=CUT_CASES, thresholds=THRESHOLDS,
                    policies=FIRST, matrix_report=MATRIX_REPORT, sources=identity(),
                    paths=info["paths"]["10"],reuse="verified untriggered reference only")
    if reentry:
        return dict(logical=8*count, references=count, new=4*count, imported=4*count,
                    baseline=count,cases=REENTRY,policies=CONFIRM,matrix_report=MATRIX_REPORT,
                    paths=info["paths"]["10"],sources=identity(),
                    **{k:info[k] for k in ("source","shapes","calendar","events","blocks","periods","costs")})
    if expanded:
        return dict(logical=count*len(MATRIX), references=count, new=count*len(EXTRA),
                    imported=count*len(PROTECTED), cases=EXPANDED, policies=MATRIX,
                    original=ORIGINAL, five_report=FIVE_REPORT, sources=identity(),
                    paths=info["paths"]["10"],
                    **{k:info[k] for k in ("source","shapes","calendar","events","blocks","periods","costs")})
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


# These pins are from the verified five-case report, never from the new run.
FIVE_MANIFEST = "5f8641228ca22e57052511e5d87040393b109d5066c5eb36cc5cc65672fc79d0"
FIVE_STAMPS = "15bb4105d20333597499784e6f42f8c5569fe8f5cc55ebe45d784143007a0ca0"


def attach_five(header, args):
    report = verified(args.five_report)
    prior = verified(args.reuse/"manifest.json")
    if any(str(seed) not in report["fingerprints"] for seed in args.seed):
        raise ValueError("missing seed in five-case report")
    original = Path(prior["prior"]).resolve()
    dest = args.workspace.resolve()
    if (dest.is_relative_to(original) or original.is_relative_to(dest)
            or args.five_report.resolve().is_relative_to(dest)
            or report["manifest"]!=prior or report["sample"]!=header["sample"]
            or not header["sample"] and digest(report)!=FIVE_REPORT):
        raise ValueError("five-case report mismatch")
    header.update(protected=True, matrix97=True, cases=EXPANDED, policies=MATRIX,
                  prior=str(args.reuse.resolve()), origin=digest(prior),
                  five_report=digest(report), fingerprints=report["fingerprints"])
    five_header(header)


def five_header(header):
    old = verified(Path(header["prior"])/"manifest.json")
    if (not header["multiyear"] or not header["protected"] or header["calibrate"]
            or (header["sources"]!=identity() and digest(header)!=MATRIX_MANIFEST)
            or header["cases"]!=EXPANDED or header["policies"]!=MATRIX
            or header["origin"]!=digest(old) or not old.get("protected") or old.get("matrix97")
            or old["cases"]!=PROTECTED or old["waits"]!=WAITS
            or any(old[k]!=header[k] for k in ("sample","start","snapshot","years","cost"))
            or (header["sample"] and old["sources"]!=identity())
            or not header["sample"] and (digest(old)!=FIVE_MANIFEST or header["five_report"]!=FIVE_REPORT
                                         or digest(header["fingerprints"])!=FIVE_STAMPS)):
        raise ValueError("five-case source mismatch")
    return old


def five_record(header, seed):
    old = five_header(header)
    prior = load(Path(header["prior"]),old,seed)
    if digest(prior)!=header["fingerprints"].get(str(seed)):
        raise ValueError("five-case path mismatch")
    return prior


def baseline(header, seed):
    folder = Path(header["prior"])
    old = prior_header(folder,header)
    if (digest(old)!=header["origin"] or header["cases"]!=PROTECTED or header["waits"]!=WAITS
            or header["calibrate"] or header["start"]!="2024-01-02"
            or (header["sources"]!=identity() and digest(header)!=FIVE_MANIFEST)):
        raise ValueError("protection source mismatch")
    return load(folder,old,seed)["rows"][BASE]


def grid_header(header):
    old = verified(Path(header["prior"])/"manifest.json")
    if (old.get("ma_stage")!="C" or header["cases"]!=ma_cases("grid")
            or header["sources"]!=identity() or header["origin"]!=digest(old)
            or any(header[k]!=old[k] for k in ("multiyear","protected","years","start","snapshot",
                                               "sample","cost","calibrate"))
            or any(header.get(k) for k in ("first_cut","matrix97","reentry","calibration"))
            or not header["sample"] and (header["origin"]!=PRIOR_MA["C"]
                or header["matrix_report"]!=GRID_REPORT or digest(header["fingerprints"])!=GRID_STAMPS)):
        raise ValueError("grid source mismatch")
    return old


def attach_matrix(header,args):
    report = verified(args.matrix_report)
    if args.ma_stage=="grid":
        if set(report.get("manifests",{}))!={"C"}:
            raise ValueError("grid requires C report")
        header.update(protected=True,ma_stage="grid",cases=ma_cases("grid"),
                      prior=str(args.reuse.resolve()),origin=digest(report["manifests"]["C"]),
                      matrix_report=digest(report),fingerprints={s:v["C"] for s,v in report["fingerprints"].items()})
        old = grid_header(header)
        if report["sample"]!=header["sample"] or any(str(s) not in header["fingerprints"] for s in args.seed):
            raise ValueError("grid report mismatch")
        ancestors = [Path(old["prior"]).resolve()]
        old = matrix_header(old)
        check_destination(args,ancestors+[Path(old["prior"]).resolve(),Path(five_header(old)["prior"]).resolve()])
        return
    old = verified(args.reuse/"manifest.json")
    if report["manifest"]!=old or report["sample"]!=header["sample"]:
        raise ValueError("matrix report mismatch")
    if any(str(seed) not in report["fingerprints"] for seed in args.seed):
        raise ValueError("missing matrix seed")
    if args.ma_stage:
        header.update(ma_stage=args.ma_stage,cases=ma_cases(args.ma_stage))
    elif args.first_cut:
        header.update(first_cut=True,cases=CUT_CASES,policies=FIRST)
    else:
        header.update(reentry=True,cases=REENTRY,policies=CONFIRM)
    header.update(protected=True,
                  prior=str(args.reuse.resolve()),origin=digest(old),
                  matrix_report=digest(report),fingerprints=report["fingerprints"])
    five = five_header(matrix_header(header))
    check_destination(args,[Path(old["prior"]).resolve(),Path(five["prior"]).resolve()])


def check_destination(args,upstream):
    dest = args.workspace.resolve()
    if (args.matrix_report.resolve().is_relative_to(dest)
            or any(dest.is_relative_to(d) or d.is_relative_to(dest) for d in upstream)):
        raise ValueError("separate recovery workspace required")


def matrix_header(header):
    if sum(bool(header.get(k)) for k in ("first_cut","reentry","ma_stage")) != 1:
        raise ValueError("matrix mode mismatch")
    cases, policies = (CUT_CASES,FIRST) if header.get("first_cut") else (REENTRY,CONFIRM)
    if header.get("ma_stage"):
        cases, policies = ma_cases(header["ma_stage"]), None
    old = verified(Path(header["prior"])/"manifest.json")
    if (not old.get("matrix97") or header.get("matrix97") or header["calibrate"]
            or not header["protected"] or (header["sources"]!=identity() and not prior_cut(header))
            or header["cases"]!=cases or header.get("policies")!=policies
            or header["origin"]!=digest(old) or old["years"]!=10 or old["cost"]!="normal"
            or any(header[k]!=old[k] for k in ("sample","years","snapshot","start","cost","multiyear"))
            or (header["sample"] and old["sources"]!=identity())
            or not header["sample"] and (header["origin"]!=MATRIX_MANIFEST
                or header["matrix_report"]!=MATRIX_REPORT or digest(header["fingerprints"])!=MATRIX_STAMPS)):
        raise ValueError("matrix source mismatch")
    return old


def matrix_record(header,seed):
    source = grid_header(header) if header.get("ma_stage")=="grid" else matrix_header(header)
    prior = load(Path(header["prior"]),source,seed)
    if digest(prior)!=header["fingerprints"].get(str(seed)):
        raise ValueError("matrix path mismatch")
    return prior


def equivalents(prior):
    aliases = {}
    for first,other,rule in (("01","02",2),("05","06",6)):
        left,right = REENTRY[first],REENTRY[other]
        audit = prior["audit"][left]
        if (not audit["episodes"] and audit==prior["audit"][right]
                and prior["rows"][left]["ledger"]==prior["rows"][right]["ledger"]):
            aliases.update({key:left for key,policy in CONFIRM.items() if policy[0]==rule})
    return aliases


def imports(prior,aliases):
    # Rebind the case identifier without changing the daily ledger or its audit.
    rows = {key:prior["rows"][key] for key in sorted(IMPORTED)}
    audit = {key:prior["audit"][key] for key in rows}
    for key,source in aliases.items():
        item = dict(rows[source],key=key)
        del item["proof"]
        rows[key] = dict(item,proof=digest(item))
        audit[key] = audit[source]
    return rows,audit


def check_calendar(row):
    from hashlib import sha256
    import pandas as pd
    dates = pd.DatetimeIndex(row["calendar"])
    if (len(dates)!=row["market"]["sessions"] or not dates.is_unique or not dates.is_monotonic_increasing
            or dates.strftime("%Y-%m-%d").tolist()!=row["calendar"]
            or not any(sha256(dates.as_unit(unit).asi8.tobytes()).hexdigest()==row["market"]["dates"]
                       for unit in ("ns","us","ms","s"))):
        raise ValueError("calendar mismatch")


def unaffected(drawdown):
    # Strictly below first cut, including a conservative margin for rounding.
    return {CUT_CASES[k]:BASE for k,point in THRESHOLDS.items() if drawdown < point-1e-10}


def worker(request,strategy):
    from sys import platform
    protected = request.get("protected",False)
    ma = request.get("ma_stage")
    source = strategy.market(request["snapshot"],request["start"],END,protected)
    results = {}
    for path in request["paths"]:
        market = generate(source,path,strategy)
        evidence = fingerprint(market)
        rows, audit, observations = {}, {}, {}
        keys = sorted(set(request["cases"].values()))
        if protected:
            keys = [BASE] + [k for k in keys if k!=BASE]
        if request.get("reentry"):
            skip = request.get("skip",{}).get(str(path["seed"]),[])
            keys = [k for k in keys if k not in skip]
        for key in keys:
            if protected and key!=BASE:
                if ma:
                    result = reference if unchanged else strategy.restore(market,index,key)
                elif request.get("first_cut") and key in unchanged:
                    result = reference
                else:
                    if request.get("first_cut"):
                        policy = FIRST[key]
                    elif request.get("reentry"):
                        policy = CONFIRM[key] if key in CONFIRM else MATRIX[key]
                    else:
                        policy = MATRIX[key] if request.get("matrix97") else WAITS[key]
                    result = strategy.protected(market, shadow, policy)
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
                if (ma!="holdout" or request.get("detail")) and item["proof"]!=request["expected"][str(path["seed"])]:
                    raise ValueError("reference market or ledger mismatch")
                shadow = strategy.shadow(market,result)
                if ma:
                    reference = result
                    index = strategy.index(market)
                    unchanged = ma!="holdout" and "cut:A" in unaffected(float((1-shadow[:,0]/shadow[:,1]).max()))
                if request.get("first_cut"):
                    reference = result
                    window = decline.period(reference["daily"],shadow)
                    unchanged = unaffected(float((1-shadow[:,0]/shadow[:,1]).max()))
                if BASE not in request["cases"].values():
                    continue
            if protected:
                stats = protection_history(result["daily"],shadow,same_day=bool(ma and key!=BASE))
                audit[key] = dict(stats,proof=digest([item["ledger"],stats]))
            if request.get("first_cut"):
                observations[key] = decline.observe(result["daily"],window)
            rows[key] = item
        results[str(path["seed"])] = dict(path=path,market=evidence,rows=rows)
        if protected:
            results[str(path["seed"])]["audit"] = audit
        if request.get("first_cut"):
            results[str(path["seed"])].update(period=window,observations=observations)
        if ma:
            results[str(path["seed"])]["index"] = dict(digest=digest(index),warm=index["summary"]["warm"])
        if request.get("reentry") or ma:
            results[str(path["seed"])]["calendar"] = market.dates.strftime("%Y-%m-%d").tolist()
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
    if header.get("first_cut"):
        fields.update(("equivalent","period","observations","observation_proof"))
        if (row.get("observation_proof")!=observation_proof(row)
                or set(row["observations"])!=set(row["rows"])
                or any((v is None)!=(row["period"] is None) for v in row["observations"].values())):
            raise ValueError("observation mismatch")
    if header.get("ma_stage"):
        fields.update(("index","index_proof"))
        if row["index_proof"] != index_proof(row):
            raise ValueError("ma index mismatch")
    if header.get("reentry") or header.get("ma_stage"):
        fields.update(("calendar","equivalent"))
        check_calendar(row)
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
            totals = exit_totals(stats["episodes"],stats["first_cut"],stats["closing"],
                                 same_day=bool(header.get("ma_stage") and key!=BASE))
            if (audit["proof"]!=digest([item["ledger"],stats])
                    or any(stats[k]!=v for k,v in totals.items())
                    or stats["triggered"]!=(stats["first_cut"] is not None)
                    or item["insolvent"]!=(item["minimum"]<=0)
                    or item["minimum"]>min(item["net"],PRINCIPAL)):
                raise ValueError("protection detail mismatch")


def observation_proof(row):
    return digest([row["period"],row["observations"],{k:v["ledger"] for k,v in row["rows"].items()}])


def index_proof(row):
    return digest([row["market"],row["index"],{k:v["ledger"] for k,v in row["rows"].items()}])


def aliases_for(row, header):
    if header.get("ma_stage")=="holdout":
        return {}
    aliases = unaffected(row["audit"][BASE]["portfolio_drawdown"])
    if header.get("ma_stage")=="grid":
        return {k:BASE for k in GRID if k not in GRID_REUSE} if "cut:A" in aliases else {}
    if header.get("ma_stage"):
        return {k:BASE for k in header["cases"] if k!="base"} if "cut:A" in aliases else {}
    return aliases


def first_exit(stats):
    return stats["episodes"][0]["exit"] if stats["episodes"] else None


def check_reference(row, prior, header):
    base = row["rows"][BASE]
    if (row["market"]!=prior["market"] or base!=prior["rows"][BASE]
            or row["audit"][BASE]!=prior["audit"][BASE]):
        raise ValueError("first-cut reference mismatch")
    aliases = aliases_for(row,header)
    if row["equivalent"] != aliases:
        raise ValueError("first-cut source mismatch")
    if header.get("ma_stage"):
        grid = header["ma_stage"]=="grid"
        if grid and (row["index"]!=prior["index"] or row["calendar"]!=prior["calendar"]
                     or any(row[s][k]!=prior[s][k] for s in ("rows","audit") for k in GRID_REUSE.values())):
            raise ValueError("grid import mismatch")
        original = prior["audit"]["C5" if grid else REENTRY["01"]]
        for key in header["cases"].values():
            if key == BASE:
                continue
            new = row["audit"][key]
            if (first_exit(new)!=first_exit(original) or new["first_cut"]!=original["first_cut"]):
                raise ValueError("first protection mismatch")
    for key in aliases:
        expected = dict(base,key=key)
        del expected["proof"]
        if (row["rows"][key]!=dict(expected,proof=digest(expected))
                or ("observations" in row and row["observations"][key]!=row["observations"][BASE])
                or row["audit"][key]!=row["audit"][BASE]):
            raise ValueError("untriggered reference mismatch")
    return len(aliases)


def load(folder,header,seed):
    row = verified(folder/f"{seed}.json")
    if header.get("ma_stage")=="holdout":
        check(row,header,validation_path(seed))
        validation.check_path(row,header)
        return row
    check(row,header,scenario(header["years"],seed,header["calibrate"]))
    if header.get("first_cut") or header.get("ma_stage"):
        check_reference(row,matrix_record(header,seed),header)
    elif header.get("reentry"):
        prior = matrix_record(header,seed)
        aliases = equivalents(prior)
        rows,audit = imports(prior,aliases)
        if (row["equivalent"]!=aliases or row["market"]!=prior["market"]
                or any(row["rows"][k]!=rows[k] or row["audit"][k]!=audit[k] for k in rows)):
            raise ValueError("recovery import mismatch")
    elif header.get("matrix97"):
        prior = five_record(header,seed)
        for section in ("rows","audit"):
            if any(row[section][key]!=item for key,item in prior[section].items()):
                raise ValueError("imported five-case mismatch")
    elif header.get("protected") and row["rows"][BASE]!=baseline(header,seed):
        raise ValueError("imported reference mismatch")
    return row


def reproduce(args,header):
    if header.get("ma_stage")=="holdout":
        validation.verify(header)
    record = load(args.workspace,header,args.seed)
    key = header["cases"][args.case]
    request = dict(header,cases={args.case:key})
    if prior_cut(header):
        request["sources"] = identity()
    if header.get("protected"):
        request["expected"] = {str(args.seed):record["rows"][BASE]["proof"]}
    result = calculate(request,[record["path"]],True)
    expected = dict(record,rows={key:record["rows"][key]})
    if header.get("protected"):
        expected["audit"] = {key:record["audit"][key]}
    if header.get("first_cut"):
        expected["observations"] = {key:record["observations"][key]}
        del expected["observation_proof"]
    if header.get("ma_stage"):
        del expected["index_proof"]
    expected.pop("equivalent",None)
    del expected["batch"]
    if result["results"][str(args.seed)]!=expected:
        raise ValueError("continuous replay mismatch")
    response = dict(daily=result["daily"],evidence=expected)
    if header.get("first_cut") or header.get("ma_stage"):
        response["source"] = record["equivalent"].get(key,key)
    return response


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
    holdout = args.ma_stage=="holdout"
    paths = [validation_path(s) if holdout else scenario(args.years,s,args.calibrate) for s in seeds]
    header = dict(multiyear=True,calibrate=args.calibrate,start=args.start,snapshot=args.snapshot,cost=args.cost,
                  years=args.years,sample=args.sample,sources=identity(),cases={k:cases[k] for k in keys})
    if holdout:
        validation.attach(header,args)
    elif args.reentry or args.first_cut or args.ma_stage:
        attach_matrix(header,args)
    elif args.matrix97:
        attach_five(header,args)
    elif args.protected:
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
    equivalent = 0
    started,peak = time.monotonic(),0
    for i in range(0,len(todo),8):
        chunk = todo[i:i+8]
        pending = iter(chunk)
        request = header
        if not holdout and (args.first_cut or args.reentry or args.ma_stage):
            imported = {p["seed"]:matrix_record(header,p["seed"]) for p in chunk}
            request = dict(header,expected={str(k):v["rows"][BASE]["proof"] for k,v in imported.items()})
            if args.ma_stage=="grid":
                request.update(cases={k:v for k,v in header["cases"].items() if k not in GRID_REUSE})
            if args.reentry:
                skip = {str(k):list(equivalents(v)) for k,v in imported.items()}
                equivalent += sum(map(len,skip.values()))
                request.update(cases={k:k for k in CONFIRM},skip=skip)
        elif args.matrix97:
            imported = {p["seed"]:five_record(header,p["seed"]) for p in chunk}
            request = dict(header,cases=EXTRA,
                           expected={str(k):v["rows"][BASE]["proof"] for k,v in imported.items()})
        elif args.protected and not holdout:
            originals = {str(p["seed"]):baseline(header,p["seed"]) for p in chunk}
            request = dict(header,expected={k:v["proof"] for k,v in originals.items()})
        def checkpoint(record,sources):
            nonlocal equivalent
            path = next(pending)
            if header["sources"]!=identity() or any(header["sources"][k]!=v for k,v in sources.items()):
                raise ValueError("source mismatch")
            row = dict(record,batch=digest(header))
            if args.ma_stage=="grid":
                prior = imported[path["seed"]]
                for section in ("rows","audit"):
                    row[section].update({k:prior[section][k] for k in GRID_REUSE.values()})
            if args.reentry:
                prior = imported[path["seed"]]
                aliases = equivalents(prior)
                if (row["market"]!=prior["market"] or
                        any(set(row[s])!=CONFIRM.keys()-aliases.keys() for s in ("rows","audit"))):
                    raise ValueError("recovery result mismatch")
                rows,audit = imports(prior,aliases)
                row["rows"].update(rows)
                row["audit"].update(audit)
                row["equivalent"] = aliases
            elif args.matrix97:
                prior = imported[path["seed"]]
                if row["market"]!=prior["market"] or any(set(row[s])!=set(EXTRA) for s in ("rows","audit")):
                    raise ValueError("matrix result mismatch")
                for section in ("rows","audit"):
                    row[section].update(prior[section])
            if args.first_cut:
                row["observation_proof"] = observation_proof(row)
            if args.ma_stage:
                row["index_proof"] = index_proof(row)
            if args.first_cut or args.ma_stage:
                row["equivalent"] = aliases_for(row,header)
            check(row,header,path)
            if holdout:
                validation.check_path(row,header)
            elif args.first_cut or args.ma_stage:
                equivalent += check_reference(row,imported[path["seed"]],header)
            elif args.protected and not args.matrix97 and not args.reentry:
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
    if args.first_cut or args.ma_stage:
        counts.update(new=(len(header["cases"])-1)*len(todo)-equivalent,imported=equivalent,equivalent=equivalent)
        if args.ma_stage=="grid":
            counts["original"] = len(GRID_REUSE)*len(todo)
            counts["imported"] += counts["original"]
            counts["new"] -= counts["original"]
    elif args.reentry:
        counts.update(new=len(CONFIRM)*len(todo)-equivalent,imported=4*len(todo),
                      baseline=len(todo),equivalent=equivalent)
    elif args.matrix97:
        counts.update(new=len(EXTRA)*len(todo),imported=len(PROTECTED)*len(todo))
    executions = counts["new"]+counts["references"] if counts else len(todo)*len(set(header["cases"].values()))
    return dict(**counts,completed=len(todo),reused=len(paths)-len(todo),executions=executions,
                peak_bytes=peak,elapsed=time.monotonic()-started,bytes=sum(f.stat().st_size for f in folder.glob("*.json")))
