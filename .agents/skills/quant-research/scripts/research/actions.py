"""Small offline actions behind the existing local command."""

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from scripts.project_paths import project_root

ROOT = project_root()
TABLES = ("results", "balances", "orders", "positions")


def register(commands):
    def command(name, handler):
        parser = commands.add_parser(name)
        parser.set_defaults(handler=handler)
        return parser

    p = command("study", study)
    p.add_argument(
        "operation", choices=["question", "link", "show", "find", "note", "review", "archive"]
    )
    for key in (
        "id",
        "text",
        "author",
        "scope",
        "revises",
        "strategy",
        "run-id",
        "evidence",
    ):
        p.add_argument("--" + key)
    p.add_argument("--package", type=Path)
    p.add_argument("--archive", type=Path)
    p.add_argument("--bundle", type=Path, action="append", default=[])
    p.add_argument("--include", action="append", default=[])
    p = command("expand", expand)
    p.add_argument("--baseline", required=True, type=Path)
    p.add_argument(
        "--axis", action="append", required=True, help="field=[1,2] or field=1:2:1"
    )
    p.add_argument("--product", action="store_true")
    p.add_argument("--select")
    p.add_argument("--out", type=Path)
    p = command("coverage", coverage)
    p.add_argument("--strategy", required=True)
    p.add_argument("--targets", type=Path, required=True)
    p.add_argument("--cases", type=Path)
    p.add_argument("--archive", type=Path)
    p.add_argument("--id")
    p = command("history", history)
    p.add_argument("--config", type=Path, required=True)
    p.add_argument("--package", type=Path, action="append")
    for name in ("verify", "read", "deliver"):
        p = command(name, data)
        p.add_argument("--source", type=Path, required=True)
        p.add_argument("--snapshot")
        if name == "read":
            p.add_argument("--table", choices=TABLES, required=True)
            p.add_argument("--limit", type=int, default=5)
            p.add_argument("--offset", type=int, default=0)
        if name == "deliver":
            p.add_argument("--execution", type=Path)
            p.add_argument("--config", type=Path)
            p.add_argument("--out", type=Path, required=True)


def respond(args):
    try:
        payload = args.handler(args)
        print(
            json.dumps(
                dict(status="complete", **payload), ensure_ascii=False, allow_nan=False
            )
        )
        return 0
    except Exception as exc:
        path = getattr(args, "out", None)
        print(
            json.dumps(
                dict(
                    status="failed",
                    reason=str(exc),
                    error=type(exc).__name__,
                    output_exists=bool(path and path.exists()),
                ),
                ensure_ascii=False,
            )
        )
        return 2


def identity(root):
    from .delivery import read, validate, origin_id, VERSIONS
    from .parameters import condition

    doc = validate(root)
    obj = dict(doc["object"])
    params = read(root / "config/scenario.json")
    if doc["schema_version"] in VERSIONS:
        source = read(root / "source/manifest.json")
        obj["delivery_id"] = doc.get("delivery_id", obj["run_id"])
        if doc.get("execution"):
            obj["offline"]=doc["execution"]["offline"]
            obj["study"]=doc["execution"]["study"]
        else:
            obj["run_id"] = origin_id(obj["strategy_id"], source, doc["snapshot_id"])
        if "coverage" in doc:
            obj["coverage"] = doc["coverage"]
        obj["native_id"] = source["object"]["local_id"]
        obj["snapshot"] = doc["snapshot_id"]
        obj["source_hash"] = doc["source_sha256"]
    else:
        obj["snapshot"] = read(root / "config/project-run.json")["snapshot_id"]
    obj.pop("status", None)
    return dict(
        **obj,
        path=str(root.resolve()),
        condition=condition(params),
        content=doc["package_sha256"],
        logic=params.get("logic_sha256"),
    )


def require_study(directory, name, project):
    path = directory / "research-notes.jsonl"
    if path.is_file():
        for line in path.read_text("utf8").splitlines():
            row = json.loads(line)
            if row["op"] == "question" and row["study"] == name and row["strategy"] == project:
                return
    raise ValueError("unknown study or wrong project")


