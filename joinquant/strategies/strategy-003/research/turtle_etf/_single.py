"""Single-instrument research mode. No portfolio redistribution."""
import numpy as np
import pandas as pd
from numba import njit

from scripts.research.local_quant_research import single_asset
from scripts.research.local_quant_research.single_asset import submit, capped_delta, scale
from ._kernel import breakout_levels, turtle_n

OPENING_TARGET = 30
MANAGED = ("G07", "G08", "G09")
GUARD_FIELDS = ("guarded", "triggered", "released", "risk_checked", "projected_risk",
                "actual_risk", "order_guarded", "order_triggered", "order_projected")
RISK_FIELDS = ("raw_order", "order_vol", "order_cap", "raw_signal", "signal_vol", "signal_cap",
               "actual_fill", "signal_limited", "order_limited")
ENTER, ADD, STOP, EXIT, REDUCE = 1, 2, -1, -2, -3
RAW, VOL, CAP, LIMITED = 3, 4, 5, 6
FIELDS = ("decision", "action", "quantity", "frozen_n", "units", "stop",
          "signal", "planned", "signal_n", "first_fill", "first_n", "protecting")


@njit
def plan(bar, equity, units, first_fill, first_n, stop, step, fixed):
    close, n, entry, low, paused, lot = bar
    if paused or not np.isfinite(n) or n <= 0:
        return 0, 0., 0.
    if units:
        if close <= stop:
            return STOP, 0., n
        if fixed:
            return (EXIT, 0., n) if close <= entry else (0, 0., 0.)
        if close < low:
            return EXIT, 0., n
        if units == 4 or close < first_fill + units * step * first_n:
            return 0, 0., 0.
    elif not close > entry:
        return 0, 0., 0.
    if fixed:
        return ENTER, 0., n  # buy the affordable lot count at execution
    return ADD if units else ENTER, int(equity * .01 / n / lot) * lot, n


@njit
def check_guard(guard, bar, cash, shares, costs, vol, weekly, action, quantity):
    price, lot = bar[0], bar[5]
    equity = cash + shares * price
    current = vol * shares * price / equity
    guard[3], guard[5] = (1 if weekly else 0), current
    if weekly and guard[0] and current <= .08 + 1e-12:
        guard[0], guard[2] = 0., 1.
    projected = current
    if action > 0:
        guard[3] += 2
        affordable = capped_delta(price, lot, cash, shares, costs, 1., True, quantity)
        if affordable:
            rate, floor, slip, _ = costs
            fee = max(floor, affordable * price * (1 + slip) * rate)
            projected = vol * (shares + affordable) * price / (equity - fee - affordable * price * slip)
        guard[4] = projected
    if not guard[0] and max(projected, current) > .12 + 1e-12:
        guard[0], guard[1] = 1., 1.


@njit
def decide(bar, cash, shares, position, params, pending, risk, guard):
    vol, week_end, weekly = risk
    equity = cash + shares * bar[0]
    units, first, initial, stop = position
    action, quantity, n = plan(bar, equity, units, first, initial, stop, params[2], params[3])
    # A blocked reduction can only be superseded by a full exit.
    if pending[0] == REDUCE and action >= 0:
        if params[4] == 9 and week_end:
            guard[3], guard[5] = 1., vol * shares * bar[0] / equity
        return
    pending[7:] = 0.
    pending[0], pending[1], pending[2] = action, quantity, n
    if not params[4]:
        return
    pending[RAW], pending[VOL], pending[CAP], pending[LIMITED] = quantity, vol, 1., 0.
    if action < 0:
        return
    if params[4] >= 8:
        dynamic = params[4] == 9
        pending[VOL] = vol if dynamic else weekly
        if pending[VOL] < 0:
            pending[0], pending[1], pending[LIMITED] = 0., 0., 2.
            return
        if dynamic:
            if not week_end and not action:
                return
            check_guard(guard, bar, cash, shares, params[0], vol, week_end, action, quantity)
            pending[7], pending[8], pending[9] = guard[0], guard[1], guard[4]
            if not guard[0]:
                return
        cap = scale(pending[VOL])
        pending[CAP] = cap
        if (dynamic or week_end) and shares * bar[0] > cap * equity:
            pending[0], pending[1], pending[LIMITED] = REDUCE, 0., 3.
        elif action > 0:
            pending[1] = capped_delta(bar[0], bar[5], cash, shares, params[0], cap, True, quantity)
            pending[LIMITED] = 1. if pending[1] < quantity else 0.
        return
    if action > 0:
        if vol < 0:
            pending[0], pending[1], pending[LIMITED] = 0., 0., 2.
            return
        factor = scale(vol)
        pending[1] = int(quantity * factor / bar[5] + 1e-10) * bar[5]
        pending[LIMITED] = 1. if pending[1] < quantity else 0.


