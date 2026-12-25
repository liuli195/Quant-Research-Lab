"""Single-instrument research mode. No portfolio redistribution."""
import numpy as np
from numba import njit

from scripts.research.local_quant_research import single_asset
from scripts.research.local_quant_research.single_asset import submit
from ._kernel import breakout_levels, turtle_n

ENTER, ADD, STOP, EXIT = 1, 2, -1, -2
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


def send(view, inputs, params, state, trace, orders):
    bars, indicators, frozen = inputs
    costs, multiple, step, fixed = params
    position, pending = state
    i = view.row
    if frozen.size:
        if (pending[0] == ENTER and position[0]) or (pending[0] == ADD and
                (not position[0] or position[0] >= 4)):
            trace[0][i] = 7
            trace[1][i], trace[2][i], trace[3][i] = pending
            pending[:] = 0.
    action, quantity, n = pending
    if not action:
        return
    if fixed and action == ENTER:
        quantity = view.cash / bars[i, 0]
    if action < 0:
        quantity = -view.positions[0]
        if not quantity:
            trace[0][i], trace[1][i] = 7, action
            pending[:] = 0.
            return
    trace[1][i], trace[2][i], trace[3][i] = action, quantity, n
    trace[11][i] = position[3]
    trace[0][i] = submit(view, bars, costs, orders, quantity)


def filled(event, inputs, params, state, trace, orders):
    position, pending = state
    if event.status != 1:
        trace[0][event.row] = 5
        return
    if event.side < 0:
        position[:] = 0.
    else:
        if not position[0]:
            position[1], position[2] = event.price, pending[2]
        position[0] += 1
        protection = event.price - params[1] * pending[2]
        position[3] = protection if params[3] else max(position[3], protection)
    pending[:] = 0.


def finish(view, inputs, params, state, trace, orders):
    bars, indicators, frozen = inputs
    position, pending = state
    i = view.row
    units, first_fill, first_n, stop = position
    trace[4][i], trace[5][i] = units, stop
    trace[9][i], trace[10][i] = first_fill, first_n
    if not frozen.size and pending[0] >= 0 and not bars[i, 1]:
        bar = indicators[i]
        equity = view.cash + view.positions[0] * bar[0]
        action, quantity, n = plan(bar, equity, units, first_fill, first_n, stop, params[2], params[3])
        pending[0], pending[1], pending[2] = action, quantity, n
    if frozen.size and pending[0] >= 0:
        # Record the very order the next open will consume, including paused buys.
        keep_paused_buy = bars[i, 1] and pending[0] > 0 and not frozen[i+1, 0]
        if not keep_paused_buy:
            pending[:] = frozen[i + 1]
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


def prepare(snapshot, config):
    group = config["gold_group"]
    if group not in ("G04", "G05", "G06"):
        raise ValueError("invalid turtle group")
    full, frame = single_asset.market(snapshot, config, *single_asset.instrument(config), "2025-12-31",
        ((.0001, 5, .0005), (.0002, 10, .0005), (.0001, 5, .001)))
    if any(key in config for key in ("risk", "costs", "signal", "research")):
        raise single_asset.StrategyEvidenceError("conflicting_turtle_config", group)
    traded = full.loc[~full.paused.astype(bool)]
    entry, low, multiple, step = entry_and_risk(group, config, traded)
    fixed = group == "G06"
    indicators = full.assign(n=turtle_n(traded), entry=entry, low_line=low,
                             lot=100. / full.share_units)
    values = indicators[["close", "n", "entry", "low_line", "paused", "lot"]].to_numpy(float)
    start = len(full) - len(frame)
    pending = np.zeros(3)
    if start and config["phase"] != "independent":
        pending[:] = plan(values[start-1], config["initial_cash"], 0., 0., 0., 0., step, fixed)
    return single_asset.prepare(frame, config, send, filled, finish,
                                (values[start:], np.empty((0, 3))), (multiple, step, fixed),
                                (np.zeros(4), pending), FIELDS, [{} for _ in frame.index])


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
    entry = levels.entry_high if group == "G04" else traded.close.rolling(100).mean()
    return entry, levels.exit_low, multiple, step


def delayed(prepared, primary):
    program = prepared.primary_program
    if not program.params[0][3]:
        return None
    bars, indicators, _ = program.inputs
    trace = primary.trace
    frozen = np.column_stack([trace[k] for k in ("action", "quantity", "frozen_n")])
    frozen[trace["decision"] != 1] = 0
    shifted = np.vstack((np.zeros((1, 3)), frozen))
    return single_asset.replay(program, (bars, indicators, shifted),
                               (np.zeros(4), np.zeros(3)))
