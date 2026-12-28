"""One observation per distinct path. Separate opportunity counts from all-path results."""
from collections import defaultdict
from itertools import combinations
from math import ceil
from statistics import fmean

from .guard_cli import digest, save, verified


PRINCIPAL = 500000


def average(numbers):
    data = [v for v in numbers if v is not None]
    return fmean(data) if data else None


def describe(rows, broker, line):
    nets = sorted(r["net"] for r in rows)
    failures = [r for r in rows if not r["success"]]
    exits = [r for r in rows if r["first_exit"] is not None]
    rounds = [episode for r in exits for episode in r["episodes"]]
    unfinished = sum(r["episodes"][-1]["sessions"] is None for r in exits)
    return dict(paths=len(rows), protected=sum(r["success"] for r in rows)/len(rows),
                failed=len(failures), shortfall=average(max(0,PRINCIPAL-r["net"]) for r in failures),
                worst_net=nets[0], bottom_one_percent=fmean(nets[:ceil(len(rows)/100)]),
                average_net=fmean(nets), average_profit=fmean(nets)-PRINCIPAL,
                worst_own_drawdown=max(r["own_loss"] for r in rows),
                worst_drawdown=max(r["drawdown"] for r in rows),
                overshoot=max(max(0, r["drawdown"]-line/100) for r in rows) if line else None,
                bank_cost=fmean(r["bank_interest"] for r in rows),
                broker_cost=fmean(r["broker_interest"] for r in rows),
                unpaid=sum(r["settlement"]["unpaid"] > 0 for r in rows),
                blocked=sum(r["blocked"] for r in rows),
                warnings=sum(r["warning"] is not None for r in rows) if broker else None,
                risks=sum(r["risk"] is not None for r in rows) if broker else None,
                cut=sum(r["first_cut"] is not None for r in rows),
                exits=len(exits), repeated=sum(r["exits"] > 1 for r in rows),
                incomplete=unfinished, exit_rounds=len(rounds),
                unresolved_rounds=sum(e["sessions"] is None for e in rounds),
                recovery_days=average(e["sessions"] for e in rounds),
                first={field:dict(observed=sum(r[field] is not None for r in rows),
                                  mean_index=average(r[field] for r in rows))
                       for field in ("first_cut","first_exit","ready","cash","done","finance","restored")
                       if broker or field not in ("done","finance")})


def contrasts(cases):
    for key, (amount, rule, line, wait, defer) in cases.items():
        if rule:
            yield key, f"{amount//10000}-base", "guard"
    for a,b in combinations(sorted(cases), 2):
        x,y = cases[a], cases[b]
        if x[1:3] != y[1:3]:
            continue
        if x[0] != y[0]:
            if x[3:] == y[3:]:
                yield (a,b,"smaller_loan") if x[0] < y[0] else (b,a,"smaller_loan")
        elif x[3] == y[3]:
            yield (a,b,"defer") if x[4] else (b,a,"defer")
        elif x[4] == y[4]:
            yield (a,b,"wait") if x[3] else (b,a,"wait")
        elif x[3] == x[4]:
            yield (a,b,"both") if x[3] else (b,a,"both")


def compare(group, left, right, effect, capital):
    pairs = [(r[left], r[right]) for r in group]
    field = {"defer":"done", "wait":"first_exit","both":"first_exit"}.get(effect, "first_cut")
    active = [(a,b) for a,b in pairs if a[field] is not None or b[field] is not None]
    common = [(a,b) for a,b in active if a[field] is not None and b[field] is not None]
    delta = fmean(a["net"]-b["net"] for a,b in pairs)
    return dict(left=left, right=right, effect=effect, paths=len(pairs),
                opportunities=len(active), common=len(common),
                active_net_delta=average(a["net"]-b["net"] for a,b in active),
                common_net_delta=average(a["net"]-b["net"] for a,b in common),
                saved=sum(a["success"] and not b["success"] for a,b in pairs),
                harmed=sum(not a["success"] and b["success"] for a,b in pairs),
                net_delta=delta, interest_saved=fmean(b["broker_interest"]-a["broker_interest"] for a,b in pairs),
                annual_cost_pp=-100*delta/capital if effect=="guard" else None,
                above_cost_watch=delta < -.003*capital if effect=="guard" else None,
                missed_rebound=average(max(0,a["missed"]-b["missed"]) for a,b in active),
                exit_delta=fmean(a["exits"]-b["exits"] for a,b in pairs))


def report(args):
    from .guard_batch import identity, load_row, matrix
    folder = args.workspace
    if args.ma_join and len(args.ma_join)!=2:
        raise ValueError("ma-join requires three stages")
    header = verified(folder/"manifest.json")
    if args.ma_join and not (header.get("multiyear") and header.get("ma_stage")):
        raise ValueError("ma-join requires ma stage")
    if header.get("multiyear"):
        from .continuous_report import report as continuous_report
        return continuous_report(args,header)
    if header.get("funding"):
        from .funding_report import funding_report
        return funding_report(args, header)
    if args.calibration:
        raise ValueError("calibration requires funding")
    cases = header["cases"]
    allowed, _ = matrix()
    if header["sources"] != identity() or any(allowed.get(k)!=v for k,v in cases.items()):
        raise ValueError("version or case mismatch")
    stage = header["stage"]
    expected = {"screening":range(1000),"validation":range(1000,11000),"history":[-1]}[stage]
    seeds = args.seed if args.sample else expected
    if (not seeds or (args.seed and not args.sample) or len(set(seeds))!=len(seeds)
            or not set(seeds).issubset(expected) or (not args.sample and stage!="validation" and cases!=allowed)
            or any(k.split("-")[0]+"-base" not in cases for k in cases)):
        raise ValueError("incomplete or invalid case matrix")
    groups = defaultdict(list)
    fingerprints, timelines = {}, {}
    for seed in seeds:
        row = load_row(folder, header, seed)
        fingerprints[str(seed)] = digest(row)
        for r in row["rows"].values():
            if (not row["valid"] or r["success"] != (r["net"] >= PRINCIPAL and not r["blocked"]
                                                       and not r["settlement"]["unpaid"])):
                raise ValueError("invalid outcome")
        groups["all"].append(row["rows"])
        family = row["path"]["family"]
        groups["all_six" if family == "all" else family].append(row["rows"])
        timelines[str(seed)] = {k:dict(cutoff=r["cutoff"], episodes=r["episodes"])
                           for k,r in row["rows"].items() if r["episodes"]}
    if sum(len(group) for k, group in groups.items() if k!="all") != len(seeds):
        raise ValueError("overlapping path groups")
    comparisons = list(contrasts(cases))
    output = {}
    for family, group in groups.items():
        output[family] = dict(
            cases={k:describe([r[k] for r in group], policy[0], policy[2]) for k,policy in cases.items()},
            pairs=[compare(group, a,b,e,800000+cases[a][0]) for a,b,e in comparisons])
    save(args.out, dict(groups=output, timelines=timelines, manifest=header, fingerprints=fingerprints,
                        sample=args.sample, notice="模拟达标率不代表真实保本概率，重叠窗口非独立样本。"
                        "按假设额度、4%年息及周年清偿测算，不假设强平价。左组减右组，节息为右减左。"))
    return dict(paths=len(seeds), cases=len(cases), sample=args.sample, stage=stage)
