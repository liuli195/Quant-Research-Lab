"""Deterministic observations supplement the public batch-to-report test."""
import numpy as np
from scripts.research.continuous_first_cut import period, observe, summarize, contrast


def sample():
    dates = ["2025-12-30","2025-12-31","2026-01-05","2026-01-06","2026-01-07","2026-01-08"]
    days = [dict(day=d,equity=v,fee=1,sold=0,held=100,repaid=0,rejected=0)
            for d,v in zip(dates,[50,45,35,28,40,-100])]
    shadow = np.array([[v,100] for v in [100,95,88,88,100,60]])
    return days,shadow


def test_common_dates():
    days,shadow = sample()
    window = period(days,shadow)
    assert window == dict(start="2025-12-31",low="2026-01-05",end="2026-01-07",peak=100,truncated=False)
    days[1].update(guard=dict(cap=.5,action=-1),interest_sale=True,sold=2)
    days[2].update(guard=dict(cap=0,action=-1),cut_order=True,sold=10,repaid=9,rejected=1)
    days[3].update(cut_order=True,sold=15,held=0,repaid=14,guard=dict(cap=0,action=0))
    result = observe(days,window)
    assert (result["at_low"],result["minimum"],result["end"]) == (35,28,40)
    assert (result["sold"],result["repaid"],result["limited"]) == (25,23,3)
    assert (result["lag"],result["exit_lag"],result["blocked"]) == (1,1,1)
    assert result["exit_balance"] == 28 and result["fees"] == 4
    days[-1]["equity"] = 1000
    assert observe(days,window) == result
    partial = observe(days,period(days[:3],shadow[:3]))
    assert partial["sale"] and partial["exit"] is None and partial["exit_balance"] is None


def test_truncated_and_no_signal():
    days,shadow = sample()
    assert period(days[:1],shadow[:1]) is None
    assert observe(days,None) is None
    window = period(days[:2],shadow[:2])
    assert window["truncated"]
    days[1]["guard"] = dict(cap=0,action=-1)
    x = observe(days,window)
    assert x["signal"] and x["sale"] is None and x["limited"] == 0
    rows = [dict(seed=0,period=None,cases=dict(A=None,base=None))]
    assert summarize(rows,"A")["safe_rate"] is None
    rows.append(dict(seed=1,period=window,cases=dict(A=x,base=x)))
    s = summarize(rows,"A")
    assert s["triggered_rate"] == .5 and s["rescue_rate"] is None and s["signal_only"] == 1


def test_failure_and_pairing():
    days,shadow = sample()
    window = period(days,shadow)
    a = observe(days,window)
    days[2]["equity"] = -1
    b = observe(days,window)
    assert b["end"]>0
    rows = [dict(seed=1,period=window,cases=dict(A=a,F=b,base=b)),
            dict(seed=2,period=window,cases=dict(A=b,F=a,base=a))]
    s = summarize(rows,"A")
    assert s["rescued"] == s["new_failed"] == 1 and s["safe_rate"] == .5
    c = contrast(rows,"A/F")["minimum"]
    assert c["mean"] == 0 and c["without_largest"] == -29


def test_interference_uses_every_path_but_delay_requires_execution():
    days,shadow = sample()
    window = period(days,shadow)
    base = observe(days,window)
    records = [dict(seed=0,period=None,cases=dict(A=None,base=None))]
    for lag in [1,5]:
        a = dict(base,lag=lag,limited=lag,fees=lag,blocked=lag-1,sale_days=1)
        records.append(dict(seed=lag,period=window,cases=dict(A=a,base=base)))
    group = summarize(records,"A")
    assert group["limited"]["mean"] == 2
    assert group["lag"]["count"] == 2 and group["lag"]["maximum"] == 5
    assert group["blocked"]["mean"] == 4/3 and group["sale_days"]["mean"] == 2/3
    assert contrast(records,"A/base")["limited"]["mean"] == 2
