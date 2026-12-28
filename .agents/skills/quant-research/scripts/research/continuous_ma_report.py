"""Paired recovery comparisons from verified stage workspaces, without trading."""
from collections import defaultdict
from itertools import combinations

from .continuous_batch import load, ma_cases
from .continuous_paths import ABOVE, MA, GRID
from .continuous_reentry import add_metrics, recovery, WINDOWS
from .continuous_report import group, observations
from .guard_cli import digest, save, verified
from .guard_report import average


def stages(args, header):
    if header["ma_stage"] in ("grid","holdout") and args.ma_join:
        raise ValueError("grid report requires one batch")
    if args.calibration or header.get("calibration"):
        raise ValueError("unexpected calibration")
    if header["ma_stage"]=="holdout":
        from .continuous_validation import verify
        verify(header)
        return {"holdout":(args.workspace,header)}
    sources = {}
    for folder in [args.workspace, *(args.ma_join or [])]:
        h = header if folder==args.workspace else verified(folder/"manifest.json")
        stage = h.get("ma_stage")
        if stage in sources or h!=dict(header,ma_stage=stage,cases=ma_cases(stage)):
            raise ValueError("duplicate or mismatched stage")
        sources[stage] = (folder,h)
    return sources


def contrasts(keys):
    for earlier,later in combinations(keys,2):
        if "base" in (earlier,later):
            continue
        x,y = MA[earlier],MA[later]
        if ((earlier in ABOVE)==(later in ABOVE) and (x[0]==y[0] or x[1]==y[1])) or x==y:
            yield later,earlier


def neighbors(keys):
    # Only adjacent periods along one axis. A hole never creates a new edge.
    for axis in (0,1):
        previous = {}
        for key,pair in GRID.items():
            fixed = pair[axis]
            if key in keys and previous.get(fixed) in keys:
                yield key,previous[fixed]
            previous[fixed] = key


def cycles(episodes, calendar):
    quick = loops = 0
    for i,e in enumerate(episodes):
        if e["cash"] is None:
            continue
        wait = calendar[e["cash"]]-calendar[e["exit"]]
        quick += wait==1
        if i and wait<=5 and calendar[e["exit"]]-calendar[episodes[i-1]["cash"]]<=20:
            loops += 1
    return dict(next_day=quick,short_loops=loops)


def matched(sources, seed):
    grid = "grid" in sources or "holdout" in sources
    stamps, rows, aliases = {}, {}, {}
    common = None
    for stage,(folder,h) in sources.items():
        record = load(folder,h,seed)
        stamps[stage] = digest(record)
        proof = [record[k] for k in ("index","calendar","market","path")]
        if common is not None and common!=proof:
            raise ValueError("stage path or index mismatch")
        common = proof
        calendar = {d:i for i,d in enumerate(record["calendar"])}
        aliases.update(record["equivalent"])
        for name,key in h["cases"].items():
            if name in rows:
                continue  # load has checked each base against the same old ledger.
            r = record["rows"][key]
            audit = record["audit"][key]
            r["pass"] = dict(observations(r))
            for field in ("rolling","anniversaries"):
                r["checks"].pop(field)
            r.update(audit=audit,clock=recovery(audit["episodes"],calendar,WINDOWS+(60,) if grid else WINDOWS))
            if grid:
                r["clock"].update(cycles(audit["episodes"],calendar))
            rows[name] = r
    firsts = {r["clock"]["first"] for k,r in rows.items() if k!="base"}
    if len(firsts)!=1:
        raise ValueError("different first sales")
    first = firsts.pop()
    enough = first is not None and calendar[first]+1+record["index"]["warm"]>=(240 if grid else 120)
    details = dict(first=first,last=record["calendar"][-1],ready=enough,index=record["index"],equivalent=aliases,
                   family=record["path"]["family"],accounts={})
    if grid:
        details["prices"] = record["market"]["prices"]
        details["events"] = record["path"]["events"]
    for name,r in rows.items():
        details["accounts"][name] = dict(
            **{k:r[k] for k in ("net","profit","minimum","insolvent","pass","drawdown","bank_interest",
                                "broker_interest","trading_cost")},
            **{k:r["audit"][k] for k in ("first_cut","exit_count","missed","episodes")},
            windows={str(k):list(v) for k,v in r["clock"]["windows"].items()},
            unreturned=r["clock"]["unreturned"])
        if grid:
            details["accounts"][name].update(next_day=r["clock"]["next_day"],short_loops=r["clock"]["short_loops"])
    return rows,details,stamps


def balance(rows,a,b,span=5):
    # Keep all-path economics. Price avoided round trips only where both clocks finished.
    idle = unreturned = short = fewer = 0
    delta = 0.
    for r in rows:
        x,y = r[a]["clock"],r[b]["clock"]
        if not x["first"] or not y["first"]:
            idle += 1
        elif x["unreturned"] or y["unreturned"]:
            unreturned += 1
        elif any(c["windows"][span][1]<len(c["waits"]) for c in (x,y)):
            short += 1
        else:
            fewer += y["windows"][span][0]-x["windows"][span][0]
            delta += r[a]["net"]-r[b]["net"]
    n = len(rows)-idle-unreturned-short
    return dict(paths=len(rows),net=average(r[a]["net"]-r[b]["net"] for r in rows),
                comparable=n,comparable_net=delta/n if n else None,idle=idle,unreturned=unreturned,
                short=short,avoided=fewer,
                cost_per_avoided=-delta/fewer if fewer>0 else None)


