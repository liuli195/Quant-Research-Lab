"""多因子轮动。计算段来自第115次回测，信号只使用当日及以前的未复权数据。"""
import numpy as np
import pandas as pd
def resolve_ma_long_windows(params):
    ma_long_by_etf = params.get("MA_long_by_etf")
    if ma_long_by_etf is None:
        return [params["MA_long"]] * len(params["etf_pool"])
    return list(ma_long_by_etf)
def resolve_crowd_thresholds(params):
    n = len(params["etf_pool"])
    starts = params.get("CrowdStart_by_etf")
    starts = list(starts) if starts is not None else [params["CrowdStart"]] * n
    ends = params.get("CrowdEnd_by_etf")
    ends = list(ends) if ends is not None else [params["CrowdEnd"]] * n
    mins = params.get("MinCrowdPenalty_by_etf")
    mins = list(mins) if mins is not None else [params["MinCrowdPenalty"]] * n
    return list(zip(starts, ends, mins))
def resolve_crowd_ret_windows(params):
    n = len(params["etf_pool"])
    shorts = params.get("CrowdRetShort_by_etf")
    shorts = list(shorts) if shorts is not None else [params["CrowdRetShort"]] * n
    mids = params.get("CrowdRetMid_by_etf")
    mids = list(mids) if mids is not None else [params["CrowdRetMid"]] * n
    return list(zip(shorts, mids))
def compose_raw_weights(tilted_weights, trend_gates, crowd_penalties):
    n = len(tilted_weights)
    raw = np.zeros(n)
    for i in range(n):
        raw[i] = (
            tilted_weights[i]
            * trend_gates[i]
            * crowd_penalties[i]
        )
    return raw
def compute_history_count(params):
    requirements = [
        max(resolve_ma_long_windows(params)),
        max(params["MomShort"], params["MomMid"], params["MomLong"]) + 1,
        params["VolWindow"] + 1,
        params["RSRS_M"] + params["RSRS_N"] - 1,
        params["CrowdWindow"],
        params["PortfolioVolWindow"] + 1,
    ]
    return max(requirements) + params.get("history_buffer", 50)
def compute_trend_gates(prices, pool, params):
    close = prices['close']
    ma_windows = resolve_ma_long_windows(params)
    gates = np.zeros(len(pool))
    for i, etf in enumerate(pool):
        if etf not in close.columns:
            continue
        ma_window = ma_windows[i]
        series = close[etf].dropna()
        if len(series) < ma_window:
            continue
        ma = series.iloc[-ma_window:].mean()
        current_close = series.iloc[-1]
        if current_close > ma:
            gates[i] = 1.0
    return gates
def compute_momentum_scores(prices, pool, trend_gates, params):
    close = prices['close']
    n = len(pool)
    scores = np.zeros(n)
    windows = [params["MomShort"], params["MomMid"], params["MomLong"]]
    period_weights = [params["w20"], params["w60"], params["w120"]]
    active_indices = [i for i in range(n) if trend_gates[i] > 0]
    if not active_indices:
        return scores
    active_pool = [pool[i] for i in active_indices if pool[i] in close.columns]
    if not active_pool:
        return scores
    active_close = close[active_pool]
    if len(active_close) <= max(windows):
        return scores
    for j, w in enumerate(windows):
        if len(active_close) <= w:
            continue
        latest = active_close.iloc[-1]
        past = active_close.iloc[-(w + 1)]
        period_ret = latest / past - 1
        ranks = period_ret.rank(pct=True).fillna(0.0)
        for idx_pos, active_i in enumerate(active_indices):
            etf_code = pool[active_i]
            scores[active_i] += period_weights[j] * float(ranks.get(etf_code, 0.0))
    return scores
def select_topk(momentum_scores, trend_gates, params):
    n = len(momentum_scores)
    selected = [False] * n
    active = [(i, momentum_scores[i]) for i in range(n) if trend_gates[i] > 0]
    active.sort(key=lambda x: x[1], reverse=True)
    k = min(params["TopK"], len(active))
    for idx, _ in active[:k]:
        selected[idx] = True
    return selected
