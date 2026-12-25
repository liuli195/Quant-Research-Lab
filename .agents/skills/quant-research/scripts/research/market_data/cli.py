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
    return parser


def coverage(root, config, calendar):
    from .query import open_snapshot
    from datetime import date
    import math
    cfg=json.loads(config.read_text("utf8"))
    sid=cfg["snapshot_id"]
    snap=open_snapshot(sid,root=root)
    selection=json.loads((root/"snapshots"/(sid+".json")).read_text("utf8"))["selection"]
    if selection!=cfg["snapshot_requirements"]:
        raise ValueError("snapshot selection mismatch")
    from scripts.project_paths import project_root
    scene=json.loads((project_root() / cfg["scenario_config"]).read_text("utf8"))
    start,end=scene["start_date"],scene["end_date"]
    if not selection["start_date"]<=start<=end<=selection["end_date"]:
        raise ValueError("dates outside snapshot")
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
    return dict(snapshot=sid,source=selection["source"],prices=selection["price_semantics"],calendar="explicit" if calendar else "observed",days=len(days),missing=gaps)


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    if arguments.command=="coverage":
        try:
            result=coverage(arguments.root,arguments.config,arguments.calendar)
            print(json.dumps(result,ensure_ascii=False))
            return 2 if result["missing"] else 0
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