def send(view, inputs, params, state, trace, orders):
    bars, indicators, frozen, vols = inputs
    costs, multiple, step, fixed, mode = params
    position, pending, guard = state
    i = view.row
    if mode:
        trace[12][i], trace[13][i], trace[14][i] = pending[RAW], pending[VOL], pending[CAP]
        trace[20][i] = pending[LIMITED]
        trace[27][i], trace[28][i], trace[29][i] = pending[7], pending[8], pending[9]
    if frozen.size:
        if (pending[0] == ENTER and position[0]) or (pending[0] == ADD and
                (not position[0] or position[0] >= 4)):
            trace[0][i] = 7
            trace[1][i], trace[2][i], trace[3][i] = pending[:3]
            pending[:] = 0.
    action, quantity, n = pending[:3]
    if len(trace) > OPENING_TARGET:
        # The original program alone advances units and protection. Size the
        # already frozen instruction at the open, before fills or close data.
        price = bars[i, 0]
        held = view.positions[0]
        equity = view.cash + held * price
        trace[OPENING_TARGET][i] = 0. if action < 0 else min(1., (held + quantity) * price / equity)
    if not action:
        return
    if fixed and action == ENTER:
        quantity = view.cash / bars[i, 0]
    if (mode == 8 or (mode == 9 and pending[7])) and (action == REDUCE or action > 0):
        trace[1][i], trace[2][i], trace[3][i] = action, quantity, n
        trace[11][i] = position[3]
        if bars[i, 1]:
            trace[0][i], trace[1][i] = 2, action
            return
        quantity = capped_delta(bars[i, 0], 100. / bars[i, 4], view.cash, view.positions[0],
                                costs, pending[CAP], action > 0, quantity)
        if not quantity:
            trace[0][i], trace[1][i] = 6, action
            pending[:] = 0.
            return
    elif action < 0:
        quantity = -view.positions[0]
        if not quantity:
            trace[0][i], trace[1][i] = 7, action
            pending[:] = 0.
            return
    trace[1][i], trace[2][i], trace[3][i] = action, quantity, n
    trace[11][i] = position[3]
    trace[0][i] = submit(view, bars, costs, orders, quantity)


def filled(event, inputs, params, state, trace, orders):
    position, pending, guard = state
    if event.status != 1:
        trace[0][event.row] = 5
        return
    if params[4]:
        trace[18][event.row] = event.size
    if event.side < 0:
        if event.position_after == 0:
            position[:] = 0.
            guard[:] = 0.
    else:
        if not position[0]:
            position[1], position[2] = event.price, pending[2]
        position[0] += 1
        protection = event.price - params[1] * pending[2]
        position[3] = protection if params[3] else max(position[3], protection)
    pending[:] = 0.