def compute_rp_weights(prices, pool, active_mask, params):
    close_ret = prices['close_ret']
    n = len(pool)
    vol_window = params["VolWindow"]
    annual_factor = params["annual_factor"]
    weights = np.zeros(n)
    active_indices = [i for i in range(n) if active_mask[i]]
    if not active_indices:
        return weights
    vols = np.zeros(n)
    for i in active_indices:
        etf = pool[i]
        if etf not in close_ret.columns:
            continue
        daily_ret = close_ret[etf].dropna().iloc[-vol_window:]
        if len(daily_ret) < 5:
            vols[i] = 1.0
        else:
            vols[i] = daily_ret.std() * np.sqrt(annual_factor)
            if vols[i] < 1e-8:
                vols[i] = 1e-8
    inverse_vols = np.zeros(n)
    for i in active_indices:
        if vols[i] > 0:
            inverse_vols[i] = 1.0 / vols[i]
    total_inv_vol = inverse_vols.sum()
    if total_inv_vol > 0:
        weights = inverse_vols / total_inv_vol
    return weights
def compute_rsrs_multipliers(prices, pool, params):
    rsrs_adj = compute_rsrs_adjusted_scores(prices, pool, params)
    full_cut = params["RSRS_NegativeFullCut"]
    n = len(pool)
    multipliers = np.ones(n)
    for i in range(n):
        raw_mult = 1.0 + rsrs_adj[i] / full_cut
        multipliers[i] = np.clip(raw_mult, params["RSRSMinMultiplier"], params["RSRSMaxMultiplier"])
    return multipliers
def compute_rsrs_adjusted_scores(prices, pool, params):
    high = prices['high']
    low = prices['low']
    n = len(pool)
    N = params["RSRS_N"]
    M = params["RSRS_M"]
    scores = np.zeros(n)
    for i, etf in enumerate(pool):
        if etf not in high.columns or etf not in low.columns:
            continue
        h = high[etf].dropna()
        l = low[etf].dropna()
        common_idx = h.index.intersection(l.index)
        h = h.loc[common_idx]
        l = l.loc[common_idx]
        min_len = M + N - 1
        if len(h) < min_len:
            continue
        h_roll = h.rolling(N)
        l_roll = l.rolling(N)
        cov_vals = h_roll.cov(l).dropna().values
        var_l_vals = l_roll.var().dropna().values
        var_h_vals = h_roll.var().dropna().values
        betas = cov_vals / var_l_vals
        r2s = cov_vals ** 2 / (var_h_vals * var_l_vals)
        bad = (
            (var_l_vals < 1e-10) | (var_h_vals < 1e-10)
            | (~np.isfinite(betas)) | (~np.isfinite(r2s))
        )
        betas[bad] = 1.0
        r2s[bad] = 0.0
        if len(betas) < M:
            continue
        beta_series = betas[-M:]
        mean_beta = np.mean(beta_series)
        std_beta = np.std(beta_series)
        if std_beta < 1e-10:
            rsrs_z = 0.0
        else:
            rsrs_z = (beta_series[-1] - mean_beta) / std_beta
        latest_r2 = r2s[-1]
        scores[i] = rsrs_z * latest_r2
    return scores
def compute_momentum_tilt_multipliers(momentum_scores, trend_gates, params):
    n = len(momentum_scores)
    tilts = np.zeros(n)
    active_indices = [i for i in range(n) if trend_gates[i] > 0]
    if not active_indices:
        return tilts
    active_scores = momentum_scores[active_indices]
    mean_score = np.mean(active_scores)
    strength = params["MomentumTiltStrength"]
    tilt_min = params["MomentumTiltMin"]
    tilt_max = params["MomentumTiltMax"]
    extreme_start = params["MomentumExtremeScoreStart"]
    extreme_cap = params["MomentumExtremeTiltCap"]
    for i in active_indices:
        edge = momentum_scores[i] - mean_score
        raw_tilt = 1.0 + strength * edge
        tilt = np.clip(raw_tilt, tilt_min, tilt_max)
        if extreme_start is not None and momentum_scores[i] >= extreme_start:
            tilt = min(tilt, extreme_cap)
        tilts[i] = tilt
    return tilts
def compute_rsrs_tilt_multipliers(prices, pool, trend_gates, params):
    rsrs_adj = compute_rsrs_adjusted_scores(prices, pool, params)
    n = len(pool)
    tilts = np.zeros(n)
    active_indices = [i for i in range(n) if trend_gates[i] > 0]
    if not active_indices:
        return tilts
    active_adj = rsrs_adj[active_indices]
    mean_adj = np.mean(active_adj)
    full_cut = params["RSRS_NegativeFullCut"]
    tilt_min = params["RSRSTiltMin"]
    tilt_max = params["RSRSTiltMax"]
    for i in active_indices:
        edge = rsrs_adj[i] - mean_adj
        raw_tilt = 1.0 + edge / full_cut
        tilts[i] = np.clip(raw_tilt, tilt_min, tilt_max)
    return tilts
