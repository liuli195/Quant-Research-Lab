from builtins import any, all, sum, divmod
'Small reference strategy. Decisions use only complete trading days.'
def crossover(closes, fast, slow):
    if len(closes) < slow + 1:
        return 0

    def difference(values):
        return sum(values[-fast:]) * slow - sum(values[-slow:]) * fast
    old = difference(closes[:-1])
    now = difference(closes)
    return 1 if old <= 0 < now else -1 if old >= 0 > now else 0
def decide(context):
    security, = SCENARIO['universe']
    settings = SCENARIO['parameters']
    prices = attribute_history(security, settings['slow'] + 1, '1d', ['close'], skip_paused=False, df=False, fq='pre')['close']
    closes = [int(round(float(value) * 1000000)) for value in prices]
    signal = crossover(closes, settings['fast'], settings['slow'])
    position = context.portfolio.positions.get(security)
    held = int(position.total_amount) if position else 0
    qty = settings['quantity'] if signal > 0 and (not held) else -int(position.closeable_amount) if signal < 0 and held else 0
    return dict(security=security, asof=str(context.previous_date), signal=signal, closes=closes, requested=qty)
'Cash account adapter for one daily open decision and end-of-day reconciliation.'
import json
from datetime import datetime, timezone
import JQAuditLog as jq_logger
PLATFORM_CAPITAL = 100000
SCENARIO = {'project_id': 'strategy-901', 'universe': ['510300.XSHG'], 'parameters': {'fast': 5, 'slow': 20, 'quantity': 100}, 'scenario_id': 'case-1'}
JQ_AUTO_AUDIT_PATH = 'jq933cbcea94498fc2778c68fbe5503f0369.jsonl'
JQ_COMPILE_LOG = 'jq939c9c805540cc24a3210a978b078abfd8.jsonl'
JQ_SOURCE_SHA = '2978cd7b488f81fb2dd440f73c991486ce4bfb533299a626a5e314f490ab9ef0'
JQ_LOG_RELEASE = '2.0.0'
JQ_LIBRARY_SHA = 'eab83c6e652ca5dc47a26afd91fdd4c64078d36663fa5b4ef1e89fbbebdf3dd2'
JQ_NATIVE_AUDIT = 'cash/1'
NOTIFY = False
BACKTEST_NOTIFY = 'off'
FeishuRelayTools = None
def clock():
    return datetime.now(timezone.utc)
def audit_event(context, event, **fields):
    path = g.audit_path
    fields.update(current_dt=str(context.current_dt), run_type=context.run_params.type, log_release=JQ_LOG_RELEASE, library_sha256=JQ_LIBRARY_SHA)
    g.audit_count = jq_logger.append_event(read_file, write_file, path, path[:-6], g.audit_count, event, fields, event == 'run_end')
def initialize(context):
    g.started_at = clock()
    g.audit_path = {'simple_backtest': JQ_COMPILE_LOG, 'full_backtest': JQ_AUTO_AUDIT_PATH}[context.run_params.type]
    if jq_logger.VERSION != JQ_LOG_RELEASE or context.portfolio.starting_cash != PLATFORM_CAPITAL:
        raise ValueError('library or initial capital mismatch')
    g.audit_count = 0
    g.sessions = []
    g.decision = None
    g.open_time = 0.0
    set_option('avoid_future_data', True)
    set_option('use_real_price', True)
    audit_event(context, 'run_start', schema=JQ_NATIVE_AUDIT, config_json=json.dumps(SCENARIO), source_sha256=JQ_SOURCE_SHA, capital=PLATFORM_CAPITAL)
    run_daily(on_open, time='open')
    run_daily(on_close, time='after_close')
def on_open(context):
    started = clock()
    day = str(context.current_dt.date())
    if g.decision is not None or (g.sessions and g.sessions[-1] >= day):
        raise ValueError('duplicate open')
    decision = decide(context)
    g.decision = dict(decision, day=day)
    security = decision['security']
    qty = decision['requested']
    g.decision['outcome'] = 'no_order'
    if qty and get_current_data()[security].paused:
        g.decision['outcome'] = 'paused'
    elif qty:
        result = order(security, qty)
        g.decision['submitted'] = str(result.order_id) if result is not None else None
        g.decision['outcome'] = 'submitted' if result is not None else 'rejected_unknown'
    g.open_time += (clock() - started).total_seconds()
def on_close(context):
    day = str(context.current_dt.date())
    if not g.decision or day != g.decision['day']:
        raise ValueError('missing open')
    account = context.portfolio
    positions = [dict(security=k, quantity=int(v.total_amount), price=float(v.price)) for k, v in account.positions.items() if v.total_amount]
    orders = [dict(order_id=str(v.order_id), security=v.security, is_buy=bool(v.is_buy), status=str(v.status), reason=str(getattr(v, 'message', '') or 'unknown'), requested=int(v.amount), filled=int(v.filled), fee=float(v.commission or 0)) for v in get_orders().values()]
    trades = [dict(order_id=str(v.order_id), security=v.security, trade_id=str(v.trade_id), price=float(v.price), quantity=int(v.amount)) for v in get_trades().values()]
    audit_event(context, 'day', decision=g.decision, positions=positions, orders=orders, trades=trades, total_value=float(account.total_value), cash=float(account.cash))
    g.sessions.append(day)
    g.decision = None
def on_strategy_end(context):
    p = context.run_params
    if not g.sessions or g.decision or g.sessions[-1] != str(context.current_dt.date()):
        raise ValueError('missing final close')
    settings = dict(start_date=str(p.start_date), end_date=str(p.end_date), frequency=p.frequency, capital=str(int(context.portfolio.starting_cash)))
    performance = dict(settings=settings, seconds=(clock() - g.started_at).total_seconds(), timings={'open': [len(g.sessions), g.open_time]})
    audit_event(context, 'run_end', days=g.sessions, total_value=float(context.portfolio.total_value), cash=float(context.portfolio.cash), performance=performance)
    if p.type == 'simple_backtest':
        log.info('compile-complete ' + g.audit_path)
