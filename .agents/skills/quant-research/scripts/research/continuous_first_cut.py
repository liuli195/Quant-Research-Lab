"""Observe one common decline after execution. No order decisions use this module."""
from math import fsum
from statistics import median

from .guard_cli import digest, save, verified


def period(days, shadow):
    """Dates of first 5% breach, earliest low and recovery (inclusive)."""
    start = next((i for i,(v,h) in enumerate(shadow[:,:2]) if 1-v/h >= .05-1e-12), None)
    if start is None:
        return None
    peak = shadow[start,1]
    back = next((i for i in range(start+1,len(days)) if shadow[i,0] >= peak), None)
    end = len(days)-1 if back is None else back
    low = min(range(start,end+1),key=lambda i:shadow[i,0])
    return dict(start=days[start]["day"],end=days[end]["day"],low=days[low]["day"],
                peak=float(peak),truncated=back is None)


def observe(days, window):
    if window is None:
        return None
    rows = [d for d in days if window["start"] <= d["day"] <= window["end"]]
    decisions = [i for i,d in enumerate(rows) if d.get("guard",{}).get("action")==-1]
    orders = [i for i,d in enumerate(rows) if d.get("cut_order")]
    sales = [i for i in orders if rows[i]["sold"]>0]
    first = decisions[0] if decisions else None
    signal = next((i for i in decisions if rows[i]["guard"]["cap"]==0),None)
    flat = next((i for i in sales if rows[i]["held"]==0),None)
    def day(i):
        return rows[i]["day"] if i is not None else None
    low = min(rows,key=lambda d:d["equity"])
    sale = sales[0] if sales else None
    return dict(signal=day(first),sale=day(sale),exit_signal=day(signal),exit=day(flat),
                lag=sale-first if sale is not None else None,
                exit_lag=flat-signal if flat is not None and signal is not None and flat>signal else None,
                exit_balance=rows[flat]["equity"] if flat is not None else None,
                sale_balance=rows[sale]["equity"] if sale is not None else None,
                sale_days=len(sales),sold=fsum(rows[i]["sold"] for i in sales),
                repaid=fsum(rows[i]["repaid"] for i in sales),
                blocked=sum(1 for i in orders if rows[i]["rejected"]>0),
                limited=sum(1 for d in rows[:-1] if d.get("guard",{}).get("cap",1)<1),
                minimum=low["equity"], minimum_day=low["day"],
                at_low=next(d["equity"] for d in rows if d["day"]==window["low"]),
                fees=fsum(d["fee"] for d in rows),end=rows[-1]["equity"])


def stats(data):
    if not data:
        return dict(count=0,mean=None,median=None,minimum=None,maximum=None)
    return dict(count=len(data),mean=fsum(data)/len(data),median=median(data),minimum=min(data),maximum=max(data))


def ratio(n,d):
    return n/d if d else None


def summarize(records,key):
    pairs = [(r["cases"][key],r["cases"]["base"]) for r in records if r["period"]]
    rows = [v for v,_ in pairs]
    minimum = [v["minimum"] for v in rows]
    failed = sum(b["minimum"]<=0 for _,b in pairs)
    saved = sum(v["minimum"]>0>=b["minimum"] for v,b in pairs)
    safe = sum(x>0 for x in minimum)
    summary = dict(paths=len(records),events=len(rows),safe=safe,safe_rate=ratio(safe,len(rows)),
                   base_failed=failed,rescued=saved,rescue_rate=ratio(saved,failed),
                   still_failed=failed-saved,new_failed=sum(v["minimum"]<=0<b["minimum"] for v,b in pairs),
                   minimum=stats(minimum),at_low=stats([v["at_low"] for v in rows]),
                   kept25=sum(x>=250000 for x in minimum),kept50=sum(x>=500000 for x in minimum),
                   exits=stats([v["exit_balance"] for v in rows if v["exit"]]),
                   signal_only=sum(bool(v["signal"] and not v["sale"]) for v in rows),
                   partial=sum(bool(v["sale"] and not v["exit"]) for v in rows),
                   truncated=sum(bool(r["period"] and r["period"]["truncated"]) for r in records))
    for label,field in (("triggered","signal"),("reduced","sale"),("cleared","exit")):
        count = sum(v[field] is not None for v in rows)
        summary[label] = count
        summary[label+"_rate"] = ratio(count,len(records))
    for field in ("limited","blocked","sale_days"):
        summary[field] = stats([r["cases"][key][field] if r["period"] else 0 for r in records])
    for field in ("lag","exit_lag","fees","repaid"):
        summary[field] = stats([v[field] for v in rows if v[field] is not None])
    summary["end_delta"] = stats([v["end"]-b["end"] for v,b in pairs])
    return summary


PAIRS = ("A/F","B/A","C/B","D/C","E/C","E/D")


def contrast(records,name):
    left,right = name.split("/")
    pairs = [(r["seed"],r["cases"][left],r["cases"][right]) for r in records if r["period"]]
    result = {}
    for field in ("minimum","at_low","end","limited","fees"):
        changes = [(v[field]-b[field],seed) for seed,v,b in pairs]
        if field == "limited":
            changes.extend((0,r["seed"]) for r in records if not r["period"])
        best = max(changes,default=None)
        result[field] = dict(stats([x for x,_ in changes]),more=sum(x>0 for x,_ in changes),
                             less=sum(x<0 for x,_ in changes),largest_seed=best[1] if best else None,
                             without_largest=stats([x for x,s in changes if s!=best[1]])["mean"])
    return result


def report(args,header):
    from .continuous_batch import BASE,CUT_CASES,load
    if args.calibration or header.get("calibration") or header["cases"]!=CUT_CASES:
        raise ValueError("first-cut matrix mismatch")
    seeds = args.seed or range(1000)
    if len(set(seeds))!=len(seeds):
        raise ValueError("duplicate seed")
    details, stamps = {}, {}
    for seed in seeds:
        row = load(args.workspace,header,seed)
        stamps[str(seed)] = digest(row)
        details[str(seed)] = dict(seed=seed,family=row["path"]["family"],
            prior_failed=row["rows"][BASE]["insolvent"],period=row["period"],
            cases={k:row["observations"][v] for k,v in CUT_CASES.items()},sources=row["equivalent"])
    records = list(details.values())
    groups = {"all":records,"stress":[r for r in records if r["family"]!="normal"],
              "original_failed":[r for r in records if r["prior_failed"]]}
    for family in sorted({r["family"] for r in records} | {"normal"}):
        groups[family] = [r for r in records if r["family"]==family]
    result = {k:{case:summarize(group,case) for case in CUT_CASES} for k,group in groups.items()}
    comparisons = {k:{name:contrast(group,name) for name in PAIRS} for k,group in groups.items()}
    save(args.out,dict(manifest=header,sample=args.sample,details=details,fingerprints=stamps,
        groups=result,pairs=comparisons.pop("all"),by_group=comparisons,
        focus={k:v for k,v in details.items() if k in {"403","439","451","751","763"}},
        notice="只观察无保护首次回撤达到5%至收复高点或期末。金额为元。无事件计入干扰分母，"
               "受限、受阻和卖出天数未触发记零，延迟只计已成交。存活按区间最低净额为正，挽救分母为同期参照耗尽。原耗尽组按十年另选。"
               "同日低点按参照组合价值；差值为左减右。未实际卖清不填余额。模拟频率不代表未来。"))
    if verified(args.out)["fingerprints"]!=stamps:
        raise ValueError("report mismatch")
    return dict(paths=len(seeds),cases=6,references=len(seeds),sample=args.sample)