def apply_relative_tilts(rp_weights, trend_gates, momentum_tilts, rsrs_tilts):
    n = len(rp_weights)
    tilted = np.zeros(n)
    active_indices = [i for i in range(n) if trend_gates[i] > 0 and rp_weights[i] > 0]
    if not active_indices:
        return tilted
    tilted_raw = np.zeros(n)
    for i in active_indices:
        tilted_raw[i] = rp_weights[i] * momentum_tilts[i] * rsrs_tilts[i]
    total_raw = tilted_raw[active_indices].sum()
    base_total = rp_weights[active_indices].sum()
    if total_raw <= 0 or base_total <= 0:
        return np.copy(rp_weights)
    for i in active_indices:
        tilted[i] = tilted_raw[i] / total_raw * base_total
    return tilted
def compute_crowd_penalties(prices, pool, params):
    close = prices['close']
    amount = prices['amount']
    n = len(pool)
    crowd_window = params["CrowdWindow"]
    thresholds = resolve_crowd_thresholds(params)
    ret_windows = resolve_crowd_ret_windows(params)
    penalties = np.ones(n)
    eligible_etfs = []
    for i, etf in enumerate(pool):
        if etf in close.columns and len(close[etf].dropna()) >= crowd_window:
            eligible_etfs.append(etf)
        else:
            penalties[i] = 1.0
    if not eligible_etfs:
        return penalties
    close_recent = close[eligible_etfs].iloc[-crowd_window:]
    ret_short_map = {}
    ret_mid_map = {}
    for i, etf in enumerate(pool):
        if etf not in eligible_etfs:
            continue
        short_w, mid_w = ret_windows[i]
        if short_w not in ret_short_map:
            ret_short_map[short_w] = close_recent / close_recent.shift(short_w) - 1
        if mid_w not in ret_mid_map:
            ret_mid_map[mid_w] = close_recent / close_recent.shift(mid_w) - 1
    eligible_amount_cols = [e for e in eligible_etfs if e in amount.columns]
    amt_ma20_df = None
    if eligible_amount_cols:
        amt_aligned = amount[eligible_amount_cols].loc[
            amount.index.intersection(close_recent.index)
        ]
        if len(amt_aligned) >= params["AmountMAWindow"]:
            amt_ma20_df = amt_aligned.rolling(params["AmountMAWindow"]).mean()
    ma20_df = close_recent.rolling(params["DeviationMAWindow"]).mean()
    deviation_df = close_recent / ma20_df - 1
    vol20_df = close_recent.ffill().pct_change().rolling(params["CrowdVolWindow"]).std() * np.sqrt(params["annual_factor"])
    for i, etf in enumerate(pool):
        if etf not in eligible_etfs:
            continue
        indicators = []
        short_w = ret_windows[i][0]
        col_short = ret_short_map[short_w][etf].dropna()
        indicators.append(percentile_rank(col_short.iloc[-1], col_short) if len(col_short) > 1 else 0.5)
        mid_w = ret_windows[i][1]
        col_mid = ret_mid_map[mid_w][etf].dropna()
        indicators.append(percentile_rank(col_mid.iloc[-1], col_mid) if len(col_mid) > 1 else 0.5)
        if amt_ma20_df is not None and etf in amt_ma20_df.columns:
            col_amt = amt_ma20_df[etf].dropna()
            indicators.append(percentile_rank(col_amt.iloc[-1], col_amt) if len(col_amt) > 1 else 0.5)
        else:
            indicators.append(0.5)
        col_dev = deviation_df[etf].dropna()
        indicators.append(percentile_rank(col_dev.iloc[-1], col_dev) if len(col_dev) > 1 else 0.5)
        col_vol = vol20_df[etf].dropna()
        indicators.append(percentile_rank(col_vol.iloc[-1], col_vol) if len(col_vol) > 1 else 0.5)
        crowd_score = np.mean(indicators)
        etf_start, etf_end, etf_min = thresholds[i]
        if crowd_score <= etf_start:
            penalty = 1.0
        elif crowd_score >= etf_end:
            penalty = etf_min
        else:
            penalty = 1.0 - (crowd_score - etf_start) / (etf_end - etf_start) * (1.0 - etf_min)
            penalty = max(etf_min, min(1.0, penalty))
        penalties[i] = penalty
    return penalties
