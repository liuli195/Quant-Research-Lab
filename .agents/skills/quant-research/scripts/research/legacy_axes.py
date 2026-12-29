"""Compatibility at the boundary for original study inputs without declarations."""
def adapter(base):
    if base.get("project_id") == "m09":
        from .legacy_m09 import normalize
        return normalize, True

    if base.get("project_id") not in {"strategy-001", "strategy-003"}:
        raise ValueError("missing expansion declaration: use original baseline")
    def validate(row):
        args = row.get("parameters", {})
        if args.get("MinWeight", 0) > args.get("MaxWeight", 1):
            raise ValueError("weight limits reversed")
        return row
    return validate, False


def check_value(base, path, value):
    name = path[-1]
    if (
        path[0] not in {"parameters","signal","risk","execution","costs"}
        or value < 0
        or (name == "TargetVol" and not 0 < value <= 1)
        or (name.endswith("Window") and not value)
        or (name == "TopK" and not 1 <= value <= len(base["universe"]))
        or (name in {"MinWeight", "MaxWeight", "RebalanceThreshold"} and value > 1)
    ):
        raise ValueError("parameter outside supported range")
