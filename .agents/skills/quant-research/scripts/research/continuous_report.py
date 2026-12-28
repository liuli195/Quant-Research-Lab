"""Paired path comparisons. No orders or settlement at observation boundaries."""
from collections import defaultdict
from math import ceil
import numpy as np

from .guard_batch import identity, policies
from .guard_cli import digest, save, verified
from .guard_report import average, PRINCIPAL
from .continuous_batch import EXPANDED, MATRIX, FIXED, PROTECTED, WAITS, calibration, load
from .continuous_paths import SOURCE
from . import continuous_reentry as recovery


def estimate(row, points):
    if any(r["arrears"]>.005 or r["insolvent"] for r in [row,*points.values()]):
        return dict(status="unpaid_or_insolvent")
    series = [(r["broker_interest"],r["net"]) for _,r in sorted(points.items())]
    x = row["broker_interest"]
    if 350000 not in points or len(series)<2:
        return dict(status="insufficient")
    if any(a>=b for (a,_),(b,_) in zip(series,series[1:])):
        return dict(status="ambiguous")
    for (a,lo),(b,hi) in zip(series,series[1:]):
        if a<=x<=b:
            value = lo+(hi-lo)*(x-a)/(b-a)
            return dict(status="endpoint" if x in (a,b) else "interpolated",
                        fixed=value,scale=value-points[350000]["net"],residual=row["net"]-value,
                        span=b-a)
    return dict(status="outside")


def estimates(rows,controls):
    output = {}
    for key,r in rows.items():
        env,rule = key.split(":")
        if rule not in tuple("DEFGHIJK"):
            continue
        points = {}
        for name,candidate in rows.items():
            cap,scheme = name.split(":")
            if cap!=env:
                continue
            if scheme in tuple("ABC"):
                points[next(n for n,k in FIXED.items() if k==scheme)] = candidate
            elif scheme.startswith("fixed-"):
                points[int(scheme[6:])] = candidate
        output[key] = estimate(r,points)
        if key in controls:
            amount = controls[key]
            ref = rows[amount]
            anchors = {k:v for k,v in points.items() if v is not ref}
            validation = estimate(ref,anchors)
            output[key]["control"] = amount
            output[key]["error"] = validation.get("residual")
    return output


def pairs(cases,controls):
    for key in cases:
        env,rule = key.split(":")
        if rule not in tuple("ABCDEFGHIJKL"):
            continue
        for ref in "ABC":
            other = env+":"+ref
            if key!=other and other in cases:
                yield key,other
        if env=="capacity" and "fixed:"+rule in cases:
            yield key,"fixed:"+rule
        if key in controls and controls[key].split(":")[1] not in tuple("ABC"):
            yield key,controls[key]
    for env in ("fixed:","capacity:"):
        for left,right in ("DH","IK","IJ","CL"):
            if env+left in cases and env+right in cases:
                yield env+left,env+right


def observations(row):
    for name,values in row["checks"].items():
        if name=="months":
            continue
        full = [w for w in values if not w["partial"]]
        for line in ("original","opening"):
            yield name+"_"+line, all(w[line]["ok"] for w in full) if full else None


def outcomes(a,b):
    return dict(near=max(a["arrears"],b["arrears"])<=.005 and
                abs(round(a["broker_interest"]-b["broker_interest"],2))<=100,
                saved=a["book_success"] and not b["book_success"],
                harmed=b["book_success"] and not a["book_success"],net=a["net"]-b["net"])


def coverage(values):
    eligible = [r for r in values if r["near"]]
    return dict(paths=len(values),near=len(eligible),coverage=len(eligible)/len(values),
                near_net=average(r["net"] for r in eligible),interval=None,
                saved=sum(r["saved"] for r in values),harmed=sum(r["harmed"] for r in values))


