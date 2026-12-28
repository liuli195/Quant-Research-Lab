"""Read-only observations over a single, unbroken account."""
from datetime import date
from math import fsum

import numpy as np

from .guard_report import PRINCIPAL


def window(days, start, stop, partial):
    base = days[start-1]["equity"] if start else PRINCIPAL
    rows = days[start:stop]
    end = rows[-1]["equity"]
    def check(line):
        count = sum(r["equity"]<line for r in rows)
        return dict(ok=end>=line,below=count,gap=max(0.,line-end),ever=count>0)
    return dict(start=rows[0]["day"],until=rows[-1]["day"],base=base,end=end,partial=partial,
                original=check(PRINCIPAL),opening=check(base),pending=rows[-1]["pending"],
                blocked=any(r["reduction_due"]>.005 or r["rejected"] or r["overdue"]>.005 for r in rows),
                arrears=max(r["overdue"] for r in rows))


def windows(days,dates,history):
    n = len(days)
    months = [0]+[i for i in range(1,n) if dates[i].month!=dates[i-1].month]+[n]
    starts = [0]+[i for i in months[1:-1] if dates[i].month==1]+[n]
    years = [window(days,a,b,history and b==n) for a,b in zip(starts,starts[1:])]
    rolling,changes = [],[]
    for k,b in enumerate(months[1:]):
        a = months[k]
        changes.append(days[b-1]["equity"]-(days[a-1]["equity"] if a else PRINCIPAL))
        rolling.append(window(days,months[max(0,k-11)],b,k<11 or (history and b==n)))
    anniversaries = []
    a = 0
    for y in range(dates[0].year+1,dates[-1].year+2):
        anniversary = dates[0].replace(year=y)
        b = next((i for i in range(a,n) if dates[i]>=anniversary),n)
        if b>a:
            anniversaries.append(window(days,a,b,b==n and dates[-1]<anniversary))
        a = b
    return dict(years=years,anniversaries=anniversaries,rolling=rolling,months=changes)


def recoveries(balances):
    high = np.maximum.accumulate(balances)
    peaks = np.flatnonzero(balances==high)
    longest = int(np.max(np.diff(peaks),initial=1)-1)
    pending = len(balances)-1-int(peaks[-1])
    return dict(drawdown=float(np.max(1-balances/high)),recovered_longest=longest,
                recovery=None if pending else longest,underwater=pending)


def metrics(result,history,calibration):
    days = result["daily"]
    for r in days:
        r["equity"] = float(r["equity"])
    dates = [date.fromisoformat(r["day"]) for r in days]
    spans = [(b-a).days for a,b in zip(dates,dates[1:])]+[1]
    length = sum(spans)
    debt_days = fsum(r["broker"]*d for r,d in zip(days,spans))
    last = days[-1]
    def total(field):
        return fsum(d[field] for d in days)
    net = last["equity"]
    balances = np.array([PRINCIPAL]+[r["equity"] for r in days])
    fee = total("fee")
    interest = last["broker_interest"]+last["bank_interest"]
    checks = windows(days,dates,history)
    changes = np.diff([days[0]["target"]]+[r["target"] for r in days])
    stats = dict(checks=checks,days=length,debt_days=debt_days,average_debt=debt_days/length,
                 bank_interest=last["bank_interest"],broker_interest=last["broker_interest"],
                 bank_paid=total("bank_paid"),broker_paid=total("broker_paid"),
                 unpaid=last["bank_unpaid"]+last["broker_unpaid"],arrears=max(r["overdue"] for r in days),
                 profit=net-PRINCIPAL,annual=(net/PRINCIPAL)**(365/length)-1 if net>0 else None,
                 **recoveries(balances),
                 insolvent=bool(balances.min()<=0),minimum=float(balances.min()),
                 efficiency=(net-PRINCIPAL)/interest if debt_days>0 else None,
                 borrowed=total("drawn"),repaid=total("repaid"),end_debt=last["broker"],
                 draws=sum(1 for r in days if r["drawn"]>0),repayments=sum(1 for r in days if r["repaid"]>0),
                 trading_cost=fee,interest_sales=sum(1 for r in days if r["interest_sale"] and r["sold"]>0),
                 interest_attempts=sum(r["interest_sale"] for r in days),
                 raised=fsum(r["sold"] for r in days if r["interest_sale"]),
                 frozen=sum(r["frozen"] for r in days),expansions=int(sum(changes>0)),cuts=int(sum(changes<0)),
                 expanded=float(changes[changes>0].sum()),cut=float(-changes[changes<0].sum()),
                 book_success=net>=PRINCIPAL,ever_below=bool(balances.min()<PRINCIPAL))
    if calibration:
        stats["debt_log"] = [[r["day"],r["broker"],span] for r,span in zip(days,spans)]
    return stats


