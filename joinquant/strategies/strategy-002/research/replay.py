"""Replay archived targets only. No signal generation or strategy evaluation."""
import json
from pathlib import Path

import numpy as np
import pandas as pd

from scripts.research.local_quant_research.contracts import (
    LedgerInput, OrderBuffer, OrderProgram, PreparedStrategy, StrategyDescriptor,
)
from scripts.research.local_quant_research.target_orders import prepare_orders, check_fill


class TargetReplay:
    descriptor = StrategyDescriptor("strategy-002", "1", (), {"frequency": "1d"})

    def prepare(self, snapshot, config):
        pool = tuple(asset["security"] for asset in config["universe"])
        archive = Path(__file__).resolve().parents[1] / "backtests/12/data"
        path, = archive.glob("attribution_log-*.parquet")
        if path.relative_to(Path(__file__).resolve().parents[4]).as_posix() != config["parameters"]["source"]:
            raise ValueError("unexpected replay input")
        source = pd.read_parquet(path)
        start, end = config["start_date"], config["end_date"]
        log = source[source.current_dt.str[:10].between(start, end)]
        days = log.loc[log.event == "rebalance_signals", "current_dt"].str[:10]
        data = pd.DataFrame([dict(x) for x in snapshot.rows if x["security"] in pool
                             and start <= str(x["date"]) <= end])
        data["date"] = data.date.astype(str)
        def prices(field):
            frame = data.pivot(index="date", columns="security", values=field).loc[:, list(pool)]
            if list(frame.index) != list(days) or frame.isna().any().any() or days.empty:
                raise ValueError("historical signal and market coverage differ")
            return frame.to_numpy(copy=True)

        close = prices("close").astype(float)
        targets = np.full_like(close, np.nan)
        triggers = log.loc[log.event == "rebalance_trigger", "current_dt"]
        if list(triggers) != [start + "T09:30:00"]:
            raise ValueError("expected a single opening rebalance")
        signal, = log[(log.event == "rebalance_signals") &
                      (log.current_dt == triggers.iloc[0])].itertuples()
        if tuple(json.loads(signal.pool)) != pool or signal.asof_date >= start:
            raise ValueError("invalid archived decision")
        weights = np.asarray(json.loads(signal.final_weights), dtype=float)
        if (weights.shape != (len(pool),) or not np.isfinite(weights).all()
                or (weights < 0).any() or weights.sum() > 1):
            raise ValueError("invalid target weights")
        targets[0] = weights
        n = len(pool)
        orders = OrderBuffer(*(np.zeros(n, dtype=dtype) for dtype in
                               (bool, int, float, float, float, float, bool, int)))
        trace = {k: np.zeros_like(close) for k in ("decision", "current", "values")}
        program = OrderProgram("replay", prepare_orders, check_fill, None,
            (targets, prices("open").astype(float), prices("paused").astype(bool)),
            (0., config["commission"]), (), trace, orders)
        ledger = LedgerInput(pd.to_datetime(days).to_numpy(), pool, close,
                             config["initial_cash"], np.zeros(n, dtype=int), True, "1D")
        return PreparedStrategy(ledger, program, None)

    def followup_program(self, prepared, primary_run):
        return None

    def build_extensions(self, prepared, execution):
        return ()


MODULE = TargetReplay()
