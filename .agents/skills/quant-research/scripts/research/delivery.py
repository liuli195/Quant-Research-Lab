"""Offline handoff. Preserve original archive evidence alongside the four analysis tables."""
import argparse
import hashlib
import json
import shutil
import uuid
from tempfile import TemporaryDirectory
from pathlib import Path

import pandas as pd

from scripts.research.analysis_data.views import open_analysis_database
from scripts.research.result_contract import is_valid_scenario_id
from scripts.research.result_package import validate_result_package

VERSION = "research-delivery/1"
SIM_VERSION = "research-delivery/2"
CLOSE_HOUR = 15
VERSIONS = (VERSION, SIM_VERSION)
TABLES = ("results", "balances", "positions", "orders")


def digest(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open("x", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2, allow_nan=False)


def safe(root, relative):
    path = root / relative
    if Path(relative).is_absolute() or ".." in Path(relative).parts or path.resolve() != path.absolute():
        raise ValueError("unsafe delivery reference")
    return path


def check_tree(root):
    import re
    if root.is_symlink() or root.is_junction():
        raise ValueError("unsafe source")
    files = set()
    for item in root.rglob("*"):
        if item.is_symlink() or item.is_junction():
            raise ValueError("unsafe link")
        if re.search(r"(?i)cookie|credential|password|storage.state|\.(dpapi|env|pem|key)$", item.name):
            raise ValueError("private file")
        if item.is_file():
            files.add(item.relative_to(root).as_posix())
    doc = read(root / "manifest.json")
    expected = (set(doc["files"]) if doc["schema_version"] in VERSIONS
                else {f["path"] for f in references(doc)})
    if files != expected | {"manifest.json"}:
        raise ValueError("unlisted or missing package files")


def event_metadata(table):
    if table.event_id.isna().any() or not table.event_id.is_unique:
        raise ValueError("ambiguous events")
    return dict(version="events/1", unique_key=["event_id"], rows=len(table),
                start=None if table.empty else table.time.min(),
                end=None if table.empty else table.time.max())


def _event_extension(table, path):
    return dict(events=dict(**event_metadata(table), status="complete",
                            schema=[dict(name=k) for k in table],
                            files=[dict(path="data/events.parquet", sha256=sha(path))]))


def inventory(root):
    files = {}
    for path in root.rglob("*"):
        key = path.relative_to(root).as_posix()
        safe(root, key)
        if path.is_file() and key != "manifest.json":
            files[key] = sha(path)
    return files


def _times(frame):
    times = pd.to_datetime(frame.time, format="mixed", errors="raise")
    if times.isna().any():
        raise ValueError("ambiguous observation")
    return times


def daily(frame, *, allow_missing=False):
    times = _times(frame)
    if times.duplicated().any():
        raise ValueError("ambiguous observation")
    ordered = times.sort_values()
    last = ordered[~ordered.dt.normalize().duplicated(keep="last")]
    if allow_missing:
        last = last[last.dt.hour >= CLOSE_HOUR]
    elif (last.dt.hour < CLOSE_HOUR).any():
        raise ValueError("missing close")
    return frame.loc[last.index].reset_index(drop=True)


def simulation_tables(frames, params):
    """Project verified observations once for both publishing and reopening."""
    returns = frames["results"]
    times = _times(returns)
    if returns.empty or times.duplicated().any():
        raise ValueError("empty or ambiguous returns")
    tail = times.max()
    if str(tail.date()) != params["end_date"]:
        raise ValueError("unexpected last observation")
    excluded = []
    if tail.hour < CLOSE_HOUR:
        excluded.append(str(tail.date()))
        returns = returns[times < tail.normalize()]
    if returns.empty:
        raise ValueError("missing close")
    results = daily(returns)
    days = set(results.time.str[:10])
    start, end = min(days), max(days)
    if start != params["start_date"]:
        raise ValueError("missing opening observation")

    def in_period(name):
        frame = frames[name]
        stamps = _times(frame)
        dates = stamps.dt.strftime("%Y-%m-%d")
        if (dates.isin(excluded) & (stamps.dt.hour >= CLOSE_HOUR)).any():
            raise ValueError("missing return close: " + name)
        if set(dates) - days - set(excluded):
            raise ValueError("unmatched return dates: " + name)
        return frame[dates.isin(days)].reset_index(drop=True)

    balances = daily(in_period("balances"), allow_missing=True)
    missing_balances = sorted(days - set(balances.time.str[:10]))
    positions = in_period("positions")
    stamp = _times(positions)
    last = stamp.groupby(stamp.dt.normalize()).transform("max")
    positions = positions[(stamp == last) & (stamp.dt.hour >= CLOSE_HOUR)].reset_index(drop=True)
    keys = ["time", "security", "side", "pindex"]
    if not positions.empty and positions.duplicated(keys).any():
        raise ValueError("ambiguous position")
    empty = balances[balances.total_value == balances.cash].time.str[:10]
    missing = sorted(days - set(positions.time.str[:10]) - set(empty))
    scope = dict(start=start, end=end, source_end=params["end_date"], excluded=excluded,
                 missing=dict(balances=missing_balances, positions=missing),
                 reasons=dict(excluded="pending_close", balances="no_closing_balance",
                              positions="no_closing_positions_or_verified_empty"))
    return dict(results=results, balances=balances, positions=positions,
                orders=in_period("orders")), scope


def _source_tables(db, raw):
    frames = {}
    for name in TABLES:
        path = raw / db.source.data_prefix / (name + ".parquet")
        frame = pd.read_parquet(path) if path.exists() else db.connection.table(name).df()
        if len(frame) != db.source.manifest["datasets"][name]["rows"]:
            raise ValueError("row count mismatch")
        frames[name] = frame
    return frames


def _events(raw, original, results, *, legacy=False):
    logs = original["datasets"].get("attribution_log", {})
    if logs.get("status") != "complete" or not logs.get("rows"):
        return None, []
    path, = [raw / f["path"] for f in logs["files"] if f["path"].endswith(".parquet")]
    events = pd.read_parquet(path)
    days = results.time.astype(str).str[:10]
    table = pd.DataFrame(dict(time=events.current_dt, event_type=events.event,
        event_id=[str(i) for i in range(len(events))], security=events.get("etf"),
        reason_code=events.get("action"), details_json=events.apply(
            lambda row: row.dropna().to_json(force_ascii=False, double_precision=15), axis=1)))
    mask = table.time.str[:10].between(days.min(), days.max())
    flows = [dict(time=v.current_dt, amount=v.amount)
             for v in events[(legacy | mask) & (events.event == "cash_adjustment")].itertuples()]
    return table[mask].reset_index(drop=True), flows


def _opening(params, results, balances):
    opening = params.get("initial_cash")
    return bool(opening and not balances.empty and results.time[0][:10] == balances.time[0][:10]
                and abs(balances.total_value[0]/opening-1-results.returns[0]) <= 1e-6)


def references(value):
    if isinstance(value, dict):
        if "path" in value and "sha256" in value:
            yield value
        for child in value.values():
            yield from references(child)
    elif isinstance(value, list):
        for child in value:
            yield from references(child)


def origin_id(strategy, original, snapshot):
    return digest([strategy, original["object"]["kind"], original["object"]["local_id"],
                   original["source"]["url"], snapshot])


def verified_execution(proof, params, doc, raw):
    import sys
    from .parameters import condition
    from scripts.research.backtest_source import prepare_code
    base,source,token=proof["baseline"],proof["source"],proof["token"]
    if (doc["object"]["kind"]!="backtest" or doc["object"]["local_id"]!=proof["ordinal"]
        or not proof["run"] or not proof["study"] or not token.startswith("bt-")
        or hashlib.sha256(source.encode()).hexdigest()!=base["logic_sha256"]
        or condition(proof["scenario"])!=condition(params)):
        raise ValueError("wrong execution origin")
    from .parameters import candidate_changes
    changes,_=candidate_changes(base,params,allow_window=True)
    code=safe(raw,doc["code"]["path"])
    actual=code.read_text("utf8").strip()
    if (sha(code)!=doc["code"]["sha256"] or actual!=prepare_code(source,changes,token).strip()
        or hashlib.sha256(actual.encode()).hexdigest()!=proof["executed_sha256"]):
        raise ValueError("unexplained source difference")
    receipt=proof["receipt"]
    if (type(proof["offline"]) is not bool or
        not receipt.startswith("offline-" if proof["offline"] else "https://www.joinquant.com/algorithm/backtest/detail?backtestId=")
        or proof["receipt_binding"]!=hashlib.sha256(json.dumps([receipt,token,proof["executed_sha256"]]).encode()).hexdigest()):
        raise ValueError("receipt mismatch")
    settings=read(safe(raw,doc["code"]["params"]["path"]))["research_params"]
    if settings["name"]!=proof["target"]:
        raise ValueError("wrong target")
    return digest([params["project_id"],proof["offline"],token,proof["target"],proof["ordinal"]])


def check_scenario(params, doc, raw, proof=None):
    if proof and proof["token"].startswith("jq93"):
        from .deployment import verify_archived
        if doc["object"]["kind"] != "backtest":
            raise ValueError("not a deployed backtest")
        return verify_archived(proof, params, doc, raw)
    if not {"scenario_id","universe","logic_sha256","project_id","start_date","end_date"} <= params.keys():
        raise ValueError("missing scenario fields")
    if not is_valid_scenario_id(params["scenario_id"]) or not params["universe"]:
        raise ValueError("invalid scenario")
    if proof is not None:
        execution=verified_execution(proof,params,doc,raw)
    elif params["logic_sha256"] != doc["code"]["sha256"]:
        raise ValueError("wrong strategy version")
    if doc["object"]["kind"] == "simulation":
        if (params["snapshot"] != doc["streams"]["data"]["cursor"]
                or params["history"] != doc["code"]["history_versions"]
                or params["end_date"] != doc["streams"]["data"]["cursors"]["results"][:10]
                or params["start_date"] != read(raw / doc["code"]["params"]["path"])["start_date"]):
            raise ValueError("wrong simulation cutoff or code history")
    if doc["object"]["kind"] == "backtest":
        if not {"frequency", "initial_cash", "commission", "parameters"} <= params.keys():
            raise ValueError("incomplete backtest conditions")
        settings = read(raw / doc["code"]["params"]["path"])["research_params"]
        for key in ("start_date", "end_date", "initial_cash", "frequency"):
            if str(params[key]) != str(settings[key]).split(" ")[0]:
                raise ValueError("settings drift: " + key)
        if "commission" in params:
            fee = float(params["commission"])
            orders = pd.read_parquet(raw / "data/orders.parquet") if (raw / "data/orders.parquet").exists() else None
            if orders is not None and not (orders.filled * orders.price * fee).round(2).eq(orders.commission).all():
                raise ValueError("commission differs from recorded orders")
        log = doc["datasets"].get("attribution_log", {})
        if log.get("status") != "complete" or not log.get("rows"):
            raise ValueError("missing frozen parameter evidence")
        evidence, = [safe(raw, f["path"]) for f in log["files"] if f["path"].endswith(".parquet")]
        frozen = pd.read_parquet(evidence, columns=["params"]).params.dropna().unique()
        if not len(frozen):
            raise ValueError("no frozen parameters")
        for entry in frozen:
            actual = json.loads(entry)
            if proof and (actual.get("audit_token")!=proof["token"] or actual.get("audit_path")!="jq_auto_audit/"+proof["token"]+".jsonl"):
                raise ValueError("wrong audit identity")
            for key in ("audit_token", "audit_path"):
                actual.pop(key, None)
            if actual != params["parameters"]:
                raise ValueError("wrong frozen parameters")
        if doc["object"]["status"] != "done":
            raise ValueError("unfinished backtest")
    if proof is not None:
        return execution


def validate(root):
    doc = read(root / "manifest.json")
    if doc.get("schema_version") not in VERSIONS:
        return validate_result_package(root)
    if "events_contract" in doc and doc["events_contract"] != "events/1":
        raise ValueError("unknown event contract")
    check_tree(root)
    body = dict(doc)
    if body.pop("package_sha256", None) != digest(body) or inventory(root) != doc["files"]:
        raise ValueError("delivery content changed")
    if not set(("condition", "object", "snapshot_id", "source_sha256", "rows", "extensions",
                "opening_verified", "cash_flow")).issubset(doc):
        raise ValueError("incomplete delivery")
    raw = root / "source"
    params = read(root / "config/scenario.json")
    with open_analysis_database(raw, snapshot_id=doc["snapshot_id"]) as db:
        src = db.source
        proof=doc.get("execution")
        run=check_scenario(params,src.manifest,raw,proof) or origin_id(params["project_id"],src.manifest,doc["snapshot_id"])
        if doc["object"]["scenario_id"] != params["scenario_id"] or (
                "delivery_id" in doc and doc["object"]["run_id"] != run):
            raise ValueError("wrong delivery identity")
        if (src.kind != doc["object"]["kind"] or not src.kind.startswith("joinquant_")
                or doc["condition"] != digest(params)
                or doc["object"]["strategy_id"] != params["project_id"]
                or doc["source_sha256"] != sha(raw / "manifest.json")):
            raise ValueError("wrong source identity")
        for ref in references([src.manifest["code"], src.manifest["datasets"]]):
            if sha(safe(raw, ref["path"])) != ref["sha256"]:
                raise ValueError("unverified source file")
        for ref in references(doc["extensions"]):
            if sha(safe(root, ref["path"])) != ref["sha256"]:
                raise ValueError("unverified extension")
        ext = doc["extensions"].get("events", {})
        if "version" in ext or doc.get("events_contract") == "events/1":
            observed = event_metadata(pd.read_parquet(root / "data/events.parquet"))
            if any(ext.get(k) != value for k, value in observed.items()):
                raise ValueError("event metadata mismatch")
        current = doc["schema_version"] == SIM_VERSION
        if not current and "coverage" in doc:
            raise ValueError("unexpected coverage")
        if current or src.kind == "joinquant_simulation":
            if src.kind != "joinquant_simulation" or not doc["snapshot_id"]:
                raise ValueError("wrong simulation identity")
            expected = _source_tables(db, raw)
            if current:
                expected, scope = simulation_tables(expected, params)
                if doc.get("coverage") != scope:
                    raise ValueError("changed simulation coverage")
            else:
                for name in ("results", "balances"):
                    reduced = daily(expected[name])
                    if len(reduced) != len(expected[name]):
                        expected[name] = reduced
            events, flows = _events(raw, src.manifest, expected["results"], legacy=not current)
            if (doc["cash_flow"] != flow_evidence(doc["snapshot_id"], flows)
                    or doc["opening_verified"] != _opening(params, expected["results"], expected["balances"])):
                raise ValueError("changed account evidence")
            if events is not None:
                path = root / "data/events.parquet"
                if (doc.get("events_contract") != "events/1"
                        or doc["extensions"] != _event_extension(events, path)
                        or not events.equals(pd.read_parquet(path))):
                    raise ValueError("changed simulation events")
            elif doc["extensions"] or "events_contract" in doc:
                raise ValueError("unexpected simulation events")
        for name in TABLES:
            if not (root / "data" / (name + ".parquet")).is_file():
                raise ValueError("missing common table")
            data = root / "data" / (name + ".parquet")
            frame = pd.read_parquet(data)
            original = raw / src.data_prefix / data.name
            if len(frame) != doc["rows"][name]:
                raise ValueError("wrong delivered row count")
            if current or (src.kind == "joinquant_simulation" and name in ("results", "balances")):
                if not expected[name].equals(frame):
                    raise ValueError("delivered facts differ from source: " + name)
            elif original.exists() and sha(data) != sha(original):
                raise ValueError("delivered facts differ from source")
            if not original.exists() and len(frame):
                raise ValueError("expected empty table")
    return doc


def flow_evidence(snapshot, flows):
    status = "recorded"
    if snapshot and (not flows or any(pd.isna(event.get("amount")) for event in flows)):
        status = "unverified"
    return dict(status=status, events=flows)


def deliver(source, out, config, snapshot=None, proof=None):
    source, out = source.resolve(), out.resolve()
    if out.exists() or source in out.parents:
        raise ValueError("need a new independent destination")
    from .market_data.storage import publish_directory
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as tmp:
        stage = Path(tmp) / "package"
        doc = _build(source, stage, config, snapshot, proof)
        if out.exists():
            raise FileExistsError(out)
        publish_directory(stage, out)
    return doc


def _build(source, out, config, snapshot, proof):
    with open_analysis_database(source, snapshot_id=snapshot) as db:
        src = db.source
        if src.kind == "local_research":
            if snapshot is not None or config is not None or proof is not None:
                raise ValueError("use the embedded local configuration")
            check_tree(source)
            shutil.copytree(source, out, symlinks=True)
            return validate(out)
        if not src.kind.startswith("joinquant_") or config is None:
            raise ValueError("expected a verified archive and explicit config")
        params = read(config)
        original = src.manifest
        run=check_scenario(params,original,source,proof) or origin_id(params["project_id"],original,snapshot)
        if proof is None and source.parent.parent.name != params["project_id"]:
            raise ValueError("wrong project")
        raw = out / "source"
        refs = list(references(original["code"])) + list(references(original["datasets"]))
        if proof and "history" in proof:
            refs.append(original["research_response"])
            if original["gate"]["exceptions"] == ["performance_profile:missing_at_source"]:
                refs.append(dict(original["code"]["params"], path="params.json"))
        for item in refs:
            path = safe(source, item["path"])
            if sha(path) != item["sha256"]:
                raise ValueError("archive drift: " + item["path"])
        for rel in {"manifest.json", *(item["path"] for item in refs)}:
            target = safe(raw, rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / rel, target)
        save(out / "config/scenario.json", params)
        data = out / "data"
        data.mkdir()
        frames = _source_tables(db, raw)
        simulation = src.kind == "joinquant_simulation"
        if simulation:
            frames, scope = simulation_tables(frames, params)
        for name, frame in frames.items():
            target = data / (name + ".parquet")
            path = raw / src.data_prefix / target.name
            if not simulation and name in ("results", "balances") and len(daily(frame)) != len(frame):
                raise ValueError("unexpected intraday results")
            if not simulation and path.exists():
                shutil.copyfile(path, target)
            else:
                frame.to_parquet(target, index=False)
        rows = {name: len(frame) for name, frame in frames.items()}
        extensions = {}
        table, flows = _events(raw, original, frames["results"])
        if table is not None:
            dest = data / "events.parquet"
            table.to_parquet(dest, index=False)
            extensions = _event_extension(table, dest)
        verified = _opening(params, frames["results"], frames["balances"])
        flow = flow_evidence(snapshot, flows)
        doc = dict(opening_verified=verified, cash_flow=flow, schema_version=VERSION, condition=digest(params), rows=rows,
            object=dict(kind=src.kind, status="complete", strategy_id=params["project_id"],
                        scenario_id=params["scenario_id"], run_id=run),
            delivery_id=uuid.uuid4().hex,
            snapshot_id=snapshot, source_sha256=sha(raw / "manifest.json"),
            extensions=extensions, files=inventory(out))
        if simulation:
            doc.update(schema_version=SIM_VERSION, coverage=scope)
        if extensions:
            doc["events_contract"] = "events/1"
        if proof is not None:
            doc["execution"]=proof
        save(out / "manifest.json", dict(doc, package_sha256=digest(doc)))
    return validate(out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--snapshot")
    args = parser.parse_args()
    print(deliver(args.source, args.out, args.config, args.snapshot)["object"])