def finish(view, inputs, params, state, trace, orders):
    bars, indicators, frozen, vols = inputs
    position, pending, guard = state
    i = view.row
    units, first_fill, first_n, stop = position
    trace[4][i], trace[5][i] = units, stop
    trace[9][i], trace[10][i] = first_fill, first_n
    guard[1:] = 0.
    if not frozen.size and (pending[0] >= 0 or pending[0] == REDUCE) and not bars[i, 1]:
        bar = indicators[i]
        decide(bar, view.cash, view.positions[0], position, params, pending, vols[i], guard)
    if frozen.size and pending[0] == REDUCE and frozen[i+1, 0] in (STOP, EXIT):
        pending[:] = frozen[i + 1]
    if frozen.size and pending[0] >= 0:
        # Record the very order the next open will consume, including paused buys.
        keep_paused_buy = bars[i, 1] and pending[0] > 0 and not frozen[i+1, 0]
        if not keep_paused_buy:
            pending[:] = frozen[i + 1]
    if params[4] == 9:
        for j in range(6):
            trace[21+j][i] = guard[j]
    if params[4]:
        trace[15][i], trace[16][i], trace[17][i] = pending[RAW], pending[VOL], pending[CAP]
        trace[19][i] = pending[LIMITED]
    trace[6][i], trace[7][i], trace[8][i] = pending[0], pending[1], pending[2]


def entry_and_risk(group, config, traded):
    if group == "G06":
        multiple = config.get("stop_n")
        if "turtle" in config or multiple not in (1.5, 2., 2.5):
            raise single_asset.StrategyEvidenceError("invalid_fixed_stop", group)
        average = traded.close.rolling(100).mean()
        return average, average, multiple, 0.
    if "stop_n" in config:
        raise single_asset.StrategyEvidenceError("conflicting_turtle_config", group)
    return turtle_levels(group, config, traded)


def risk_calendar(full, config, mode, volatility):
    risk = np.full((len(full), 3), -1.)
    risk[:, 0] = volatility
    risk[:, 1] = 0
    if mode < 8:
        return risk
    following = pd.Timestamp(config.get("next_session"))
    if pd.isna(following) or following <= full.index[-1]:
        raise single_asset.StrategyEvidenceError("invalid_next_session", "next session")
    weeks = full.index.append(pd.DatetimeIndex([following])).to_period("W-FRI")
    last = -1.
    for i, v in enumerate(volatility):
        risk[i, 1] = weeks[i] != weeks[i+1]
        if risk[i, 1] and v >= 0:
            last = v
        risk[i, 2] = last
    return risk


def prepare(snapshot, config):
    group = config["gold_group"]
    if group not in ("G04", "G05", "G06", "G11", *MANAGED):
        raise ValueError("invalid turtle group")
    full, frame = single_asset.market(snapshot, config, *single_asset.instrument(config), "2025-12-31",
        ((.0001, 5, .0005), (.0002, 10, .0005), (.0001, 5, .001)))
    if any(key in config for key in ("risk", "costs", "signal", "research")):
        raise single_asset.StrategyEvidenceError("conflicting_turtle_config", group)
    traded = full.loc[~full.paused.astype(bool)]
    entry, low, multiple, step = entry_and_risk(group, config, traded)
    mode = int(group[-1]) if group in MANAGED else 0
    if (mode or group == "G11") and (config["phase"] != "experiment" or config["initial_cash"] != 1000000
                 or config["turtle"] != dict(entry_days=55, exit_days=20, stop_n=2., add_n=.5)
                 or (config["execution"]["additional_delay_days"] and
                     (config["commission"], config["one_way_slippage"]) != (.0001, .0005))):
        raise single_asset.StrategyEvidenceError("invalid_managed_scenario", group)
    fixed = group == "G06"
    indicators = full.assign(n=turtle_n(traded), entry=entry, low_line=low,
                             lot=100. / full.share_units)
    values = indicators[["close", "n", "entry", "low_line", "paused", "lot"]].to_numpy(float)
    start = len(full) - len(frame)
    vols = np.zeros(len(full))
    context = [{} for _ in frame.index]
    # Compiled callbacks require identical tuple widths, even in inactive branches.
    fields = FIELDS + RISK_FIELDS + GUARD_FIELDS
    if group == "G11":
        fields += ("opening_target",)
        single_asset.weekly_limits(full, frame, config, context)
    if mode:
        series = traded.close.pct_change().rolling(40).std() * np.sqrt(252.)
        vols = series.reindex(full.index).fillna(-1.).to_numpy(float)
        context = [dict(volatility=None if v < 0 else v, paused=bool(p))
                   for v, p in zip(vols[start:], frame.paused)]
    calendar = risk_calendar(full, config, mode, vols)
    if mode >= 8:
        for record, (_, end, weekly) in zip(context, calendar[start:]):
            record.update(week_end=bool(end), weekly_vol=None if weekly < 0 else weekly,
                          skipped_review=bool(end and record["paused"]))
    pending = np.zeros(10)
    guard = np.zeros(6)
    position = np.zeros(4)
    params = (multiple, step, fixed, mode)
    if start and config["phase"] != "independent":
        costs = (config["commission"], config["minimum_fee"], config["one_way_slippage"],
                 config["execution"]["additional_delay_days"])
        decide(values[start-1], config["initial_cash"], 0., position, (costs, *params),
               pending, calendar[start-1], guard)
    return single_asset.prepare(frame, config, send, filled, finish,
                                (values[start:], np.empty((0, 10)), calendar[start:]), params,
                                (position, pending, guard), fields, context)


