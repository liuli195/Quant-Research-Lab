"""Frozen research and holdout windows for the 002 allocation study."""

import hashlib
import re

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
