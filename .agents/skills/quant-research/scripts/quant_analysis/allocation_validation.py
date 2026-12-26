"""Match each validation account against explicitly supplied experiment packages."""

from dataclasses import replace
import pandas as pd
import hashlib
import json
from pathlib import Path

from scripts.research.local_quant_research.allocation_window import FIRST, check_window

from .holdout import provenance
from .package_source import open_package_source


# Frozen execution file lists. Analysis code and package locations are not part of them.
ORIGINAL = "e15b2805c765a46ba4db24e8ede3a1fc81ea01122344cb812fb41ab9b7ee3c68"
VALIDATOR = "0ea25f3668b7a51c843b993c918e30fc84a443977883dfcb9095c96c2714f301"


def _version(package):
    _, strategy, files, inputs = provenance(package)
    sources = {f["path"]: f["sha256"] for f in files}
    version = hashlib.sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest()
    if strategy.get("module") != "allocation" or inputs or len(sources) != len(files):
        raise ValueError("unexpected allocation source")
    return version


def _batches(package):
    path = package.root / "evidence/market-snapshot.json"
    return json.loads(path.read_text(encoding="utf8"))["batches"]


def _settings(params):
    variable = {"phase", "calendar", "start_date", "end_date", "prior_runs"}
    return {k: v for k, v in params.items() if k not in variable}


def prior_paths(manifest):
    if not manifest:
        raise ValueError("allocation requires --prior-package mapping")
    paths = json.loads(manifest.read_text(encoding="utf8"))
    if not isinstance(paths, dict) or not all(isinstance(p, str) for p in paths.values()):
        raise ValueError("invalid prior package mapping")
    return {digest: manifest.parent / Path(path) for digest, path in paths.items()}


def sources(package, manifest):
    params = package.params
    check_window(params)
    if _version(package) != VALIDATOR:
        raise ValueError("unexpected allocation validation version")
    history = params["calendar"][:params["calendar"].index(FIRST)]
    paths = prior_paths(manifest)
    result = []
    for start, digest in params["prior_runs"][package.scenario_id].items():
        if digest not in paths:
            raise ValueError(f"missing allocation prior: {start}")
        old = open_package_source(paths[digest])
        original = old.params
        if (old.content_sha256 != digest or old.strategy_id != "strategy-002"
                or original.get("phase") != "experiment" or original["end_date"] != "2025-12-31"
                or original["start_date"] != start or _settings(original) != _settings(params)
                or _version(old) not in (ORIGINAL, VALIDATOR)):
            raise ValueError(f"allocation prior mismatch: {start}")
        expected = original["calendar"]
        if params["phase"] == "independent":
            expected = expected[-len(history):]
        if expected != history or _batches(old) != _batches(package):
            raise ValueError(f"allocation prior history mismatch: {start}")
        result.append(old)
    return result


def _check_prefix(key, old, replay):
    old, replay = old.reset_index(drop=True), replay.reset_index(drop=True)
    if old.equals(replay):
        return
    count = min(len(old), len(replay))
    for column in old:
        a, b = old[column][:count], replay[column][:count]
        mismatch = ~(a.eq(b) | (a.isna() & b.isna()))
        if mismatch.any():
            index = mismatch.idxmax()
            raise ValueError(f"allocation replay mismatch: {key}.{column} {old.date[index]}")
    raise ValueError(f"allocation replay mismatch: {key} after {count} rows")


def _carry(full, previous):
    cut = pd.Timestamp(FIRST)
    def daily(series):
        return series.rename("return").rename_axis("date").reset_index()

    _check_prefix("returns", daily(previous.returns), daily(full.returns[full.returns.index < cut]))
    sliced = {}
    for key in ("balances", "positions", "orders", "events"):
        frame = getattr(full, key)
        # Includes the original end-date event with its separately computed digest.
        _check_prefix(key, getattr(previous, key), frame[frame.date < cut])
        sliced[key] = frame[frame.date >= cut].reset_index(drop=True)
    opening = float(previous.balances.total_value.iloc[-1])
    returns = full.returns[full.returns.index >= cut]
    if abs(opening * (1 + returns.iloc[0]) - sliced["balances"].total_value.iloc[0]) > 0.01:
        raise ValueError("allocation opening value mismatch")
    params = dict(full.params, start_date=FIRST, initial_cash=opening)
    return replace(full, **sliced, params=params, returns=returns, full_period=full)


def validate(package, scenario, manifest, load):
    prior = sources(package, manifest)
    if scenario.params["phase"] == "carry":
        scenario = _carry(scenario, load(prior[0]))
    if list(scenario.returns.index.strftime("%Y-%m-%d")) != scenario.params["calendar"][-238:]:
        raise ValueError("unexpected allocation validation dates")
    return scenario
