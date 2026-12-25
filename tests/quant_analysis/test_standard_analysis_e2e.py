from __future__ import annotations

import pytest

import hashlib
import json
import os
from pathlib import Path
import subprocess

import pyarrow as pa
import pyarrow.parquet as pq

from scripts.research.result_contract import ResultExtension
from tests.local_quant_research.test_analysis_data_views import _write_result_package
from tests.quant_analysis.test_unified_analysis import _standard_package_inputs, _write_json


def _tree_sha(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        digest.update(path.relative_to(root).as_posix().encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()


@pytest.mark.real
def test_standard_analysis_skill_runs_only_the_read_only_package_flow(
    repo_root: Path, tmp_path: Path
) -> None:
    attribution = ResultExtension(
        name="audit_events",
        schema_version="attribution/1",
        table=pa.table(
            {
                "time": ["2024-01-03 16:00:00", "2024-01-03 16:00:00"],
                "event_id": ["loss-exit", "offsetting-gain"],
                "event_type": ["valuation", "valuation"],
                "security": ["TEST.X", "OFFSET.X"],
                "reason_code": ["protective_stop", "mark_to_market"],
                "details_json": [
                    json.dumps(
                        {
                            "action": "full_exit",
                            "position_before": 10,
                            "position_after": 0,
                            "source_reason": "protective_stop",
                            "security_daily_pnl": -5.0,
                            "common_stop_before": 9.5,
                            "fill_price": 9.0,
                            "daily_security_pnl_total": 10.0,
                            "portfolio_daily_pnl": 10.0,
                            "reconciliation_difference": 0.0,
                        }
                    ),
                    json.dumps(
                        {
                            "source_reason": "mark_to_market",
                            "security_daily_pnl": 15.0,
                            "daily_security_pnl_total": 10.0,
                            "portfolio_daily_pnl": 10.0,
                            "reconciliation_difference": 0.0,
                        }
                    ),
                ],
            }
        ),
        unique_key=("event_id",),
        evidence={"status": "complete"},
    )
    scenario = {"project_id": "minimal", "scenario_id": "baseline", "risk": {},
                "universe": [{"security": "TEST.X", "asset_group": "etf"},
                             {"security": "OFFSET.X", "asset_group": "etf"}]}
    root, packages, plan, benchmark = _standard_package_inputs(
        repo_root, tmp_path, extensions=(attribution,), scenario=scenario,
    )
    plan_document = json.loads(plan.read_text(encoding="utf-8"))
    plan_document["scenarios"].append(
        {
            "scenario_id": "double-commission",
            "dimension": "cost_execution",
            "overrides": {"costs": {"commission_multiplier": 2.0}},
        }
    )
    _write_json(plan, plan_document)
    cost_scenario = json.loads((root / "config/baseline.json").read_text(encoding="utf-8"))
    cost_scenario["scenario_id"] = "double-commission"
    cost_scenario["costs"] = {"commission_multiplier": 2.0}
    packages.append(
        _write_result_package(
            root / "cost-package", strategy_id="minimal", scenario=cost_scenario
        )
    )
    before = {package: _tree_sha(package) for package in packages}
    skill = (
        repo_root / ".agents/skills/quant-research/references/analysis.md"
    ).read_text(encoding="utf-8")
    assert "scripts\\analyze_quant_robustness.py" in skill
    network_guard = tmp_path / "network-guard"
    network_guard.mkdir()
    (network_guard / "sitecustomize.py").write_text(
        "import socket\n"
        "class _OfflineSocket(socket.socket):\n"
        "    def connect(self, *args, **kwargs):\n"
        "        raise RuntimeError('network is forbidden by the standard analysis E2E')\n"
        "    def connect_ex(self, *args, **kwargs):\n"
        "        raise RuntimeError('network is forbidden by the standard analysis E2E')\n"
        "socket.socket = _OfflineSocket\n",
        encoding="utf-8",
    )
    environment = {
        **os.environ,
        "PYTHONUTF8": "1",
        "PYTHONPATH": os.pathsep.join(
            [str(network_guard), str(repo_root), os.environ.get("PYTHONPATH", "")]
        ),
    }
    command = [
        str(repo_root / ".venv/Scripts/python.exe"),
        str(
            repo_root
            / ".agents/skills/quant-research/scripts/analyze_quant_robustness.py"
        ),
        "run",
        "--repository",
        str(root),
        "--package",
        str(packages[0]),
        "--package",
        str(packages[1]),
        "--analysis-plan",
        str(plan),
        "--benchmark-manifest",
        str(benchmark),
    ]

    analysis_process = subprocess.run(
        command,
        cwd=repo_root,
        env=environment,
        capture_output=True,
        text=True,
        shell=False,
        check=True,
    )
    analysis = json.loads(analysis_process.stdout)
    workspace = root / ".local/standard-strategy-analysis" / analysis["analysis_id"]
    report_process = subprocess.run(
        [
            str(repo_root / ".venv/Scripts/python.exe"),
            str(
                repo_root
                / ".agents/skills/quant-research/scripts/analyze_quant_robustness.py"
            ),
            "report",
            "--repository",
            str(root),
            "--workspace",
            str(workspace),
        ],
        cwd=repo_root,
        env=environment,
        capture_output=True,
        text=True,
        shell=False,
        check=True,
    )

    assert json.loads(report_process.stdout)["decision"] == "revise_before_joinquant"
    assert (workspace / "deterministic-analysis.json").is_file()
    assert (workspace / "standard-strategy-analysis-report.md").is_file()
    assert (workspace / "recommendation.json").is_file()
    report = (workspace / "standard-strategy-analysis-report.md").read_text(encoding="utf-8")
    assert "double-commission" in report
    assert "TEST.X" in report
    assert "-5.0" in report
    assert "protective_stop" in report
    assert "退出" in report
    assert "已勾稽" in report
    assert pq.read_table(packages[0] / "data/positions.parquet").num_rows == 0
    assert "market_snapshot_missing_at_source" not in report
    assert all(_tree_sha(package) == digest for package, digest in before.items())

@pytest.mark.real
def test_command_separates_fee_change_from_order_sequence(tmp_path, repo_root):
    from tests.local_quant_research.test_result_package import CountingLedger, _orders, _result_request
    from scripts.research.result_package import write_result_package
    import sys

    code = repo_root / "tests/local_quant_research/fixtures/minimal_strategy/strategy.py"
    for i in (0, 1):
        orders = _orders()
        orders["commission"][0] += i
        write_result_package(_result_request(code, tmp_path / str(i), CountingLedger(orders=orders)))
    result = subprocess.run([
        sys.executable, str(repo_root / ".agents/skills/quant-research/scripts/analyze_quant_robustness.py"),
        "compare", "--table", "orders", "--package", str(tmp_path / "0"),
        "--other", str(tmp_path / "1")
    ], capture_output=True, text=True, check=True)
    data = json.loads(result.stdout)
    assert data["order_only"] == [] and data["other_differences"] == 1
    assert data["details"][0]["fields"] == ["commission"]
