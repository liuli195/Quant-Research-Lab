"""Match each validation account against explicitly supplied experiment packages."""

import hashlib
import json
from pathlib import Path

from scripts.research.local_quant_research.allocation_window import FIRST, check_window

from .holdout import provenance
from .package_source import open_package_source


# Frozen execution file lists. Analysis code and package locations are not part of them.
ORIGINAL = "e15b2805c765a46ba4db24e8ede3a1fc81ea01122344cb812fb41ab9b7ee3c68"
VALIDATOR = "f73cf65740d0d88db2a1cabb01c46f451868bc46779c93fe9f6132080eaed16a"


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
        if original["calendar"][-len(history):] != history or _batches(old) != _batches(package):
            raise ValueError(f"allocation prior history mismatch: {start}")
        result.append(old)
    return result


def validate(package, scenario, manifest):
    sources(package, manifest)
    if list(scenario.returns.index.strftime("%Y-%m-%d")) != scenario.params["calendar"][-238:]:
        raise ValueError("unexpected independent dates")
    return scenario
