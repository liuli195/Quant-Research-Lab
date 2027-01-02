from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_SCRIPTS = REPO_ROOT / ".agents" / "skills" / "quant-research" / "scripts"
sys.path.insert(0, str(SKILL_SCRIPTS.parent))
sys.path.insert(0, str(SKILL_SCRIPTS))
DOCS_SCRIPTS = REPO_ROOT / ".agents" / "skills" / "joinquant-docs-sync" / "scripts"
sys.path.insert(0, str(DOCS_SCRIPTS))
STANDARD_ANALYSIS_SKILL_SCRIPTS = SKILL_SCRIPTS


@pytest.fixture
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture
def direct_git(monkeypatch):
    """Use the selected Git for Windows installation without its launcher."""
    if os.name != "nt" or not (git := shutil.which("git")):
        return
    launcher = Path(git).resolve()
    native = launcher.parent.parent / "mingw64/bin/git.exe"
    if launcher.parent.name not in {"bin", "cmd"} or not native.is_file():
        return
    core = subprocess.check_output([git, "--exec-path"], text=True).strip()
    if Path(core).resolve() == (native.parent.parent / "libexec/git-core").resolve():
        monkeypatch.setenv("PATH", str(native.parent), prepend=os.pathsep)


def _copy_research_files(repo_root, root, relatives):
    for relative in relatives:
        source, target = repo_root / relative, root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            shutil.copy2(source, target)


@pytest.fixture
def research_repo_base(repo_root: Path):
    # Keep transient copies off the collection root and Windows paths short.
    parent = repo_root / ".local"
    if parent.resolve() != parent:
        raise pytest.UsageError("research temporary directory outside repository")
    parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".q", dir=parent) as directory:
        root = Path(directory)
        _copy_research_files(repo_root, root, (
            ".agents/skills/quant-research/references/manifest.schema.json",
            "tests/local_quant_research/fixtures/minimal_strategy_b",
            "joinquant/strategies/strategy-003/manifest.json",
            "joinquant/strategies/strategy-003/research/baseline.json",
            "joinquant/strategies/strategy-003/research/turtle_etf",
        ))
        venv = root / ".venv"
        try:
            subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(venv), str(repo_root / ".venv")],
                capture_output=True, shell=False, check=True,
            )
            yield root
        finally:
            if venv.exists():
                venv.rmdir()


@pytest.fixture
def isolated_research_repo(repo_root: Path, research_repo_base: Path):
    # Allocation tests populate the full scripts tree directly in the base.
    _copy_research_files(repo_root, research_repo_base, (
        ".agents/skills/quant-research/scripts/__init__.py",
        ".agents/skills/quant-research/scripts/project_paths.py",
        ".agents/skills/quant-research/scripts/research/__init__.py",
        ".agents/skills/quant-research/scripts/research/result_contract.py",
        ".agents/skills/quant-research/scripts/research/result_package.py",
        ".agents/skills/quant-research/scripts/research/local_quant_research",
        ".agents/skills/quant-research/scripts/research/market_data",
        ".agents/skills/quant-research/scripts/research/analysis_data",
    ))
    return research_repo_base


def pytest_collection_modifyitems(items):
    # Keep cleanup and the current restore on separate workers without the opt-in legacy run.
    priority = {
        "test_m09_backup.py::test_cleanup": 0,
        "test_m09_backup.py::test_missing_daily_return[date]": 1,
        "test_m09_backup.py::test_remote[False]": 2,
        "test_m09_backup.py::test_missing_daily_return[return]": 3,
        "test_generic_e2e.py::test_minimal_strategy_completes_public_run": 4,
        "test_m09_revision.py::test_same_session_inputs[1-curve_stock]": 0,
        "test_m09_platform.py::test_replay_partial[False]": 1,
    }
    items.sort(key=lambda item: priority.get(item.nodeid.rsplit("/", 1)[-1], 6))


