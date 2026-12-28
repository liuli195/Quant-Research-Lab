"""Paired recovery comparisons from verified stage workspaces, without trading."""
from collections import defaultdict
from itertools import combinations

from .continuous_batch import load, ma_cases
from .continuous_paths import ABOVE, MA
from .continuous_reentry import add_metrics, recovery
from .continuous_report import group, observations
from .guard_cli import digest, save, verified
from .guard_report import average


def stages(args, header):
    if args.calibration or header.get("calibration"):
        raise ValueError("unexpected calibration")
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


def matched(sources, seed):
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
            r.update(audit=audit,clock=recovery(audit["episodes"],calendar))
            rows[name] = r
    firsts = {r["clock"]["first"] for k,r in rows.items() if k!="base"}
    if len(firsts)!=1:
        raise ValueError("different first sales")
    first = firsts.pop()
    enough = first is not None and calendar[first]+1+record["index"]["warm"]>=120
    details = dict(first=first,last=record["calendar"][-1],ready=enough,index=record["index"],equivalent=aliases,
                   family=record["path"]["family"],accounts={})
    for name,r in rows.items():
        details["accounts"][name] = dict(
            **{k:r[k] for k in ("net","profit","minimum","insolvent","pass","drawdown","bank_interest",
                                "broker_interest","trading_cost")},
            **{k:r["audit"][k] for k in ("first_cut","exit_count","missed","episodes")},
            windows={str(k):list(v) for k,v in r["clock"]["windows"].items()},
            unreturned=r["clock"]["unreturned"])
    return rows,details,stamps


def balance(rows,a,b):
    # Keep all-path economics. Price avoided round trips only where both clocks finished.
    idle = unreturned = short = fewer = 0
    delta = 0.
    for r in rows:
        x,y = r[a]["clock"],r[b]["clock"]
        if not x["first"] or not y["first"]:
            idle += 1
        elif x["unreturned"] or y["unreturned"]:
            unreturned += 1
        elif any(c["windows"][5][1]<len(c["waits"]) for c in (x,y)):
            short += 1
        else:
            fewer += y["windows"][5][0]-x["windows"][5][0]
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
        stats["cases"][k]["trigger_without_sale"] = sum(
            r[k]["audit"]["triggered"] and not r[k]["audit"]["exit_count"] for r in rows)
    for a,b in pairs:
        stats["pairs"][a+"/"+b].update(balance(rows,a,b))
    return stats


def sensitivity(indexed,pairs):
    output = {}
    for a,b in pairs:
        top = max(indexed,key=lambda s:indexed[s][a]["net"]-indexed[s][b]["net"])
        results = {}
        for label,skip in (("best",{top}),("763",{"763"}),("799",{"799"}),("763+799",{"763","799"})):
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


def report(args,header):
    sources = stages(args,header)
    seeds = args.seed or list(range(1000))
    if len(set(seeds))!=len(seeds):
        raise ValueError("duplicate seed")
    keys = ["base"]+[k for k in MA if k[0] in sources]
    pairs = list(contrasts(keys))
    indexed,details,stamps = {},{},{}
    subsets = defaultdict(list)
    for seed in seeds:
        rows,d,proof = matched(sources,seed)
        indexed[str(seed)],details[str(seed)],stamps[str(seed)] = rows,d,proof
        subsets["normal" if d["family"]=="normal" else "stress"].append(rows)
        if d["first"]:
            subsets["sold"].append(rows)
            subsets["ready" if d["ready"] else "short"].append(rows)
    failures = original_failures(indexed)
    subsets["original_failed"] = [indexed[seed] for seed in failures]
    terminal = terminal_signals(details)
    if not args.sample and "139" not in terminal:
        raise ValueError("missing terminal signal 139")
    if not args.sample and (len(subsets["normal"])!=250 or len(failures)!=20):
        raise ValueError("original failure population mismatch")
    summaries = {k:summarize(subsets[k],keys,pairs) for k in
                 ("normal","stress","sold","ready","short","original_failed")}
    summaries["all"] = summarize(list(indexed.values()),keys,pairs,True)
    save(args.out,dict(sample=args.sample,manifests={k:h for k,(_,h) in sources.items()},
                       groups=summaries,without=sensitivity(indexed,pairs),details=details,
                       original_failures=failures,terminal_signals=terminal,fingerprints=stamps))
    if verified(args.out)["fingerprints"]!=stamps:
        raise ValueError("stage report mismatch")
    return dict(paths=len(seeds),cases=len(keys)-1,sample=args.sample)
