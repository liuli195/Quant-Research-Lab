from __future__ import annotations

import argparse
import importlib
import json
from pathlib import Path
import sys
import time


_SKILL_SCRIPTS = Path(__file__).resolve().parent
_REPOSITORY = _SKILL_SCRIPTS.parent
for path in (_SKILL_SCRIPTS, _REPOSITORY):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

reporting = importlib.import_module("quant_analysis.reporting")
unified_analysis = importlib.import_module("quant_analysis.unified_analysis")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the read-only standard quant analysis Skill backend"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    from scripts.research.guard_batch import register
    register(commands)
    expand = commands.add_parser("expand", help="只展开既有分析计划，不执行回测")
    expand.add_argument("--repository", type=Path, required=True)
    expand.add_argument("--analysis-plan", type=Path, required=True)
    from quant_analysis.analysis_plan import expand_analysis_plan
    expand.set_defaults(handler=lambda args: expand_analysis_plan(args.repository, args.analysis_plan))
    run = commands.add_parser("run")
    run.add_argument("--repository", type=Path, required=True)
    run.add_argument("--prior-package", type=Path)
    run.add_argument("--reference", type=Path)
    run.add_argument("--reference-prior", type=Path)
    run.add_argument("--package", type=Path, action="append", required=True)
    run.add_argument("--analysis-plan", type=Path, required=True)
    run.add_argument("--benchmark-manifest", type=Path, required=True)
    report = commands.add_parser("report")
    report.add_argument("--repository", type=Path, required=True)
    report.add_argument("--workspace", type=Path, required=True)
    from quant_analysis.slices import register
    register(commands)
    parity = commands.add_parser("parity", help="核对正式回测与本地运行，输出差异证据")
    proof = parity.add_mutually_exclusive_group()
    proof.add_argument("--plan",type=Path)
    proof.add_argument("--execution",type=Path)
    for key in ("cloud", "local", "out", "cloud-report", "local-report", "market"):
        parity.add_argument("--" + key, type=Path, required=key in {"cloud","local","out"})
    from scripts.research.parity import parity_action
    for side in ("cloud", "local"):
        parity.add_argument("--" + side + "-sha256", required=False, help="对应分析命令返回的报告摘要")
    parity.set_defaults(handler=parity_action)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if hasattr(args, "handler"):
        from scripts.research.actions import respond
        return respond(args)
    if args.command == "run":
        started = time.perf_counter()
        result = unified_analysis.run_standard_analysis(
            args.repository,
            args.package,
            args.analysis_plan,
            args.benchmark_manifest,
            args.prior_package, args.reference, args.reference_prior,
        )
        from scripts.research.delivery import sha
        report = (args.repository / ".local/standard-strategy-analysis"
                  / result["analysis_id"] / "deterministic-analysis.json")
        print(
            json.dumps(
                {
                    "analysis_id": result["analysis_id"],
                    "report_sha256": sha(report),
                    "status": "complete",
                    "next_action": result["next_action"],
                    "baseline": result["baseline"],
                    "evidence_matrix": result["evidence_matrix"],
                    "analysis_seconds": time.perf_counter() - started,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 0
    delivery = reporting.write_standard_analysis_delivery(
        args.repository, args.workspace
    )
    print(json.dumps(delivery, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
