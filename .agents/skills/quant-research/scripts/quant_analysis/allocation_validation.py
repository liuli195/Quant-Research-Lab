"""Match each validation account against explicitly supplied experiment packages."""

from dataclasses import replace
import pandas as pd
import hashlib
import json
from pathlib import Path

from scripts.research.market_data.allocation_window import BALANCE_GROUPS, FIRST, check_window

from .holdout import provenance
from .package_source import open_package_source


# Frozen execution file lists. Analysis code and package locations are not part of them.
ORIGINAL = "e15b2805c765a46ba4db24e8ede3a1fc81ea01122344cb812fb41ab9b7ee3c68"
VALIDATOR = "058500a94c4f75416d1d0091714098e15b9a7587b59c7ccc152de7c0f0d60697"


MATRIX_VERSION = "59360d7beb00f9ad6a61d781ec9d5b95c49912d189956fc6e6e77a602a413165"
BALANCE_VERSION = "25b781ff560bcdaada79673812a52d98c31fd8e913b8e2ce147310bc68d57287"


def _version(package):
    _, strategy, files, inputs = provenance(package)
    sources = {f["path"]: f["sha256"] for f in files}
    version = hashlib.sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest()
    if strategy.get("module") != "allocation" or inputs or len(sources) != len(files):
        raise ValueError("unexpected allocation source")
    return version


def matrix_versions(left, right, *, historical_reference):
    a, b = provenance(left), provenance(right)
    same_pool = left.params["matrix_pool"] == right.params["matrix_pool"]
    if same_pool and a[0] != b[0]:
        raise ValueError("allocation snapshot mismatch")
    versions = (_version(left), _version(right))
    if a[1:] == b[1:]:
        return versions
    # The two frozen lists differ only in allocation.py and allocation_window.py.
    if (not same_pool or not historical_reference
            or versions != (BALANCE_VERSION, MATRIX_VERSION)
            or a[1] != b[1] or a[3] != b[3]):
        raise ValueError("allocation code mismatch")
    return versions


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
    version = _version(package)
    if version not in (VALIDATOR, MATRIX_VERSION, BALANCE_VERSION):
        raise ValueError("unexpected allocation validation version")
    allowed_prior = (ORIGINAL, VALIDATOR) if version == VALIDATOR else (version,)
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
                or _version(old) not in allowed_prior):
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


def validate_matrix(package, scenario):
    check_window(scenario.params)
    allowed = (BALANCE_VERSION,) if scenario.params["allocation_group"] in BALANCE_GROUPS else (
        MATRIX_VERSION, BALANCE_VERSION
    )
    if package.strategy_id != "strategy-002" or _version(package) not in allowed:
        raise ValueError("unexpected allocation matrix version")
    days = scenario.params["calendar"]
    sessions = days[days.index(scenario.params["start_date"]):]
    if list(scenario.returns.index.strftime("%Y-%m-%d")) != sessions:
        raise ValueError("unexpected matrix return dates")


def matrix_segments(full):
    """Slice an already verified continuous ledger, without restarting it."""
    cut = pd.Timestamp(FIRST)
    before = full.returns.index < cut
    opening = float(full.balances.loc[full.balances.date < cut, "total_value"].iloc[-1])
    segments = {}
    for name, mask, capital in (
        ("through_2025", before, full.params["initial_cash"]),
        ("from_2026", ~before, opening),
    ):
        returns = full.returns[mask]
        tables = {}
        for key in ("balances", "positions", "orders", "events"):
            frame = getattr(full, key)
            tables[key] = frame[frame.date.isin(returns.index)].reset_index(drop=True)
        if abs(capital * (1 + returns.iloc[0]) - tables["balances"].total_value.iloc[0]) > .01:
            raise ValueError("matrix opening value mismatch")
        params = dict(full.params, initial_cash=capital, start_date=str(returns.index[0].date()),
                      end_date=str(returns.index[-1].date()))
        if name == "through_2025":
            params["next_session"] = FIRST
        segments[name] = replace(full, params=params, returns=returns, **tables)
    return segments
