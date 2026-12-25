from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

if not __package__:
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    __package__ = "scripts.research.market_data"

from .storage import audit_store


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="共享行情中心维护工具")
    subparsers = parser.add_subparsers(dest="command", required=True)
    audit = subparsers.add_parser("audit", help="只读校验全部行情批次和快照")
    audit.add_argument("--root", type=Path, required=True, help="行情中心根目录")
    coverage=subparsers.add_parser("coverage",help="按明确场景检查行情和必需字段")
    coverage.add_argument("--root",type=Path,required=True)
    coverage.add_argument("--config",type=Path,required=True)
    coverage.add_argument("--calendar",type=Path,help="交易日列表，缺省按快照中已观察日期检查")
    catalog = subparsers.add_parser("catalog", help="列举校验过的行情与基准版本")
    catalog.add_argument("--root", type=Path, required=True)
    catalog.add_argument("--security", action="append", default=[])
    bind = subparsers.add_parser("bind", help="检查明确的快照后另存配置")
    for name in ("root", "config", "out"):
        bind.add_argument("--" + name, type=Path, required=True)
    bind.add_argument("--snapshot", required=True)
    bind.add_argument("--calendar", type=Path)
    from .transfer import register
    register(subparsers)
    return parser


def coverage(root, config, calendar, *, snapshot=None, out=None):
    from .query import open_snapshot
    from datetime import date
    import math
    from scripts.project_paths import project_root
    if out is not None:
        from ..local_quant_research.runner import load_run_config
        if not out.resolve().is_relative_to(project_root()):
            raise ValueError("output must be in the project")
        cfg = dict(load_run_config(config, repo_root=project_root()).document)
    else:
        cfg = json.loads(config.read_text("utf8"))
    sid = snapshot if snapshot is not None else cfg["snapshot_id"]
    snap=open_snapshot(sid,root=root)
    selection=json.loads((root/"snapshots"/(sid+".json")).read_text("utf8"))["selection"]
    if snapshot is not None:
        cfg.update(snapshot_id=sid, snapshot_requirements=selection)
    if selection!=cfg["snapshot_requirements"]:
        raise ValueError("snapshot selection mismatch")
    scene=json.loads((project_root() / cfg["scenario_config"]).read_text("utf8"))
    start,end=scene["start_date"],scene["end_date"]
    if not selection["start_date"]<=start<=end<=selection["end_date"]:
        raise ValueError(f"{[x['security'] for x in scene['universe']]} dates {start}..{end} outside snapshot ending {selection['end_date']}")
    symbols=[x["security"] for x in scene["universe"]]
    if not symbols or len(symbols)!=len(set(symbols)):
        raise ValueError("invalid universe")
    rows={(str(x["date"])[:10],x["security"]):x for x in snap.rows if start<=str(x["date"])[:10]<=end}
    days={day for day,_ in rows}
    if calendar:
        days={date.fromisoformat(v).isoformat() for v in json.loads(calendar.read_text("utf8")) if start<=v<=end}
    if not days:
        raise ValueError("no trading dates")
    gaps=[]
    for day in sorted(days):
        for symbol in symbols:
            row=rows.get((day,symbol))
            missing=[k for k in ("open","close") if not row or not isinstance(row.get(k),(float,int)) or not math.isfinite(row[k]) or row[k]<=0]
            if missing:
                gaps.append(dict(date=day,security=symbol,fields=missing))
    comparisons = benchmark_gaps(root, days)
    if out is not None and not gaps:
        from .economic_returns import snapshot_return_panel
        from ..delivery import save
        quote = scene.get("quote_unit")
        if quote:
            matches = [item for item in snap.corporate_actions
                       if item["source_event_id"] == quote["event"]
                       and item["security"] == quote["security"] and item["status"] == "active"
                       and item["announcement_date"] == quote["boundary"]
                       and item["split_ratio"] == quote["ratio"]]
            if len(matches) != 1:
                raise ValueError(f"split mismatch {quote['security']} {quote['boundary']}")
        snapshot_return_panel(snap, symbols)
        save(out, cfg)
    return dict(benchmark_sets=comparisons,snapshot=sid,source=selection["source"],prices=selection["price_semantics"],calendar="explicit" if calendar else "observed",days=len(days),missing=gaps)


def benchmark_gaps(root, days):
    import pyarrow.parquet as pq
    from .benchmark_sets import open_benchmark_set, BenchmarkSetError

    results = {}
    for path in sorted((root / "benchmark-sets").glob("*/manifest.json")):
        try:
            entry = open_benchmark_set(path.parent)
            rows = pq.read_table(entry.root / "benchmark-returns.parquet").to_pylist()
            results[entry.benchmark_set_id] = {
                key: sorted(days - {row["time"] for row in rows if row["benchmark_id"] == key})
                for key in entry.manifest["benchmarks"]
            }
        except (BenchmarkSetError, OSError, ValueError, TypeError, KeyError) as exc:
            results[path.parent.name] = {"unavailable": str(exc)}
    return results


def catalog(root, securities):
    from .benchmark_sets import open_benchmark_set
    from .storage import validate_snapshot

    if not (root / "snapshots").is_dir():
        raise ValueError("missing snapshots directory")
    snapshots = []
    for path in sorted((root / "snapshots").glob("*.json")):
        record = validate_snapshot(path.stem, root=root)
        selection = record.document["selection"]
        if set(securities) <= set(selection["securities"]):
            snapshots.append(dict(snapshot=path.stem, count=len(selection["securities"]),
                                  coverage=[dict(item) for item in record.document["coverage"]]))
    benchmarks = []
    for path in sorted((root / "benchmark-sets").glob("*/manifest.json")):
        entry = open_benchmark_set(path.parent)
        benchmarks.append(dict(id=entry.benchmark_set_id, benchmarks=entry.manifest["benchmarks"]))
    return dict(snapshots=snapshots, benchmark_sets=benchmarks)


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    if hasattr(arguments, "handler"):
        try:
            print(json.dumps(arguments.handler(arguments), ensure_ascii=False))
            return 0
        except (ValueError, KeyError, OSError, RuntimeError, TypeError) as exc:
            print(json.dumps(dict(status="failed", reason=str(exc)), ensure_ascii=False))
            return 2
    if arguments.command in {"coverage", "catalog", "bind"}:
        try:
            if arguments.command == "catalog":
                result = catalog(arguments.root, arguments.security)
            elif arguments.command == "bind":
                result = coverage(arguments.root, arguments.config, arguments.calendar,
                                  snapshot=arguments.snapshot, out=arguments.out)
            else:
                result = coverage(arguments.root, arguments.config, arguments.calendar)
            print(json.dumps(result,ensure_ascii=False))
            return 2 if result.get("missing") else 0
        except (ValueError,KeyError,OSError,RuntimeError,TypeError) as exc:
            print(json.dumps(dict(error=str(exc)),ensure_ascii=False))
            return 2
    if arguments.command == "audit":
        print(
            json.dumps(
                audit_store(root=arguments.root),
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 0
    raise AssertionError(f"unhandled command: {arguments.command}")


if __name__ == "__main__":
    raise SystemExit(main())
