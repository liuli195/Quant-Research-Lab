"""Actions for portfolios using raw execution prices and a single shared ledger."""

import numpy as np
import pandas as pd
from numba import njit

from scripts.research.market_data.contracts import ALLOCATION_STOCK
from scripts.research.market_data.economic_returns import derive_continuous_prices
from .contracts import StrategyEvidenceError


def fund_prices(snapshot, symbols, days, start, *, stocks=(ALLOCATION_STOCK,), ex_adjustment=None):
    prices = pd.DataFrame([dict(r) for r in snapshot.rows]).sort_values("date")
    prices.date = prices.date.astype(str)
    units = np.ones((len(days), len(symbols)))
    continuous, claims = [], []
    for j, symbol in enumerate(symbols):
        frame = prices[prices.security == symbol].reset_index(drop=True)
        if frame.date.tolist() != days:
            raise StrategyEvidenceError(
                "calendar", f"{symbol} missing or repeated market day"
            )
        if symbol in stocks:
            invalid = ((frame.low_limit <= 0) | (frame.high_limit <= frame.low_limit)
                       | (frame.open <= 0) | (frame.close <= 0)
                       | frame[["open", "close", "high_limit", "low_limit", "paused"]].isna().any(axis=1))
            if invalid.any():
                raise StrategyEvidenceError("prices", f"{symbol} {frame.date[invalid].iloc[0]} invalid limits or price")
        events = [r for r in snapshot.corporate_actions if r["security"] == symbol]
        try:
            result = derive_continuous_prices(
                frame, security=symbol, corporate_actions=events
            )
        except ValueError as exc:
            raise StrategyEvidenceError("action_mismatch", str(exc)) from exc
        continuous.append(result.frame.close.to_numpy())
        seen = set()
        for event in result.applications:
            day = event.application_date
            i = days.index(day)
            label = f"{symbol} {day}"
            if (
                day in seen
                or event.announcement_date > day
                or not event.price_basis_changed
            ):
                raise StrategyEvidenceError("invalid_action", label)
            seen.add(day)
            prior = frame.close.iloc[i - 1]
            if symbol in stocks and event.event_type != "cash_dividend":
                raise StrategyEvidenceError("unsupported stock action", label)
            if event.event_type == "split":
                ratio = event.split_ratio
                if ratio not in (2.0, 5.0):
                    raise StrategyEvidenceError("unsupported_split", label)
                units[i:, j] *= ratio
                expected = prior / ratio
            else:
                deduction = (ex_adjustment(event, prior, frame.iloc[i]) if ex_adjustment
                             else event.cash_per_share)
                expected = prior - deduction
                (raw,) = [
                    r for r in events if r["source_event_id"] == event.source_event_id
                ]
                rec, pay = raw["record_date"], raw["pay_date"]
                if (
                    not rec
                    or not pay
                    or not (rec < day <= pay and (day < pay or symbol in stocks))
                    or rec not in days
                    or event.announcement_date > rec
                    or (pay <= days[-1] and pay not in days)
                ):
                    raise StrategyEvidenceError("dividend_dates", label)
                if rec >= days[start]:
                    claims.append(
                        (
                            j,
                            days.index(rec) - start,
                            i - start,
                            days.index(pay) - start if pay in days else len(days),
                            event.cash_per_share,
                        )
                    )
            # 512890 resumed with a published reference, not the last traded
            # close divided by two. Keep the exact source identity, both quotes
            # and the exchange-confirmed split. Never infer extra cash or units.
            # SSE disclosure: 2021-10-25/512890_20211025_1_lJ5GeyLb.pdf
            if (
                symbol == "512890.XSHG"
                and day == "2021-10-25"
                and event.effective_date == "2021-10-22"
                and event.split_ratio == 2
                and event.source_event_id == "FUND_DIVIDEND:76583"
                and event.source_record_sha256
                == "37f8d996789ad7083e43f80415ee3f41c922fa7880ddbbe96f3d40ad6464e88d"
                and frame.paused.iloc[i - 1]
                and prior == 1.639
            ):
                expected = 0.801
            tick = 0.01 if symbol in stocks else 0.001
            if abs(expected - frame.pre_close.iloc[i]) > tick / 2 + 1e-8:
                raise StrategyEvidenceError("price_basis", label)

    def panel(field):
        return (
            prices.pivot(index="date", columns="security", values=field)
            .loc[days, list(symbols)]
            .to_numpy()
        )

    if set(prices.security) != set(symbols):
        raise StrategyEvidenceError("pool", "unexpected snapshot securities")
    bars = np.stack(
        [panel(k) for k in ("open", "close", "paused", "high_limit", "low_limit")],
        axis=2,
    )
    if not np.isfinite(bars).all() or (bars[:, :, :2] <= 0).any():
        raise StrategyEvidenceError("prices", "invalid fund prices")
    return (
        bars,
        np.column_stack(continuous),
        units[start:],
        np.asarray(claims).reshape(-1, 5),
    )


@njit
def lock_rights(view, inputs, params, state, trace, orders):
    # Registration uses actual post-fill shares, including any preceding split.
    for k, claim in enumerate(inputs[3]):
        if view.row == claim[1]:
            j = int(claim[0])
            state[0][k] = view.positions[j] * inputs[1][view.row, j] * claim[4]


@njit
def settle(view, claims, rights, count, orders):
    # A claim is a non-tradable column valued at par. On ex day the framework
    # credits the full acquisition cost, so cash does not move. Redeem after
    # market orders on pay day. Neither posting is an ETF trade or commission.
    enabled, side, size, price, fees, lot, partial, priority = orders
    outstanding = 0.0
    for k, claim in enumerate(claims):
        col = count + k
        if claim[2] == claim[3]:
            # A zero-valued settlement entry credits cash after market orders.
            # Notional 1 offsets the posting itself. Only the dividend is cash.
            if rights[k] and view.row == claim[3]:
                enabled[col], side[col], size[col] = True, 1, 1.0
                price[col], fees[col] = 1.0, -1.0 - rights[k]
                lot[col], priority[col] = np.nan, 2
                outstanding += rights[k]
            continue
        outstanding += view.positions[col]
        if not rights[k] or view.row != claim[2] and view.row != claim[3]:
            continue
        opening = view.row == claim[2]
        enabled[col] = True
        side[col] = 1 if opening else -1
        size[col] = rights[k]
        price[col] = 1.0
        fees[col] = -rights[k] if opening else 0.0
        lot[col] = np.nan
        priority[col] = -1 if opening else 2
        if opening:
            outstanding += rights[k]
    return outstanding
