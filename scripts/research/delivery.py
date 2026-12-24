"""Offline handoff. Preserve original archive evidence alongside the four analysis tables."""
import argparse
import hashlib
import json
import shutil
import uuid
from pathlib import Path

import pandas as pd

from scripts.research.analysis_data.views import open_analysis_database
from scripts.research.result_contract import is_valid_scenario_id
from scripts.research.result_package import validate_result_package

VERSION = "research-delivery/1"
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
    expected = (set(doc["files"]) if doc["schema_version"] == VERSION
                else {f["path"] for f in references(doc)})
    if files != expected | {"manifest.json"}:
        raise ValueError("unlisted or missing package files")


def event_metadata(table):
    if table.event_id.isna().any() or not table.event_id.is_unique:
        raise ValueError("ambiguous events")
    return dict(version="events/1", unique_key=["event_id"], rows=len(table),
                start=None if table.empty else table.time.min(),
                end=None if table.empty else table.time.max())


def inventory(root):
    files = {}
    for path in root.rglob("*"):
        key = path.relative_to(root).as_posix()
        safe(root, key)
        if path.is_file() and key != "manifest.json":
            files[key] = sha(path)
    return files


def daily(frame):
    times = pd.to_datetime(frame.time, format="mixed", errors="raise")
    if times.isna().any() or times.duplicated().any():
        raise ValueError("ambiguous observation")
    ordered = frame.loc[times.sort_values().index]
    days = times.loc[ordered.index].dt.normalize()
    result = ordered.loc[~days.duplicated(keep="last")]
    if (times.loc[result.index].dt.hour < 15).any():
        raise ValueError("missing close")
    return result.reset_index(drop=True)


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
    tools=str(Path(__file__).resolve().parents[2]/".agents/skills/joinquant-archive-sync/scripts")
    if tools not in sys.path:
        sys.path.insert(0,tools)
    from joinquant_sync.backtest_source import prepare_code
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
    if doc.get("schema_version") != VERSION:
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
        for name in TABLES:
            if not (root / "data" / (name + ".parquet")).is_file():
                raise ValueError("missing common table")
            data = root / "data" / (name + ".parquet")
            frame = pd.read_parquet(data)
            original = raw / src.data_prefix / data.name
            if len(frame) != doc["rows"][name]:
                raise ValueError("wrong delivered row count")
            if original.exists() and sha(data) != sha(original):
                if not doc["snapshot_id"] or name not in ("results", "balances") or not (
                        daily(pd.read_parquet(original)).equals(frame)):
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
        rows = {}
        for name in TABLES:
            target = data / (name + ".parquet")
            path = raw / src.data_prefix / target.name
            if path.exists():
                shutil.copyfile(path, target)
            else:
                db.connection.table(name).df().to_parquet(target, index=False)
            frame = pd.read_parquet(target)
            if len(frame) != original["datasets"][name]["rows"]:
                raise ValueError("row count mismatch")
            if name in ("results", "balances"):
                reduced = daily(frame)
                if len(frame) != len(reduced):
                    if not snapshot:
                        raise ValueError("unexpected intraday results")
                    reduced.to_parquet(target, index=False)
                frame = reduced
            rows[name] = len(frame)
        extensions = {}
        flows = []
        logs = original["datasets"].get("attribution_log", {})
        if logs.get("status") == "complete" and logs.get("rows"):
            path, = [raw / f["path"] for f in logs["files"] if f["path"].endswith(".parquet")]
            events = pd.read_parquet(path)
            for event in events[events.event == "cash_adjustment"].itertuples():
                flows.append(dict(time=event.current_dt, amount=event.amount))
            table = pd.DataFrame(dict(time=events.current_dt, event_type=events.event,
                event_id=[str(i) for i in range(len(events))], security=events.get("etf"),
                reason_code=events.get("action"), details_json=events.apply(
                    lambda row: row.dropna().to_json(force_ascii=False, double_precision=15), axis=1)))
            # Lifecycle events can fall before the first trading day. Keep them in source.
            days = pd.read_parquet(data / "results.parquet").time.astype(str).str[:10]
            table = table[table.time.str[:10].between(days.min(), days.max())]
            dest = data / "events.parquet"
            table.to_parquet(dest, index=False)
            extensions["events"] = dict(**event_metadata(table), status="complete", schema=[dict(name=k) for k in table],
                files=[dict(path="data/events.parquet", sha256=sha(dest))])
        results = pd.read_parquet(data / "results.parquet")
        balances = pd.read_parquet(data / "balances.parquet")
        opening = params.get("initial_cash")
        verified = bool(opening and results.time[0][:10] == balances.time[0][:10]
                        and abs(balances.total_value[0]/opening-1-results.returns[0]) <= 1e-6)
        flow = flow_evidence(snapshot, flows)
        doc = dict(opening_verified=verified, cash_flow=flow, schema_version=VERSION, condition=digest(params), rows=rows,
            object=dict(kind=src.kind, status="complete", strategy_id=params["project_id"],
                        scenario_id=params["scenario_id"], run_id=run),
            delivery_id=uuid.uuid4().hex,
            snapshot_id=snapshot, source_sha256=sha(raw / "manifest.json"),
            extensions=extensions, files=inventory(out))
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