def validate(row):
    net = row["net"]
    checks = row["checks"]
    years = checks["years"]
    if (abs(row["profit"]+PRINCIPAL-net)>.005 or abs(sum(checks["months"])-row["profit"])>.005
            or abs(row["borrowed"]-row["repaid"]-row["end_debt"])>.005
            or abs(row["debt_days"]*.04/365-row["broker_interest"])>.00501
            or abs(row["days"]*12000/365-row["bank_interest"])>.00501
            or abs(row["unpaid"]+row["bank_paid"]+row["broker_paid"]
                   -row["bank_interest"]-row["broker_interest"])>.005
            or len(years)!=(row["years"] or 3) or len(checks["rolling"])!=len(years)*12):
        raise ValueError("continuous balance mismatch")
    for key in ("years","anniversaries","rolling"):
        base = PRINCIPAL
        for w in checks[key]:
            if ((key!="rolling" and w["base"]!=base) or w["original"]["ok"]!=(w["end"]>=PRINCIPAL)
                    or w["opening"]["ok"]!=(w["end"]>=w["base"])):
                raise ValueError("window mismatch")
            base = w["end"]
        if base!=net:
            raise ValueError("terminal mismatch")


def fully_invested(cap, held, reference):
    return cap == 1 and reference > 0 and held >= .98 * reference


def exit_totals(episodes, first_cut, closing, same_day=False):
    last = first_cut
    for e in episodes:
        if (not last or last >= e["exit"]
                or (e["complete"] is None)!=(e["sessions"] is None)
                or (e["complete"] and (not e["cash"] or e["cash"]>e["complete"] or e["sessions"]<=0))
                or (e["loan"] and (not e["cash"] or e["loan"]<e["cash"]
                                   or (not same_day and e["loan"]==e["cash"])))
                or (e["cash"] and e["cash"]<=e["exit"]) or e["missed"]<0):
            raise ValueError("episode mismatch")
        last = max(e[k] for k in ("exit","cash","loan","complete") if e[k])
    return dict(exit_count=len(episodes),
                pending_exit=first_cut is not None and not fully_invested(**closing),
                missed=fsum(e["missed"] for e in episodes))


def protection_history(days, reference, same_day=False):
    """Measure actual flat-to-reentry periods; a blocked sale never starts a clock."""
    debt = 1000000.
    values = np.array([PRINCIPAL+debt] + [d["equity"]+debt+d["bank_interest"]+d["broker_interest"]
                                     for d in days])
    cut = [i for i,d in enumerate(days) if d.get("guard",{}).get("action",0)<0]
    exits = [i for i,d in enumerate(days) if i and days[i-1]["held"]>0 and not d["held"]
             and "guard" in d and days[i-1]["guard"]["cap"]==0]
    episodes = []
    for begin,end in zip(exits,exits[1:]+[len(days)]):
        def first(condition):
            return next((i for i in range(begin+1,end) if condition(days[i])),None)
        cash = first(lambda d:d["bought"]>0)
        loan = first(lambda d:d["drawn"]>0)
        # MA signals are index points. Exposure comparisons use the monetary shadow.
        complete = next((i for i in range(begin+1,end) if fully_invested(
            days[i]["guard"]["cap"],days[i]["held"],reference[i,0])),None)
        missed = max(0., reference[(cash or end)-1,0]-reference[begin,0])
        episodes.append(dict(exit=days[begin]["day"],cash=days[cash]["day"] if cash else None,
                             loan=days[loan]["day"] if loan else None,
                             complete=days[complete]["day"] if complete else None,
                             sessions=complete-begin if complete else None,missed=float(missed)))
    closing = dict(cap=days[-1].get("guard",{}).get("cap",1.),
                   held=days[-1]["held"],reference=reference[-1,0])
    first_cut = days[cut[0]]["day"] if cut else None
    return dict(portfolio_drawdown=recoveries(values)["drawdown"],triggered=bool(cut),
                first_cut=first_cut,
                blocked_days=sum(bool(d["rejected"] or d["overdue"]>.005) for d in days),
                closing=closing,episodes=episodes,**exit_totals(episodes,first_cut,closing,same_day))


def recovery_examples():
    # Show why a finished episode says nothing about a later cut.
    full = PRINCIPAL + 1000000.
    def observe(points):
        days = [dict(day=f"2025-01-0{i+1}",guard=dict(cap=cap,action=action,reference=full),
                     equity=PRINCIPAL,held=held,bought=buy,drawn=0,rejected=0,overdue=0,
                     bank_interest=0,broker_interest=0)
                for i,(cap,action,held,buy) in enumerate(points)]
        return protection_history(days,np.full((len(days),1),full))
    cut = [(.5,-1,full,0),(.5,0,full/2,0)]
    restored = [(0,-1,full,0),(0,0,0,0),(1,0,full,full)]
    return dict(partial=observe(cut),recovered=observe(restored),second_cut=observe(restored+cut))