def percentile_rank(value, series):
    if len(series) == 0:
        return 0.5
    ranked = (series < value).mean()
    return float(ranked)
def compute_portfolio_vol_scale_detail(prices, pool, raw_weights, params):
    close_ret = prices['close_ret']
    vol_window = params["PortfolioVolWindow"]
    target_vol = params["TargetVol"]
    annual_factor = params["annual_factor"]
    n = len(pool)
    active_indices = [i for i in range(n) if raw_weights[i] > 1e-8]
    if not active_indices:
        return 1.0, None
    returns_list = []
    for i in active_indices:
        etf = pool[i]
        if etf not in close_ret.columns:
            return 1.0, None
        ret = close_ret[etf].dropna().iloc[-vol_window:]
        if len(ret) < vol_window:
            return 1.0, None
        returns_list.append(ret.values)
    if not returns_list:
        return 1.0, None
    ret_matrix = np.column_stack(returns_list)
    cov_daily = np.atleast_2d(np.cov(ret_matrix, rowvar=False))
    cov_annual = cov_daily * annual_factor
    active_weights = np.array([raw_weights[i] for i in active_indices])
    portfolio_var = active_weights @ cov_annual @ active_weights
    portfolio_vol = np.sqrt(max(portfolio_var, 0))
    vol_ratio = float(portfolio_vol / target_vol)
    if portfolio_vol <= target_vol or portfolio_vol < 1e-8:
        return 1.0, vol_ratio
    scale = target_vol / portfolio_vol
    return min(scale, params["MaxPortfolioVolScale"]), vol_ratio
def compute_portfolio_vol_scale(prices, pool, raw_weights, params):
    scale, _vol_ratio = compute_portfolio_vol_scale_detail(prices, pool, raw_weights, params)
    return scale
def compute_portfolio_vol_asset_scales(prices, pool, raw_weights, params):
    base_scale, vol_ratio = compute_portfolio_vol_scale_detail(prices, pool, raw_weights, params)
    asset_scales = np.full(len(pool), base_scale)
    mode = params["PortfolioVolReliefMode"]
    meta = {
        "mode": mode,
        "vol_ratio": vol_ratio,
        "base_scale": base_scale,
        "relief_asset": None,
        "relief_weight": 0.0,
        "reason": "baseline",
    }
    if mode == "fixed_gold":
        return apply_fixed_gold_vol_relief(pool, raw_weights, asset_scales, meta, params)
    if mode == "dyn_marginal":
        return apply_dynamic_marginal_vol_relief(prices, pool, raw_weights, asset_scales, meta, params)
    return asset_scales, meta
def apply_fixed_gold_vol_relief(pool, raw_weights, asset_scales, meta, params):
    gold_code = "518880.XSHG"
    vol_ratio = meta["vol_ratio"]
    base_scale = meta["base_scale"]
    if vol_ratio is None or vol_ratio <= 1.0:
        meta["reason"] = "vol_not_above_target"
        return asset_scales, meta
    if vol_ratio > params["GoldVolReliefMaxRatio"]:
        meta["reason"] = "ratio_too_high"
        return asset_scales, meta
    if gold_code not in pool:
        meta["reason"] = "gold_not_in_pool"
        return asset_scales, meta
    gold_idx = pool.index(gold_code)
    if raw_weights[gold_idx] <= 1e-8:
        meta["reason"] = "gold_not_active"
        return asset_scales, meta
    new_scale = min(1.0, base_scale + (1.0 - base_scale) * params["GoldVolReliefFraction"])
    asset_scales[gold_idx] = new_scale
    meta["relief_asset"] = gold_code
    meta["relief_weight"] = float(raw_weights[gold_idx] * (new_scale - base_scale))
    meta["reason"] = "fixed_gold"
    return asset_scales, meta
