"""Shared parameter expansion for legacy plans and independent previews."""

import copy
import hashlib
import itertools
import json
import math
import re
from decimal import Decimal, InvalidOperation
from typing import Any


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def _sha256(value: object) -> str:
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def expand_rows(baseline, scenarios):
    expanded_scenarios: list[dict[str, Any]] = []
    for scenario in scenarios:
        params = _deep_merge(baseline, scenario["overrides"])
        params["scenario_id"] = scenario["scenario_id"]
        expanded_scenarios.append(
            {
                "scenario_id": scenario["scenario_id"],
                "dimension": scenario["dimension"],
                "overrides": copy.deepcopy(scenario["overrides"]),
                "params": params,
                "params_sha256": _sha256(params),
            }
        )

    return expanded_scenarios


LIMIT = 1000


def condition(params):
    return _sha256({k: v for k, v in params.items() if k != "scenario_id"})


def _values(raw):
    if raw.startswith("["):
        values = json.loads(raw)
        if not values or len(values) > LIMIT:
            raise ValueError("expected 1..1000 axis values")
        return values
    try:
        start, end, step = map(Decimal, raw.split(":"))
        if not all(
            v.is_finite() and abs(v.adjusted()) < 100 for v in (start, end, step)
        ):
            raise ValueError("invalid numeric range")
        if step <= 0 or end < start or (end - start) / step >= LIMIT:
            raise ValueError(
                "expected ascending range, positive step, at most 1000 values"
            )
        return [start + step * i for i in range(int((end - start) / step) + 1)]
    except InvalidOperation as exc:
        raise ValueError("expected list or start:end:step") from exc


def _pools(base, request):
    """Expand only declared pools, before allocating any product."""
    current = base["universe"]
    if isinstance(request, list):
        pools = request
    elif isinstance(request, dict) and len(request) == 1:
        op, arg = next(iter(request.items()))
        if op == "choose" and isinstance(arg, dict):
            codes, n = arg.get("from"), arg.get("count")
            if (not isinstance(codes,list) or type(n) is not int or not 1 <= n <= len(codes)
                    or any(not isinstance(s,str) for s in codes) or len(set(codes)) != len(codes)
                    or math.comb(len(codes), n) > LIMIT):
                raise ValueError("invalid or oversized pool selection")
            pools = list(map(list, itertools.combinations(codes,n)))
        elif isinstance(arg, list) and len(arg) <= LIMIT:
            pools = []
            for entry in arg:
                pool = current.copy()
                if op == "remove":
                    pool.remove(entry)
                elif op == "add":
                    pool.append(entry)
                elif op == "replace" and isinstance(entry,list) and len(entry)==2:
                    pool[pool.index(entry[0])] = entry[1]
                else:
                    raise ValueError("invalid pool operation")
                pools.append(pool)
        else:
            raise ValueError("invalid pool settings")
    else:
        raise ValueError("invalid pool axis")
    if not 1 <= len(pools) <= LIMIT:
        raise ValueError("invalid pool count")
    return [{"universe":pool} for pool in pools]


