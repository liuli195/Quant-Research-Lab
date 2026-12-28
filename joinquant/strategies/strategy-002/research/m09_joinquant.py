"""JoinQuant daily strategy. Co-deploy m09.py as a research library. Offline by default."""
from copy import deepcopy
import numpy as np
import pandas as pd
import m09

START = "2023-06-13"
ORDINARY = 0
LIMITS = {}
# Verified snapshot 1306b008c, (security index, register, ex, payment, per share).
# Extend before a later distribution. Never infer cash from a price gap.
DIVIDENDS = [
    (1,"2024-04-23","2024-04-24","2024-04-29",1.5),
    (1,"2024-08-20","2024-08-21","2024-08-26",1.5),
    (1,"2024-10-25","2024-10-28","2024-10-31",1.5),
    (1,"2025-04-18","2025-04-21","2025-04-24",1.5),
    (1,"2025-11-28","2025-12-01","2025-12-04",1.5),
    (5,"2023-07-20","2023-07-21","2023-07-21",.8533),
    (5,"2024-07-18","2024-07-19","2024-07-19",.82),
    (5,"2025-01-23","2025-01-24","2025-01-24",.21),
    (5,"2025-07-17","2025-07-18","2025-07-18",.733),
    (5,"2026-02-11","2026-02-12","2026-02-12",.21),
    (5,"2026-07-16","2026-07-17","2026-07-17",.79),
]
SPLITS = {}  # ex date -> {security index: share multiplier}


def initialize(context):
    set_option("use_real_price", True)
    set_option("avoid_future_data", True)
    for asset in ("stock", "fund"):
        set_order_cost(OrderCost(open_tax=0, close_tax=.0005 if asset=="stock" else 0,
                                 open_commission=.0001, close_commission=.0001,
                                 min_commission=5), type=asset)
        set_slippage(PriceRelatedSlippage(.001), type=asset)
    g.forecast = None
    g.sequence, g.sent, g.outbox = 0, set(), {}
    g.audit_path = "m09-%s.jsonl" % getattr(context.run_params, "start_date", "offline")
    g.book = m09.Accounts(ORDINARY, LIMITS)
    g.index = m09.Index()
    g.valid = []
    g.previous = g.previous_day = g.next_day = g.weekly = None
    g.opened = g.closed = None
    g.calendar = [str(d)[:10] for d in get_all_trade_days() if str(d)[:10] >= START]
    run_daily(deliver, time="15:40", reference_security="000300.XSHG")
    run_daily(on_open, time="open", reference_security="000300.XSHG")
    run_daily(on_close, time="15:30", reference_security="000300.XSHG")


def same_week(a, b):
    return pd.Timestamp(a).isocalendar()[:2] == pd.Timestamp(b).isocalendar()[:2]


def prices(days):
    data = get_price(list(m09.SYMBOLS), start_date=days[0], end_date=days[-1],
                     frequency="daily", fields=["pre_close","open","close","paused"],
                     skip_paused=False, fq=None, panel=False)
    data = data.copy()
    data["time"] = pd.to_datetime(data.time).dt.strftime("%Y-%m-%d")
    frame = data.set_index(["time","code"]).reindex(pd.MultiIndex.from_product([days, m09.SYMBOLS]))
    raw = frame[["pre_close","open","close","paused"]].to_numpy(dtype=float).reshape(len(days),6,4)
    if not np.isfinite(raw).all() or raw[:,:,:3].min() <= 0:
        raise ValueError("incomplete M09 close")
    return raw


def observe(day, bars):
    ref, opening, close, paused = bars.T
    target = None
    if len(g.valid) == 100 and (g.index.weights is None or not same_week(day,g.previous_day)):
        target, _, _ = m09.allocation(g.valid)
    if g.previous is None:
        g.factor = np.ones(6)
    else:
        expected = g.previous.copy()
        for j, _, ex, _, amount in DIVIDENDS:
            if day == ex:
                expected[j] -= amount
        for j, split in SPLITS.get(day, {}).items():
            expected[j] /= split
        if np.any(abs(expected-ref) > np.array([.0005001]*5+[.005001])):
            raise ValueError("unverified corporate action " + day)
        g.factor *= g.previous/ref
    signal = g.index.step(day, ref, opening, close, target) if len(g.valid)==100 else None
    if not paused.any():
        g.valid = g.valid[-99:]+[(close*g.factor).tolist()]
    g.previous, g.previous_day = close, day
    return signal


def prepare(day):
    if g.previous_day is None:
        days = g.calendar[:g.calendar.index(day)]
        if len(days) < 100:
            raise ValueError("insufficient M09 history")
        for d, bars in zip(days, prices(days)):
            observe(d, bars)
        g.index.normalize()
        g.weekly, g.vol, g.risk = m09.allocation(g.valid)
    elif day != g.next_day:
        raise ValueError("missing close or expired plan")