def apply_dynamic_marginal_vol_relief(prices, pool, raw_weights, asset_scales, meta, params):
    vol_ratio = meta["vol_ratio"]
    base_scale = meta["base_scale"]
    if vol_ratio is None or vol_ratio <= 1.0:
        meta["reason"] = "vol_not_above_target"
        return asset_scales, meta
    if vol_ratio > params["DynamicVolReliefMaxRatio"]:
        meta["reason"] = "ratio_too_high"
        return asset_scales, meta
    selected_idx, reason = select_dynamic_marginal_relief_asset(
        prices, pool, raw_weights, params
    )
    if selected_idx is None:
        meta["reason"] = reason
        return asset_scales, meta
    new_scale = min(1.0, base_scale + (1.0 - base_scale) * params["DynamicVolReliefFraction"])
    asset_scales[selected_idx] = new_scale
    meta["relief_asset"] = pool[selected_idx]
    meta["relief_weight"] = float(raw_weights[selected_idx] * (new_scale - base_scale))
    meta["reason"] = "selected_low_marginal_risk"
    return asset_scales, meta
def select_dynamic_marginal_relief_asset(prices, pool, raw_weights, params):
    active_indices = [i for i, weight in enumerate(raw_weights) if weight > 1e-8]
    if not active_indices:
        return None, "no_active_asset"
    close_ret = prices.get("close_ret")
    if close_ret is None:
        return None, "insufficient_cov_data"
    active_codes = [pool[i] for i in active_indices]
    for code in active_codes:
        if code not in close_ret.columns:
            return None, "insufficient_cov_data"
    cov_window = params["DynamicVolReliefCovWindow"]
    active_returns = close_ret[active_codes].dropna().iloc[-cov_window:]
    if len(active_returns) < cov_window:
        return None, "insufficient_cov_data"
    momentum_window = params["DynamicVolReliefMomentumWindow"]
    positive_candidates = []
    for active_pos, code in enumerate(active_codes):
        momentum_ret = close_ret[code].dropna().iloc[-momentum_window:]
        if len(momentum_ret) < momentum_window:
            continue
        momentum = float(np.prod(1.0 + momentum_ret.values) - 1.0)
        if momentum >= 0.0:
            positive_candidates.append(active_pos)
    if not positive_candidates:
        return None, "no_positive_momentum_asset"
    cov_daily = np.atleast_2d(np.cov(active_returns.values, rowvar=False))
    cov_annual = cov_daily * params["annual_factor"]
    active_weights = np.array([raw_weights[i] for i in active_indices])
    marginal_scores = cov_annual @ active_weights
    best_active_pos = min(
        positive_candidates,
        key=lambda active_pos: marginal_scores[active_pos],
    )
    return active_indices[best_active_pos], "selected_low_marginal_risk"
def apply_weight_constraints(final_weights, params):
    max_w = params["MaxWeight"]
    min_w = params["MinWeight"]
    max_total = params["MaxTotalWeight"]
    n = len(final_weights)
    result = np.copy(final_weights)
    for i in range(n):
        if result[i] > max_w:
            result[i] = max_w
        if result[i] < min_w:
            result[i] = 0.0
    total = result.sum()
    if total > max_total:
        result = result * max_total / total
    return result

def signal(prices, params):
    pool = params["etf_pool"]
    trend_gates = compute_trend_gates(prices, pool, params)
    active_mask = [gate > 0 for gate in trend_gates]
    rp_weights = compute_rp_weights(prices, pool, active_mask, params)
    momentum_scores = compute_momentum_scores(prices, pool, trend_gates, params)
    momentum_tilts = compute_momentum_tilt_multipliers(momentum_scores, trend_gates, params)
    rsrs_tilts = compute_rsrs_tilt_multipliers(prices, pool, trend_gates, params)
    tilted_weights = apply_relative_tilts(rp_weights, trend_gates, momentum_tilts, rsrs_tilts)
    crowd_penalties = compute_crowd_penalties(prices, pool, params)
    raw_weights = compose_raw_weights(tilted_weights, trend_gates, crowd_penalties)
    portfolio_vol_asset_scales, portfolio_vol_meta = compute_portfolio_vol_asset_scales(
        prices, pool, raw_weights, params
    )
    portfolio_vol_scale = portfolio_vol_meta["base_scale"]
    final_weights = raw_weights * portfolio_vol_asset_scales
    final_weights_before_constraints = np.copy(final_weights)
    final_weights = apply_weight_constraints(final_weights, params)
    return dict(
        trend_gates=trend_gates,
        rp_weights=rp_weights,
        momentum_scores=momentum_scores,
        momentum_tilts=momentum_tilts,
        rsrs_tilts=rsrs_tilts,
        tilted_weights=tilted_weights,
        crowd_penalties=crowd_penalties,
        raw_weights=raw_weights,
        portfolio_vol_scale=portfolio_vol_scale,
        portfolio_vol_relief_mode=portfolio_vol_meta["mode"],
        portfolio_vol_ratio=portfolio_vol_meta["vol_ratio"],
        portfolio_vol_base_scale=portfolio_vol_meta["base_scale"],
        portfolio_vol_asset_scales=portfolio_vol_asset_scales,
        portfolio_vol_relief_asset=portfolio_vol_meta["relief_asset"],
        portfolio_vol_relief_weight=portfolio_vol_meta["relief_weight"],
        portfolio_vol_relief_reason=portfolio_vol_meta["reason"],
        final_weights_before_constraints=final_weights_before_constraints,
        final_weights=final_weights,
    )

