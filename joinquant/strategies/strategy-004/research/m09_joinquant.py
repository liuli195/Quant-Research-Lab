"""JoinQuant daily strategy. Assemble from deployment.json before deployment. Offline by default."""
from bisect import bisect_right
from copy import deepcopy
import numpy as np
import pandas as pd
import m09

START = "2023-06-13"
SCENARIO = globals().get("SCENARIO", {})
LIMITS = {}
SESSION_RELEASES = globals().get("SESSION_RELEASES")
# Publication evidence only. Session dates always come from the platform.
PUBLICATIONS = [('2023-12-27T00:00', '2024-12-31', 'https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20231226_5733941.shtml'),
    ('2024-12-24T00:00', '2025-12-31', 'https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20241223_10767110.shtml'),
    ('2025-12-23T00:00', '2026-12-31', 'https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20251222_10802510.shtml')]


def wall_time():
    from datetime import datetime, timedelta
    return (datetime.utcnow()+timedelta(hours=8)).strftime("%Y-%m-%dT%H:%M")


def known_sessions(day, opening):
    if SESSION_RELEASES is not None:
        return SESSION_RELEASES
    stamp = day+("T09:30" if opening else "T15:30")
    eligible = [row for row in PUBLICATIONS if row[0]<=stamp and row[1]>=day]
    # A current simulation can attest only what it actually saw by the cutoff.
    if eligible:
        known, through, source = max(eligible)
    elif g.simulation and g.observed_release and g.observed_release["known_at"]<=stamp:
        return [g.observed_release]
    else:
        return []
    dates = g.calendar[bisect_right(g.calendar,known[:10]):bisect_right(g.calendar,through)]
    if not dates:
        return []
    return [dict(source=source,known_at=known,through=min(through,g.calendar[-1]),days=dates)]
# Verified snapshot 1306b008c, (security code, register, ex, payment, per share).
# Extend before a later distribution. Never infer cash from a price gap.
DIVIDENDS = [
    ("511090.XSHG","2024-04-23","2024-04-24","2024-04-29",1.5),
    ("511090.XSHG","2024-08-20","2024-08-21","2024-08-26",1.5),
    ("511090.XSHG","2024-10-25","2024-10-28","2024-10-31",1.5),
    ("511090.XSHG","2025-04-18","2025-04-21","2025-04-24",1.5),
    ("511090.XSHG","2025-11-28","2025-12-01","2025-12-04",1.5),
    ("600900.XSHG","2023-07-20","2023-07-21","2023-07-21",.8533),
    ("600900.XSHG","2024-07-18","2024-07-19","2024-07-19",.82),
    ("600900.XSHG","2025-01-23","2025-01-24","2025-01-24",.21),
    ("600900.XSHG","2025-07-17","2025-07-18","2025-07-18",.733),
    ("600900.XSHG","2026-02-11","2026-02-12","2026-02-12",.21),
    ("600900.XSHG","2026-07-16","2026-07-17","2026-07-17",.79),
]
SPLIT_ANNOUNCEMENTS = {}  # published effective date -> {code: (announcement date, ratio)}
SPLITS = {}  # ex date -> {security code: share multiplier}


def observed_sessions():
    dates = [str(d)[:10] for d in get_all_trade_days() if str(d)[:10] >= START]
    if not dates or dates != sorted(set(dates)):
        raise ValueError("交易日缺失或重复，请核实聚宽日历")
    return dates


def initialize(context):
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
    g.published = set()
    run_daily(deliver, time="15:40", reference_security="000300.XSHG")
    run_daily(on_open, time="open", reference_security="000300.XSHG")
    run_daily(on_close, time="15:30", reference_security="000300.XSHG")


def same_week(a, b):
    return pd.Timestamp(a).isocalendar()[:2] == pd.Timestamp(b).isocalendar()[:2]