def compare(a,b):
    result = {k:a[k]-b[k] for k in ("net","broker_interest","bank_interest","average_debt",
                                      "trading_cost","drawdown","interest_sales","constrained")}
    result["equal_interest"] = result["net"]+result["broker_interest"]+result["bank_interest"]
    result.update(outcomes(a,b))
    for label in ("months","years"):
        def contributions(r):
            data = r["checks"][label]
            return data if label=="months" else [v["end"]-v["base"] for v in data if not v["partial"]]
        x,y = contributions(a),contributions(b)
        best = int(np.argmax(y))
        result["without_"+label] = result["net"]-x[best]+y[best]
    for (k,x),(_,y) in zip(a["pass"].items(),b["pass"].items()):
        result["saved_"+k] = x and not y
        result["harmed_"+k] = y and not x
    if "audit" in a:
        result.update(rescued=b["insolvent"] and not a["insolvent"],
                      new_failures=a["insolvent"] and not b["insolvent"],
                      opportunity_loss=b["net"]-a["net"],
                      lost_profit=b["net"]>PRINCIPAL and a["net"]<=PRINCIPAL)
    return result


def worst_percent(nets):
    return average(sorted(nets)[:ceil(len(nets)*.01)]) if len(nets)>=100 else None


def examples():
    from .continuous_checks import window
    def day(y,v):
        return dict(day=str(y)+"-12-31",equity=v,pending=0,overdue=0,reduction_due=0,rejected=0)
    account = [day(2024,800000),day(2025,720000)]
    case = window(account,1,2,False)
    def point(x):
        return dict(arrears=0,insolvent=False,net=PRINCIPAL+x,broker_interest=x)
    refs = {0:point(0),350000:point(14000)}
    from .continuous_checks import recoveries
    win = dict(point(100),book_success=True)
    lose = dict(point(0),book_success=False,net=490000)
    costly = dict(win,broker_interest=201)
    rescue = coverage([outcomes(win,lose),outcomes(lose,costly),outcomes(lose,costly)])
    return dict(check=case,rescue=rescue,open_loss=recoveries(np.array([500000,800000,720000])),endpoint=estimate(point(14000),refs),outside=estimate(point(20000),refs),
                duplicate=estimate(point(14000),dict(refs)|{700000:point(14000)}),
                tail=worst_percent(range(1,201)))


def episode_counts(episodes):
    return dict(cash_returns=sum(bool(e["cash"]) for e in episodes),
                loan_returns=sum(bool(e["loan"]) for e in episodes),
                completed=sum(bool(e["complete"]) for e in episodes),
                duration=sum(e["sessions"] or 0 for e in episodes))


def brief(rows):
    nets = sorted(r["net"] for r in rows)
    n = len(rows)
    summary = dict(paths=n,tail=worst_percent(nets),
                   worst=nets[0],unrecovered=sum(r["recovery"] is None for r in rows),
                   warning=sum(bool(r["warning"]) for r in rows),risk=sum(bool(r["risk"]) for r in rows))
    for k in ("net","annual","drawdown","efficiency","average_debt","bank_interest","broker_interest",
              "borrowed","repaid","draws","repayments","interest_sales","raised","constrained","frozen",
              "expansions","cuts","expanded","cut","book_success","ever_below","insolvent","trading_cost",
              "minimum","recovered_longest","min_ratio","arrears"):
        summary[k] = average(r[k] for r in rows)
    for k in rows[0]["pass"]:
        summary[k] = average(r["pass"][k] for r in rows)
    if "audit" in rows[0]:
        audits = [r["audit"] for r in rows]
        counts = [a["counts"] if "counts" in a else episode_counts(a["episodes"]) for a in audits]
        completed = sum(c["completed"] for c in counts)
        summary.update(exhausted=sum(r["insolvent"] for r in rows),
                       terminal_nonpositive=sum(r["net"]<=0 for r in rows),
                       lowest=min(r["minimum"] for r in rows),
                       trigger_rate=average(a["triggered"] for a in audits),
                       blocked=sum(a["blocked_days"]>0 for a in audits),
                       portfolio_drawdown=average(a["portfolio_drawdown"] for a in audits),
                       worst_portfolio=max(a["portfolio_drawdown"] for a in audits),
                       worst_own=max(r["drawdown"] for r in rows),
                       flat_paths=sum(a["exit_count"]>0 for a in audits),exits=sum(a["exit_count"] for a in audits),
                       repeat_paths=sum(a["exit_count"]>1 for a in audits),
                       cash_returns=sum(c["cash_returns"] for c in counts),
                       loan_returns=sum(c["loan_returns"] for c in counts),
                       completed=completed,
                       still_out=sum(a["pending_exit"] for a in audits),
                       sessions=sum(c["duration"] for c in counts)/completed if completed else None,
                       missed=average(a["missed"] for a in audits))
    return summary