def turtle_levels(group, config, traded):
    rules = config.get("turtle")
    if not isinstance(rules, dict) or set(rules) != {"entry_days", "exit_days", "add_n", "stop_n"}:
        raise single_asset.StrategyEvidenceError("missing_turtle_rules", group)
    step, multiple = rules["add_n"], rules["stop_n"]
    if (step not in (.4, .5, .6) or multiple not in (1.5, 2., 2.5)
            or rules["exit_days"] not in (15, 20, 25)
            or rules["entry_days"] not in ((55,) if group == "G05" else (50, 55, 60))):
        raise single_asset.StrategyEvidenceError("unsupported_turtle_rules", group)
    levels = breakout_levels(traded, rules["entry_days"], rules["exit_days"])
    entry = levels.entry_high if group != "G05" else traded.close.rolling(100).mean()
    return entry, levels.exit_low, multiple, step


def controlled(prepared, primary):
    trace = primary.trace
    _, context = prepared.context
    targets = np.full(len(context), -1.)
    for i, row in enumerate(context):
        action = trace["action"][i]
        row.update({key: float(trace[key][i]) for key in FIELDS[1:]})
        if i and not action and trace["action"][i-1] > 0 and trace["decision"][i-1] != 1:
            row["cancel_buy"] = float(trace["opening_target"][i])
        if action or (i and context[i-1]["review"] and trace["opening_target"][i] > 0):
            targets[i] = trace["opening_target"][i]
            row["plan_reason"] = {ENTER: "entry", ADD: "add", EXIT: "exit",
                                  STOP: "stop", 0: "review"}[action]
    return single_asset.limited_program(prepared, targets, preserve_order=True)


def delayed(prepared, primary):
    if "opening_target" in primary.trace:
        return controlled(prepared, primary)
    program = prepared.primary_program
    if not program.params[0][3]:
        return None
    bars, indicators, _, vols = program.inputs
    trace = primary.trace
    if program.params[4] == 9:
        # Delayed runs inherit the original close checks, never recompute them.
        for i, row in enumerate(prepared.context[1]):
            row.update({name: float(trace[name][i]) for name in GUARD_FIELDS[:6]})
    frozen = np.column_stack([trace[k] for k in ("action", "quantity", "frozen_n")])
    extra = ("raw_order", "order_vol", "order_cap", "order_limited", *GUARD_FIELDS[6:])
    frozen = np.column_stack((frozen, *(trace.get(k, np.zeros(len(bars))) for k in extra)))
    frozen[trace["decision"] != 1] = 0
    shifted = np.vstack((np.zeros((1, 10)), frozen))
    return single_asset.replay(program, (bars, indicators, shifted, vols),
                               (np.zeros(4), np.zeros(10), np.zeros(6)))