def on_open(context):
    day = str(context.current_dt.date())
    if g.opened == day:
        return
    prepare(day)
    current = get_current_data()
    bars = []
    for symbol in m09.SYMBOLS:
        quote = current[symbol]
        px = float(quote.day_open)
        if not np.isfinite(px) or px <= 0:
            raise ValueError("missing opening quote")
        bars.append([px, None, int(quote.paused), quote.high_limit, quote.low_limit])
    book = deepcopy(g.book)
    book.begin(day, [SPLITS.get(day, {}).get(j,1) for j in range(6)])
    plan = m09.plan(book, bars, g.weekly)
    g.book, g.opened, g.plan, g.requests = book, day, plan, []
    # Never fund purchases from assumed sale proceeds. Reserve pending buys at
    # their planned cost and stop new purchases on any sale shortfall.
    available = deepcopy(book)
    prices_now = [bar[0] for bar in bars]
    shortfall = False
    audit("open", context, dict(day=day, opening=bars, plan=plan))
    for leg in plan["orders"]:
        if leg["qty"] > 0:
            required = leg["amount"] + leg["fee"]
            if leg["method"] == "finance":
                funded = (available.capacity(prices_now) >= required and
                          available.available_for(leg["j"]) >= leg["amount"] and
                          available.cash[1] >= leg["fee"])
            else:
                funded = available.cash[leg["owner"]] >= required
            if shortfall or not funded:
                g.requests.append((leg, None))
                continue
        result = order(leg["symbol"], leg["qty"])
        g.requests.append((leg, result.order_id if result is not None else None))
        if leg["qty"] < 0:
            if result is None or abs(result.filled) != -leg["qty"]:
                shortfall = True
            else:
                available.fill(m09.ticket(leg["owner"], leg["j"], leg["qty"],
                                          float(result.price), leg["method"]))
        elif result is not None:
            available.fill(leg)


def reconcile():
    fills, rejected = [], []
    orders = get_orders()
    for leg, identifier in g.requests:
        result = orders.get(identifier)
        if identifier is not None and result is None:
            raise ValueError("missing order status")
        size = int(abs(result.filled)) if result else 0
        if size != abs(leg["qty"]):
            rejected.append(leg["symbol"])
        if size:
            fills.append(m09.ticket(leg["owner"], leg["j"], size if leg["qty"]>0 else -size,
                                    float(result.price), leg["method"]))
    return fills, rejected


def on_close(context):
    day = str(context.current_dt.date())
    if g.closed == day:
        deliver(context)
        return
    if g.opened != day:
        raise ValueError("opening not processed")
    bars = prices([day])[0]
    fills, rejected = reconcile()
    book = deepcopy(g.book)
    for leg in fills:
        book.fill(leg)
    if rejected and book.guard.action == "restore":
        book.retry = True
    signal = observe(day, bars)
    claims = [(j, ex, pay, amount) for j, rec, ex, pay, amount in DIVIDENDS if rec == day]
    account = book.finish(bars[:,2].tolist(), signal, claims)
    g.next_day = next((d for d in g.calendar if d > day), None)
    g.weekly = None
    if g.next_day and not same_week(day,g.next_day):
        g.weekly, g.vol, g.risk = m09.allocation(g.valid)
    g.last_row = dict(signal, account=account, orders=fills, rejected=rejected, plan=g.plan)
    g.book, g.closed = book, day
    splits = [SPLITS.get(g.next_day, {}).get(j,1) for j in range(6)]
    forecast = m09.preview(book, signal, bars[:,2].tolist(), g.next_day, g.weekly, splits)
    g.last_row.update(preview=forecast, volatility=g.vol, portfolio_vol=g.risk,
                      scheduled=g.weekly, quotes=bars.tolist(), requests=g.requests)
    publish(context, g.last_row)


# Off unless explicitly enabled at the simulation stage. No credentials in source.
NOTIFY = False
try:
    import FeishuRelayTools
except ImportError:
    FeishuRelayTools = None


def audit(event, context, payload):
    import json
    record = dict(event=event, simulated=str(context.current_dt), version="M09-40-100/1",
                  sequence=g.sequence, payload=payload)
    text = json.dumps(record, ensure_ascii=False, allow_nan=False, default=str)
    if context.run_params.type == "sim_trade" and "write_file" in globals():
        write_file(g.audit_path, text+"\n", append=True)
    log.info(text)
    g.sequence += 1


def queue(phase, signal, trade, payload):
    key = "M09-40-100/v1/%s/%s/%s/%s" % (signal,trade,payload["action"],phase)
    if key not in g.sent:
        g.outbox[key] = dict(payload, phase=phase, batch_id=key, signal_date=signal,
                             trade_date=trade, asof_date=signal)
    return key


def deliver(context):
    day = str(context.current_dt.date())
    for key, payload in list(g.outbox.items()):
        if payload["phase"] == "plan" and payload["trade_date"] <= day:
            payload = dict(phase="expired", text="过期计划勿执行 "+key, batch_id=key+"/expired")
        if not NOTIFY or context.run_params.type != "sim_trade":
            status = "offline"
        else:
            try:
                status = "sent" if FeishuRelayTools.report_signal_plan(deepcopy(payload)) else "failed"
            except Exception:
                status = "failed"
        if status != "failed":
            g.sent.add(key)
            del g.outbox[key]
        audit("notice", context, dict(batch=key, status=status, content=payload))


def publish(context, row):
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
            lines.append("未完成 "+m09.SYMBOLS[j])
        for leg, identifier in row["requests"]:
            if leg["symbol"] in row["rejected"]:
                result = get_orders().get(identifier)
                left = abs(leg["qty"])-(int(abs(result.filled)) if result else 0)
                if left:
                    lines.append("未完成 %s %s %s 剩余%d股/份" % (
                        ("普通","信用")[leg["owner"]], m09.METHODS[leg["method"]],leg["symbol"],left))
        if account["alert"]:
            lines.append("风险线" if account["alert"]=="risk" else "警戒线")
            lines.append("维持担保比例 %.2f%%，停止新增融资" % (100*account["ratio"]))
        if account["arrears"]>.005:
            lines.append("未付息 %.2f元" % account["arrears"])
        queue("receipt", prior["signal_date"] if prior else day, day,
              dict(text="\n".join(lines), orders=row["orders"], action=row["plan"]["reason"],
                   plan_id=prior["plan_id"] if prior else None))
    audit("close", context, row)
    deliver(context)
