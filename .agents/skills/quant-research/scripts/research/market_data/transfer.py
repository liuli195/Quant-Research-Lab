"""Offline export requests and immutable, verified imports."""
import hashlib
import json
import tempfile
import uuid
from datetime import date
from pathlib import Path

from .contracts import ALLOCATION_STOCK
from .contracts import MARKET_DATA_FIELDS, SnapshotSelection
from .joinquant_export import ExportRequest, render_export_program, verify_transfer
from .storage import import_batch, create_snapshot, publish_directory


def register(commands):
    prepare_cmd = commands.add_parser("prepare", help="只生成导出请求，不接入云端")
    prepare_cmd.add_argument("--security", action="append", required=True)
    prepare_cmd.add_argument("--end", required=True)
    prepare_cmd.add_argument("--out", type=Path, required=True)
    prepare_cmd.set_defaults(handler=prepare)
    for name, handler in (("receive", receive), ("receive-mixed", receive_mixed), ("benchmarks", benchmarks)):
        cmd = commands.add_parser(name)
        cmd.add_argument("--root", type=Path, required=True)
        cmd.add_argument("--source", type=Path, required=True)
        if name == "receive-mixed":
            cmd.add_argument("--security", action="append")
        cmd.set_defaults(handler=handler)


def program(request):
    spec = ExportRequest(request["securities"], MARKET_DATA_FIELDS, request["end"])
    return render_export_program(spec, prefix=request["prefix"]).encode("utf8")


def prepare(args):
    request = dict(securities=[key.strip() for key in args.security], end=args.end, prefix=uuid.uuid4().hex + "-")
    data = program(request)
    request["sha256"] = hashlib.sha256(data).hexdigest()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.out.parent) as temp:
        folder = Path(temp) / "request"
        folder.mkdir()
        (folder / "export.py").write_bytes(data)
        (folder / "request.json").write_text(json.dumps(request), "utf8")
        if args.out.exists():
            raise FileExistsError(args.out)
        publish_directory(folder, args.out)
    return request


def _read_pair(folder, request, stage):
    receipt = json.loads((folder / "receipt.json").read_text("utf8"))
    for key in ("market_data", "corporate_actions"):
        item = receipt[key]
        filename = key.replace("_", "-") + ".csv"
        if item["remote_path"] != request["prefix"] + filename:
            raise ValueError("wrong transfer identity")
        target = stage / filename
        target.write_bytes((folder / filename).read_bytes())
        check = verify_transfer(local_file=target, remote_sha256=item["sha256"],
                                remote_cleaned=receipt.get("remote_cleaned") is True)
        if check.status != "complete" or target.stat().st_size != item["bytes"]:
            raise ValueError(f"transfer verification failed for {key}: {check.reasons}")
    return receipt


def _check_events(batch, securities):
    import pyarrow.parquet as pq

    seen = set()
    for item in pq.read_table(batch.path / "corporate-actions.parquet").to_pylist():
        if item["security"] not in securities:
            raise ValueError("unexpected corporate action security")
        key = (item["security"], item["effective_date"], item["event_type"])
        if item["status"] == "active":
            if key in seen:
                raise ValueError(f"ambiguous duplicate event: {key}")
            seen.add(key)


