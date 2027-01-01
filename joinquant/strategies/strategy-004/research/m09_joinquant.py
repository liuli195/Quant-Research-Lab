"""JoinQuant daily strategy. Assemble from deployment.json before deployment. Offline by default."""
from bisect import bisect_right
from copy import deepcopy
import numpy as np
import pandas as pd
import m09

START = "2023-06-13"
SCENARIO = globals().get("SCENARIO", {})
PLATFORM_CAPITAL = None
LIMITS = {}
SESSION_RELEASES = globals().get("SESSION_RELEASES")
# Dated exchange announcements, shared with the local calendar input.
# Only announced forward schedules. Actual sessions always come from JoinQuant.
PUBLICATIONS = [
    dict(known_at='2023-12-27T00:00', through='2024-12-31', source='https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20231226_5733941.shtml', days=(
        "2023-12-27 2023-12-28 2023-12-29 2024-01-02 2024-01-03 2024-01-04 2024-01-05 2024-01-08 2024-01-09 "
        "2024-01-10 2024-01-11 2024-01-12 2024-01-15 2024-01-16 2024-01-17 2024-01-18 2024-01-19 2024-01-22 "
        "2024-01-23 2024-01-24 2024-01-25 2024-01-26 2024-01-29 2024-01-30 2024-01-31 2024-02-01 2024-02-02 "
        "2024-02-05 2024-02-06 2024-02-07 2024-02-08 2024-02-19 2024-02-20 2024-02-21 2024-02-22 2024-02-23 "
        "2024-02-26 2024-02-27 2024-02-28 2024-02-29 2024-03-01 2024-03-04 2024-03-05 2024-03-06 2024-03-07 "
        "2024-03-08 2024-03-11 2024-03-12 2024-03-13 2024-03-14 2024-03-15 2024-03-18 2024-03-19 2024-03-20 "
        "2024-03-21 2024-03-22 2024-03-25 2024-03-26 2024-03-27 2024-03-28 2024-03-29 2024-04-01 2024-04-02 "
        "2024-04-03 2024-04-08 2024-04-09 2024-04-10 2024-04-11 2024-04-12 2024-04-15 2024-04-16 2024-04-17 "
        "2024-04-18 2024-04-19 2024-04-22 2024-04-23 2024-04-24 2024-04-25 2024-04-26 2024-04-29 2024-04-30 "
        "2024-05-06 2024-05-07 2024-05-08 2024-05-09 2024-05-10 2024-05-13 2024-05-14 2024-05-15 2024-05-16 "
        "2024-05-17 2024-05-20 2024-05-21 2024-05-22 2024-05-23 2024-05-24 2024-05-27 2024-05-28 2024-05-29 "
        "2024-05-30 2024-05-31 2024-06-03 2024-06-04 2024-06-05 2024-06-06 2024-06-07 2024-06-11 2024-06-12 "
        "2024-06-13 2024-06-14 2024-06-17 2024-06-18 2024-06-19 2024-06-20 2024-06-21 2024-06-24 2024-06-25 "
        "2024-06-26 2024-06-27 2024-06-28 2024-07-01 2024-07-02 2024-07-03 2024-07-04 2024-07-05 2024-07-08 "
        "2024-07-09 2024-07-10 2024-07-11 2024-07-12 2024-07-15 2024-07-16 2024-07-17 2024-07-18 2024-07-19 "
        "2024-07-22 2024-07-23 2024-07-24 2024-07-25 2024-07-26 2024-07-29 2024-07-30 2024-07-31 2024-08-01 "
        "2024-08-02 2024-08-05 2024-08-06 2024-08-07 2024-08-08 2024-08-09 2024-08-12 2024-08-13 2024-08-14 "
        "2024-08-15 2024-08-16 2024-08-19 2024-08-20 2024-08-21 2024-08-22 2024-08-23 2024-08-26 2024-08-27 "
        "2024-08-28 2024-08-29 2024-08-30 2024-09-02 2024-09-03 2024-09-04 2024-09-05 2024-09-06 2024-09-09 "
        "2024-09-10 2024-09-11 2024-09-12 2024-09-13 2024-09-18 2024-09-19 2024-09-20 2024-09-23 2024-09-24 "
        "2024-09-25 2024-09-26 2024-09-27 2024-09-30 2024-10-08 2024-10-09 2024-10-10 2024-10-11 2024-10-14 "
        "2024-10-15 2024-10-16 2024-10-17 2024-10-18 2024-10-21 2024-10-22 2024-10-23 2024-10-24 2024-10-25 "
        "2024-10-28 2024-10-29 2024-10-30 2024-10-31 2024-11-01 2024-11-04 2024-11-05 2024-11-06 2024-11-07 "
        "2024-11-08 2024-11-11 2024-11-12 2024-11-13 2024-11-14 2024-11-15 2024-11-18 2024-11-19 2024-11-20 "
        "2024-11-21 2024-11-22 2024-11-25 2024-11-26 2024-11-27 2024-11-28 2024-11-29 2024-12-02 2024-12-03 "
        "2024-12-04 2024-12-05 2024-12-06 2024-12-09 2024-12-10 2024-12-11 2024-12-12 2024-12-13 2024-12-16 "
        "2024-12-17 2024-12-18 2024-12-19 2024-12-20 2024-12-23 2024-12-24 2024-12-25 2024-12-26 2024-12-27 "
        "2024-12-30 2024-12-31 "
    ).split()),
    dict(known_at='2024-12-24T00:00', through='2025-12-31', source='https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20241223_10767110.shtml', days=(
        "2024-12-24 2024-12-25 2024-12-26 2024-12-27 2024-12-30 2024-12-31 2025-01-02 2025-01-03 2025-01-06 "
        "2025-01-07 2025-01-08 2025-01-09 2025-01-10 2025-01-13 2025-01-14 2025-01-15 2025-01-16 2025-01-17 "
        "2025-01-20 2025-01-21 2025-01-22 2025-01-23 2025-01-24 2025-01-27 2025-02-05 2025-02-06 2025-02-07 "
        "2025-02-10 2025-02-11 2025-02-12 2025-02-13 2025-02-14 2025-02-17 2025-02-18 2025-02-19 2025-02-20 "
        "2025-02-21 2025-02-24 2025-02-25 2025-02-26 2025-02-27 2025-02-28 2025-03-03 2025-03-04 2025-03-05 "
        "2025-03-06 2025-03-07 2025-03-10 2025-03-11 2025-03-12 2025-03-13 2025-03-14 2025-03-17 2025-03-18 "
        "2025-03-19 2025-03-20 2025-03-21 2025-03-24 2025-03-25 2025-03-26 2025-03-27 2025-03-28 2025-03-31 "
        "2025-04-01 2025-04-02 2025-04-03 2025-04-07 2025-04-08 2025-04-09 2025-04-10 2025-04-11 2025-04-14 "
        "2025-04-15 2025-04-16 2025-04-17 2025-04-18 2025-04-21 2025-04-22 2025-04-23 2025-04-24 2025-04-25 "
        "2025-04-28 2025-04-29 2025-04-30 2025-05-06 2025-05-07 2025-05-08 2025-05-09 2025-05-12 2025-05-13 "
        "2025-05-14 2025-05-15 2025-05-16 2025-05-19 2025-05-20 2025-05-21 2025-05-22 2025-05-23 2025-05-26 "
        "2025-05-27 2025-05-28 2025-05-29 2025-05-30 2025-06-03 2025-06-04 2025-06-05 2025-06-06 2025-06-09 "
        "2025-06-10 2025-06-11 2025-06-12 2025-06-13 2025-06-16 2025-06-17 2025-06-18 2025-06-19 2025-06-20 "
        "2025-06-23 2025-06-24 2025-06-25 2025-06-26 2025-06-27 2025-06-30 2025-07-01 2025-07-02 2025-07-03 "
        "2025-07-04 2025-07-07 2025-07-08 2025-07-09 2025-07-10 2025-07-11 2025-07-14 2025-07-15 2025-07-16 "
        "2025-07-17 2025-07-18 2025-07-21 2025-07-22 2025-07-23 2025-07-24 2025-07-25 2025-07-28 2025-07-29 "
        "2025-07-30 2025-07-31 2025-08-01 2025-08-04 2025-08-05 2025-08-06 2025-08-07 2025-08-08 2025-08-11 "
        "2025-08-12 2025-08-13 2025-08-14 2025-08-15 2025-08-18 2025-08-19 2025-08-20 2025-08-21 2025-08-22 "
        "2025-08-25 2025-08-26 2025-08-27 2025-08-28 2025-08-29 2025-09-01 2025-09-02 2025-09-03 2025-09-04 "
        "2025-09-05 2025-09-08 2025-09-09 2025-09-10 2025-09-11 2025-09-12 2025-09-15 2025-09-16 2025-09-17 "
        "2025-09-18 2025-09-19 2025-09-22 2025-09-23 2025-09-24 2025-09-25 2025-09-26 2025-09-29 2025-09-30 "
        "2025-10-09 2025-10-10 2025-10-13 2025-10-14 2025-10-15 2025-10-16 2025-10-17 2025-10-20 2025-10-21 "
        "2025-10-22 2025-10-23 2025-10-24 2025-10-27 2025-10-28 2025-10-29 2025-10-30 2025-10-31 2025-11-03 "
        "2025-11-04 2025-11-05 2025-11-06 2025-11-07 2025-11-10 2025-11-11 2025-11-12 2025-11-13 2025-11-14 "
        "2025-11-17 2025-11-18 2025-11-19 2025-11-20 2025-11-21 2025-11-24 2025-11-25 2025-11-26 2025-11-27 "
        "2025-11-28 2025-12-01 2025-12-02 2025-12-03 2025-12-04 2025-12-05 2025-12-08 2025-12-09 2025-12-10 "
        "2025-12-11 2025-12-12 2025-12-15 2025-12-16 2025-12-17 2025-12-18 2025-12-19 2025-12-22 2025-12-23 "
        "2025-12-24 2025-12-25 2025-12-26 2025-12-29 2025-12-30 2025-12-31 "
    ).split()),
    dict(known_at='2025-12-23T00:00', through='2026-12-31', source='https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20251222_10802510.shtml', days=(
        "2025-12-23 2025-12-24 2025-12-25 2025-12-26 2025-12-29 2025-12-30 2025-12-31 2026-01-05 2026-01-06 "
        "2026-01-07 2026-01-08 2026-01-09 2026-01-12 2026-01-13 2026-01-14 2026-01-15 2026-01-16 2026-01-19 "
        "2026-01-20 2026-01-21 2026-01-22 2026-01-23 2026-01-26 2026-01-27 2026-01-28 2026-01-29 2026-01-30 "
        "2026-02-02 2026-02-03 2026-02-04 2026-02-05 2026-02-06 2026-02-09 2026-02-10 2026-02-11 2026-02-12 "
        "2026-02-13 2026-02-24 2026-02-25 2026-02-26 2026-02-27 2026-03-02 2026-03-03 2026-03-04 2026-03-05 "
        "2026-03-06 2026-03-09 2026-03-10 2026-03-11 2026-03-12 2026-03-13 2026-03-16 2026-03-17 2026-03-18 "
        "2026-03-19 2026-03-20 2026-03-23 2026-03-24 2026-03-25 2026-03-26 2026-03-27 2026-03-30 2026-03-31 "
        "2026-04-01 2026-04-02 2026-04-03 2026-04-07 2026-04-08 2026-04-09 2026-04-10 2026-04-13 2026-04-14 "
        "2026-04-15 2026-04-16 2026-04-17 2026-04-20 2026-04-21 2026-04-22 2026-04-23 2026-04-24 2026-04-27 "
        "2026-04-28 2026-04-29 2026-04-30 2026-05-06 2026-05-07 2026-05-08 2026-05-11 2026-05-12 2026-05-13 "
        "2026-05-14 2026-05-15 2026-05-18 2026-05-19 2026-05-20 2026-05-21 2026-05-22 2026-05-25 2026-05-26 "
        "2026-05-27 2026-05-28 2026-05-29 2026-06-01 2026-06-02 2026-06-03 2026-06-04 2026-06-05 2026-06-08 "
        "2026-06-09 2026-06-10 2026-06-11 2026-06-12 2026-06-15 2026-06-16 2026-06-17 2026-06-18 2026-06-22 "
        "2026-06-23 2026-06-24 2026-06-25 2026-06-26 2026-06-29 2026-06-30 2026-07-01 2026-07-02 2026-07-03 "
        "2026-07-06 2026-07-07 2026-07-08 2026-07-09 2026-07-10 2026-07-13 2026-07-14 2026-07-15 2026-07-16 "
        "2026-07-17 2026-07-20 2026-07-21 2026-07-22 2026-07-23 2026-07-24 2026-07-27 2026-07-28 2026-07-29 "
        "2026-07-30 2026-07-31 2026-08-03 2026-08-04 2026-08-05 2026-08-06 2026-08-07 2026-08-10 2026-08-11 "
        "2026-08-12 2026-08-13 2026-08-14 2026-08-17 2026-08-18 2026-08-19 2026-08-20 2026-08-21 2026-08-24 "
        "2026-08-25 2026-08-26 2026-08-27 2026-08-28 2026-08-31 2026-09-01 2026-09-02 2026-09-03 2026-09-04 "
        "2026-09-07 2026-09-08 2026-09-09 2026-09-10 2026-09-11 2026-09-14 2026-09-15 2026-09-16 2026-09-17 "
        "2026-09-18 2026-09-21 2026-09-22 2026-09-23 2026-09-24 2026-09-28 2026-09-29 2026-09-30 2026-10-08 "
        "2026-10-09 2026-10-12 2026-10-13 2026-10-14 2026-10-15 2026-10-16 2026-10-19 2026-10-20 2026-10-21 "
        "2026-10-22 2026-10-23 2026-10-26 2026-10-27 2026-10-28 2026-10-29 2026-10-30 2026-11-02 2026-11-03 "
        "2026-11-04 2026-11-05 2026-11-06 2026-11-09 2026-11-10 2026-11-11 2026-11-12 2026-11-13 2026-11-16 "
        "2026-11-17 2026-11-18 2026-11-19 2026-11-20 2026-11-23 2026-11-24 2026-11-25 2026-11-26 2026-11-27 "
        "2026-11-30 2026-12-01 2026-12-02 2026-12-03 2026-12-04 2026-12-07 2026-12-08 2026-12-09 2026-12-10 "
        "2026-12-11 2026-12-14 2026-12-15 2026-12-16 2026-12-17 2026-12-18 2026-12-21 2026-12-22 2026-12-23 "
        "2026-12-24 2026-12-25 2026-12-28 2026-12-29 2026-12-30 2026-12-31 "
    ).split()),
]