import json

import pyarrow as pa

from scripts.research.local_quant_research.contracts import (
    LedgerInput, OrderBuffer, OrderProgram, PreparedStrategy, StrategyDescriptor,
)
from scripts.research.result_contract import ResultExtension


def history(frames, day, params):
    count = compute_history_count(params)
    window = {k: v.loc[:day].tail(count) for k, v in frames.items()}
    prices = {key: pd.DataFrame({k: v[field] for k, v in window.items()})
              for key, field in zip(("close", "high", "low", "amount"),
                                    ("close", "high", "low", "money"))}
    prices["close_ret"] = prices["close"].ffill().pct_change()
    return prices


from scripts.research.local_quant_research.target_orders import prepare_orders, check_fill


def weekly(dates):
    weeks = dates.to_period("W-FRI")
    return np.flatnonzero(~weeks.duplicated(keep="last"))


from scripts.research.local_quant_research import single_asset
from scripts.research.local_quant_research.single_asset import submit


def place_target(view, inputs, params, state, trace, orders):
    bars, targets = inputs
    costs, threshold, hold = params
    decision, requested = trace[:2]
    pending, = state
    i = view.row
    if not np.isnan(targets[i]):
        pending[0] = np.nan if targets[i] < 0 else targets[i]
    weight = pending[0]
    if np.isnan(weight):
        return
    requested[i] = weight
    held = view.positions[0]
    opening = bars[i, 0]
    equity = view.cash + held * opening
    if ((hold and weight > 0 and held > 0) or (weight == 0 and held == 0)
            or abs(weight - held * opening / equity) < threshold):
        if len(trace) > 2:
            trace[2][i] = held * opening / equity
        decision[i] = 6
        pending[0] = np.nan
        return
    decision[i] = submit(view, bars, costs, orders, int(equity * weight / opening) - held)
    if decision[i] == 4 and weight > 0 and held > 0:
        pending[0] = np.nan


def target_filled(event, inputs, params, state, trace, orders):
    if event.status == 1:
        state[0][0] = np.nan
    else:
        trace[0][event.row] = 5


def single_target(group, series, params, evidence):
    close = series.close
    if group in ("G01", "G12", "G13"):
        prices = history({params["etf_pool"][0]: series}, series.index[-1], params)
        result = signal(prices, params)
        windows = {"trend": params["MA_long_by_etf"][0], "momentum": params["MomLong"]+1,
                   "crowd": params["CrowdWindow"], "risk": params["PortfolioVolWindow"]+1,
                   "rsrs": params["RSRS_N"] + params["RSRS_M"] - 1}
        evidence.update(single_rank_neutral=True, history_days=len(close),
                        short_windows=[k for k, n in windows.items() if len(close) < n],
                        trend_days=windows["trend"], crowd_start=params["CrowdStart_by_etf"][0],
                        raw_weight=float(result["raw_weights"][0]),
                        risk_scale=float(result["portfolio_vol_asset_scales"][0]))
        if group != "G01":
            evidence.update(risk_scale=1.)
            return float(apply_weight_constraints(result["raw_weights"].copy(), params)[0])
        return float(result["final_weights"][0])
    if len(close) < 100:
        return None
    if close.iloc[-1] <= close.iloc[-100:].mean():
        return 0.
    if group == "G03" and any(close.iloc[-1] <= close.iloc[-n:].mean() for n in (20, 40)):
        return None
    return 1.