def group(records,keys,contrasts,bootstrap=True):
    cases = {k:brief([r[k] for r in records]) for k in keys}
    if "clock" in records[0].get("A",{}):
        baseline = average(row["A"]["profit"] for row in records)
        for k in keys:
            recovery.add_metrics(cases[k],[row[k] for row in records],baseline)
    n = len(records)
    comparisons = {}
    for left,right in contrasts:
        values = [compare(r[left],r[right]) for r in records]
        stats = {k:average(r[k] for r in values) for k in values[0]}
        stats.update(coverage(values))
        if "rescued" in values[0]:
            for name in ("rescued","new_failures","lost_profit"):
                stats[name] = sum(v[name] for v in values)
        if keys==EXPANDED:
            stats["still_failed"] = cases[right]["exhausted"]-stats["rescued"]
            if right=="A":
                cuts = [r[right]["net"]-r[left]["net"] for r in records
                        if r[left]["audit"]["triggered"] and not r[left]["audit"]["exit_count"]]
                stats.update(triggered_without_exit_paths=len(cuts),triggered_without_exit_loss=average(cuts))
        comparisons[left+"/"+right] = stats
    if bootstrap and n>=2 and comparisons:
        # Each draw selects paired whole paths, shared across all contrasts.
        deltas = np.array([[r[a]["net"]-r[b]["net"] for a,b in contrasts] for r in records])
        rng = np.random.default_rng(92027)
        indices = rng.integers(0,n,size=(5000,n))
        means = np.vstack([deltas[idx].mean(axis=1) for idx in np.array_split(indices,250 if len(contrasts)>100 else 50)])
        for stats,interval in zip(comparisons.values(),np.quantile(means,[.025,.975],axis=0).T):
            stats["interval"] = interval.tolist()
    return dict(cases=cases,pairs=comparisons)


def matrix_contrasts():
    # Hold the other three settings fixed. Compare rules to 01, lines to the one below.
    by_policy = {tuple(policy):key for key,policy in MATRIX.items()}
    for key,policy in MATRIX.items():
        if key=="A":
            continue
        yield key,"A"
        line = policy[1]
        for index,value in enumerate((1,max(5,line-1),20,20)):
            if policy[index]!=value:
                other = policy.copy()
                other[index] = value
                yield key,by_policy[tuple(other)]


def compact_path(rows):
    # Keep only the figures needed for paired comparisons. Full windows and
    # episodes remain in the checked path file indexed by the report.
    failed = rows["A"]["insolvent"]
    index = defaultdict(list)
    for key,row in rows.items():
        audit = row["audit"]
        audit["counts"] = episode_counts(audit.pop("episodes"))
        audit.pop("closing")
        checks = row["checks"]
        checks["months"] = np.asarray(checks["months"])
        checks["years"] = [dict(base=w["base"],end=w["end"],partial=False)
                           for w in checks["years"] if not w["partial"]]
        if not audit["triggered"]:
            index["untouched"].append(key)
        elif not audit["exit_count"]:
            index["triggered_without_exit"].append(key)
        if audit["pending_exit"]:
            index["still_out"].append(key)
        if key!="A":
            if row["insolvent"]:
                index["still_failed" if failed else "new_failures"].append(key)
            elif failed:
                index["rescued"].append(key)
    return {k:index[k] for k in ("rescued","still_failed","new_failures","untouched","triggered_without_exit","still_out")}


