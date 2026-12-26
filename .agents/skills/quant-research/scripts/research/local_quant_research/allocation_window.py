"""Frozen research and holdout windows for the 002 allocation study."""

import hashlib
import re

FIRST = "2026-01-05"
LAST = "2026-12-25"
# SHA256 of the 238 comma-separated ISO sessions, excluding exchange holidays.
CALENDAR = "660fcff82b26a9e3326cd5bc041f69eaad156b9cca74fc67817695dd3d6069f1"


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
    if phase != "independent" or config["start_date"] != FIRST or end != LAST:
        raise ValueError("invalid allocation validation window")
    cut = days.index(FIRST)
    if (cut < 100 or days[cut - 1] != "2025-12-31"
            or hashlib.sha256(",".join(days[cut:]).encode()).hexdigest() != CALENDAR):
        raise ValueError("invalid allocation validation calendar")
    runs = config.get("prior_runs")
    if not isinstance(runs, dict) or config["scenario_id"] not in runs:
        raise ValueError("missing allocation prior runs")
    for refs in runs.values():
        if not isinstance(refs, dict) or not refs or not all(
            isinstance(x, str) and re.fullmatch("[0-9a-f]{64}", x)
            for pair in refs.items() for x in pair
        ):
            raise ValueError("invalid allocation prior runs")