def prepare_single(snapshot, config):
    group = config["gold_group"]
    if group not in ("G00", "G01", "G02", "G03", "G10", "G12", "G13"):
        raise ValueError("invalid rotation group")
    symbol, category = single_asset.instrument(config)
    full, frame = single_asset.market(snapshot, config, symbol, category, "2025-12-31",
        ((.0001, 5, .0005), (.0002, 10, .0005), (.0001, 5, .001)))
    params = dict(config["parameters"])
    if group in ("G01", "G12", "G13"):
        if (params["ExecutionTimingMode"] != "weekend-close-signal-next-open"
                or params["fq_mode"] is not None or params["use_real_price"]):
            raise ValueError("unsupported execution conditions")
        index = params["etf_pool"].index(symbol)
        for key, value in list(params.items()):
            if key.endswith("_by_etf") and value is not None:
                params[key] = [value[index]]
        params.update(etf_pool=[symbol], MaxWeight=1., MaxTotalWeight=1.)
    delay = config["execution"]["additional_delay_days"]
    offset = len(full) - len(frame)
    targets = np.full(len(frame), np.nan)
    context = [dict(signal=None, due=None) for _ in frame.index]
    if group in ("G10", "G12", "G13"):
        single_asset.weekly_limits(full, frame, config, context)
    if group == "G10":
        weights = [1. if i == 0 or context[i-1]["review"] else -1. for i in range(len(frame))]
        targets[0] = 1.
    elif group == "G00":
        targets[0] = 1.
    else:
        days = full.index
        if not config.get("next_session"):
            raise single_asset.StrategyEvidenceError("missing_next_session", "next session")
        next_day = pd.Timestamp(config["next_session"])
        if next_day <= days[-1]:
            raise ValueError("invalid next session")
        weeks = days.append(pd.DatetimeIndex([next_day])).to_period("W-FRI")
        tradable = full.loc[~full.paused.astype(bool)]
        first = offset if config["phase"] == "independent" else max(0, offset - 1)
        for i in range(first, len(full)):
            if weeks[i] == weeks[i + 1] or full.paused.iloc[i]:
                continue
            evidence = {}
            target = single_target(group, tradable.loc[:days[i]], params, evidence)
            if i >= offset:
                context[i-offset]["signal"] = target
                context[i-offset]["calculation"] = evidence
            scheduled = i + 1 - offset
            if scheduled < len(frame):
                targets[scheduled] = -1. if target is None else target
            due = scheduled + delay
            if due < len(frame):
                context[due]["basis"] = evidence
                context[due]["due"] = str(days[i].date())
    rotation = group in ("G01", "G12", "G13")
    threshold = params["RebalanceThreshold"] if rotation else 0.
    if group == "G13":
        context[0]["limit_rotation"] = True
    fields = ("decision", "requested") + (("unchanged",) if group == "G13" else ())
    prepared = single_asset.prepare(frame, config, place_target, target_filled, None,
                                (targets,), (threshold, not rotation),
                                (np.array([np.nan]),), fields, context)
    if group == "G10":
        for row, target in zip(context, weights):
            row["limit_target"] = target
    return prepared