def _axis(base, expression, pool, fields):
    field, raw = expression.split("=", 1)
    if field == "universe" and pool:
        return field, _pools(base, json.loads(raw))
    path = field.split(".")
    if fields is not None and field not in fields:
        raise ValueError("undeclared parameter: " + field)
    if path[0] in {"project_id", "scenario_id", "expansion", "universe"} or re.search("password|secret|token|credential|cookie|api_key", field, re.I):
        raise ValueError("unsupported parameter field")
    old = base
    for part in path:
        if not isinstance(old, dict) or part not in old:
            raise ValueError("unknown parameter field")
        old = old[part]
    rows = []
    for value in _values(raw):
        if type(old) not in (int, float) or type(value) not in (int, float, Decimal):
            raise ValueError("numeric fields only")
        if not math.isfinite(value) or (type(old) is int and int(value) != value):
            raise ValueError("invalid numeric type")
        value = type(old)(value)
        if fields is None:
            from .legacy_axes import check_value
            check_value(base, path, value)
        for part in reversed(path):
            value = {part: value}
        rows.append(value)
    return field, rows


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _declaration(spec):
    if not isinstance(spec, dict) or set(spec) - {"fields", "constraints", "pool", "units"}:
        raise ValueError("invalid expansion declaration")
    fields, pool = spec["fields"], spec.get("pool")
    if not isinstance(fields, dict) or not isinstance(spec.get("constraints"), list):
        raise ValueError("declare fields and constraints (empty list if none)")
    if pool is not None and (not isinstance(pool, list) or not pool or
                             any(not isinstance(x, str) or not x for x in pool)
                             or len(set(pool)) != len(pool)):
        raise ValueError("invalid pool declaration")

    def validate(row):
        values = {}
        for name, bounds in fields.items():
            if not isinstance(bounds, list) or len(bounds) != 2 or not all(map(_number, bounds)):
                raise ValueError("missing limits: " + name)
            item = row
            for key in name.split("."):
                if not isinstance(item, dict) or key not in item:
                    raise ValueError("missing parameter: " + name)
                item = item[key]
            if not _number(item) or not bounds[0] <= item <= bounds[1]:
                raise ValueError("outside limits: " + name)
            values[name] = item
        for relation in spec["constraints"]:
            if not isinstance(relation, list) or len(relation) != 3:
                raise ValueError("invalid parameter relation")
            left, op, right = relation
            terms = right if isinstance(right, list) else [right]
            if (left not in values or op not in ("<", "<=") or not terms
                    or any(key not in values for key in terms)):
                raise ValueError("unknown relation: " + str(relation))
            limit = sum(values[key] for key in terms)
            if not _number(limit) or values[left] > limit or (op == "<" and values[left] == limit):
                raise ValueError("conflicting parameters: " + str(relation))
        if pool is not None:
            symbols = row["universe"]
            if (not isinstance(symbols, list) or not symbols or len(set(symbols)) != len(symbols)
                    or set(symbols) - set(pool)):
                raise ValueError("invalid universe")
            row = dict(row, universe=sorted(symbols))
        return row
    return validate, pool is not None, fields


def preview(base, axes, product=False):
    if not isinstance(base, dict):
        raise ValueError("expected baseline")
    base = dict(base)
    if "expansion" in base:
        normalize, pool, fields = _declaration(base.pop("expansion"))
    else:
        from .legacy_axes import adapter
        normalize, pool = adapter(base)
        fields = None
    base = normalize(base)
    if (
        not axes
        or not isinstance(base, dict)
        or not base.get("project_id")
        or not base.get("universe")
    ):
        raise ValueError("need baseline, universe and at least one axis")
    fields, values = zip(*[_axis(base, axis, pool, fields) for axis in axes])
    if len(fields) != len(set(fields)):
        raise ValueError("duplicate axis")
    size = (math.prod if product else sum)(map(len, values))
    if size > LIMIT:
        raise ValueError(f"{size} combinations exceed {LIMIT}")
    groups = (
        itertools.product(*values)
        if product
        else ([row] for row in itertools.chain.from_iterable(values))
    )
    scenarios = []
    for i, group in enumerate(groups, 1):
        patch = {}
        for item in group:
            patch = _deep_merge(patch, item)
        scenarios.append(
            dict(scenario_id=f"case-{i}", overrides=patch, dimension="preview")
        )
    seen = {}
    for row in expand_rows(base, scenarios):
        params = row["params"]
        if normalize:
            params = row["params"] = normalize(params)
            row["params_sha256"] = _sha256(params)
        key = condition(params)
        row.update(condition=key, duplicate_of=seen.get(key))
        seen.setdefault(key, row["scenario_id"])
        yield row


def candidate_changes(base,config,*,allow_window=False):
    if allow_window:
        from datetime import date

        start, end = (date.fromisoformat(config[k]) for k in ("start_date", "end_date"))
        cash = config["initial_cash"]
        if (
            start > end
            or type(cash) is not int
            or cash <= 0
            or config["frequency"] != "day"
        ):
            raise ValueError("invalid_daily_settings")
        base = dict(
            base,
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            initial_cash=cash,
        )
    changes = {
        k: v for k, v in config["parameters"].items() if v != base["parameters"].get(k)
    }
    if changes:
        axes = [
            f"parameters.{name}={json.dumps([value])}"
            for name, value in changes.items()
        ]
        (candidate,) = preview(base, axes, True)
        expected = candidate["condition"]
    else:
        expected = condition(base)
    if condition(config) != expected:
        raise ValueError("unsupported_condition_change")
    return changes,expected
