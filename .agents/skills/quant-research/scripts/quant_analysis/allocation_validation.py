"""Match each 002 validation account to its own frozen experiment evidence."""

import json

from .holdout import provenance
from .package_source import open_package_source
from scripts.research.local_quant_research.allocation_window import FIRST, check_window


def _code_matches(old, new):
    before, after = provenance(old)[1:], provenance(new)[1:]
    if before == after:
        return True
    # Reviewed transition from 5506518. All other execution sources must match.
    strategy = "joinquant/strategies/strategy-002/research/allocation.py"
    window = "scripts/research/local_quant_research/allocation_window.py"
    def files(version):
        return {f["path"]: f["sha256"] for f in version[1]}

    left, right = files(before), files(after)
    return (
        before[0] == after[0] and before[2] == after[2]
        and left.pop(strategy, None) == "69a97538e94dfd8f3ec5a619ffd4cb9f0bf99fba8c2b955d1a36c3d4d51054d7"
        and right.pop(strategy, None) == "e32750b7323c4bfbe83ddb331c9b2e989b574e6aeb8a2e9a3816c5c975306cc8"
        and right.pop(window, None) == "6c561dc55cea61dd0fd912c3f4a977a24ca4fc864a8f1625633ecceb2f921ce4"
        and left == right
    )


def _batches(package):
    path = package.root / "evidence/market-snapshot.json"
    return json.loads(path.read_text(encoding="utf8"))["batches"]


def _settings(params):
    variable = {"phase", "calendar", "start_date", "end_date", "prior_runs"}
    return {k: v for k, v in params.items() if k not in variable}


def _prior(package, run, digest):
    path = package.root.parent / run
    if path.resolve().parent != package.root.parent:
        raise ValueError("invalid allocation prior location")
    old = open_package_source(path)
    a, b = old.params, package.params
    if (old.content_sha256 != digest or old.strategy_id != "strategy-002"
            or a.get("phase") != "experiment" or a["end_date"] != "2025-12-31"
            or _settings(a) != _settings(b) or not _code_matches(old, package)):
        raise ValueError(f"allocation prior mismatch: {run}")
    history = b["calendar"][:b["calendar"].index(FIRST)]
    if a["calendar"][-len(history):] != history or _batches(old) != _batches(package):
        raise ValueError(f"allocation prior history mismatch: {run}")
    return old


def validate(package, scenario):
    params = scenario.params
    check_window(params)
    for run, digest in params["prior_runs"][package.scenario_id].items():
        _prior(package, run, digest)
    if list(scenario.returns.index.strftime("%Y-%m-%d")) != params["calendar"][-238:]:
        raise ValueError("unexpected independent dates")
    return scenario