def report(args,header):
    from .continuous_batch import prior_cut
    if args.sample!=header["sample"] or bool(args.seed)!=args.sample or header["calibrate"]:
        raise ValueError("sample or calibration mismatch")
    if ((header["sources"]!=identity() and not prior_cut(header)) or header["start"]!="2024-01-02"
            or not args.sample and header["snapshot"]!=SOURCE):
        raise ValueError("source mismatch")
    if header.get("ma_stage"):
        from .continuous_ma_report import report as ma_report
        return ma_report(args,header)
    if header.get("first_cut"):
        from .continuous_first_cut import report as first_report
        return first_report(args,header)
    years = header["years"]
    protected = header.get("protected",False)
    expanded = header.get("matrix97",False)
    reentry = header.get("reentry",False)
    expected = recovery.REENTRY if reentry else EXPANDED if expanded else PROTECTED
    if reentry and (expanded or not protected or years!=10):
        raise ValueError("invalid reentry mode")
    if expanded and not protected:
        raise ValueError("invalid matrix97 mode")
    if protected and (args.calibration or header.get("calibration") or header["cases"]!=expected):
        raise ValueError("invalid protection matrix")
    proof = calibration(args.calibration,header) if args.calibration else None
    if proof!=header.get("calibration") or (not args.sample and years and not proof and not protected):
        raise ValueError("missing calibration")
    controls = proof["controls"] if proof else {}
    cases = expected if protected else dict(policies(),**{k:k for k in controls.values()})
    keys = header["cases"]
    if (not args.sample and keys!=cases or not keys
            or any(cases.get(k)!=v for k,v in keys.items()) or not set(controls.values())<=keys.keys()):
        raise ValueError("incomplete continuous matrix")
    seeds = args.seed or (list(range(1000)) if years else [-1])
    if len(set(seeds))!=len(seeds):
        raise ValueError("duplicate seed")
    contrasts = [(k,"A") for k in WAITS] if protected else list(pairs(keys,controls))
    if expanded:
        contrasts = list(matrix_contrasts())
    if reentry:
        contrasts = list(recovery.comparisons())
    stamps,details,groups = {},{},defaultdict(list)
    indexed = {}
    shocks = {}
    for seed in seeds:
        record = load(args.workspace,header,seed)
        stamps[str(seed)] = digest(record)
        rows = {key:record["rows"][value] for key,value in keys.items()}
        path = record["path"]
        for r in record["rows"].values():
            r["pass"] = dict(observations(r))
            r["checks"].pop("rolling")
            r["checks"].pop("anniversaries")
        if protected:
            for key,r in rows.items():
                r["audit"] = record["audit"][keys[key]]
        groups[path["family"]].append(rows)
        indexed[str(seed)] = rows
        if reentry:
            recovery.attach_clocks(rows,record["calendar"])
        if expanded or reentry:
            details[str(seed)] = compact_path(rows)
            if reentry:
                details[str(seed)].update(equivalent=record["equivalent"],accounts={
                    k:dict(exit_count=r["audit"]["exit_count"], **{
                        field:r[field] for field in ("net","minimum","insolvent","drawdown","pass",
                                                 "bank_interest","broker_interest","trading_cost")})
                    for k,r in rows.items()})
        else:
            details[str(seed)] = dict(estimates={} if protected else estimates(rows,controls),
                                      contrasts={a+"/"+b:compare(rows[a],rows[b]) for a,b in contrasts})
        if protected and not expanded and not reentry:
            details[str(seed)]["accounts"] = {key:dict(r["audit"], **{
                k:r[k] for k in ("minimum","net","insolvent","annual","drawdown","bank_interest",
                                 "broker_interest","recovery","borrowed","repaid","pass")})
                for key,r in rows.items()}
        shocks[str(seed)] = {e["family"] for e in path["events"]}
        if path["events"]:
            flavor = "locked" if any(e["family"]=="locked" for e in path["events"]) else "smooth"
            groups[flavor].append(rows)
    families = [k for k in groups if k not in ("locked","smooth")]
    summaries = {k:group(records,keys,contrasts) for k,records in groups.items()}
    if protected:
        if not args.sample and (len(groups["normal"])!=250 or
                sum(d["A"]["insolvent"] for d in indexed.values())!=20):
            raise ValueError("original failure population mismatch")
        if len(families)==1:
            summaries["all"] = summaries[families[0]]
    if len(families)>1:
        total = [r for k in families for r in groups[k]]
        summaries["all"] = group(total,keys,contrasts,False)
        # Draw independently within each family while preserving its original size.
        rng = np.random.default_rng(20027)
        combined = np.zeros((5000,len(contrasts)))
        for k in families:
            rows = groups[k]
            diff = np.array([[r[a]["net"]-r[b]["net"] for a,b in contrasts] for r in rows])
            for offset in range(0,5000,50):
                indices = rng.integers(0,len(rows),size=(50,len(rows)))
                combined[offset:offset+50] += diff[indices].sum(axis=1)
        if all(len(groups[k])>=2 for k in families):
            for summary,interval in zip(summaries["all"]["pairs"].values(),
                                        np.quantile(combined/len(total),[.025,.975],axis=0).T):
                summary["interval"] = interval.tolist()
    extra = {}
    if reentry:
        common = {}
        for label,cases in recovery.PROTECTIONS.items():
            subset = [row for row in indexed.values() if row[cases[0]]["clock"]["first"]]
            scope = ("A",*cases)
            pairs_in_scope = [(a,b) for a,b in contrasts if a in scope and b in scope]
            common[label] = group(subset,scope,pairs_in_scope,False) if subset else None
        stress = [row for family in families if family!="normal" for row in groups[family]]
        if stress:
            summaries["stress"] = group(stress,keys,contrasts,False)
        extra.update(by_shock={},common=common,without_paths=recovery.sensitivity(indexed,contrasts),
                     focus={k:details[k] for k in ("763","799") if k in details},
                     recovery_note="实际卖清后首次买回的次日开始观察，主看5个交易日内再清仓。观察期不足单列。"
                                   "利润保留率按各组平均利润除以无保护组正的平均利润。空值表示样本不足或未恢复。")
    omissions = {}
    for family in families:
        remaining = [r for k in families if k!=family for r in groups[k]]
        if remaining:
            omissions[family] = {a+"/"+b:average(r[a]["net"]-r[b]["net"] for r in remaining)
                                 for a,b in contrasts}
    without_shock = {}
    for shock in sorted(set().union(*shocks.values())):
        if reentry:
            affected = [indexed[k] for k,events in shocks.items() if shock in events]
            extra["by_shock"][shock] = group(affected,keys,contrasts,False)
        remaining = [indexed[k] for k in shocks if shock not in shocks[k]]
        without_shock[shock] = dict(paths=len(remaining),net={
            a+"/"+b:average(r[a]["net"]-r[b]["net"] for r in remaining) for a,b in contrasts})
    save(args.out,dict(without_shock=without_shock,sample=args.sample,manifest=header,groups=summaries,without=omissions,
                       fingerprints=stamps,details=details,**extra,
                       notice=("97组同样本筛选有偏差，不代表未来最优。样本不足不报区间或尾部。"
                               "未触发、触发但未清仓、未完整恢复按路径列出。触发不代表已减仓成交。逐日账可按编号重放。" if expanded else "") +
                              ("年度只检查，不结算。模拟频率不代表真实概率。金额为元，回撤为比例。"
                               "救回按全程日末未耗尽，期末另计。错过反弹是估算，不重复扣减。"
                               "参照最佳月和年只剔除同期贡献。空值表示不可判定或未恢复。" if protected else "连续持有，年度只检查。两笔各4%，担保折算和续借为研究假设。模拟频率不代表真实概率。"
                       "同息估算的剩余项含费用、路径和估算误差。利息与平均借款非独立证据。"
                       "历史无独立校准。空值表示不可判定。重放可查逐日和各窗口。")))
    if verified(args.out)["fingerprints"]!=stamps:
        raise ValueError("report mismatch")
    return dict(paths=len(seeds),cases=len(keys),sample=args.sample)