def wall_time():
    from datetime import datetime, timedelta
    return (datetime.utcnow()+timedelta(hours=8)).strftime("%Y-%m-%dT%H:%M")


def known_sessions(day, opening):
    if SESSION_RELEASES is not None:
        return SESSION_RELEASES
    stamp = day+("T09:30" if opening else "T15:30")
    eligible = [v for v in PUBLICATIONS if v["known_at"]<=stamp and v["through"]>=day]
    for current in (g.observed_release, g.pending_release):
        if current and current["known_at"]<=stamp and current["through"]>=day:
            eligible.append(current)
    return [max(eligible,key=lambda v:v["known_at"])] if eligible else []


# Compatibility inputs for old offline fixtures. Production rebuilds these from
# the native tables before every decision, including after a process restart.
DIVIDENDS = []
SPLIT_ANNOUNCEMENTS = {}
SPLITS = {}


def field(row, name):
    value = row.get(name)
    return None if pd.isna(value) else value


# Verified pre-window unit conversions in the archived FUND_DIVIDEND batches.
# Last date is the first confirmed post-conversion quote, including IPOs.
OLD_UNITS = {
    "99335": ("511090.XSHG","2023-05-29","2023-05-30","2023-05-31",.01,"2023-06-13"),
    "76583": ("512890.XSHG","2021-10-21","2021-10-22","2021-10-25",2.,"2021-10-25"),
    "79074": ("513100.XSHG","2022-01-12","2022-01-13","2022-01-14",5.,"2022-01-14"),
    "12195": ("518880.XSHG","2013-07-24","2013-07-25","2013-07-26",.377613556,"2013-07-29"),
}


# STK_XR_XD implementation notices. The 2005 row has no XR date.
OLD_TRANSFERS = {
    "141322": ("2005-08-09","2005-08-11",None,"2005-08-17",.421,1.74),
    "141331": ("2010-07-14","2010-07-19","2010-07-20","2010-07-23",5.,3.2199),
}


