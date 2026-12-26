"""Prove an unchanged prefix before measuring a later period."""
from dataclasses import replace
import json

import pandas as pd

from .package_source import open_package_source


def provenance(package):
    config = package.root / "config"
    code = json.loads((config / "code-identity.json").read_text(encoding="utf8"))
    project = json.loads((config / "project-run.json").read_text(encoding="utf8"))
    return (project["snapshot_id"], project["strategy"], code["files"],
            code["inputs"]["declared_inputs"])


def validation(package, scenario, prior_path, load):
    current = scenario.params
    mode = current.get("phase")
    if "matrix_pool" in current:
        from .allocation_validation import validate_matrix
        if prior_path is not None:
            raise ValueError("matrix does not use prior packages")
        validate_matrix(package, scenario)
        return scenario
    if "allocation_group" in current and mode != "experiment":
        from .allocation_validation import validate
        return validate(package, scenario, prior_path, load)
    if "gold_group" not in current or mode not in ("carry", "independent"):
        if prior_path:
            raise ValueError("unexpected prior package")
        return scenario
    if not prior_path:
        raise ValueError("validation requires prior package")
    prior = open_package_source(prior_path)
    original = prior.params
    if (prior.content_sha256 != current["prior_sha256"] or original["phase"] != "experiment"
            or prior.strategy_id != package.strategy_id
            or prior.scenario_id != "baseline" or package.scenario_id != "baseline"
            or provenance(package)[1:] != provenance(prior)[1:]):
        raise ValueError("prior identity mismatch")
    boundary = current["validation_start"]
    variable = {"end_date", "next_session", "calendar", "validation_start", "prior_sha256", "phase"}
    if mode == "independent":
        variable.add("start_date")
    def frozen(params):
        return {k: v for k, v in params.items() if k not in variable}
    dates = current["calendar"]
    history = [day for day in dates if day < boundary]
    after = [day for day in dates if day >= boundary]
    if (not history or not after or not original.get("next_session") or original["calendar"] != history
            or original["end_date"] != history[-1]
            or original.get("next_session") != after[0]
            or pd.Timestamp(history[-1]).year + 1 != pd.Timestamp(boundary).year
            or frozen(original) != frozen(current)):
        raise ValueError("prior calendar or frozen settings mismatch")
    previous = load(prior)
    if previous.events.empty or scenario.events.empty:
        raise ValueError("missing boundary evidence")
    cutoff = pd.Timestamp(boundary)
    earlier = previous.events.sort_values("date").iloc[-1]
    first = scenario.events.loc[scenario.events.date >= cutoff].sort_values("date").iloc[0]
    if (json.loads(earlier.details_json)["history_through"]
            != json.loads(first.details_json)["history_before"]):
        raise ValueError("historical prices changed")
    if list(scenario.returns.loc[cutoff:].index.strftime("%Y-%m-%d")) != after:
        raise ValueError("unexpected validation dates")
    if mode == "independent":
        if scenario.returns.index.min() < cutoff:
            raise ValueError("unexpected independent dates")
        return replace(scenario, params={**current, "original_start": original["start_date"]})
    sliced = {}
    for key in ("balances", "positions", "orders", "events"):
        old = getattr(previous, key).reset_index(drop=True)
        full = getattr(scenario, key)
        prefix = full[full.date < cutoff].reset_index(drop=True)
        if not old.equals(prefix):
            raise ValueError("replay prefix changed: " + key)
        sliced[key] = full[full.date >= cutoff].reset_index(drop=True)
    if not previous.returns.equals(scenario.returns.loc[scenario.returns.index < cutoff]):
        raise ValueError("replay returns changed")
    last = previous.balances.iloc[-1]
    held = previous.positions.loc[previous.positions.date == last.date]
    opening = dict(initial_cash=float(last.total_value), start_date=boundary,
                   original_start=original["start_date"],
                   carried_cash=float(last.cash), carried_shares=float(held.amount.sum()))
    return replace(scenario, **sliced, params={**current, **opening},
                   returns=scenario.returns.loc[cutoff:])
