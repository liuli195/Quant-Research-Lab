"""Offline public deployment commands."""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / ".agents/skills/quant-research"


def cli(root, *args, status=0, skill=SKILL, entry="jq_sync.py"):
    result = subprocess.run([sys.executable, str(skill/"scripts"/entry), *map(str,args)],
                            cwd=root, env=dict(os.environ, QUANT_PROJECT_ROOT=str(root),
                                              PYTHONPATH="", PYTHONIOENCODING="utf-8"),
                            text=True, encoding="utf8", capture_output=True, timeout=35)
    assert result.returncode == status, (result.stdout, result.stderr)
    return json.loads(result.stdout)


def test_readiness(tmp_path):
    code = ROOT/"joinquant/strategies/strategy-001/backtests/115/code.py"
    checks = cli(tmp_path, "backtest", "check", "--source", code)["checks"]
    assert checks["syntax"]["status"] == "verified"
    assert checks["fills"]["status"] == "pending"
    assert checks["ledger"]["status"] == "not_applicable"
    bad = tmp_path/"bad.py"
    bad.write_text("def initialize(ctx): pass")
    report = cli(tmp_path, "backtest", "check", "--source", bad, status=2)
    assert report["checks"]["audit"]["status"] == "failed"
    assert not (tmp_path/".local").exists()
    source = code.read_text("utf8")
    start = source.index("    write_file(path,")
    bad.write_text(source[:start]+"    pass"+source[source.index("\n", start):], "utf8")
    check = cli(tmp_path, "backtest", "check", "--source", bad, status=2)
    assert "append" in check["checks"]["audit"]["evidence"]
    for wrong in ['write_file("other",', 'x = lambda: write_file(path,']:
        bad.write_text(source.replace("write_file(path,", wrong), "utf8")
        cli(tmp_path, "backtest", "check", "--source", bad, status=2)
    bad.write_text(source.replace("    write_file(path,", '    path = "other"\n    write_file(path,'), "utf8")
    cli(tmp_path, "backtest", "check", "--source", bad, status=2)
    for assignment in ['path = "other"\n    if flag: path: str\n    ', 'path = "other"; path: str; ', 'path: str = "other"; ', 'path = "other"; ']:
        bad.write_text(source.replace("    write_file(path,", '    '+assignment+'write_file(path,'), "utf8")
        result = cli(tmp_path, "backtest", "check", "--source", bad, status=2)
        assert result["checks"]["audit"]["evidence"] == "wrong log destination"
    failed = cli(tmp_path, "backtest", "prepare", "--run", "bad", "--archive",
                 tmp_path/"audit-missing", "--study", "a", "--account", "b", status=2)
    assert failed["next"] == failed["checks"]["inputs"]["next"]