def equity_source(table, stock, codes, pub, day, staging):
    """Read the complete range, subdividing only a saturated response."""
    from jqdata import finance, query
    date_field = getattr(table,pub)
    first = "2000-01-01"
    scope = ("stock" if stock else "fund",tuple(sorted(codes)))
    names = ["code",pub]+(
        ["bonus_cancel_pub_date","a_registration_date","a_xr_date","a_bonus_date",
         "plan_progress","transfer_ratio","dividend_ratio","bonus_ratio_rmb","note_of_no_dividend"]
        if stock else ["dividend_cancel_date","record_date","ex_date","otc_ex_date",
                       "pay_date","fund_paid_date","process_id","event_id","proportion","split_ratio"])

    def page(start,stop,lo=None,hi=None):
        criteria = [table.code.in_(list(codes)),date_field<stop,date_field>=start]
        if lo is not None:
            criteria.append(table.id>=lo)
        if hi is not None:
            criteria.append(table.id<hi)
        request = [scope[0],scope[1],start,stop,None,lo,hi]
        g.equity_check["requests"].append(request)
        result = measured("query",finance.run_query,query(table).filter(*criteria).limit(3000))
        g.query_rows += len(result)
        g.empty_queries += int(len(result)==0)
        request[4] = len(result)
        rows = {}
        for row in result.to_dict("records"):
            key = field(row,"id")
            published = str(row.get(pub))[:10]
            if (str(row.get("code")) not in codes or not start<=published<stop
                    or key is None or key in rows or (lo is not None and key<lo) or (hi is not None and key>=hi)):
                raise ValueError(str(row.get("code"))+" 权益查询不完整，越界或重复编号")
            rows[key] = {name:field(row,name) for name in names}
            rows[key]["id"] = key
        if len(rows)<3000:
            return rows
        # Half-open id ranges preserve all rows even on one publication day.
        mid = sorted(rows)[len(rows)//2]
        left,right = page(start,stop,lo,mid),page(start,stop,mid,hi)
        left.update(right)
        if any(left.get(key)!=value for key,value in rows.items()):
            raise ValueError("权益查询不完整，分页前后不一致")
        return left

    rows = page(first,day)
    if staging is not None:
        for row in rows.values():
            identity = (scope[0],row["id"])
            if identity in staging:
                raise ValueError(str(row["code"])+" 权益跨范围重复")
            staging[identity] = row
    return rows.values()


def native_events(day,only=None,staging=None):
    from jqdata import finance
    for stock in (False, True):
        codes = {s if stock else s.split(".")[0]:s for s,a in zip(g.cfg.codes,g.cfg.items)
                 if (a["kind"]=="stock")==stock and (only is None or only==s)}
        if not codes:
            continue
        table = finance.STK_XR_XD if stock else finance.FUND_DIVIDEND
        pub = "implementation_pub_date" if stock else "pub_date"
        for row in equity_source(table,stock,codes,pub,day,staging):
            if str(row["code"]) not in codes:
                continue
            code = codes[str(row["code"])]
            def stamp(name):
                x = field(row,name)
                return pd.Timestamp(x).date().isoformat() if x is not None else None
            released = stamp(pub)
            if not released:
                raise ValueError(code+" 缺少权益公告时间")
            if released>=day:
                continue
            cancelled = stamp("bonus_cancel_pub_date" if stock else "dividend_cancel_date")
            if cancelled and cancelled<day:
                continue
            if stock:
                rec, ex, pay = map(stamp,("a_registration_date","a_xr_date","a_bonus_date"))
                if "取消" in str(field(row,"plan_progress")) and not cancelled:
                    raise ValueError(code+" 撤销日期缺失")
                transfer = field(row,"transfer_ratio")
                shares = field(row,"dividend_ratio")
                old = OLD_TRANSFERS.get(str(field(row,"id")))
                if old or transfer or shares:
                    if (code == "600900.XSHG" and not shares and not cancelled
                            and field(row,"plan_progress") == "实施方案" and pay and pay < START
                            and old == (released,rec,ex,pay,transfer,field(row,"bonus_ratio_rmb"))):
                        continue
                    raise ValueError(code+" 请核实送转或撤销记录")
                if rec and ex and pay and released < rec < ex <= pay < START:
                    continue
                if not ex and not rec and field(row,"note_of_no_dividend"):
                    continue
                amount = float(field(row,"bonus_ratio_rmb") or 0)/10
                ratio = None
            else:
                rec = stamp("record_date")
                ex = stamp("ex_date") or stamp("otc_ex_date")
                pay = stamp("pay_date") or stamp("fund_paid_date")
                status = field(row,"process_id")
                old = OLD_UNITS.get(str(field(row,"id")))
                identity, first_quote = (old[:5], old[5]) if old else (None, None)
                if (identity == (code, rec, ex, released, field(row,"split_ratio"))
                        and first_quote <= START and not pay and not cancelled
                        and field(row,"event_id") in (404002,404003,404004,404005)
                        and (status is None or int(status) == 405002)):
                    if first_quote == START:
                        if field(row,"event_id") != 404003:
                            raise ValueError(code+" 折算类型不符")
                        g.check_first_quote = True
                    continue
                if status is None or (int(status)==405003 and not cancelled):
                    raise ValueError(code+" 缺少权益状态或撤销日期")
                event = field(row,"event_id")
                if event not in (404001,404002,404003,404004,404005):
                    raise ValueError(code+" 未知权益类型")
                if event == 404001 and rec and ex and pay and released < rec < ex <= pay < START:
                    continue
                amount = float(field(row,"proportion") or 0)
                ratio = None if event==404001 else float(field(row,"split_ratio") or 0)
                if ratio is not None:
                    ex = ex or rec
            if ex and ex < START:
                raise ValueError(code+" 权益跨越预热边界，请核实")
            value = amount if ratio is None else ratio
            if (not ex or not np.isfinite(value) or value<=0 or not field(row,"id")
                    or (ratio is None and (not rec or not pay or not released<rec<ex<=pay))):
                raise ValueError(code+" 权益时间或单位未核实，请核对公告后重试")
            if ratio is not None and released>=ex:
                raise ValueError(code+" 拆合公告时间无法证明")
            yield dict(source="stock" if stock else "fund",code=code,record=rec,ex=ex,pay=pay,known=released,
                       cash=amount if ratio is None else 0,ratio=ratio,id=str(row["id"]))


EQUITY_DIGEST = "006f8d10e4b7e9f232acc875292e541d9ceed6297921ccad6952896518ccf77f"


def load_equity(context):
    import hashlib, json
    if getattr(g, "archive_version", None):
        if g.archive_version != EQUITY_DIGEST:
            raise ValueError("权益资料版本改变")
        return
    raw = read_file("equity004.json")
    raw = raw if isinstance(raw,bytes) else raw.encode("utf8")
    raw = raw.replace(b"\r\n",b"\n")
    if hashlib.sha256(raw).hexdigest()!=EQUITY_DIGEST:
        raise ValueError("权益资料摘要不符")
    data = json.loads(raw.decode("utf8"))
    if (data["schema"]!=1 or data["pool"]!=list(g.cfg.codes) or data["start"]!=START
            or data["end"]!="2026-12-23" or not isinstance(data["events"],list)
            or str(getattr(context.run_params,"end_date",data["end"]))[:10]>data["end"]):
        raise ValueError("权益资料范围不符")
    g.equity_archive = sorted(data["events"], key=lambda r:r["known"])
    g.release_days = [r["known"] for r in g.equity_archive]
    g.visible_cut = None
    # Exact offline evidence of later overwrites, separate from model input.
    g.later_snapshots = data.get("later_snapshots",[])
    g.archive_version, g.archive_end = EQUITY_DIGEST, data["end"]
    g.equity_check["reads"] += 1


def public_events(day):
    if day>g.archive_end or g.archive_version!=EQUITY_DIGEST:
        raise ValueError("未覆盖的权益日期或版本")
    from bisect import bisect_left
    cut = bisect_left(g.release_days,day)
    if g.visible_cut==cut:
        return g.visible_rows
    visible, versions = {}, {}
    for row in g.equity_archive[:cut]:
        known = row["known"]
        source, code = row["source"],row["code"]
        key = (source,row["id"])
        stock = g.cfg.items[g.cfg.codes.index(code)]["kind"]=="stock"
        if (source!=("stock" if stock else "fund") or not row["id"] or not row["ref"]
                or (key in versions and (versions[key]>=known or row.get("replaces")!=versions[key]))):
            raise ValueError(code+" 权益版本不明")
        versions[key] = known
        if row["status"]=="cancelled":
            if key not in visible or visible[key]["code"]!=code:
                raise ValueError(code+" 撤销缺少原件")
            del visible[key]
            continue
        split = row["unit"]=="ratio" and not stock
        ex,rec,pay = row["ex"],row["record"],row["pay"]
        amount = float(row["value"])/(10 if stock else 1)
        if (row["status"]!="active" or not np.isfinite(amount) or amount<=0
                or (not split and row["unit"]!=("ten" if stock else "one"))
                or ex<START or known>=ex or (not split and not known<rec<ex<=pay)):
            raise ValueError(code+" 公开权益资料错误")
        for stamp in (known,ex) if split else (known,rec,ex,pay):
            if pd.Timestamp(stamp).date().isoformat()!=stamp:
                raise ValueError(code+" 日期错误")
        visible[key] = dict(source=source,code=code,record=rec,ex=ex,pay=pay,known=known,
                            cash=0 if split else amount,ratio=amount if split else None,id=row["id"])
    g.visible_rows = sorted(visible.values(),key=lambda r:(r["source"],r["known"],r["id"]))
    g.visible_cut = cut
    return g.visible_rows


def compare_equity(day, rows, only=None):
    # The exchange history is authoritative. A later platform snapshot
    # must never be used to rewrite an earlier dated announcement.
    native = list(native_events(day,only,{}))
    wanted = [v for v in rows if not only or v["code"]==only]
    actual = {(v["source"],v["id"]):v for v in native}
    expected = {(v["source"],v["id"]):v for v in wanted}
    if len(actual)!=len(native):
        raise ValueError("平台权益编号冲突")
    for key in set(actual)|set(expected):
        old, now = expected.get(key),actual.get(key)
        snapshot = now
        if old and now and old["known"]!=now["known"]:
            original = min(row["known"] for row in g.equity_archive[:g.visible_cut]
                           if row["known"]<day and (row["source"],row["id"])==key)
            if now["known"]==original:
                now = dict(now,known=old["known"])
        if old==now:
            continue
        if not any(p.get("ref") and p["known"]>=day and p["original"]==old
                   and p["snapshot"]==snapshot for p in g.later_snapshots):
            raise ValueError((old or now)["code"]+" 平台权益与当时公告不符 "+day)


def on_event(context,event):
    if getattr(event,"name",None)=="Dividends" and event.security in g.cfg.codes:
        for detail in getattr(event,"dividends",None) or [{}]:
            g.equity_notices.add((event.security,str(detail.get("date") or context.current_dt)[:10],
                                  detail.get("bonus_pre_tax"),detail.get("scale_factor")))


def recheck_conflict(day,code):
    if not g.simulation and code not in g.equity_check["conflicts"]:
        g.equity_check["conflicts"].append(code)
        compare_equity(day,public_events(day),code)


def check_clock(context,phase):
    if g.simulation:
        stamp = wall_time()
        expected = str(context.current_dt.date())+("T09:30" if phase=="open" else "T15:30")
        if stamp!=expected or context.current_dt.strftime("%Y-%m-%dT%H:%M")!=expected:
            raise ValueError("模拟权益查询已偏离决策时间 "+expected)


def decision_seal():
    import hashlib,json
    state = (g.equity_owner, g.prepared, g.closed, g.opened, g.cfg.codes, g.equity_ready,
             g.table_seal, list(g.observed_events.values()),g.event_inputs)
    return hashlib.sha256(json.dumps(state,sort_keys=True,default=str).encode("utf8")).hexdigest()


def save_decision():
    if g.simulation:
        g.completed_equity = decision_seal()


def verify_decision(context):
    if not getattr(g,"prepared",None):
        if getattr(g,"completed_equity",None) or g.sessions or getattr(g,"event_inputs",None) and g.closed:
            raise ValueError("权益预备状态缺失，请重放")
        return
    if g.simulation and g.audit_path!=JQ_LIVE_LOG:
        raise ValueError("模拟权益场次日志不符")
    if g.equity_owner!=(JQ_SOURCE_SHA,context.run_params.type,JQ_LIVE_OWNER,JQ_ORIGINAL_START):
        raise ValueError("重启权益来源不符")
    if g.simulation and (not getattr(g,"completed_equity",None)
                         or g.completed_equity!=decision_seal() or g.table_seal!=table_version()):
        raise ValueError("前次权益核实状态不完整，请重放 "+str(g.closed))


def begin_check(context,phase):
    check_clock(context,phase)
    g.equity_check = dict(at=str(context.current_dt),phase=phase,reads=0,requests=[],conflicts=[],
                          source="tables" if g.simulation else "archive",complete=False)


def check_notices(day,rows):
    errors = {}
    for code,stamp,cash,ratio in sorted(g.equity_notices,key=str):
        if not any(v["code"]==code and stamp in (v["ex"],v["pay"],v["record"])
                   and (cash is None or abs(v["cash"]-float(cash))<1e-10)
                   and (ratio is None or (v["ratio"] or 1)==float(ratio)) for v in rows):
            errors[code] = code+" 分红通知无对应公告"
            try:
                recheck_conflict(day,code)
            except Exception as failure:
                errors[code] = str(failure) or errors[code]
    g.equity_check["notices"] = sorted(g.equity_notices,key=str)
    if errors:
        g.equity_check["notice_errors"] = errors
        raise ValueError(str(errors))


def decide_events(day):
    if g.simulation:
        rows = update_events(day)
    else:
        rows = public_events(day)
        if not getattr(g,"prepared",None):
            compare_equity(day,rows)
        apply_events(day,rows,None)
        check_notices(day,rows)
    finish_check(rows)
    return rows


def finish_check(rows):
    import hashlib,json
    digest = hashlib.sha256(json.dumps(rows,sort_keys=True,allow_nan=False).encode("utf8")).hexdigest()
    g.equity_check.update(complete=True,version=digest)
    g.equity_notices.clear()
    if g.simulation:
        g.equity_ready = (g.equity_check["at"],g.equity_check["phase"],digest)
        g.equity_check["table_version"] = g.table_seal


def table_version():
    import hashlib,json
    content = sorted(g.event_history.items())
    return hashlib.sha256(json.dumps(content,default=str,sort_keys=True).encode("utf8")).hexdigest()


def errors_for_missing(day,staging,only=None):
    for key,row in g.event_history.items():
        if only and row["code"] not in (only,only.split(".")[0]):
            continue
        after = staging.get(key)
        if not after or after["code"]!=row["code"]:
            raise ValueError(str(row["code"])+" 既有权益记录消失，请核实 "+day+" 后重放")


def update_events(day):
    staging = {}
    evidence = set(g.equity_notices)
    rows = list(native_events(day,None,staging))
    if evidence!=g.equity_notices:
        raise ValueError("权益查询中出现新提示")
    if g.simulation:
        check_notices(day,rows)
    return apply_events(day,rows,staging)


def validate_rows(rows):
    cash, forecasts, observed = [], {}, {}
    ids = set()
    for event in rows:
        identity = (event["source"],event["id"])
        if identity in ids:
            raise ValueError(event["code"]+" 重复权益编号，请核实")
        ids.add(identity)
        code, ex, rec = event["code"], event["ex"], event["record"]
        key = (code, ex, event["ratio"] is None)
        if key in observed:
            raise ValueError(code+" 重复权益，请核对 "+ex)
        observed[key] = event
        if event["ratio"] is None:
            cash.append((code,rec,ex,event["pay"],event["cash"]))
        else:
            forecasts.setdefault(ex,{})[code] = (event["known"],event["ratio"])
    return cash,forecasts,observed


def recover_registration(day,late):
    # Registration alone changes no past cash or NAV. Rebuild only before
    # the first affected opening, from the confirmed prior close.
    if not late:
        return []
    last = g.last_row
    if (last["day"]!=g.closed or not last["platform"]["verified"] or g.next_day!=day
            or last["account"]["positions"]!=g.book.pos or str(g.book.last)!=g.closed):
        raise ValueError(g.closed+" 登记日分户证据不完整")
    trial = deepcopy(g.book)
    for event in late:
        j = g.cfg.codes.index(event["code"])
        for owner in (0,1):
            amount = last["account"]["positions"][owner][j]*event["cash"]
            trial.registered.append((event["ex"],(event["pay"],owner,amount)))
    forecast = m09.preview(trial,last,g.previous,day,g.weekly,
                            m09.announced_splits(g.cfg.codes,day,g.closed,SPLIT_ANNOUNCEMENTS),
                            hold_buys=PLATFORM_CAPITAL is not None and g.hold_buys)
    prior = {k:v for k,v in g.forecast.items() if k!="plan_id"} if g.forecast else None
    if forecast!=prior:
        raise ValueError(g.closed+" 晚到登记会改变历史预案，请重放")
    g.equity_check["recovered"] = [e["id"] for e in late]
    return trial.registered[len(g.book.registered):]


def apply_events(day,rows,staging):
    late = []
    cash,forecasts,observed = validate_rows(rows)
    if getattr(g,"prepared",None):
        previous = g.observed_events
        if g.simulation:
            by_id = {(v["source"],v["id"]):v for v in previous.values()}
            for v in rows:
                prior = by_id.get((v["source"],v["id"]))
                if prior and prior!=v and v["known"]<=prior["known"]:
                    raise ValueError(v["code"]+" 已见更正缺少可核对的公告日")
        for key in sorted(set(previous)|set(observed)):
            old,new = previous.get(key),observed.get(key)
            if (g.simulation and old is None and new and key[2] and new["record"]==g.closed
                    and g.equity_check["phase"]=="open" and new["ex"]>=day
                    and getattr(g,"last_row",None)):
                late.append(new)
                continue
            for item in (old,new):
                if (item and old!=new and (item["record"] if key[2] else key[1])<=g.closed):
                    raise ValueError(key[0]+" "+key[1]+" 既有权益发生修订，请核实分户与登记日后重放")
    if staging is not None:
        errors_for_missing(day,staging)
        if late:
            g.equity_check["supplement"] = recover_registration(day,late)
        g.event_history = staging
        if g.simulation:
            g.table_seal = table_version()
    g.observed_events = observed
    g.event_inputs = (cash, forecasts)
    restore_events()
    return rows


def restore_events():
    global DIVIDENDS, SPLIT_ANNOUNCEMENTS, SPLITS
    if hasattr(g,"event_inputs"):
        DIVIDENDS, SPLIT_ANNOUNCEMENTS = g.event_inputs
        SPLITS = g.effective_splits


def confirm_splits(day, current=None, bars=None, positions=None, only=None):
    # A schedule is only a forecast. A real position switch or an observed
    # ex-reference confirms the first effective session, never a price drop.
    for ex,events in SPLIT_ANNOUNCEMENTS.items():
        if day<ex:
            continue
        for code,(released,ratio) in events.items():
            if (only and code!=only) or released>=day or (ex,code) in g.confirmed:
                continue
            j = g.cfg.codes.index(code)
            if current is not None:
                quote = current[code]
                held = g.book.quantity()[j]
                if not held:
                    continue
                position = positions.get(code)
                actual = getattr(position,"total_amount",None)
                expected = sum(int(round(p[j]*ratio)) for p in g.book.pos)
                ref = getattr(quote,"pre_close",None)
                if actual==held and quote.paused:
                    continue
                if actual!=expected or expected==held:
                    raise ValueError(code+" 拆合份额未同步")
                if ref is None:
                    # get_current_data does not guarantee a reference. Record
                    # verified units, defer trading and verify the daily bar.
                    g.price_pending.add(code)
                elif not np.isfinite(ref) or abs(g.previous[j]/ratio-ref)>.0005001:
                    raise ValueError(code+" 拆合参考价未同步")
            else:
                if g.previous is None:
                    continue
                ref = bars[j,0]
                if abs(g.previous[j]-ref)<=.0005001:
                    continue
                if abs(g.previous[j]/ratio-ref)>.0005001 or (getattr(g,"prepared",None) and g.open_holdings[j]):
                    recheck_conflict(day,code)
                    raise ValueError(code+" 拆合换价未核实 "+day)
            SPLITS.setdefault(day,{})[code] = ratio
            g.confirmed.add((ex,code))


def observed_sessions():
    if PLATFORM_CAPITAL is not None:
        from jqdata import get_all_trade_days as sessions
    else:
        sessions = get_all_trade_days
    dates = [str(d)[:10] for d in sessions() if str(d)[:10] >= START]
    if not dates or dates != sorted(set(dates)):
        raise ValueError("交易日缺失或重复，请核实聚宽日历")
    return dates


def measured(key, function, *args, **kwargs):
    from datetime import datetime, timezone
    start = datetime.now(timezone.utc)
    try:
        return function(*args,**kwargs)
    finally:
        stat = g.timings.setdefault(key,[0,0.])
        stat[0] += 1
        stat[1] += (datetime.now(timezone.utc)-start).total_seconds()


def initialize(context):
    from datetime import datetime, timezone
    if getattr(g,"equity_owner",None):
        if g.equity_owner!=(JQ_SOURCE_SHA,context.run_params.type,JQ_LIVE_OWNER,JQ_ORIGINAL_START):
            raise ValueError("重启权益来源不符")
        verify_decision(context)
        restore_events()
        register_sessions()
        return
    g.started_at = datetime.now(timezone.utc)
    g.timings = {"day_write":[0,0.]}
    g.batch_lines, g.batch_days, g.batch_bytes = [],set(),0
    g.query_rows = g.empty_queries = 0
    if context.run_params.type == "full_backtest" and "enable_profile" in globals():
        # diagnostic only
        pass
    set_option("use_real_price", True)
    set_option("avoid_future_data", True)
    cfg = g.cfg = m09.Settings(SCENARIO)
    for asset in ("stock", "fund"):
        set_order_cost(OrderCost(open_tax=0, close_tax=cfg.Stamp if asset=="stock" else 0,
                                 open_commission=cfg.Commission, close_commission=cfg.Commission,
                                 min_commission=cfg.Minimum), type=asset)
        set_slippage(PriceRelatedSlippage(2*cfg.Slippage), type=asset)
    m09.validate_releases(SESSION_RELEASES or [])
    g.simulation = context.run_params.type == "sim_trade"
    g.equity_check, g.equity_notices = {},set()
    g.observed_release = g.pending_release = None
    g.forecast = None
    g.sequence, g.sent, g.outbox = 0, set(), {}
    g.audit_failed, g.audit_hash = False, b""
    g.audit_count, g.pending_bytes, g.pending, g.sessions = 0, 0, [], []
    g.book = m09.Accounts(None, LIMITS, cfg)
    g.index = m09.Index(cfg)
    g.valid = []
    g.previous = g.previous_day = g.next_day = g.weekly = None
    g.opened = g.closed = None
    g.calendar = observed_sessions()
    g.activation = None
    g.platform_cash = getattr(getattr(context,"portfolio",None),"cash",None)
    g.first_issue = None
    g.fee_difference = 0.
    g.platform_rights, g.timing_gap, g.tax_total = {}, 0., 0.
    g.hold_buys = False
    g.published = set()
    g.event_history = {}
    g.effective_splits, g.confirmed, g.observed_events = {},set(),{}
    g.equity_owner = (JQ_SOURCE_SHA,context.run_params.type,JQ_LIVE_OWNER,JQ_ORIGINAL_START)
    register_sessions()


def register_sessions():
    run_daily(deliver, time="15:40", reference_security="000300.XSHG")
    run_daily(on_open, time="open", reference_security="000300.XSHG")
    run_daily(on_close, time="15:30", reference_security="000300.XSHG")


def same_week(a, b):
    return pd.Timestamp(a).isocalendar()[:2] == pd.Timestamp(b).isocalendar()[:2]


def prices(days):
    columns = ["pre_close","open","close","paused"]
    check_ex = "600900.XSHG" in g.cfg.codes and "2023-07-21" in days and PLATFORM_CAPITAL is not None
    data = get_price(list(g.cfg.codes), start_date=days[0], end_date=days[-1],
                     frequency="daily", fields=columns + (["high_limit","low_limit"] if check_ex else []),
                     skip_paused=False, fq=None, panel=False)
    if len(days) == 1 and list(data["code"]) == list(g.cfg.codes):
        # Do not trust ordering or dates returned by the data provider.
        if all(str(stamp)[:10] == days[0] for stamp in data["time"]):
            raw = np.asarray(data[["pre_close","open","close","paused"]],dtype=float)
            if not np.isfinite(raw).all() or raw[:,:3].min() <= 0:
                raise ValueError("incomplete M09 close")
            return raw[None,:,:]
    data = data.copy()
    data["time"] = pd.to_datetime(data.time).dt.strftime("%Y-%m-%d")
    frame = data.set_index(["time","code"]).reindex(pd.MultiIndex.from_product([days, g.cfg.codes]))
    if START in days and getattr(g, "check_first_quote", False):
        first = frame.loc[(START, "511090.XSHG")]
        if first["paused"] or first["pre_close"] != 100.597:
            raise ValueError("511090.XSHG 折算后首日价格未核实")
    if check_ex:
        stock = frame.xs("600900.XSHG", level=1)
        if (stock.loc["2023-07-20","close"] != 22.4 or
                list(stock.loc["2023-07-21",["pre_close","high_limit","low_limit"]]) != [21.58,23.74,19.42]):
            raise ValueError("600900.XSHG 2023-07-21 除息参考价或涨跌停价不符")
    raw = np.asarray(frame[["pre_close","open","close","paused"]],dtype=float).reshape(len(days),g.cfg.n,4)
    if not np.isfinite(raw).all() or raw[:,:,:3].min() <= 0:
        raise ValueError("incomplete M09 close")
    return raw


def adjustment(code, ex, amount):
    event = g.observed_events.get((code, ex, True), {})
    return m09.ex_adjustment(code, ex, amount, event.get("known"), event.get("id"))


def observe(day, bars):
    offsets = dict(g.cash_offsets)
    ref, opening, close, paused = bars.T
    # A suspended security may retain its pre-distribution mark. Strip only
    # verified cash rights until the native reference switches on resumption.
    if g.previous is not None:
        for j,code in enumerate(g.cfg.codes):
            due = sum(adjustment(s, ex, a) for s,_,ex,_,a in DIVIDENDS if s==code and ex==day)
            carried = g.cash_offsets.get(code,0.)
            if (due or carried) and paused[j] and abs(ref[j]-g.previous[j]-carried)<.0005:
                offsets[code] = carried+due
                bars[j,:3] -= carried+due
            else:
                offsets.pop(code,None)
    target = None
    if len(g.valid) == g.cfg.warm and (g.index.weights is None or not same_week(day,g.previous_day)):
        target, _, _ = m09.allocation(g.valid, g.cfg)
    if g.previous is None:
        g.factor = np.ones(g.cfg.n)
    else:
        expected = g.previous.copy()
        for j, _, ex, _, amount in DIVIDENDS:
            if day == ex and j in g.cfg.codes:
                expected[g.cfg.codes.index(j)] -= adjustment(j, ex, amount)
        for j, split in SPLITS.get(day, {}).items():
            if j in g.cfg.codes:
                expected[g.cfg.codes.index(j)] /= split
        for code,item,want,actual in zip(g.cfg.codes,g.cfg.items,expected,ref):
            if abs(want-actual)>(.005001 if item["kind"]=="stock" else .0005001):
                recheck_conflict(day,code)
                raise ValueError("unverified corporate action %s %s expected %s observed %s" %
                                 (day,code,want,actual))
        g.factor *= g.previous/ref
    signal = g.index.step(day, ref, opening, close, target) if len(g.valid)==g.cfg.warm else None
    if not paused.any():
        g.valid = g.valid[1-g.cfg.warm:]+[(close*g.factor).tolist()]
    g.cash_offsets = offsets
    g.previous, g.previous_day = close, day
    return signal


def splits(day):
    return [SPLITS.get(day, {}).get(code,1) for code in g.cfg.codes]


def refresh_calendar(book, day, opening=False):
    if day >= g.calendar[-1] or (not opening and g.simulation and SESSION_RELEASES is None):
        g.calendar = observed_sessions()
    if g.simulation and SESSION_RELEASES is None:
        cutoff = day+("T09:30" if opening else "T15:30")
        if g.pending_release and g.pending_release["known_at"]<=cutoff:
            g.observed_release,g.pending_release = g.pending_release,None
        stamp = wall_time()
        if not opening and stamp and stamp >= day+"T15:30" and not g.pending_release and g.calendar[-1] > day:
            # Late simulations may use this snapshot only at a later decision.
            g.pending_release = dict(source="live platform observation",known_at=stamp,
                                     through=g.calendar[-1],days=list(g.calendar))
    releases = known_sessions(day,opening)
    if SESSION_RELEASES is not None:
        m09.validate_releases(releases)
    evidence = book.use_calendar(g.calendar, releases, day, opening)
    if not opening:
        i = bisect_right(book.calendar,day)
        g.next_day = book.calendar[i] if i < len(book.calendar) else None
        if not g.next_day:
            log.warning("缺少已公布的下一交易日，暂缓相关计划")
    stamp = evidence["known_at"]
    if evidence["source"]!="observed" and stamp not in g.published and (opening or g.next_day):
        evidence["sessions"] = list(book.calendar[bisect_right(book.calendar,day):])
    return evidence


def prepare(context, day):
    if PLATFORM_CAPITAL is not None:
        portfolio = context.portfolio
        if (not np.isfinite([portfolio.cash,portfolio.total_value]).all()
                or abs(portfolio.cash-PLATFORM_CAPITAL)>.005 or abs(portfolio.total_value-PLATFORM_CAPITAL)>.005
                or any(p.total_amount for p in portfolio.positions.values())):
            raise ValueError("预备日平台垫资或持仓不符")
    evidence = refresh_calendar(g.book, day)
    days = g.calendar[:g.calendar.index(day)+1]
    if len(days) < g.cfg.warm:
        raise ValueError("insufficient M09 history: 请补齐共同交易日后重试")
    if not g.next_day:
        audit_event("calendar_wait", context, dict(calendar=evidence))
        flush(context)
        g.closed = day
        return
    g.previous_day = g.previous = None
    g.valid = []
    g.cash_offsets = {}
    g.index = m09.Index(g.cfg)
    begin_check(context,"prepare")
    if not g.simulation:
        load_equity(context)
    g.confirmed, g.effective_splits = set(), {}
    events = decide_events(day)
    check_clock(context,"prepare")
    if getattr(g, "check_first_quote", False) and START not in days:
        raise ValueError("511090.XSHG 缺少首日行情")
    for d, bars in zip(days, measured("prices",prices,days)):
        if not g.simulation:
            apply_events(d,public_events(d),None)
        confirm_splits(d,bars=bars)
        observe(d, bars)
    if len(g.valid) < g.cfg.warm:
        raise ValueError("共同有效历史不足，请补齐停牌前历史并重新准备")
    g.index.normalize()
    g.weekly, g.vol, g.risk = m09.allocation(g.valid, g.cfg)
    if not g.audit_count:
        _start(context)
    g.forecast = measured("preview",m09.preview,g.book, dict(day=day), g.previous, g.next_day, g.weekly, m09.announced_splits(g.cfg.codes,g.next_day,day,SPLIT_ANNOUNCEMENTS))
    if g.forecast:
        message = dict(g.forecast["notice"], action=g.forecast["reason"])
        g.forecast["plan_id"] = queue("plan", day, g.next_day, message)
    g.platform_cash = getattr(getattr(context,"portfolio",None),"cash",g.platform_cash)
    if PLATFORM_CAPITAL is not None and context.run_params.type == "full_backtest":
        # The platform and strategy are both empty through this close.
        g.platform_rights = {(e["code"], e["ex"]): 0. for e in events
                             if e["ratio"] is None and e["record"] <= day < e["ex"]}
    g.prepared = g.closed = day
    save_decision()
    audit_event("prepare", context, dict(config=g.cfg.data, platform_capital=PLATFORM_CAPITAL, equity_events=events, preview=g.forecast, calendar=evidence,
                                   warning="请核对分红拆分资料覆盖及平台可用资金"))
    deliver(context)
    flush(context)


def retry_tables(day, failure):
    # A failed multi-symbol response is never committed piecemeal.
    errors,staging,rows = {},{},[]
    g.equity_check["retry"] = str(failure) or type(failure).__name__
    evidence = set(g.equity_notices)
    for code in g.cfg.codes:
        try:
            group = list(native_events(day,code,staging))
            validate_rows(group)
            errors_for_missing(day,staging,code)
            rows.extend(group)
        except Exception as error:
            errors[code] = str(error) or type(error).__name__
    if errors and g.simulation:
        # Keep independent risk reductions possible, but do not rely on
        # yesterday's notice for any security with a changed response.
        for code in g.cfg.codes:
            before = [v for v in g.observed_events.values() if v["code"]==code]
            if before!=[v for v in rows if v["code"]==code]:
                errors.setdefault(code,"权益回包发生变化，本轮未完成")
    if not errors:
        try:
            if evidence!=g.equity_notices:
                raise ValueError("重试期间收到新提示")
            check_notices(day,rows)
            apply_events(day,rows,staging)
            finish_check(rows)
        except Exception as error:
            errors = {s:str(error) for s in g.cfg.codes}
    return errors


def retry_events(day, failure):
    if g.equity_check.get("notice_errors"):
        return g.equity_check["notice_errors"]
    if g.simulation:
        return retry_tables(day,failure)
    return {code:str(failure) or type(failure).__name__ for code in g.cfg.codes}


def check_open_units(day,code,quote,positions):
    j = g.cfg.codes.index(code)
    actual = getattr(positions.get(code),"total_amount",0)
    ratio = SPLITS.get(day,{}).get(code,1.)
    if actual!=sum(int(round(p[j]*ratio)) for p in g.book.pos):
        raise ValueError(code+" 开盘份额无法核对")
    ref = getattr(quote,"pre_close",None)
    if ref is None or quote.paused or code in g.cash_offsets:
        return
    due = sum(adjustment(s,ex,a) for s,_,ex,_,a in DIVIDENDS if s==code and ex==day)
    expected = (g.previous[j]-due)/ratio
    if not actual and any(code in forecasts and ex<=day and (ex,code) not in g.confirmed
                          for ex,forecasts in SPLIT_ANNOUNCEMENTS.items()):
        return  # No held units; the day bar independently confirms the switch.
    tolerance = .005001 if g.cfg.items[j]["kind"]=="stock" else .0005001
    if not np.isfinite(ref) or abs(ref-expected)>tolerance:
        raise ValueError(code+" 开盘参考价无法核对")


def on_open(context):
    verify_decision(context)
    day = str(context.current_dt.date())
    if getattr(g,"placing",None):
        raise ValueError(g.placing+" 下单中断，核对原委托后重放")
    if g.opened == day or (g.closed and day<=g.closed):
        return
    if not getattr(g,"prepared",None):
        g.activation = g.activation or day
        g.opened = day
        log.warning("未有建仓前预案，延后至下一交易日，今日收盘准备")
        return
    if g.closed and (day != g.next_day or
                     g.calendar[bisect_right(g.calendar,g.closed):bisect_right(g.calendar,day)] != [day]):
        observed = observed_sessions()
        if observed[bisect_right(observed,g.closed):bisect_right(observed,day)] != [day]:
            raise ValueError("missing close or expired plan")
        g.calendar = observed
        if g.closed==g.prepared or not same_week(g.closed,day):
            g.weekly, g.vol, g.risk = m09.allocation(g.valid, g.cfg)
        else:
            g.weekly = None
    begin_check(context,"open")
    current = get_current_data()
    g.open_holdings = g.book.quantity()
    restore_events()
    errors = {}
    g.price_pending = set()
    try:
        events = decide_events(day)
    except Exception as failure:
        errors = retry_events(day,failure)
        events = list(g.observed_events.values())
    check_clock(context,"open")
    if g.simulation and PLATFORM_CAPITAL is not None:
        due = sum(x[2] for x in g.book.rights if x[0]<=day)
        due += sum(x[2] for ex,x in g.book.registered+g.equity_check.get("supplement",[]) if ex==day and x[0]<=day)
        actual = context.portfolio.cash
        if not np.isfinite(actual) or abs(actual-g.platform_cash-due)>=.005:
            errors["cash"] = "模拟现金与应收不符 "+day
    positions = getattr(getattr(context,"portfolio",None),"positions",{})
    for code in g.cfg.codes:
        if code not in errors:
            try:
                confirm_splits(day,current=current,positions=positions,only=code)
                if PLATFORM_CAPITAL is not None:
                    check_open_units(day,code,current[code],positions)
            except Exception as error:
                errors[code] = str(error) or type(error).__name__
                try:
                    recheck_conflict(day,code)
                except Exception as conflict:
                    errors[code] += " "+str(conflict)
    for code in g.price_pending:
        errors[code] = "等待日线参考价核对"
    g.open_events = dict(g.observed_events)
    g.blocked_codes = set(errors)
    g.equity_block = str(errors) if errors else None
    if errors:
        log.warning("权益待核实，保留独立还款及减险 "+g.equity_block)
    bars = []
    for symbol in g.cfg.codes:
        quote = current[symbol]
        px = float(quote.day_open)
        if quote.paused and (symbol in g.cash_offsets or any(s==symbol and ex==day for s,_,ex,_,_ in DIVIDENDS)):
            px = g.previous[g.cfg.codes.index(symbol)]-sum(adjustment(s, ex, a) for s,_,ex,_,a in DIVIDENDS if s==symbol and ex==day)
        if not np.isfinite(px) or px <= 0:
            raise ValueError("missing opening quote")
        blocked = symbol in errors
        bars.append([px, None, int(bool(quote.paused or blocked)), quote.high_limit, quote.low_limit])
    book = deepcopy(g.book)
    if g.closed:
        refresh_calendar(book, day, True)
    book.registered.extend(g.equity_check.get("supplement",[]))
    book.begin(day, splits(day))
    if g.equity_block and book.guard.action!="exit":
        pending = (book.retry,book.guard.action,book.deferred or g.weekly is not None)
        book.retry = book.deferred = False
        book.guard.action = "hold"
        if g.weekly is not None:
            book.weights = g.weekly
        plan = measured("open",m09.plan,book,bars,None)
        book.retry,book.guard.action,book.deferred = pending
    else:
        plan = measured("open",m09.plan,book,bars,g.weekly)
    g.placing = day
    g.book, g.opened, g.plan, g.requests = book, day, plan, []
    # Never fund purchases from assumed sale proceeds. Reserve pending buys at
    # their planned cost and stop new purchases on any sale shortfall.
    available = deepcopy(book) if plan["orders"] else None
    prices_now = [bar[0] for bar in bars]
    strict = g.cfg.data["project_id"]=="strategy-004"
    shortfall = bool(g.equity_block or (strict and g.hold_buys))
    platform_cash = getattr(getattr(context,"portfolio",None),"available_cash",None)
    g.shortage = False
    g.no_order_reason = {}
    audit_event("open", context, dict(day=day, equity_block=g.equity_block, equity_events=events, splits=splits(day), opening=bars, plan=plan, calendar=getattr(book,"evidence",None)))
    for leg in plan["orders"]:
        if shortfall and not m09.independent_sale(available,plan["orders"],leg):
            g.no_order_reason[len(g.requests)] = "risk_block" if g.equity_block or (strict and g.hold_buys) else "prior_shortfall"
            g.requests.append((leg, None))
            continue
        if leg["qty"] > 0:
            required = m09.cash_change(leg["amount"],leg["fee"])
            issue = m09.funding_issue(available, prices_now, leg)
            if strict:
                actual = getattr(context.portfolio,"available_cash",None)
                if actual is None or platform_cash is None or not np.isfinite([actual,platform_cash]).all():
                    shortfall = True
                else:
                    platform_cash = min(actual,platform_cash)
            if platform_cash is not None and required > platform_cash:
                g.shortage = True
                shortfall = True
            if shortfall or issue:
                g.no_order_reason[len(g.requests)] = issue or "platform_cash"
                shortfall = True
                g.requests.append((leg, None))
                continue
        result = order(leg["symbol"], leg["qty"])
        if result is None:
            g.no_order_reason[len(g.requests)] = "order_returned_none"
        g.requests.append((leg, result.order_id if result is not None else None))
        if result is not None and "get_trades" in globals():
            try:
                reported_fill(result,leg,result.order_id,get_trades(),day,context.current_dt)
                fee = getattr(result,"commission",None)
                if fee is None or not np.isfinite(fee) or fee<0:
                    shortfall = True
                    continue
            except Exception:
                shortfall = True
                continue
        elif strict:
            shortfall = True
            continue
        if leg["qty"] < 0:
            if result is None or abs(result.filled) != -leg["qty"]:
                shortfall = True
            else:
                sale = m09.ticket(leg["owner"], leg["j"], leg["qty"],float(result.price), leg["method"], g.cfg)
                available.fill(sale)
                if platform_cash is not None:
                    platform_cash = m09.cash_change(platform_cash,sale["amount"],-max(sale["fee"],getattr(result,"commission",0.) or 0.))
        elif result is not None and abs(result.filled)==leg["qty"]:
            bought = m09.ticket(leg["owner"], leg["j"], leg["qty"],float(result.price), leg["method"],g.cfg)
            available.fill(bought)
            if platform_cash is not None:
                platform_cash = m09.cash_change(platform_cash,-bought["amount"],-max(bought["fee"],getattr(result,"commission",0.) or 0.))
        else:
            shortfall = True
    g.placing = None
    save_decision()


def reported_fill(result, leg, identifier, trades, day, cutoff):
    if (result.add_time>cutoff or str(result.add_time)[11:16]<"09:30" or str(result.add_time)[:10]!=day or result.order_id!=identifier or result.security!=leg["symbol"]
            or result.is_buy!=(leg["qty"]>0) or result.amount!=abs(leg["qty"])
            or int(result.filled)!=result.filled or not 0<=result.filled<=result.amount):
        raise ValueError("委托方向或数量不符 "+str(identifier))
    matches = []
    for key,trade in trades.items():
        if trade.order_id!=identifier:
            continue
        if (trade.trade_id!=key or trade.security!=leg["symbol"] or
                str(trade.time)[:10]!=day or str(trade.time)[11:16]>"15:30"
                or str(trade.time)[11:16]<"09:30" or trade.time<result.add_time or trade.time>cutoff
                or getattr(trade,"is_buy",result.is_buy)!=result.is_buy
                or not np.isfinite(trade.price) or trade.price<=0 or
                int(trade.amount)!=trade.amount or trade.amount<=0):
            raise ValueError("成交明细不符 "+str(key))
        matches.append(dict(id=key,order=identifier,security=trade.security,time=str(trade.time),
                            price=float(trade.price),quantity=int(trade.amount)*(1 if result.is_buy else -1)))
    shares = sum(abs(v["quantity"]) for v in matches)
    value = sum(abs(v["quantity"])*v["price"] for v in matches)
    if (shares!=result.filled or shares and (not np.isfinite(result.price)
            or abs(value/shares-result.price)>.00001)):
        raise ValueError("成交数量或均价不符 "+str(identifier))
    return matches


def dividend_changes(day, events, codes, quantities, registered, timing, tax, paid):
    # JoinQuant full backtest only. Capture rights at the registration close,
    # independently of later sales, cash observations and strategy settlement.
    pending = registered.copy()
    gross = withheld = 0.
    for event in events:
        if event["ratio"] is not None:
            continue
        key = (event["code"], event["ex"])
        if event["record"] == day:
            pending[key] = quantities[codes.index(event["code"])] * event["cash"]
        if event["ex"] == day:
            if key not in pending:
                raise ValueError(event["code"]+" 缺少分红登记记录 "+day)
            amount = pending.pop(key)
            gross += amount
            if event["source"] == "stock":
                withheld += amount * .2
    timing += gross - paid
    tax += withheld
    return pending, dict(platform_dividend=gross-withheld, dividend_tax=withheld,
                         tax_total=tax, timing_gap=timing, dividend_gap=timing-tax)


def platform_ledger(context,day,orders,fills,bars,account,dividends,paid):
    portfolio = getattr(context,"portfolio",None)
    if "get_trades" not in globals() or portfolio is None:
        return dict(verified=False,day=day,cash=getattr(portfolio,"cash",None),
                    total_value=getattr(portfolio,"total_value",None),issues=["缺少平台成交或账户证据"])
    trades = get_trades()
    ids = [identifier for _,identifier in g.requests if identifier is not None]
    if len(set(ids))!=len(ids) or set(ids)!=set(orders) or any(t.order_id not in ids for t in trades.values()):
        raise ValueError("委托或成交无法归属 "+day)
    issues,records,fees = [],[],{}
    for leg,identifier in g.requests:
        if identifier is None:
            continue
        result = orders[identifier]
        records.extend(reported_fill(result,leg,identifier,trades,day,context.current_dt))
        fee = getattr(result,"commission",None)
        if fee is None or not np.isfinite(fee) or fee<0:
            issues.append("缺少平台费用 "+str(identifier))
        else:
            fees[str(identifier)]=float(fee)
    quantities=[]
    extra = [s for s,p in portfolio.positions.items() if s not in g.cfg.codes and p.total_amount]
    if extra:
        issues.append("多余持仓 "+str(extra))
    for j,code in enumerate(g.cfg.codes):
        position=portfolio.positions.get(code)
        qty=position.total_amount if position else 0
        expected=sum(owner[j] for owner in account["positions"])
        if qty!=expected:
            issues.append("%s 份额 %s/%s"%(code,qty,expected))
        quantities.append(int(qty))
    cash,assets=float(portfolio.cash),float(portfolio.total_value)
    if not np.isfinite([cash,assets]).all():
        raise ValueError("平台资金缺失")
    value=sum(q*r[2] for q,r in zip(quantities,bars))
    if g.platform_cash is None:
        issues.append("未取得前日现金")
    expected_cash=(g.platform_cash or 0.)-sum(t["quantity"]*t["price"] for t in records)-sum(fees.values())+dividends["platform_dividend"]
    if abs(cash-expected_cash)>=.005:
        issues.append("现金差异，核对到账日及税费 %s/%s"%(cash,expected_cash))
    strategy_value=sum(q*r[2] for q,r in zip(quantities,g.strategy_quotes))
    if abs(assets-cash-value)>=.005:
        issues.append("平台总值不符 %s/%s"%(assets,cash+value))
    fee_gap = g.fee_difference+sum(t["fee"] for t in fills)-sum(fees.values())
    bridge = dict(extra_capital=(PLATFORM_CAPITAL or 0)-g.cfg.Own-g.cfg.Bank,
                  debt=account["debt"],paid_interest=account["paid"][1],fee_difference=fee_gap,
                  strategy_cash=sum(account["cash"]))
    bridge.update(dividends)
    explained = (bridge["dividend_gap"]+bridge["extra_capital"]-bridge["debt"]+bridge["paid_interest"]
                 +bridge["fee_difference"]+bridge["strategy_cash"])
    if PLATFORM_CAPITAL is not None and abs(cash-explained)>=.005:
        issues.append("分户现金差异 %s/%s"%(cash,explained))
    return dict(day=day,verified=not issues,bridge=bridge,issues=issues,cash=cash,expected_cash=expected_cash,
                total_value=assets,mark_difference=value-strategy_value,quantities=quantities,trades=records,fees=fees,
                strategy_fees=sum(t["fee"] for t in fills),dividend_before_tax=paid)


def reconcile():
    fills, rejected = [], []
    orders = get_orders() if "get_trades" in globals() or any(i is not None for _,i in g.requests) else {}
    for leg, identifier in g.requests:
        result = orders.get(identifier)
        if identifier is not None and result is None:
            raise ValueError("missing order status")
        size = int(abs(result.filled)) if result else 0
        if size != abs(leg["qty"]):
            rejected.append(leg["symbol"])
        if size:
            fills.append(m09.ticket(leg["owner"], leg["j"], size if leg["qty"]>0 else -size,
                                    float(result.price), leg["method"], g.cfg))
    return fills, rejected, orders


def on_close(context):
    verify_decision(context)
    day = str(context.current_dt.date())
    if g.closed and day<g.closed:
        return
    if g.closed == day:
        deliver(context)
        flush(context)
        return
    if not getattr(g,"prepared",None):
        prepare(context, day)
        return
    if getattr(g,"placing",None):
        raise ValueError(g.placing+" 下单中断，核对原委托后重放")
    if g.opened != day:
        raise ValueError("opening not processed")
    restore_events()
    begin_check(context,"close")
    fills = []
    prior = dict(calendar=g.calendar,next_day=g.next_day,pending_release=g.pending_release,
                 observed_release=g.observed_release,observed_events=g.observed_events,event_inputs=g.event_inputs,
                 event_history=g.event_history,confirmed=set(g.confirmed),
                 effective_splits=deepcopy(g.effective_splits),equity_notices=set(g.equity_notices))
    if g.simulation:
        prior.update(table_seal=g.table_seal,equity_ready=g.equity_ready)
    snapshot = (g.previous_day,g.previous,g.valid,g.cash_offsets,deepcopy(g.index),g.factor.copy())
    try:
        fills, rejected, statuses = reconcile()
        decide_events(day)
        check_clock(context,"close")
        if g.equity_block or g.simulation:
            changed = sorted(key for key in set(g.open_events)|set(g.observed_events)
                             if key[1]<=day and g.open_events.get(key)!=g.observed_events.get(key))
            if changed:
                raise ValueError(str(changed)+" 开盘已用权益发生变化，请核对重放")
            if any(ex<=day and (ex,s) not in g.confirmed and g.open_holdings[g.cfg.codes.index(s)]
                   and s in g.blocked_codes for ex,row in SPLIT_ANNOUNCEMENTS.items() for s in row):
                raise ValueError((g.equity_block or day)+" 请复核开盘份额并重放")
        bars = measured("prices",prices,[day])[0]
        book = deepcopy(g.book)
        for leg in fills:
            book.fill(leg)
        m09.reconcile_recovery(book,g.plan,rejected)
        raw_quotes = bars.tolist()
        confirm_splits(day,bars=bars)
        signal = observe(day, bars)
        claims = [(g.cfg.codes.index(j), ex, pay, amount) for j, rec, ex, pay, amount in DIVIDENDS
                  if rec == day and j in g.cfg.codes]
        evidence = refresh_calendar(book, day)
        account = book.finish(bars[:,2].tolist(), signal, claims)
        g.strategy_quotes = bars.tolist()
        paid = sum(v[-1] for v in account["dividends"])
        rights = g.platform_rights
        dividends = dict(platform_dividend=paid, dividend_gap=0.)
        if PLATFORM_CAPITAL is not None and context.run_params.type == "full_backtest":
            rights, dividends = dividend_changes(
                day, g.observed_events.values(), g.cfg.codes, book.quantity(), rights,
                g.timing_gap, g.tax_total, paid)
        platform = platform_ledger(context,day,statuses,fills,raw_quotes,account,dividends,paid)
        if (g.simulation and PLATFORM_CAPITAL is not None and not platform["verified"]
                and (paid or "cash" in g.blocked_codes)):
            raise ValueError(day+" 模拟到账未核实，保留原账 "+str(platform["issues"]))
    except Exception as error:
        prior["equity_notices"].update(g.equity_notices)
        for key,value in prior.items():
            setattr(g,key,value)
        restore_events()
        g.previous_day,g.previous,g.valid,g.cash_offsets,g.index,g.factor = snapshot
        audit_event("pending_equity",context,dict(day=day,reason=str(error) or type(error).__name__,
                                                  orders=fills,requests=g.requests,direct=g.book.direct))
        flush(context)
        raise
    if not platform["verified"]:
        g.first_issue = g.first_issue or platform
        log.warning(day+" "+str(platform["issues"]))
    g.platform_rights = rights
    g.timing_gap = dividends.get("timing_gap", 0.)
    g.tax_total = dividends.get("tax_total", 0.)
    g.platform_cash = platform.get("cash")
    g.fee_difference = platform.get("bridge",{}).get("fee_difference",g.fee_difference)
    g.hold_buys = not platform["verified"]
    applied = g.weekly
    vol, risk = (g.vol,g.risk) if applied is not None else (None,None)
    g.weekly = None
    if g.next_day and not same_week(day,g.next_day):
        g.weekly, g.vol, g.risk = m09.allocation(g.valid, g.cfg)
    g.last_row = dict(signal, platform=platform, platform_shortage=g.shortage, account=account, orders=fills, rejected=rejected, plan=g.plan)
    g.book, g.closed = book, day
    forecast = measured("preview",m09.preview,book, signal, bars[:,2].tolist(), g.next_day, g.weekly, m09.announced_splits(g.cfg.codes,g.next_day,day,SPLIT_ANNOUNCEMENTS), hold_buys=PLATFORM_CAPITAL is not None and g.hold_buys)
    g.last_row.update(tax_basis="分红按公告税前额，平台实收差异另核",raw_quotes=raw_quotes,equity_block=g.equity_block,equity_events=list(g.observed_events.values()),splits=splits(day),preview=forecast, calendar=evidence, volatility=vol, portfolio_vol=risk,
                      scheduled=applied, quotes=bars.tolist(), requests=g.requests)
    outcomes = []
    for leg, identifier in g.requests:
        result = statuses.get(identifier)
        size = int(abs(result.filled)) if result else 0
        outcomes.append(dict(order_id=identifier, requested=abs(leg["qty"]), filled=size,
                             status=str(getattr(result,"status","unconfirmed")),
                             reason=str(getattr(result,"message","")) if result else getattr(g,"no_order_reason",{}).get(len(outcomes),"no order id")))
    g.last_row["outcomes"] = outcomes
    g.sessions.append(day)
    save_decision()
    publish(context, g.last_row, statuses)
    flush(context)


# Off unless explicitly enabled at the simulation stage. No credentials in source.
NOTIFY = False
BACKTEST_NOTIFY = "off"  # "all" or ("YYYY-MM-DD", "YYYY-MM-DD") inclusive
# Only a separately provisioned, hook-free plan sender may be injected.
FeishuRelayTools = None


# Provision distinct, empty files before starting a run. Never truncate them.
JQ_AUTO_AUDIT_PATH = "jq93UNSET.jsonl"
JQ_COMPILE_LOG = "jq93COMPILEUNSET.jsonl"
JQ_SOURCE_SHA = ""
JQ_LIVE_LOG = "jq93LIVEUNSET.jsonl"
JQ_LOG_RELEASE = "2.0.0"
JQ_LIBRARY_SHA = "eab83c6e652ca5dc47a26afd91fdd4c64078d36663fa5b4ef1e89fbbebdf3dd2"
JQ_NATIVE_AUDIT = "M09/5"
JQ_LIVE_OWNER = ""
JQ_ORIGINAL_START = ""
import JQAuditLog as jq_logger


AUDIT_BYTES = 256*1024


def write_audit(key, path, text):
    stride = AUDIT_BYTES//4 if len(text.encode("utf8"))>AUDIT_BYTES else len(text)
    for i in range(0,len(text),stride):
        measured(key,write_file,path,text[i:i+stride],append=True)


def drain_batch():
    if not g.batch_lines:
        return
    # Bypass logger retries for a physical batch of already numbered lines.
    failed = g.audit_failed
    g.audit_failed = True
    text = "".join(g.batch_lines)
    write_audit("batch_write",g.audit_path,text)
    g.batch_lines, g.batch_days, g.batch_bytes = [],set(),0
    g.audit_failed = failed


def _append(context, event, **fields):
    path = g.audit_path
    fields.update(current_dt=str(context.current_dt), log_release=JQ_LOG_RELEASE,
                  library_sha256=JQ_LIBRARY_SHA)
    if g.audit_failed:
        raise ValueError("audit append uncertain")
    g.audit_failed = True

    combine = (context.run_params.type=="full_backtest" and event=="day"
               and g.timings["day_write"][1]>3.)
    captured = []

    def physical_read(name):
        drain_batch()
        return read_file(name)

    def capture(name, line, append):
        import hashlib
        g.audit_hash = hashlib.sha256(g.audit_hash+line.encode("utf8")).digest()
        if combine:
            captured.append(line)
        else:
            key = "day_write" if event=="day" else "boundary_write"
            write_audit(key,name,line)

    g.audit_count = jq_logger.append_event(physical_read, capture, path, path[:-6],
                                         g.audit_count, event, fields, g.live or event == "run_end")
    for line in captured:
        size = len(line.encode("utf8"))
        if g.batch_bytes+size>AUDIT_BYTES:
            drain_batch()
        g.batch_lines.append(line)
        g.batch_days.add(str(context.current_dt.date()))
        g.batch_bytes += size
        if len(g.batch_days)>=10 or g.batch_bytes>=AUDIT_BYTES:
            drain_batch()
    g.audit_failed = False


def _start(context):
    import json
    paths = {"simple_backtest": JQ_COMPILE_LOG, "full_backtest": JQ_AUTO_AUDIT_PATH,
             "sim_trade": JQ_LIVE_LOG}
    mode = context.run_params.type
    if mode not in paths:
        raise ValueError("unknown run type")
    g.live = mode == "sim_trade"
    g.audit_path = paths[mode]
    if (not g.audit_path or "UNSET" in g.audit_path or len(set(paths.values())) != len(paths) or
            jq_logger.VERSION != JQ_LOG_RELEASE):
        raise ValueError("missing isolated audit file or incompatible library")
    if g.live and (not JQ_LIVE_OWNER or JQ_ORIGINAL_START != (g.activation or str(context.current_dt.date()))):
        raise ValueError("missing simulation ownership")
    _append(context, "run_start", log_activation=True, schema=JQ_NATIVE_AUDIT, run_type=mode,
            source_sha256=JQ_SOURCE_SHA, owner=JQ_LIVE_OWNER if g.live else "", config_json=json.dumps(g.cfg.data,allow_nan=False))


def flush(context):
    if g.pending:
        _append(context, "day", data="".join(g.pending))
        g.pending = []
        g.pending_bytes = 0


def _json_number(value):
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError("invalid audit value")


def audit_event(event, context, payload):
    import json
    if not g.audit_count:
        _start(context)
    record = dict(event=event, simulated=str(context.current_dt), version=JQ_NATIVE_AUDIT,
                  sequence=g.sequence, payload=payload)
    if event in ("prepare","open","close","pending_equity"):
        record["equity_check"] = g.equity_check
    text = json.dumps(record, ensure_ascii=False, allow_nan=False, default=_json_number)
    line = text+"\n"
    size = len(line.encode("utf8"))
    if g.pending_bytes + size > AUDIT_BYTES:
        flush(context)
    g.pending.append(line)
    g.pending_bytes += size
    if g.live:
        flush(context)
    if g.live:
        log.info(text)
    if (payload.get("calendar") or {}).get("sessions"):
        g.published.add(payload["calendar"]["known_at"])
    g.sequence += 1


def on_strategy_end(context):
    if g.audit_failed or not g.audit_count or g.closed != str(context.current_dt.date()):
        raise ValueError("missing final close")
    flush(context)
    drain_batch()
    observed = observed_sessions()
    start = bisect_right(observed,getattr(g,"prepared",None) or g.closed)
    if g.sessions != observed[start:bisect_right(observed,g.closed)]:
        raise ValueError("missing trading day")
    import hashlib
    raw = read_file(g.audit_path)
    head = jq_logger.inspect_log(raw, g.audit_path[:-6])
    digest = b""
    for line in (raw if isinstance(raw,bytes) else raw.encode("utf8")).splitlines(True):
        digest = hashlib.sha256(digest+line).digest()
    if head != (g.audit_count,g.closed,False) or digest != g.audit_hash:
        raise ValueError("audit readback mismatch")
    if g.first_issue and g.cfg.data["project_id"]=="strategy-004":
        raise ValueError("平台未核实 "+g.first_issue["day"]+str(g.first_issue["issues"]))
    if PLATFORM_CAPITAL is not None:
        if not g.sessions:
            raise ValueError("预备日后缺少交易日")
        last = g.last_row["platform"]
        if (not np.isfinite([context.portfolio.cash,context.portfolio.total_value]).all()
                or abs(context.portfolio.cash-last["cash"])>.005
                or abs(context.portfolio.total_value-last["total_value"])>.005):
            raise ValueError("平台终值与最后收盘不符")
    extra = {}
    if not g.simulation:
        begin_check(context,"end")
        compare_equity(g.closed,list(g.observed_events.values()))
        check_notices(g.closed,list(g.observed_events.values()))
        g.equity_check["complete"] = True
        extra["equity_check"] = g.equity_check
    if context.run_params.type == "simple_backtest":
        from datetime import datetime, timezone
        params = context.run_params
        actual = dict(start_date=str(params.start_date),end_date=str(params.end_date),
                      frequency=params.frequency,
                      capital=str(int(context.portfolio.starting_cash)))
        extra["performance"] = dict(settings=actual,seconds=(datetime.now(timezone.utc)-g.started_at).total_seconds(),
                                    timings=g.timings, query_rows=g.query_rows, empty_queries=g.empty_queries)
    _append(context,"run_end",run_type=context.run_params.type,total_value=float(context.portfolio.total_value),
            cash=float(context.portfolio.cash), event_count=g.sequence, days=g.sessions, **extra)
    if context.run_params.type=="simple_backtest":
        log.info("compile-complete "+g.audit_path)
    if context.run_params.type=="full_backtest":
        log.info(str((g.timings,g.query_rows,g.empty_queries)))


def queue(phase, signal, trade, payload):
    key = "M09/v2/%s/%s/%s/%s" % (signal,trade,payload["action"],phase)
    prefix = "【004 多资产长期配置】"
    key = g.audit_path+"/"+key
    if not g.live:
        prefix = "历史回测，勿执行 "+prefix+g.audit_path+"\n"
    payload = dict(payload, strategy_name="004 多资产长期配置", text=prefix+payload["text"])
    if key not in g.sent:
        g.outbox[key] = dict(payload, phase=phase, batch_id=key, signal_date=signal,
                             trade_date=trade, asof_date=signal)
    return key


def history_enabled(day):
    from datetime import datetime
    scope = BACKTEST_NOTIFY
    if scope == "all":
        return True
    if scope == "off":
        return False
    if isinstance(scope,(list,tuple)) and len(scope)==2:
        try:
            if (all(datetime.strptime(x,"%Y-%m-%d").date().isoformat()==x for x in scope)
                    and scope[0]<=scope[1]):
                return scope[0]<=day<=scope[1]
        except (ValueError,TypeError):
            pass
    log.warning("历史通知范围无效，禁止外发")
    return False


def deliver(context):
    day = str(context.current_dt.date())
    for key, payload in list(g.outbox.items()):
        actual = wall_time() if g.live else None
        if g.live and not actual:
            log.warning("缺少实际时间，禁止发送可执行计划，请核实时钟再重试")
        if payload["phase"] == "plan" and (payload["trade_date"] <= day or
                (g.live and (not actual or actual < day+"T15:30" or actual >= payload["trade_date"]+"T09:30"))):
            payload = dict(phase="expired", text="过期计划勿执行 "+key, batch_id=key+"/expired")
            if not g.live:
                payload["text"] = "历史回测，勿执行 "+payload["text"]
        enabled = (NOTIFY is True and payload["phase"] != "expired" and
                   (payload["phase"] == "plan" or payload.get("trade_date") == day)) if g.live else (context.run_params.type in ("simple_backtest","full_backtest") and history_enabled(day) and day == (
            payload.get("signal_date") if payload["phase"]=="plan" else payload.get("trade_date")))
        if not enabled:
            status = "offline"
        else:
            try:
                status = "sent" if FeishuRelayTools.report_signal_plan(deepcopy(payload)) else "failed"
            except Exception:
                # No retry after an ambiguous transport failure.
                status = "unknown"
        if status != "failed":
            g.sent.add(key)
            del g.outbox[key]
        audit_event("notice", context, dict(batch=key, status=status, content=payload, attempted_at=actual))
    flush(context)


def publish(context, row, statuses):
    day = row["day"]
    prior = g.forecast
    g.forecast = row["preview"]
    if g.forecast:
        message = dict(g.forecast["notice"], action=g.forecast["reason"])
        g.forecast["plan_id"] = queue("plan", day, g.next_day, message)
    account = row["account"]
    if ((PLATFORM_CAPITAL is not None and g.hold_buys) or prior or row["orders"] or row["rejected"] or row["plan"]["blocked"]
            or account["alert"] or account["arrears"]>.005):
        lines = ["M09 %s 模拟成交/风险，勿重复操作" % day]
        if PLATFORM_CAPITAL is not None and g.hold_buys:
            lines.append("平台账未核实，暂停买入，请核对 "+str(row["platform"]["issues"]))
        lines.append("信用直接还本 %.2f元 直接还款利息 %.2f元 融资余额 %.2f元" %
                     (account["direct_principal"],account["direct_interest"],account["debt"]))
        if g.shortage:
            lines.append("平台资金不足，已拒绝未覆盖的买单")
        expected = prior["orders"] if prior else row["plan"]["orders"]
        if prior and not row["orders"] and expected:
            lines.append("原计划取消或未成交，勿补单")
        remaining = {}
        for sign, legs in ((1, expected),(-1, row["orders"])):
            for leg in legs:
                key = (leg["owner"], leg["method"], leg["symbol"])
                remaining[key] = remaining.get(key, 0) + sign*abs(leg["qty"])
                if sign < 0:
                    lines.append("%s %s %s %d股/份 %.2f元" % (
                        ("普通","信用")[leg["owner"]], m09.METHODS[leg["method"]], leg["symbol"],
                        abs(leg["qty"]),leg["amount"]))
        for (owner, method, code), qty in remaining.items():
            if qty:
                lines.append("%s %s %s %s%d股/份" % (("普通","信用")[owner],
                             m09.METHODS[method], code, "预案剩余" if qty>0 else "较预案多", abs(qty)))
        for j in row["plan"]["blocked"]:
            lines.append("未完成 "+g.cfg.codes[j])
        for leg, identifier in row["requests"]:
            if leg["symbol"] in row["rejected"]:
                result = statuses.get(identifier)
                left = abs(leg["qty"])-(int(abs(result.filled)) if result else 0)
                if left:
                    lines.append("未完成 %s %s %s 剩余%d股/份" % (
                        ("普通","信用")[leg["owner"]], m09.METHODS[leg["method"]],leg["symbol"],left))
        if account["calendar_incomplete"]:
            lines.append("到期日期暂定，须补齐交易日历")
        if account["alert"] in ("maturity","overdue"):
            lines.append("待还本息缺口 %.2f元，停止新增融资" % account["maturity_gap"])
        elif account["alert"]:
            lines.append("风险线" if account["alert"]=="risk" else "警戒线")
            lines.append("维持担保比例 %.2f%%，停止新增融资" % (100*account["ratio"]))
        if account["arrears"]>.005:
            lines.append("未付息 %.2f元" % account["arrears"])
        if row["plan"]["target"] is not None:
            for code, weight in zip(g.cfg.codes, row["plan"]["target"]):
                lines.append("%s 目标%.2f元(%.2f%%)" % (code,row["plan"]["budget"]*weight,100*weight))
        queue("receipt", prior["signal_date"] if prior else day, day,
              dict(text="\n".join(lines), orders=row["orders"], action=row["plan"]["reason"],
                   plan_id=prior["plan_id"] if prior else None))
    audit_event("close", context, row)
    deliver(context)
