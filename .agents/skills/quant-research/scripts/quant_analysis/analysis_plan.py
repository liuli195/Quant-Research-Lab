from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from scripts.research.parameters import _sha256, expand_rows


SCHEMA_PATH = Path(__file__).with_name("schemas") / "analysis-plan.schema.json"


class AnalysisPlanError(ValueError):
    """Raised when an analysis plan cannot be safely and deterministically expanded."""


def _load_json(path: Path, *, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AnalysisPlanError(f"cannot read {label}: {path}") from exc
    if not isinstance(value, dict):
        raise AnalysisPlanError(f"{label} must be a JSON object")
    return value


def _resolve_plan_path(repo_root: Path, path: str | Path) -> Path:
    candidate = Path(path)
    return (
        candidate.resolve()
        if candidate.is_absolute()
        else (repo_root / candidate).resolve()
    )


def _resolve_plan_file(plan_root: Path, value: object, *, label: str) -> Path:
    if not isinstance(value, str) or not value:
        raise AnalysisPlanError(f"{label} must be a plan-relative path")
    candidate = Path(value)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise AnalysisPlanError(f"{label} must stay inside the analysis plan bundle")
    resolved = (plan_root / candidate).resolve()
    try:
        resolved.relative_to(plan_root)
    except ValueError as exc:
        raise AnalysisPlanError(f"{label} must stay inside the analysis plan bundle") from exc
    if not resolved.is_file():
        raise AnalysisPlanError(f"{label} does not exist: {value}")
    return resolved


def _validate_plan(document: dict[str, Any]) -> None:
    schema = _load_json(SCHEMA_PATH, label="analysis plan schema")
    errors = sorted(
        Draft202012Validator(schema).iter_errors(document),
        key=lambda error: tuple(str(part) for part in error.absolute_path),
    )
    if errors:
        paths = [
            ".".join(str(part) for part in error.absolute_path) or "$"
            for error in errors
        ]
        raise AnalysisPlanError(f"analysis plan schema validation failed at {paths}")


SINGLE_BASE = dict(commission=.0001, minimum_fee=5, one_way_slippage=.0005,
                   execution={"additional_delay_days": 0})


def single_cost_changes():
    base = SINGLE_BASE
    return [
        {"commission": base["commission"] * 2, "minimum_fee": base["minimum_fee"] * 2},
        {"one_way_slippage": base["one_way_slippage"] * 2},
        {"execution": {"additional_delay_days": 1}},
    ]


def single_asset_checks(base, scenarios):
    """Validate one controlled change per comparison. Partial plans are diagnostic only."""
    group = base["gold_group"]
    if group not in ("G00", "G01", "G02", "G03", "G04", "G05", "G06", "G07", "G08", "G09", "G10", "G11", "G12", "G13"):
        raise AnalysisPlanError("unknown group")
    if any(base[k] != v for k, v in SINGLE_BASE.items()):
        raise AnalysisPlanError("invalid single asset baseline costs")
    costs = single_cost_changes()
    if group in ("G10", "G12", "G13") and (
            base.get("phase") != "experiment" or base.get("initial_cash") != 1000000
            or base["end_date"] > "2025-12-31" or base.get("project_id") != "strategy-001"):
        raise AnalysisPlanError("invalid controlled rotation")
    if group in ("G07", "G08", "G09", "G11") and (
            base.get("turtle") != dict(entry_days=55, exit_days=20, add_n=.5, stop_n=2)
            or base.get("phase") != "experiment" or base.get("initial_cash") != 1000000
            or base["end_date"] > "2025-12-31" or base.get("project_id") != "strategy-003"):
        raise AnalysisPlanError("invalid managed baseline")
    parameters = []
    if group in ("G04", "G05"):
        if base["turtle"] != dict(entry_days=55, exit_days=20, add_n=.5, stop_n=2):
            raise AnalysisPlanError("invalid turtle baseline")
        axes = dict(exit_days=(15, 25), stop_n=(1.5, 2.5), add_n=(.4, .6))
        if group == "G04":
            axes["entry_days"] = (50, 60)
        parameters = [{"turtle": {key: value}} for key, pair in axes.items() for value in pair]
    if group == "G06":
        if base.get("stop_n") != 2 or "turtle" in base:
            raise AnalysisPlanError("invalid fixed stop baseline")
        parameters = [{"stop_n": value} for value in (1.5, 2.5)]
    if scenarios[0]["dimension"] != "baseline":
        raise AnalysisPlanError("expected baseline dimension")
    for row in scenarios[1:]:
        allowed = {"cost_execution": costs, "parameter": parameters}.get(row["dimension"], [])
        if row["overrides"] not in allowed:
            raise AnalysisPlanError("expected a single change per distinct scenario")
        allowed.remove(row["overrides"])
    return not costs and not parameters


def check_single_shocks(universe, definitions):
    if len(universe) != 1:
        raise AnalysisPlanError("single asset expected")
    (security, group), = universe.items()
    seen = set()
    for row in definitions:
        if row.get("use_stop_failure_loss"):
            raise AnalysisPlanError("expected a price shock")
        assets = row.get("asset_group_shocks", {})
        funds = row.get("security_shocks", {})
        values = [*assets.values(), *funds.values()]
        if (set(assets) - {group} or set(funds) - {security} or len(values) != 1
                or values[0] not in (-.05, -.10, -.15) or values[0] in seen):
            raise AnalysisPlanError("shock must target the selected fund once per drop")
        seen.add(values[0])
    return len(seen) == 3


def expand_analysis_plan(
    repo_root: str | Path, plan_path: str | Path
) -> dict[str, Any]:
    root = Path(repo_root).resolve()
    plan_file = _resolve_plan_path(root, plan_path)
    plan = _load_json(plan_file, label="analysis plan")
    _validate_plan(plan)

    baseline_file = _resolve_plan_file(
        plan_file.parent,
        plan["baseline_config"],
        label="baseline_config",
    )
    baseline = _load_json(baseline_file, label="baseline config")
    if baseline.get("project_id") != plan["strategy_id"]:
        raise AnalysisPlanError("baseline project_id must match strategy_id")

    baseline_universe = baseline.get("universe")
    if not isinstance(baseline_universe, list) or not baseline_universe:
        raise AnalysisPlanError("baseline universe must be a non-empty list")
    try:
        universe = {
            item["security"]: item["asset_group"]
            for item in baseline_universe
            if isinstance(item, dict)
        }
    except (KeyError, TypeError) as exc:
        raise AnalysisPlanError("baseline universe is invalid") from exc
    if len(universe) != len(baseline_universe) or any(
        not isinstance(value, str) or not value
        for value in (*universe.keys(), *universe.values())
    ):
        raise AnalysisPlanError("baseline universe is invalid")

    scenarios = plan["scenarios"]
    scenario_ids = [scenario["scenario_id"] for scenario in scenarios]
    if len(scenario_ids) != len(set(scenario_ids)):
        raise AnalysisPlanError("scenario_id values must be unique")
    if scenarios[0]["scenario_id"] != "baseline" or scenarios[0]["overrides"]:
        raise AnalysisPlanError("baseline must be first and have empty overrides")

    extra = {}
    if "allocation_group" in baseline:
        from scripts.research.market_data.allocation_window import FIRST, check_window

        try:
            check_window(baseline)
        except (ValueError, KeyError, TypeError) as exc:
            raise AnalysisPlanError("invalid allocation baseline") from exc
        if "matrix_pool" in baseline:
            for shock in plan["analyses"]["position_shocks"]:
                if any(group not in shock.get("asset_group_shocks", {})
                       and symbol not in shock.get("security_shocks", {})
                       for symbol, group in universe.items()):
                    raise AnalysisPlanError("matrix position shock missing asset group")
            for period in plan["analyses"]["fixed_periods"]:
                if not baseline["start_date"] <= period["start"] <= period["end"] <= baseline["end_date"]:
                    raise AnalysisPlanError("period outside matrix dates")
        if baseline["phase"] != "experiment":
            if set(baseline["prior_runs"]) != set(scenario_ids):
                raise AnalysisPlanError("missing allocation prior scenario")
            for period in plan["analyses"]["fixed_periods"]:
                if not FIRST <= period["start"] <= period["end"] <= baseline["end_date"]:
                    raise AnalysisPlanError("period outside allocation validation")
        if (baseline["project_id"] != "strategy-002" or baseline["initial_cash"] != 1000000
                or any(baseline.get(k) != v for k,v in SINGLE_BASE.items())):
            raise AnalysisPlanError("invalid allocation baseline")
        pending = single_cost_changes()
        for scenario in scenarios[1:]:
            if scenario["dimension"] != "cost_execution" or scenario["overrides"] not in pending:
                raise AnalysisPlanError("allocation requires one distinct execution change")
            pending.remove(scenario["overrides"])
        if pending:
            raise AnalysisPlanError("missing allocation cost scenarios")
    if "gold_group" in baseline:
        challenges = single_asset_checks(baseline, scenarios)
        shocks = check_single_shocks(universe, plan["analyses"]["position_shocks"])
        extra.update(all_challenges=challenges, complete_position_shocks=shocks)
        if baseline["phase"] != "experiment" and len(scenarios) != 1:
            raise AnalysisPlanError("validation only accepts frozen baseline")
        if (plan["thresholds"] != dict(cagr_min_exclusive=0, max_drawdown_abs_max=.2, calmar_min=.5)
                or plan["analyses"]["rolling"] != dict(window_years=3, step_months=3,
                                                        minimum_positive_cagr_fraction=.7)):
            raise AnalysisPlanError("changed single asset thresholds")
        for period in plan["analyses"]["fixed_periods"]:
            start = baseline.get("validation_start", baseline["start_date"])
            if not start <= period["start"] <= period["end"] <= baseline["end_date"]:
                raise AnalysisPlanError("fixed period outside single asset dates")
    expanded_scenarios = expand_rows(baseline, scenarios)

    return {
        **extra,
        "schema_version": "analysis-scenarios/1",
        "strategy_id": plan["strategy_id"],
        "analysis_plan": plan_file.relative_to(root).as_posix()
        if plan_file.is_relative_to(root)
        else str(plan_file),
        "analysis_plan_sha256": _sha256(plan),
        "baseline_config": baseline_file.relative_to(plan_file.parent).as_posix(),
        "baseline_config_sha256": _sha256(baseline),
        "universe": universe,
        "analyses": copy.deepcopy(plan["analyses"]),
        "thresholds": copy.deepcopy(plan["thresholds"]),
        "scenarios": expanded_scenarios,
    }
