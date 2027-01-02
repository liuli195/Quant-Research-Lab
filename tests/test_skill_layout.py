from __future__ import annotations


import hashlib
import json
import os
from pathlib import Path


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_claude_skill_resolves_to_agents_skill(repo_root: Path) -> None:
    source = repo_root / ".agents" / "skills" / "quant-research"
    claude = repo_root / ".claude" / "skills" / "quant-research"
    assert (source / "SKILL.md").is_file()
    assert claude.is_symlink()
    assert claude.resolve() == source.resolve()
    assert _sha256(claude / "SKILL.md") == _sha256(source / "SKILL.md")
    assert _sha256(claude / "scripts" / "jq_sync.py") == _sha256(
        source / "scripts" / "jq_sync.py"
    )


def test_skill_contains_no_plugin_manifest(repo_root: Path) -> None:
    environment = repo_root / ".venv"
    checked = None
    errors = []
    for parent, directories, files in repo_root.walk(on_error=errors.append):
        # Directory symlinks appear in files. Match their name without following other links.
        for name in directories + files:
            if os.path.normcase(name) in (".codex-plugin", ".claude-plugin"):
                assert not list((parent / name).glob("plugin.json"))
        # Walk the root environment first. Only prune aliases after leaving its subtree.
        if parent == repo_root and ".venv" in directories:
            directories.remove(".venv")
            directories.insert(0, ".venv")
        elif parent == environment:
            try:
                checked = environment.stat()
            except OSError:
                pass
        elif checked and not errors and ".venv" in directories and not parent.is_relative_to(environment):
            link = parent / ".venv"
            try:
                if checked.st_ino and link.is_junction() and os.path.samestat(checked, link.stat()):
                    directories.remove(".venv")
            except OSError:
                pass


def test_skill_routes_every_operation_through_one_cli(repo_root: Path) -> None:
    skill = (
        repo_root / ".agents" / "skills" / "quant-research" / "SKILL.md"
    ).read_text(encoding="utf-8")
    assert skill.startswith("---\nname: quant-research\ndescription: Use when ")
    assert "scripts/jq_sync.py" in skill
    for command in (
        "auth",
        "list-targets",
        "sync-backtest",
        "sync-active-simulations",
        "verify",
        "query",
        "export-csv",
        "self-test",
    ):
        assert f"`{command}`" in skill
    assert "latest" in skill
    assert "1000" in skill
    assert "capped_free" in skill
    assert "missing_at_source" in skill
    assert "auth_required" in skill
    assert "积分" in skill
    assert "归因" in skill


def test_joinquant_docs_skill_resolves_to_agents_skill(repo_root: Path) -> None:
    source = repo_root / ".agents" / "skills" / "joinquant-docs-sync"
    claude = repo_root / ".claude" / "skills" / "joinquant-docs-sync"
    assert (source / "SKILL.md").is_file()
    assert (source / "agents" / "openai.yaml").is_file()
    assert (source / "references" / "sources.json").is_file()
    assert claude.is_symlink()
    assert claude.resolve() == source.resolve()
    assert _sha256(claude / "SKILL.md") == _sha256(source / "SKILL.md")
    assert _sha256(claude / "scripts" / "jq_docs_sync.py") == _sha256(
        source / "scripts" / "jq_docs_sync.py"
    )


def test_joinquant_docs_skill_routes_operations_through_one_cli(
    repo_root: Path,
) -> None:
    skill = (
        repo_root / ".agents" / "skills" / "joinquant-docs-sync" / "SKILL.md"
    ).read_text(encoding="utf-8")
    assert skill.startswith("---\nname: joinquant-docs-sync\ndescription: Use when ")
    assert "scripts/jq_docs_sync.py" in skill
    for command in ("preview", "sync", "verify", "self-test"):
        assert f"`{command}`" in skill
    assert "Cookie" in skill
    assert "Token" in skill
    assert "SHA-256" in skill


def test_local_quant_research_skill_resolves_to_agents_skill(
    repo_root: Path,
) -> None:
    source = repo_root / ".agents" / "skills" / "quant-research"
    claude = repo_root / ".claude" / "skills" / "quant-research"
    assert (source / "SKILL.md").is_file()
    assert (source / "agents" / "openai.yaml").is_file()
    assert claude.is_symlink()
    assert claude.resolve() == source.resolve()
    assert _sha256(claude / "SKILL.md") == _sha256(source / "SKILL.md")