def receive(args):
    from .economic_returns import snapshot_return_panel
    from .query import open_snapshot

    request = json.loads((args.source / "request.json").read_text("utf8"))
    data = program(request)
    if (not request["prefix"] or hashlib.sha256(data).hexdigest() != request["sha256"]
            or (args.source / "export.py").read_bytes() != data):
        raise ValueError("export request changed")
    args.root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.root) as temp:
        stage = Path(temp)
        receipt = _read_pair(args.source, request, stage)
        common = dict(source=dict(name="joinquant", environment="research"),
                      asset_type="etf", frequency="1d", fields=list(MARKET_DATA_FIELDS),
                      price_semantics=dict(fq=None, skip_paused=False))
        actions = receipt["corporate_actions"]
        manifest = dict(common, schema_version=3, export_code_sha256=request["sha256"],
                        corporate_actions=dict(status=actions["status"],
                            knowledge_cutoff_date=request["end"],
                            source=dict(name="joinquant", dataset="finance.FUND_DIVIDEND")))
        inputs = dict(csv_path=stage / "market-data.csv", manifest=manifest,
                      corporate_actions_csv_path=stage / "corporate-actions.csv")
        batch = import_batch(root=stage, **inputs)
        _check_events(batch, request["securities"])
        actual = batch.manifest["securities"]
        reported = receipt["market_data"]
        expected = sorted((r["security"], r["first_market_date"], r["last_market_date"],
                           r["market_rows"]) for r in reported["securities"])
        if (sorted(request["securities"]) != sorted(r["security"] for r in actual)
                or expected != sorted((r["security"], r["start_date"], r["end_date"], r["rows"])
                                      for r in actual)
                or sum(r["rows"] for r in actual) != reported["rows"]
                or any(r["end_date"] != request["end"] for r in actual)
                or actions["rows"] != batch.manifest["corporate_actions"]["rows"]):
            raise ValueError("transfer coverage mismatch")
        selection = SnapshotSelection(**common, securities=sorted(request["securities"]),
                                      start_date=min(r["start_date"] for r in actual),
                                      end_date=request["end"])
        snapshot = create_snapshot(root=stage, batch_ids=[batch.batch_id], selection=selection)
        view = open_snapshot(snapshot.snapshot_id, root=stage)
        snapshot_return_panel(view)
        stored = import_batch(root=args.root, **inputs)
        if stored.batch_id != batch.batch_id:
            raise ValueError("batch identity changed")
        result = create_snapshot(root=args.root, batch_ids=[stored.batch_id], selection=selection)
        return dict(snapshot=result.snapshot_id, batch=stored.batch_id, rows=len(view.rows))


def benchmarks(args):
    from .benchmark_sets import (SourcePayload, open_benchmark_set, from_sources)

    source = open_benchmark_set(args.source)
    dates = source.manifest["requested_range"]
    inputs = []
    for item in source.manifest["sources"]:
        path = source.root / item["path"]
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise ValueError("changed benchmark source")
        inputs.append(SourcePayload(item["name"], path.name, item["provider"], item["source_id"],
                                    item["url"], item["content_type"], data))
    args.root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.root) as temp:
        checked = from_sources(Path(temp), date.fromisoformat(dates["start"]),
                               date.fromisoformat(dates["end"]), inputs)
        if checked.benchmark_set_id != source.benchmark_set_id or checked.manifest != source.manifest:
            raise ValueError("benchmark reconstruction mismatch")
        target = args.root / "benchmark-sets" / checked.benchmark_set_id
        target.parent.mkdir(exist_ok=True)
        if target.exists():
            if open_benchmark_set(target).manifest != checked.manifest:
                raise ValueError("benchmark collision")
        else:
            publish_directory(checked.root, target)
    return dict(benchmark_set=checked.benchmark_set_id)


def receive_mixed(args):
    """Import an offline, explicitly sourced stock + ETF export without a cloud request."""
    from .query import open_snapshot
    from .economic_returns import snapshot_return_panel

    manifest = json.loads((args.source / "manifest.json").read_text("utf8"))
    if manifest["asset_type"] != "mixed" or manifest["fields"] != list(MARKET_DATA_FIELDS):
        raise ValueError("expected full mixed raw market data")
    inputs = dict(csv_path=args.source / "prices.csv", manifest=manifest,
                  corporate_actions_csv_path=args.source / "actions.csv")
    args.root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.root) as temp:
        stage = Path(temp)
        batch = import_batch(root=stage, **inputs)
        actual = batch.manifest["securities"]
        available = {r["security"] for r in actual}
        securities = sorted(args.security or available)
        if ALLOCATION_STOCK not in securities or not set(securities) <= available:
            raise ValueError("expected a covered stock selection including 600900.XSHG")
        _check_events(batch, available)
        selection = SnapshotSelection(
            source=manifest["source"], asset_type="mixed", frequency="1d",
            fields=MARKET_DATA_FIELDS, price_semantics=manifest["price_semantics"],
            securities=securities, start_date=min(r["start_date"] for r in actual),
            end_date=max(r["end_date"] for r in actual),
        )
        record = create_snapshot(root=stage, batch_ids=[batch.batch_id], selection=selection)
        snapshot_return_panel(open_snapshot(record.snapshot_id, root=stage))
        stored = import_batch(root=args.root, **inputs)
        if stored.batch_id != batch.batch_id:
            raise ValueError("mixed batch identity changed")
        result = create_snapshot(root=args.root, batch_ids=[stored.batch_id], selection=selection)
        return dict(snapshot=result.snapshot_id, batch=stored.batch_id, securities=securities)