def summarize(rows, keys, pairs, bootstrap=False):
    if not rows:
        return None
    stats = group(rows,keys,[(k,"base") for k in keys if k!="base"]+pairs,bootstrap)
    stats["versus_base"] = {}
    baseline = average(r["base"]["profit"] for r in rows)
    for k in keys:
        if k=="base":
            continue
        stats["versus_base"][k] = stats["pairs"].pop(k+"/base")
        add_metrics(stats["cases"][k],[r[k] for r in rows],baseline)
        if k in GRID:
            for field in ("next_day","short_loops"):
                stats["cases"][k][field] = sum(r[k]["clock"][field] for r in rows)
            saved = [r[k] for r in rows if r["base"]["insolvent"] and not r[k]["insolvent"]]
            stats["cases"][k].update(saved_net=average(r["net"] for r in saved),
                                     saved_minimum=average(r["minimum"] for r in saved))
        stats["cases"][k]["trigger_without_sale"] = sum(
            r[k]["audit"]["triggered"] and not r[k]["audit"]["exit_count"] for r in rows)
    for a,b in pairs:
        stats["pairs"][a+"/"+b].update(balance(rows,a,b))
        if a in GRID:
            stats["pairs"][a+"/"+b]["by_window"] = {
                str(w):balance(rows,a,b,w) for w in rows[0][a]["clock"]["windows"]}
    return stats


def sensitivity(indexed,pairs,holdout=False):
    output = {}
    for a,b in pairs:
        top = max(indexed,key=lambda s:indexed[s][a]["net"]-indexed[s][b]["net"])
        results = {}
        omissions = [("best",{top})]
        if not holdout:
            omissions.extend([("763",{"763"}),("799",{"799"}),("763+799",{"763","799"})])
        for label,skip in omissions:
            remaining = [r for seed,r in indexed.items() if seed not in skip]
            if remaining and skip<=indexed.keys():
                results[label] = dict(excluded=sorted(skip),**balance(remaining,a,b))
        output[a+"/"+b] = results
    return output


def original_failures(indexed):
    return [seed for seed,r in indexed.items() if r["base"]["insolvent"]]


def terminal_signals(details):
    return {seed:dict(last=d["last"],first_cut=d["last"],exit_count=0)
            for seed,d in details.items()
            if any(k!="base" and not a["exit_count"] and a["first_cut"]==d["last"]
                   for k,a in d["accounts"].items())}


def build_report(sources,seeds,sample):
    header = next(iter(sources.values()))[1]
    if len(set(seeds))!=len(seeds):
        raise ValueError("duplicate seed")
    grid = "grid" in sources or "holdout" in sources
    holdout = "holdout" in sources
    keys = ["base"]+[k for k in GRID if k in header["cases"]] if grid else ["base"]+[k for k in MA if k[0] in sources]
    pairs = list(neighbors(keys) if grid else contrasts(keys))
    indexed,details,stamps = {},{},{}
    subsets = defaultdict(list)
    for seed in seeds:
        rows,d,proof = matched(sources,seed)
        indexed[str(seed)],details[str(seed)],stamps[str(seed)] = rows,d,proof
        subsets["normal" if d["family"]=="normal" else "stress"].append(rows)
        if d["first"]:
            subsets["sold"].append(rows)
            subsets["ready" if d["ready"] else "short"].append(rows)
        elif grid:
            subsets["unsold"].append(rows)
    failures = original_failures(indexed)
    subsets["original_failed"] = [indexed[seed] for seed in failures]
    terminal = terminal_signals(details)
    if not sample and not holdout and "139" not in terminal:
        raise ValueError("missing terminal signal 139")
    if not sample and (len(subsets["normal"])!=250 or not holdout and len(failures)!=20):
        raise ValueError("original failure population mismatch")
    summaries = {k:summarize(subsets[k],keys,pairs) for k in
                 ("normal","stress","sold","ready","short","original_failed")}
    summaries["all"] = summarize(list(indexed.values()),keys,pairs,True)
    extra = {}
    if grid:
        summaries["unsold"] = summarize(subsets["unsold"],keys,pairs)
        extra["periods"] = {k:GRID[k] for k in keys if k!="base"}
        extra["neighbors"] = {k:[b if k==a else a for a,b in pairs if k in (a,b)] for k in keys if k!="base"}
        if holdout and len({d["prices"] for d in details.values()})!=len(details):
            raise ValueError("repeated holdout market")
        if not sample and not holdout and (len(subsets["sold"])!=739 or len(subsets["ready"])!=646):
            raise ValueError("grid window population mismatch")
    return dict(sample=sample,manifests={k:h for k,(_,h) in sources.items()},
                       groups=summaries,without=sensitivity(indexed,pairs,holdout),details=details,
                       original_failures=failures,terminal_signals=terminal,fingerprints=stamps,**extra)


def report(args,header):
    data = build_report(stages(args,header),args.seed or list(range(1000)),args.sample)
    save(args.out,data)
    if verified(args.out)["fingerprints"]!=data["fingerprints"]:
        raise ValueError("stage report mismatch")
    return dict(paths=len(data["fingerprints"]),cases=len(data["groups"]["all"]["cases"])-1,sample=args.sample)