def test_local_research_and_standard_analysis_skills_do_not_call_each_other(
    repo_root: Path,
) -> None:
    local_skill = (
        repo_root / ".agents" / "skills" / "quant-research" / "references/local.md"
    ).read_text(encoding="utf-8")
    analysis_skill = (
        repo_root / ".agents" / "skills" / "quant-research" / "references/analysis.md"
    ).read_text(encoding="utf-8")
    local_runtime = repo_root / ".agents/skills/quant-research/scripts" / "research" / "local_quant_research"
    analysis_runtime = (
        repo_root
        / ".agents"
        / "skills"
        / "quant-research"
        / "scripts" / "quant_analysis"
    )

    assert "analyze_quant_robustness.py" not in local_skill
    assert "quant_analysis" not in local_skill
    assert "不得联网、认证、读取凭证或调用本地回测" in analysis_skill
    assert all(
        "quant_analysis" not in path.read_text(encoding="utf-8")
        and "scripts.research.analysis_data" not in path.read_text(encoding="utf-8")
        for path in local_runtime.rglob("*.py")
    )
    assert all(
        "scripts.research.local_quant_research" not in path.read_text(encoding="utf-8")
        for path in analysis_runtime.rglob("*.py")
    )


def test_standard_analysis_skill_is_the_only_public_entry(repo_root: Path) -> None:
    source = repo_root / ".agents" / "skills" / "quant-research"
    claude = repo_root / ".claude" / "skills" / "quant-research"

    assert (source / "SKILL.md").is_file()
    assert (source / "agents" / "openai.yaml").is_file()
    assert (source / "scripts" / "analyze_quant_robustness.py").is_file()
    assert (source / "scripts" / "quant_analysis" / "__init__.py").is_file()
    assert claude.is_symlink()
    assert claude.readlink() == Path("../../.agents/skills/quant-research")
    assert claude.resolve() == source.resolve()
    skill = (source / "references/analysis.md").read_text(encoding="utf-8")
    assert skill.startswith("---\nname: quant-research\ndescription: Use when ")
    assert "scripts\\analyze_quant_robustness.py" in skill
    assert "`run`" in skill
    assert "`report`" in skill
    assert "--package" in skill
    assert "--analysis-plan" in skill
    assert "--benchmark-manifest" in skill
    assert "--source-registry" not in skill
    assert not (
        source / "scripts" / "quant_analysis" / "source_registry.py"
    ).exists()
    assert not (
        source / "scripts" / "quant_analysis" / "schemas" / "source-registry.schema.json"
    ).exists()
    assert "-m scripts.research.quant_analysis" not in skill
    assert "不得启动、提交、同步或修改" in skill


def test_build_and_verify_covers_joinquant_docs_sync(repo_root: Path) -> None:
    config = json.loads((repo_root / ".build-and-verify/config.json").read_text(encoding="utf-8"))
    checks = {check["id"]: check for check in config["verify"]["checks"]}
    for identity in ("verify.market-unit", "verify.docs-real"):
        check = checks[identity]
        assert "tests/joinquant_docs_sync/test_cli.py" in check["command"]
        assert ".agents/skills/joinquant-docs-sync/**" in check["paths"]
        assert ".claude/skills/joinquant-docs-sync" in check["paths"]
        assert "tests/joinquant_docs_sync/**" in check["inputs"]
    assert "verify.docs-real" in config["verify"]["realChecks"]
    merged = checks["verify.market-unit"]
    assert merged["id"] not in config["verify"]["realChecks"]
    assert merged["command"].endswith(' -m "not real"')
    assert "NUMBA_DISABLE_JIT=1" in merged["command"]
    expected = {"tests/joinquant_docs_sync/test_cli.py"} | {
        f"tests/local_quant_research/test_{name}.py" for name in (
            "market_data_candidate_screen", "market_data_economic_returns",
            "market_data_query", "market_data_storage", "benchmark_set_contract", "joinquant_export",
        )
    }
    assert {x for x in merged["command"].split() if x.startswith("tests/")} == expected
    for key in ("paths", "inputs"):
        assert expected | {
            ".agents/skills/joinquant-docs-sync/**", ".claude/skills/joinquant-docs-sync",
            "tests/joinquant_docs_sync/**", "tests/local_quant_research/fixtures/daily-bars.csv",
            ".agents/skills/quant-research/scripts/research/market_data/**",
        } <= set(merged[key])