def prices(days):
    data = get_price(list(g.cfg.codes), start_date=days[0], end_date=days[-1],
                     frequency="daily", fields=["pre_close","open","close","paused"],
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
    raw = np.asarray(frame[["pre_close","open","close","paused"]],dtype=float).reshape(len(days),g.cfg.n,4)
    if not np.isfinite(raw).all() or raw[:,:,:3].min() <= 0:
        raise ValueError("incomplete M09 close")
    return raw


def observe(day, bars):
    ref, opening, close, paused = bars.T
    target = None
    if len(g.valid) == g.cfg.warm and (g.index.weights is None or not same_week(day,g.previous_day)):
        target, _, _ = m09.allocation(g.valid, g.cfg)
    if g.previous is None:
        g.factor = np.ones(g.cfg.n)
    else:
        expected = g.previous.copy()
        for j, _, ex, _, amount in DIVIDENDS:
            if day == ex and j in g.cfg.codes:
                expected[g.cfg.codes.index(j)] -= amount
        for j, split in SPLITS.get(day, {}).items():
            if j in g.cfg.codes:
                expected[g.cfg.codes.index(j)] /= split
        if np.any(abs(expected-ref) > np.array([.005001 if a["kind"]=="stock" else .0005001 for a in g.cfg.items])):
            raise ValueError("unverified corporate action " + day)
        g.factor *= g.previous/ref
    signal = g.index.step(day, ref, opening, close, target) if len(g.valid)==g.cfg.warm else None
    if not paused.any():
        g.valid = g.valid[1-g.cfg.warm:]+[(close*g.factor).tolist()]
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
        if not opening and stamp and stamp >= day+"T15:30" and not g.pending_release:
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
        g.published.add(stamp)
    return evidence


def prepare(context, day):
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
    g.index = m09.Index(g.cfg)
    for d, bars in zip(days, prices(days)):
        observe(d, bars)
    if len(g.valid) < g.cfg.warm:
        raise ValueError("共同有效历史不足，请补齐停牌前历史并重新准备")
    g.index.normalize()
    g.weekly, g.vol, g.risk = m09.allocation(g.valid, g.cfg)
    if not g.audit_count:
        _start(context)
    g.forecast = m09.preview(g.book, dict(day=day), g.previous, g.next_day, g.weekly, m09.announced_splits(g.cfg.codes,g.next_day,day,SPLIT_ANNOUNCEMENTS))
    if g.forecast:
        message = dict(g.forecast["notice"], action=g.forecast["reason"])
        g.forecast["plan_id"] = queue("plan", day, g.next_day, message)
    g.prepared = g.closed = day
    audit_event("prepare", context, dict(config=g.cfg.data, preview=g.forecast, calendar=evidence,
                                   warning="请核对分红拆分资料覆盖及平台可用资金"))
    deliver(context)
    flush(context)


def on_open(context):
    day = str(context.current_dt.date())
    if g.opened == day:
        return
    if g.previous_day is None:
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
    current = get_current_data()
    bars = []
    for symbol in g.cfg.codes:
        quote = current[symbol]
        px = float(quote.day_open)
        if not np.isfinite(px) or px <= 0:
            raise ValueError("missing opening quote")
        bars.append([px, None, int(quote.paused), quote.high_limit, quote.low_limit])
    book = deepcopy(g.book)
    if g.closed:
        refresh_calendar(book, day, True)
    book.begin(day, splits(day))
    plan = m09.plan(book, bars, g.weekly)
    g.book, g.opened, g.plan, g.requests = book, day, plan, []
    # Never fund purchases from assumed sale proceeds. Reserve pending buys at
    # their planned cost and stop new purchases on any sale shortfall.
    available = deepcopy(book) if plan["orders"] else None
    prices_now = [bar[0] for bar in bars]
    shortfall = False
    platform_cash = getattr(getattr(context,"portfolio",None),"available_cash",None)
    g.shortage = False
    audit_event("open", context, dict(day=day, opening=bars, plan=plan, calendar=getattr(book,"evidence",None)))
    for leg in plan["orders"]:
        if shortfall and not m09.independent_sale(available,plan["orders"],leg):
            g.requests.append((leg, None))
            continue
        if leg["qty"] > 0:
            required = m09.cash_change(leg["amount"],leg["fee"])
            if leg["method"] == "finance":
                limit = min(available.capacity(prices_now), available.available_for(leg["j"]))
                funded = m09.purchase_fits(available, prices_now, (), dict(leg), limit, 0)
            else:
                funded = available.cash[leg["owner"]] >= required
            if platform_cash is not None and required > platform_cash:
                g.shortage = True
                shortfall = True
            if shortfall or not funded:
                shortfall = True
                g.requests.append((leg, None))
                continue
        result = order(leg["symbol"], leg["qty"])
        g.requests.append((leg, result.order_id if result is not None else None))
        if leg["qty"] < 0:
            if result is None or abs(result.filled) != -leg["qty"]:
                shortfall = True
            else:
                sale = m09.ticket(leg["owner"], leg["j"], leg["qty"],float(result.price), leg["method"], g.cfg)
                available.fill(sale)
                if platform_cash is not None:
                    platform_cash = m09.cash_change(platform_cash,sale["amount"],-sale["fee"])
        elif result is not None and abs(result.filled)==leg["qty"]:
            bought = m09.ticket(leg["owner"], leg["j"], leg["qty"],float(result.price), leg["method"],g.cfg)
            available.fill(bought)
            if platform_cash is not None:
                platform_cash = m09.cash_change(platform_cash,-bought["amount"],-bought["fee"])
        else:
            shortfall = True


def reconcile():
    fills, rejected = [], []
    orders = get_orders() if any(i is not None for _,i in g.requests) else {}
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
    day = str(context.current_dt.date())
    if g.closed == day:
        deliver(context)
        flush(context)
        return
    if g.previous_day is None:
        prepare(context, day)
        return
    if g.opened != day:
        raise ValueError("opening not processed")
    bars = prices([day])[0]
    fills, rejected, statuses = reconcile()
    book = deepcopy(g.book)
    for leg in fills:
        book.fill(leg)
    m09.reconcile_recovery(book,g.plan,rejected)
    signal = observe(day, bars)
    claims = [(g.cfg.codes.index(j), ex, pay, amount) for j, rec, ex, pay, amount in DIVIDENDS
              if rec == day and j in g.cfg.codes]
    evidence = refresh_calendar(book, day)
    account = book.finish(bars[:,2].tolist(), signal, claims)
    applied = g.weekly
    vol, risk = (g.vol,g.risk) if applied is not None else (None,None)
    g.weekly = None
    if g.next_day and not same_week(day,g.next_day):
        g.weekly, g.vol, g.risk = m09.allocation(g.valid, g.cfg)
    g.last_row = dict(signal, platform_shortage=g.shortage, account=account, orders=fills, rejected=rejected, plan=g.plan)
    g.book, g.closed = book, day
    forecast = m09.preview(book, signal, bars[:,2].tolist(), g.next_day, g.weekly, m09.announced_splits(g.cfg.codes,g.next_day,day,SPLIT_ANNOUNCEMENTS))
    g.last_row.update(preview=forecast, calendar=evidence, volatility=vol, portfolio_vol=risk,
                      scheduled=applied, quotes=bars.tolist(), requests=g.requests)
    outcomes = []
    for leg, identifier in g.requests:
        result = statuses.get(identifier)
        size = int(abs(result.filled)) if result else 0
        outcomes.append(dict(order_id=identifier, requested=abs(leg["qty"]), filled=size,
                             status=str(getattr(result,"status","unconfirmed")),
                             reason=str(getattr(result,"message","")) if result else "no order id"))
    g.last_row["outcomes"] = outcomes
    g.sessions.append(day)
    publish(context, g.last_row, statuses)
    flush(context)


# Off unless explicitly enabled at the simulation stage. No credentials in source.
NOTIFY = False
BACKTEST_NOTIFY = "off"  # "all" or ("YYYY-MM-DD", "YYYY-MM-DD") inclusive
try:
    import FeishuRelayTools
except ImportError:
    FeishuRelayTools = None


# Provision distinct, empty files before starting a run. Never truncate them.
JQ_AUTO_AUDIT_PATH = "jq93UNSET.jsonl"
JQ_LIVE_LOG = "jq93LIVEUNSET.jsonl"
JQ_LOG_RELEASE = "2.0.0"
JQ_LIBRARY_SHA = "eab83c6e652ca5dc47a26afd91fdd4c64078d36663fa5b4ef1e89fbbebdf3dd2"
JQ_NATIVE_AUDIT = "M09/5"
JQ_LIVE_OWNER = ""
JQ_ORIGINAL_START = ""
import JQAuditLog as jq_logger


def _append(context, event, **fields):
    path = g.audit_path
    fields.update(current_dt=str(context.current_dt), log_release=JQ_LOG_RELEASE,
                  library_sha256=JQ_LIBRARY_SHA)
    if g.audit_failed:
        raise ValueError("audit append uncertain")
    g.audit_failed = True

    def capture(name, line, append):
        import hashlib
        g.audit_hash = hashlib.sha256(g.audit_hash+line.encode("utf8")).digest()
        write_file(name, line, append=append)

    g.audit_count = jq_logger.append_event(read_file, capture, path, path[:-6],
                                         g.audit_count, event, fields, g.live or event == "run_end")
    g.audit_failed = False


def _start(context):
    import json
    g.live = context.run_params.type == "sim_trade"
    g.audit_path = JQ_LIVE_LOG if g.live else JQ_AUTO_AUDIT_PATH
    if ("UNSET" in g.audit_path or JQ_LIVE_LOG == JQ_AUTO_AUDIT_PATH or
            jq_logger.VERSION != JQ_LOG_RELEASE):
        raise ValueError("missing isolated audit file or incompatible library")
    if g.live and (not JQ_LIVE_OWNER or JQ_ORIGINAL_START != (g.activation or str(context.current_dt.date()))):
        raise ValueError("missing simulation ownership")
    _append(context, "run_start", log_activation=True, schema=JQ_NATIVE_AUDIT,
            owner=JQ_LIVE_OWNER if g.live else "", config_json=json.dumps(g.cfg.data,allow_nan=False))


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
    text = json.dumps(record, ensure_ascii=False, allow_nan=False, default=_json_number)
    line = text+"\n"
    size = len(line.encode("utf8"))
    if g.pending_bytes + size > 256*1024:
        flush(context)
    g.pending.append(line)
    g.pending_bytes += size
    if g.live:
        flush(context)
    if g.live:
        log.info(text)
    g.sequence += 1


def on_strategy_end(context):
    if g.audit_failed or not g.audit_count or g.closed != str(context.current_dt.date()):
        raise ValueError("missing final close")
    flush(context)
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
    _append(context,"run_end",total_value=float(context.portfolio.total_value),
            cash=float(context.portfolio.cash), event_count=g.sequence, days=g.sessions)


def queue(phase, signal, trade, payload):
    key = "M09/v2/%s/%s/%s/%s" % (signal,trade,payload["action"],phase)
    if not g.live:
        key = JQ_AUTO_AUDIT_PATH+"/"+key
        payload = dict(payload,text="历史回测，勿执行 "+JQ_AUTO_AUDIT_PATH+"\n"+payload["text"])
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
    actual = wall_time() if g.live else None
    for key, payload in list(g.outbox.items()):
        if payload["phase"] == "plan" and (payload["trade_date"] <= day or
                (g.live and (not actual or actual < day+"T15:30" or actual >= payload["trade_date"]+"T09:30"))):
            payload = dict(phase="expired", text="过期计划勿执行 "+key, batch_id=key+"/expired")
            if not g.live:
                payload["text"] = "历史回测，勿执行 "+payload["text"]
        enabled = NOTIFY if g.live else (context.run_params.type in ("simple_backtest","full_backtest") and history_enabled(day) and day == (
            payload.get("signal_date") if payload["phase"]=="plan" else payload.get("trade_date")))
        if not enabled:
            status = "offline"
        else:
            try:
                status = "sent" if FeishuRelayTools.report_signal_plan(deepcopy(payload)) else "failed"
            except Exception:
                status = "failed"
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
    if (prior or row["orders"] or row["rejected"] or row["plan"]["blocked"]
            or account["alert"] or account["arrears"]>.005):
        lines = ["M09 %s 模拟成交/风险，勿重复操作" % day]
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
        if not g.live:
            for code, weight in zip(g.cfg.codes, row["plan"]["target"]):
                lines.append("%s 目标%.2f元(%.2f%%)" % (code,row["plan"]["budget"]*weight,100*weight))
        queue("receipt", prior["signal_date"] if prior else day, day,
              dict(text="\n".join(lines), orders=row["orders"], action=row["plan"]["reason"],
                   plan_id=prior["plan_id"] if prior else None))
    audit_event("close", context, row)
    deliver(context)
