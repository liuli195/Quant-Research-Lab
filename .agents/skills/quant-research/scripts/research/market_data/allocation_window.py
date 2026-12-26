"""Frozen research and holdout windows for the 002 allocation study."""

import hashlib
import re

from .contracts import ALLOCATION_STOCK

MEAL = "159985.XSHE"
MATRIX_CALENDAR = "fdf42987e9a4e8cb58875d5c65aa9793e113066e990b2bf70cdf851f658468b4"
_CORE = {"513100.XSHG", "518880.XSHG"}
_RED = _CORE | {"512890.XSHG"}
_STOCK = _CORE | {ALLOCATION_STOCK}
_BOND = "511090.XSHG"
MATRIX = {
    "B": _RED,
    "F": _RED | {_BOND},
    "G": _RED | {_BOND, MEAL},
    "H": _STOCK,
    "I": _RED | _STOCK,
    "J": _STOCK | {_BOND},
    "K": _RED | _STOCK | {_BOND},
    "L": _STOCK | {_BOND, MEAL},
    "M": _RED | _STOCK | {_BOND, MEAL},
    "N": _RED | {_BOND, MEAL},
}


BALANCE_CALENDAR = "489ac32357848387a71d91e4469a30707b6e1b4993d132d9c7d483b3b87a49f0"
BALANCE_GROUPS = ("07", "08", "09", "10", "11", "12")


def check_matrix(config):
    pool = MATRIX.get(config["matrix_pool"])
    universe = config["universe"]
    extra = BALANCE_GROUPS if config["matrix_pool"] in ("M", "G") else ()
    if (not pool or config["allocation_group"] not in ("01", "02", "03", "04") + extra
            or len(universe) != len(pool) or {v["security"] for v in universe} != pool):
        raise ValueError("invalid allocation matrix membership")
    for item in universe:
        kind = "stock" if item["security"] == ALLOCATION_STOCK else "etf"
        if item.get("asset_group") != kind:
            raise ValueError("invalid allocation security type")
    days = config["calendar"]
    if (config["allocation_group"] in BALANCE_GROUPS
            and hashlib.sha256(",".join(days).encode()).hexdigest() != BALANCE_CALENDAR):
        raise ValueError("invalid allocation balance calendar")
    start = days.index("2024-01-02")
    if (config["phase"] != "experiment" or "prior_runs" in config
            or config["start_date"] != days[start] or start < 100
            or hashlib.sha256(",".join(days[start:]).encode()).hexdigest() != MATRIX_CALENDAR):
        raise ValueError("invalid allocation matrix period")


FIRST = "2026-01-05"
LAST = "2026-12-25"
# SHA256 of the 238 comma-separated ISO sessions, excluding exchange holidays.
CALENDAR = "660fcff82b26a9e3326cd5bc041f69eaad156b9cca74fc67817695dd3d6069f1"


def original_starts(config):
    core = {"513100.XSHG", "518880.XSHG"}
    equity = core | {"159819.XSHE"}
    red = core | {"512890.XSHG"}
    ten = red | {"511260.XSHG"}
    thirty = red | {"511090.XSHG"}
    meal = {"159985.XSHE"}
    pool = {item["security"] for item in config["universe"]}
    if config["allocation_group"] != "04" and pool != equity:
        raise ValueError("unsupported validation group")
    if pool == core | {"511010.XSHG"}:
        return {"2014-01-02", "2021-02-26"}
    if pool in (thirty, thirty | meal):
        return {"2024-01-02"}
    if pool == red or (pool == equity and config["allocation_group"] != "04"):
        return {"2021-02-26"}
    if pool in (equity, ten, ten | meal):
        return {"2021-02-26", "2024-01-02"}
    raise ValueError("unsupported validation pool")


def check_window(config):
    phase = config["phase"]
    days = config["calendar"]
    end = config["end_date"]
    if not days or days != sorted(set(days)) or days[-1] != end:
        raise ValueError("invalid allocation calendar")
    if "matrix_pool" in config:
        return check_matrix(config)
    if config["allocation_group"] in BALANCE_GROUPS:
        raise ValueError("balance group requires M or G matrix pool")
    if any(row["security"] == ALLOCATION_STOCK for row in config["universe"]):
        raise ValueError("stock requires matrix_pool")
    if phase == "experiment":
        if end > "2025-12-31" or "prior_runs" in config:
            raise ValueError("invalid allocation experiment")
        return
    if phase not in ("independent", "carry") or end != LAST:
        raise ValueError("invalid allocation validation window")
    if phase == "independent" and config["start_date"] != FIRST:
        raise ValueError("invalid allocation validation window")
    cut = days.index(FIRST)
    if (cut < 100 or days[cut - 1] != "2025-12-31"
            or hashlib.sha256(",".join(days[cut:]).encode()).hexdigest() != CALENDAR):
        raise ValueError("invalid allocation validation calendar")
    runs = config.get("prior_runs")
    if not isinstance(runs, dict) or config["scenario_id"] not in runs:
        raise ValueError("missing allocation prior runs")
    starts = original_starts(config)
    if phase == "carry":
        if config["start_date"] not in starts:
            raise ValueError("invalid allocation carry start")
        starts = {config["start_date"]}
    seen = set()
    for refs in runs.values():
        if not isinstance(refs, dict) or set(refs) != starts:
            raise ValueError("missing or unexpected allocation prior start")
        for digest in refs.values():
            if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest) or digest in seen:
                raise ValueError("invalid or duplicate allocation prior")
            seen.add(digest)