def study(args):
    from .study_archive import export, load, check_text

    path = ROOT / ".local/research-notes.jsonl"
    archived = []
    if args.archive and args.operation != "archive":
        if args.operation not in ("show", "find", "note", "review"):
            raise ValueError("archived evidence is immutable")
        archived = load(args.archive, identity, ROOT)
        path = args.archive / "revisions.jsonl"
    rows = (
        [json.loads(line) for line in path.read_text("utf8").splitlines()]
        if path.exists()
        else []
    )
    if archived:
        if any(r.get("op") not in ("note", "review") for r in rows):
            raise ValueError("invalid archived revision")
        rows = archived + rows
    op = args.operation
    if getattr(args, "bundle", None) and op != "archive":
        raise ValueError("--bundle requires archive")
    if op == "archive":
        return export(rows, {args.id, *args.include}, args.archive, identity, ROOT, args.bundle)
    if op == "find":
        if not args.run_id:
            raise ValueError("need --run-id")
        return dict(links=[r for r in rows if r.get("run_id") == args.run_id])
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", args.id or ""):
        raise ValueError("need a study id")
    prior = [r for r in rows if r["study"] == args.id]
    if bool(prior) == (op == "question"):
        raise ValueError("study already exists" if prior else "unknown study")
    if op == "show":
        return dict(
            records=prior,
            executions=len({r["run_id"] for r in prior if r["op"] == "link"}),
        )
    row = dict(
        study=args.id,
        op=op,
        record=uuid.uuid4().hex,
        time=datetime.now(timezone.utc).isoformat(),
    )
    if op == "link":
        if not args.package:
            raise ValueError("need --package")
        ref = identity(args.package)
        if ref["strategy_id"] != prior[0]["strategy"]:
            raise ValueError("wrong strategy")
        for old in prior:
            if old.get("run_id")==ref["run_id"] and old["op"]=="link":
                if old["reference"]["content"] != ref["content"]:
                    raise ValueError("conflicting execution")
                return dict(record=old,path=str(path),reused=True)
        row.update(run_id=ref["run_id"], reference=ref)
    else:
        if not (args.text or "").strip():
            raise ValueError("need non-sensitive text")
        row.update(text=args.text)
        if op == "question":
            if not args.strategy:
                raise ValueError("need --strategy")
            row.update(strategy=args.strategy)
        else:
            if not args.author or not args.scope or not args.evidence:
                raise ValueError("need author, scope and evidence")
            if args.revises and not any(
                r["op"] == op and r["record"] == args.revises for r in prior
            ):
                raise ValueError("unknown earlier record")
            links = [r["record"] for r in prior if r["op"] == "link"]
            if not links:
                raise ValueError("link evidence first")
            row.update(
                author=args.author,
                scope=args.scope,
                evidence=args.evidence,
                revises=args.revises,
                links=links,
            )
    check_text(row)
    with path.open("a", encoding="utf8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    return dict(record=row, path=str(path))


def expand(args):
    from .parameters import preview
    from .delivery import read, save
    from .local_quant_research.runner import _contains_sensitive_key

    base = read(args.baseline)
    if _contains_sensitive_key(base):
        raise ValueError("sensitive configuration")
    rows = list(preview(base, args.axis, args.product))
    if args.select:
        selected = next((r for r in rows if r["scenario_id"] == args.select), None)
        if not selected:
            raise ValueError("unknown case")
        if args.out:
            if (
                args.out.resolve().is_relative_to(args.baseline.resolve().parent)
                and (args.baseline.parent / "manifest.json").exists()
            ):
                raise ValueError("cannot write into a source archive")
            save(args.out, selected["params"])
        return dict(selected=selected, output=str(args.out) if args.out else None)
    if args.out:
        raise ValueError("select one case before saving")
    for row in rows:
        row.pop("params")
    return dict(count=len(rows), unique=len({r["condition"] for r in rows}), cases=rows)


def coverage(args):
    from .coverage import reconcile
    from .delivery import read
    from types import SimpleNamespace

    if not re.fullmatch(r"strategy-[0-9]+", args.strategy):
        raise ValueError("expected local strategy id")
    if (args.archive or args.cases) and not args.id:
        raise ValueError("need --id to match study executions")
    references = []
    if args.id:
        query = SimpleNamespace(id=args.id, archive=args.archive, operation="show")
        records = study(query)["records"]
        if records[0]["strategy"] != args.strategy:
            raise ValueError("study strategy mismatch")
        for row in records:
            if row["op"] == "link":
                ref = row["reference"]
                if not args.archive and identity(Path(ref["path"])) != ref:
                    raise ValueError("changed registered evidence")
                references.append(ref)
    cases = []
    if args.cases:
        preview = read(args.cases)
        cases = preview["cases"]
        if not cases or preview["status"] != "complete" or preview["count"] != len(cases):
            raise ValueError("invalid parameter preview")
    return reconcile(ROOT / "joinquant/strategies" / args.strategy,
                     read(args.targets), references, cases)


def history(args):
    from .local_quant_research.runner import (
        load_run_config,
        _v2_identity,
        compute_run_id,
        canonical_digest,
    )
    from .market_data.query import open_snapshot
    from .parameters import condition
    from .delivery import read

    cfg = load_run_config(args.config, repo_root=ROOT)
    market = ROOT / ".local/market-data"
    open_snapshot(cfg.snapshot_id, root=market)
    snapshot = read(market / "snapshots" / (cfg.snapshot_id + ".json"))
    if snapshot["selection"] != cfg.snapshot_requirements:
        raise ValueError("snapshot requirements differ")
    _, config, code, inputs, _, _ = _v2_identity(
        cfg, repo_root=ROOT, config_path=args.config
    )
    expected = compute_run_id(canonical_digest(snapshot), config, code)
    params = inputs["scenario_document"]
    paths = args.package or sorted(
        (ROOT / ".local/quant-research" / params["project_id"]).glob("*/manifest.json")
    )
    candidates = []
    for item in paths:
        path = item if args.package else item.parent
        ref = identity(path)
        differences = []
        if ref["kind"] != "local_research":
            differences.append("platform")
        else:
            code_id = read(path / "config/code-identity.json")
            old_code = canonical_digest(
                dict(
                    code_identity=dict(schema_version=1, files=code_id["files"]),
                    runtime_lock=read(path / "evidence/runtime-lock.json"),
                )
            )
            if old_code != code:
                differences.append("code_or_runtime")
            if code_id["inputs"]["declared_inputs"] != inputs["declared_inputs"]:
                differences.append("declared_inputs")
        if ref["snapshot"] != cfg.snapshot_id:
            differences.append("snapshot")
        if ref["condition"] != condition(params):
            differences.append("parameters")
        if not differences and ref["run_id"] != expected:
            differences.append("execution_or_config_identity")
        ref.update(
            differences=differences,
            conflict="parameters" in differences
            and ref["scenario_id"] == params["scenario_id"],
            exact=not differences and ref["run_id"] == expected,
        )
        candidates.append(ref)
    return dict(expected=expected, candidates=candidates)


def data(args):
    import pandas as pd
    from .delivery import VERSIONS, read, deliver, sha, digest

    root = args.source.resolve()
    if args.action == "deliver":
        if args.out.resolve().is_relative_to(root):
            raise ValueError("destination must be independent")
        proof=read(args.execution) if args.execution else None
        if proof:
            require_study(ROOT / ".local", proof["study"], read(args.config)["project_id"])
        if args.out.exists():
            ref = identity(args.out)
            source_doc = read(root / "manifest.json")
            if args.config:
                matches = (
                    ref.get("source_hash") == sha(root / "manifest.json")
                    and ref["snapshot"] == args.snapshot
                    and digest(read(args.config))
                    == digest(read(args.out / "config/scenario.json"))
                )
                if matches:
                    source, _ = archive(root, args.snapshot)
                    existing=read(args.out/"manifest.json").get("execution")
                    matches = existing==proof and (proof is not None or source["run_id"]==ref["run_id"])
            else:
                matches = (
                    source_doc["object"]["kind"] == "local_research"
                    and args.snapshot is None
                    and identity(root)["content"] == ref["content"]
                )
            if not matches:
                raise ValueError("existing destination conflicts with request")
            return dict(package=ref, reused=True)
        deliver(root, args.out, args.config, args.snapshot,proof)
        return dict(package=identity(args.out), reused=False)
    doc = read(root / "manifest.json")
    if (
        doc.get("schema_version") in VERSIONS
        or doc["object"]["kind"] == "local_research"
    ):
        ref = identity(root)
        if args.snapshot and args.snapshot != ref["snapshot"]:
            raise ValueError("wrong snapshot")
        if args.action == "read":
            frame = pd.read_parquet(root / "data" / (args.table + ".parquet"))
    else:
        ref, frame = archive(root, args.snapshot, getattr(args, "table", None))
    if args.action == "verify":
        return dict(source=ref)
    if not 1 <= args.limit <= 1000 or args.offset < 0:
        raise ValueError("invalid page")
    page = frame.iloc[args.offset : args.offset + args.limit]
    return dict(
        source=ref,
        table=args.table,
        total=len(frame),
        rows=json.loads(page.to_json(orient="records", double_precision=15)),
    )


def archive(root, snapshot, table=None):
    from .delivery import read, sha, references, safe, origin_id
    from .analysis_data.views import open_analysis_database

    frame = None
    doc = read(root / "manifest.json")
    with open_analysis_database(root, snapshot_id=snapshot) as db:
        for item in references([doc["code"], doc["datasets"]]):
            if sha(safe(root, item["path"])) != item["sha256"]:
                raise ValueError("archive drift")
        ref = dict(
            path=str(root),
            kind=db.source.kind,
            native_id=doc["object"]["local_id"],
            snapshot=snapshot,
            source_hash=sha(root / "manifest.json"),
            run_id=origin_id(root.parent.parent.name, doc, snapshot),
        )
        if table:
            frame = db.connection.table(table).df()
    return ref, frame