@pytest.hookimpl(specname="pytest_collection_modifyitems", trylast=True)
def pytest_collection_modifyitems_sync(config, items):
    if "verify.sync-real" not in Path(config.option.basetemp or "").parts:
        return

    # Keep prepared_runs alive within each 14-item batch, leaving the heavy first batch alone.
    prefix = "tests/joinquant_sync/test_multirun.py::"
    disconnect = prefix + "test_existing_strategy_new_run_and_disconnect"
    batches = (
        (14, ["False-True", "False-False", "True-False"]),
        (28, ["False-None", "error-False", "error-True", "error-None", "noend-False", "noclock-False"]),
    )
    slots = [(start + i, f"{disconnect}[{case}]") for start, cases in batches for i, case in enumerate(cases)]
    slots.append((42, prefix + "test_ordinary_archive_collision"))
    by_name = {item.nodeid: item for item in items}
    for slot, name in slots:
        item = by_name.get(name)
        if item is not None and items.index(item) > slot:
            items.remove(item)
            items.insert(slot, item)


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "real: requires real file, native database, process, or browser behavior"
    )
    config.addinivalue_line("markers", "extended_rehearsal: opt-in offline integration exercise")
    if config.getoption("markexpr") == "not real":
        import socket

        # Ordinary calculations do not verify optional CCXT/IPv6 host capabilities.
        optional_host = pytest.MonkeyPatch()
        config.add_cleanup(optional_host.undo)
        optional_host.setitem(sys.modules, "ccxt", None)
        optional_host.setattr(socket, "has_ipv6", False)

    # Cache only a known path: gettempdir() would otherwise probe with real writes.
    temp_root = Path(os.environ.get("TMPDIR") or REPO_ROOT).resolve()
    if not temp_root.is_relative_to(REPO_ROOT) or not temp_root.is_dir():
        temp_root = REPO_ROOT
    if temp_root == REPO_ROOT and (REPO_ROOT / ".local").is_dir():
        temp_root = (REPO_ROOT / ".local").resolve()
        if not temp_root.is_relative_to(REPO_ROOT):
            raise pytest.UsageError("temporary directory outside repository")
    tempfile.tempdir = str(temp_root)

    basetemp = config.getoption("basetemp")
    if config.getoption("markexpr") == "real" and basetemp:
        parent = Path(basetemp).resolve().parent
        if not parent.is_relative_to(REPO_ROOT):
            raise pytest.UsageError("real check basetemp must be inside the repository")
        parent.mkdir(parents=True, exist_ok=True)


@pytest.fixture(scope="session")
def real_temp_directory(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.getbasetemp() / "native-temp"
    root.mkdir()
    return root


def _bind_temporary_files(monkeypatch: pytest.MonkeyPatch, directory: Path) -> None:
    root = str(directory)
    for name in ("TEMP", "TMP", "TMPDIR"):
        monkeypatch.setenv(name, root)
    monkeypatch.setattr(tempfile, "tempdir", root)


@pytest.fixture(autouse=True)
def isolate_real_temporary_files(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    if request.node.get_closest_marker("real") is not None:
        _bind_temporary_files(monkeypatch, request.getfixturevalue("real_module_temp"))


@pytest.fixture(scope="module")
def real_module_temp(real_temp_directory):
    # Shared setup precedes the per-test fixture. Keep the binding through teardown.
    with pytest.MonkeyPatch.context() as patch:
        _bind_temporary_files(patch, real_temp_directory)
        yield real_temp_directory


@pytest.fixture(scope="module")
def offline_browser(real_module_temp):
    """Reuse the process only. offline_page.fixture owns each offline context."""
    from contextlib import nullcontext
    from types import SimpleNamespace
    from playwright.sync_api import sync_playwright

    with sync_playwright() as engine, pytest.MonkeyPatch.context() as patch:
        browser = options = None

        def launch(**kwargs):
            nonlocal browser, options
            if browser is None:
                browser = engine.chromium.launch(downloads_path=real_module_temp, **kwargs)
                options = kwargs
            assert kwargs == options
            return SimpleNamespace(new_context=fresh_context, close=check_closed)

        def check_closed():
            assert not browser.contexts

        def fresh_context(**kwargs):
            check_closed()
            assert kwargs["offline"] and kwargs["service_workers"] == "block"
            context = browser.new_context(**kwargs)
            assert not context.cookies() and not context.pages
            return context

        shared = SimpleNamespace(chromium=SimpleNamespace(launch=launch))
        try:
            patch.setattr("playwright.sync_api.sync_playwright", lambda: nullcontext(shared))
            yield
        finally:
            if browser is not None:
                browser.close()