class Rotation:
    descriptor = StrategyDescriptor("strategy-001", "1", ("rotation",), {"frequency": "1d"})

    def prepare(self, snapshot, config):
        if "gold_group" in config:
            return prepare_single(snapshot, config)
        params = config["parameters"]
        pool = tuple(params["etf_pool"])
        if (params["ExecutionTimingMode"] != "weekend-close-signal-next-open"
                or params["fq_mode"] is not None or params["use_real_price"]
                or config["frequency"] != "day" or config["initial_cash"] <= 0):
            raise ValueError("unsupported execution conditions")
        frame = pd.DataFrame([dict(r) for r in snapshot.rows if r["security"] in pool])
        frame["date"] = pd.to_datetime(frame.date)
        frames = {k: frame[(frame.security == k) & ~frame.paused].set_index("date").sort_index()
                  for k in pool}
        def matrix(field):
            return frame.pivot(index="date", columns="security", values=field).loc[
                config["start_date"]:config["end_date"], list(pool)]
        raw = matrix("open")
        dates = raw.index
        if raw.isna().any().any() or not len(dates):
            raise ValueError("market coverage gap")
        opens = raw.to_numpy(float, copy=True)
        close = matrix("close").to_numpy(float, copy=True)
        # Only the historical execution/valuation unit, never the signal prices.
        rule = config["quote_unit"]
        action, = [a for a in snapshot.corporate_actions if a["source_event_id"] == rule["event"]]
        if (action["security"] != rule["security"] or action["split_ratio"] != rule["ratio"]
                or str(action["announcement_date"]) != rule["boundary"]):
            raise ValueError("unverified split")
        for prices in (opens, close):
            sel = dates < rule["boundary"], pool.index(rule["security"])
            prices[sel] = np.floor_divide(np.rint(prices[sel] * 1000), rule["ratio"]) / 1000
        plans = {}
        targets = np.full_like(close, np.nan)
        for i in weekly(dates):
            prices = history(frames, dates[i], params)
            plans[i] = signal(prices, params)
            if i + 1 < len(dates):
                targets[i+1] = plans[i]["final_weights"]
        n = len(pool)
        orders = OrderBuffer(*(np.zeros(n, dtype=dtype) for dtype in
                               (bool, int, float, float, float, float, bool, int)))
        trace = {k: np.zeros_like(close) for k in ("decision", "current", "values")}
        program = OrderProgram("rotation", prepare_orders, check_fill, None,
            (targets, opens, matrix("paused").to_numpy(bool)),
            (params["RebalanceThreshold"], config["commission"]), (), trace, orders)
        ledger = LedgerInput(dates.to_numpy(), pool, close, config["initial_cash"],
                             np.zeros(n, dtype=int), True, "1D")
        return PreparedStrategy(ledger, program, (dates, plans))

    def followup_program(self, prepared, primary_run):
        program = prepared.primary_program
        if program.program_id == "single_asset" and prepared.context[1][0].get("limit_rotation"):
            trace = primary_run.trace
            targets = np.full(len(trace["requested"]), -1.)
            previous = 0.
            for i, row in enumerate(prepared.context[1]):
                if trace["decision"][i]:
                    raw = trace["requested"][i]
                    if trace["decision"][i] != 6 and raw != previous:
                        row["plan_reason"] = "rebalance" if raw else "exit"
                        previous = raw
                    targets[i] = trace["unchanged"][i] if trace["decision"][i] == 6 else previous
            return single_asset.limited_program(prepared, targets)
        if program.program_id == "single_asset" and "limit_target" in prepared.context[1][0]:
            return single_asset.limited_program(prepared, [x["limit_target"] for x in prepared.context[1]])
        if program.program_id == "single_asset" and program.params[0][3]:
            bars, frozen = program.inputs
            return single_asset.replay(program, (bars, np.r_[np.nan, frozen[:-1]]),
                                       (np.array([np.nan]),))
        return None

    def build_extensions(self, prepared, execution):
        if prepared.primary_program.program_id == "single_asset":
            return single_asset.events(prepared, execution, "rotation", quantities=("actual_fill",))
        dates, plans = prepared.context
        trace = execution.final.trace
        values = execution.final.ledger.value["total_value"]
        rows = []
        def add(i, event, **details):
            suffix = "T15:30:00" if event in ("rebalance_signals", "weekend_close_plan_cached") else "T09:30:00"
            rows.append(dict(event_id=str(len(rows)), time=str(dates[i].date()) + suffix,
                security=details.get("etf", ""), reason_code=details.get("action", ""),
                event_type=event, details_json=json.dumps(details, allow_nan=False,
                    default=lambda x: x.tolist())))
        actions = ("", "skip_zero_target_zero_position", "skip_threshold", "skip_paused",
                   "no_order", "order_sent")
        for i, plan in plans.items():
            day = str(dates[i].date())
            weights = plan["final_weights"]
            add(i, "rebalance_signals", asof_date=day, **plan)
            add(i, "weekend_close_plan_cached", signal_date=day, target_weights=weights,
                target_values=weights * values[i], plan_cached=True)
            if i+1 < len(dates):
                add(i+1, "weekend_close_execute", signal_date=day, final_weights=weights,
                    execution_order_called=True)
                for j, symbol in enumerate(prepared.ledger_input.symbols):
                    add(i+1, "rebalance_order", etf=symbol, action=actions[int(trace["decision"][i+1,j])],
                        current_weight=trace["current"][i+1,j], target_weight=weights[j],
                        target_value=trace["values"][i+1,j])
        return (ResultExtension("rotation", "rotation/1", pa.Table.from_pylist(rows),
                                ("event_id",), {}),)


MODULE = Rotation()