def test_build_and_verify_covers_required_checks_without_local_data(
    repo_root: Path,
) -> None:
    config = json.loads(
        (repo_root / ".build-and-verify/config.json").read_text(encoding="utf-8")
    )
    checks = {check["id"]: check for check in config["verify"]["checks"]}
    assert len(checks) == len(config["verify"]["checks"])
    assert {
        "verify.sync-unit", "verify.sync-real", "verify.browser-real",
        "verify.market-unit", "verify.market-real", "verify.skill-layout",
        "verify.analysis-unit", "verify.analysis-real", "verify.quant-real",
        "verify.quant-unit", "verify.quant-calculation", "verify.worktree-setup",
        "verify.quant-backup", "verify.docs-real",
    } == checks.keys()
    assert list(checks)[:9] == [
        "verify.quant-real", "verify.quant-backup", "verify.sync-real", "verify.worktree-setup",
        "verify.browser-real", "verify.docs-real", "verify.market-real", "verify.analysis-real",
        "verify.skill-layout",
    ]
    for identity, files in (
        ("verify.quant-backup", ["m09_backup", "generic_e2e", "turtle_e2e"]),
        ("verify.quant-real", ["m09_revision", "m09_execution", "m09_platform"]),
    ):
        check = checks[identity]
        expected = [f"tests/local_quant_research/test_{name}.py" for name in files]
        assert [x for x in check["command"].split() if x.startswith("tests/")] == expected
        assert check["command"].endswith(" ".join(expected) + ' -m real -k "not extended_rehearsal"')
        assert set(expected) <= set(check["inputs"]) & set(check["paths"])
    real = config["verify"]["realChecks"]
    assert config["version"] == 2
    assert config["build"]["checks"] == []
    assert config["verify"]["maxParallel"] == 6
    assert all(check["checkParallel"] is True for check in checks.values())
    assert set(list(checks)[:len(real)]) == set(real)
    assert len(real) == 8
    assert config["verify"]["fullBudgetSeconds"] == 60
    assert config["verify"]["enforceLocalBudget"] is True
    assert real and len(real) == len(set(real))
    assert set(real) < set(checks)
    assert "verify.local-quant-research-jit" not in checks
    assert all(check["paths"] and check["inputs"] for check in checks.values())
    for identity, check in checks.items():
        assert check["command"].split().count("-q") == 1
        assert check["command"].split().count("--tb=short") == 1
        assert "PYTEST_DISABLE_PLUGIN_AUTOLOAD=1" in check["command"]
        assert ".\\.venv\\Scripts\\python.exe -m pytest" in check["command"]
        assert "--basetemp=.local/pytest/" + identity in check["command"]
        assert ('-m real' if identity in real else '-m "not real"') in check["command"]
    worktree = checks["verify.worktree-setup"]
    assert worktree["pytestXdistWorkers"] == 2
    assert "-p xdist.plugin" in worktree["command"]
    workers = {"verify.quant-real": 3, "verify.quant-backup": 3, "verify.sync-real": 4}
    for identity, check in checks.items():
        assert check["pytestXdistWorkers"] == workers.get(identity, 2)
    assert all("-p xdist.plugin" in check["command"] for check in checks.values())
    numeric = checks["verify.quant-calculation"]
    assert "NUMBA_DISABLE_JIT=1" in numeric["command"]
    assert "test_turtle_vectorbt_callbacks.py" in numeric["command"]
    assert "verify.quant-equivalence" not in checks
    assert "verify.skill-layout-real" not in checks
    assert "test_local_research_equivalence.py" in checks["verify.quant-unit"]["command"]
    assert all(not path.startswith(".local/") for check in checks.values() for path in check["inputs"])


def test_full_verify_checkout_downloads_git_lfs_objects(repo_root: Path) -> None:
    workflow = (
        repo_root / ".github" / "workflows" / "full-verify.yml"
    ).read_text(encoding="utf-8")

    assert "uses: actions/checkout@v4\n        with:\n          lfs: true" in workflow
    assert '$buildAndVerify.mode -eq "dev"' in workflow
    assert "$buildAndVerify.sourceCommit" in workflow
    assert '$buildAndVerify.mode -eq "release"' in workflow
    assert "$buildAndVerify.packageVersion" in workflow
    assert 'PYTHONUTF8: "1"' in workflow


def test_research_discovery_and_command_reference(repo_root: Path) -> None:
    for client in (".agents", ".claude"):
        skill = repo_root / client / "skills/quant-research"
        entry = (skill / "SKILL.md").read_text("utf8")
        assert "references/commands.md" in entry
        assert any(line.startswith("description:") and "研究归档" in line
                   for line in entry.split("---", 2)[1].splitlines())
        guide = (skill / "references/commands.md").read_text("utf8")
        for command in ("catalog", "bind", "receive", "benchmarks", "parity", "--bundle", "--targets"):
            assert command in guide
        for script in ("research/market_data/cli.py", "research/local_quant_research/cli.py",
                       "analyze_quant_robustness.py", "jq_sync.py"):
            assert (skill / "scripts" / script).is_file()
            assert "scripts/" + script in guide
