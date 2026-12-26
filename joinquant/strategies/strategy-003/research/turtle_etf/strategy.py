from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Mapping

from scripts.research.local_quant_research.contracts import (
    ExecutionBundle,
    ExecutionRun,
    OrderProgram,
    PreparedStrategy,
    ResultExtension,
    StrategyDescriptor,
)

from scripts.research.local_quant_research import single_asset
from . import _single
from ._attribution import build_turtle_attribution
from ._delayed import build_delayed_program
from ._kernel import prepare_turtle_strategy

if TYPE_CHECKING:
    from scripts.research.market_data.query import SnapshotView


@dataclass(frozen=True, slots=True)
class TurtleStrategyModule:
    descriptor: StrategyDescriptor

    def prepare(
        self,
        snapshot: SnapshotView,
        config: Mapping[str, object],
    ) -> PreparedStrategy:
        if "gold_group" in config:
            return _single.prepare(snapshot, config)
        return prepare_turtle_strategy(snapshot, config)

    def followup_program(
        self,
        prepared: PreparedStrategy,
        primary_run: ExecutionRun,
    ) -> OrderProgram | None:
        if prepared.primary_program.program_id == "single_asset":
            return _single.delayed(prepared, primary_run)
        return build_delayed_program(prepared, primary_run)

    def build_extensions(
        self,
        prepared: PreparedStrategy,
        execution: ExecutionBundle,
    ) -> tuple[ResultExtension, ...]:
        if prepared.primary_program.program_id == "single_asset":
            mode = prepared.primary_program.params[4]
            exclude = () if mode == 9 else _single.GUARD_FIELDS
            if not mode and "opening_target" not in execution.primary.trace:
                exclude += _single.RISK_FIELDS
            return single_asset.events(
                prepared, execution, "turtle_etf",
                exclude=exclude,
                prices=("first_fill", "first_n", "frozen_n", "stop", "signal_n", "protecting"),
                quantities=("quantity", "planned", "raw_order", "raw_signal", "actual_fill"),
            )
        return (build_turtle_attribution(prepared, execution),)


MODULE = TurtleStrategyModule(
    descriptor=StrategyDescriptor(
        strategy_id="strategy-003",
        contract_version="strategy-module/1",
        extension_names=("turtle_etf",),
        accounting={"lot_size": 100, "cash_sharing": True},
    )
)
