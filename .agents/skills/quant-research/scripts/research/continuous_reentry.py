"""Compare recovery on matched, uninterrupted account paths and actual fills."""
from itertools import combinations
from statistics import median

from .guard_report import average
from .continuous_batch import REENTRY

PROTECTIONS = {"02":("01","02","03","04"), "06":("05","06","07","08")}
WINDOWS = (1,5,10,20)


def comparisons():
    for key in REENTRY:
        if key!="A":
            yield key,"A"
    for cases in PROTECTIONS.values():
        for earlier,later in combinations(cases,2):
            yield later,earlier
    yield from zip(PROTECTIONS["06"],PROTECTIONS["02"])


def recovery(episodes, calendar, spans=WINDOWS):
    waits, loans, next_exits = [], [], []
    for i,event in enumerate(episodes):
        start = calendar[event["exit"]]
        if event["cash"] is None:
            continue
        buy = calendar[event["cash"]]
        waits.append(buy-start)
        if event["loan"]:
            loans.append(calendar[event["loan"]]-start)
        following = calendar[episodes[i+1]["exit"]]-buy if i+1<len(episodes) else None
        next_exits.append((len(calendar)-1-buy,following))
    windows = {}
    for span in spans:
        eligible = [gap for remaining,gap in next_exits if remaining>=span]
        windows[span] = (sum(gap is not None and 0<gap<=span for gap in eligible),len(eligible))
    return dict(first=episodes[0]["exit"] if episodes else None,
                unreturned=len(episodes)-len(waits),waits=waits,loans=loans,windows=windows)


def attach_clocks(rows,calendar):
    locations = {d:i for i,d in enumerate(calendar)}
    for row in rows.values():
        row["clock"] = recovery(row["audit"]["episodes"],locations)
    for cases in PROTECTIONS.values():
        if len({rows[k]["clock"]["first"] for k in cases})!=1:
            raise ValueError("first actual exit mismatch")


def add_metrics(stats,rows,baseline):
    clocks = [r["clock"] for r in rows]
    waits = [w for c in clocks for w in c["waits"]]
    profit = average(r["profit"] for r in rows)
    stats.update(median_net=median(r["net"] for r in rows), profit=profit,
                 profit_retained=profit/baseline if baseline>0 else None,
                 unreturned=sum(c["unreturned"] for c in clocks),
                 cash_sessions=average(waits),median_cash_sessions=median(waits) if waits else None,
                 loan_sessions=average(w for c in clocks for w in c["loans"]),reexit={})
    for span in clocks[0]["windows"]:
        counts,sizes = zip(*(c["windows"][span] for c in clocks))
        count,eligible = sum(counts),sum(sizes)
        stats["reexit"][str(span)] = dict(count=count,eligible=eligible,short=len(waits)-eligible,
                                          rate=count/eligible if eligible else None)


def sensitivity(indexed,contrasts):
    output = {}
    for skip in (("763",),("799",),("763","799")):
        remaining = [r for seed,r in indexed.items() if seed not in skip]
        if not set(skip)<=indexed.keys() or not remaining:
            continue
        output["+".join(skip)] = dict(paths=len(remaining), pairs={
            a+"/"+b:dict(net=average(r[a]["net"]-r[b]["net"] for r in remaining),
                        rescued=sum(r[b]["insolvent"] and not r[a]["insolvent"] for r in remaining),
                        new_failures=sum(r[a]["insolvent"] and not r[b]["insolvent"] for r in remaining))
            for a,b in contrasts})
    return output
