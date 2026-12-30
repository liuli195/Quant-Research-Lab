from __future__ import annotations

import hashlib
import io
import json
import os
import zipfile
from contextlib import contextmanager
from pathlib import Path

import pytest


class FakePage:
    url = "https://www.joinquant.com/user/login/index"


def test_login_redirect_is_auth_required() -> None:
    from joinquant_sync.browser import AuthRequired, ensure_authenticated

    with pytest.raises(AuthRequired):
        ensure_authenticated(FakePage())


def test_research_export_filters_time_series_after_saved_cursors() -> None:
    from joinquant_sync.research_cloud import build_research_export_script

    script = build_research_export_script(
        "backtest", "export.json", after_times={"results": "2026-07-10"}
    )
    assert '"results": "2026-07-10"' in script
    assert "_incremental" in script
    assert 'str(row.get("time")) >= cursor' in script
    assert '"params": _safe("get_params", gt.get_params)' in script
    assert '"status": _safe("get_status", gt.get_status)' in script


def test_research_transport_leaves_xsrf_to_jupyter_ajax() -> None:
    import joinquant_sync.research_cloud as research_cloud

    scripts = research_cloud._EXECUTE_JS + research_cloud._FILE_JS
    assert "document.cookie" not in scripts
    assert 'require(["base/js/utils"]' in scripts
    assert "utils.ajax" in scripts


def test_research_frame_waits_for_runtime_after_workspace_url() -> None:
    from joinquant_sync.research_cloud import _research_frame

    class Frame:
        url = "https://www.joinquant.com/user/1/tree"

        def __init__(self) -> None:
            self.calls: list[tuple[str, object]] = []

        def evaluate(self, expression: str) -> str:
            self.calls.append(("evaluate", expression))
            return "loading"

        def wait_for_load_state(self, state: str, *, timeout: int) -> None:
            self.calls.append(("load", (state, timeout)))

        def wait_for_function(self, expression: str, *, timeout: int) -> None:
            self.calls.append(("runtime", (expression, timeout)))

    class Page:
        url = "https://www.joinquant.com/research"

        def __init__(self) -> None:
            self.research = Frame()

        def goto(self, *_args: object, **_kwargs: object) -> None:
            return None

        def wait_for_selector(self, *_args: object, **_kwargs: object) -> None:
            return None

        def frame(self, *, name: str) -> Frame:
            assert name == "research"
            return self.research

        def wait_for_timeout(self, _milliseconds: int) -> None:
            return None

    page = Page()
    assert _research_frame(page) is page.research
    assert page.research.calls[0][0] == "load"
    assert page.research.calls[1][0] == "runtime"
    expression = str(page.research.calls[1][1][0])
    assert 'document.readyState === "complete"' in expression
    assert 'typeof require === "function"' in expression
    assert 'typeof requirejs === "function"' in expression


def test_research_frame_reports_runtime_readiness_timeout() -> None:
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

    from joinquant_sync.research_cloud import ResearchCloudError, _research_frame

    class Frame:
        url = "https://www.joinquant.com/user/1/tree"

        def wait_for_load_state(self, _state: str, *, timeout: int) -> None:
            assert timeout == 60_000
            raise PlaywrightTimeoutError("timeout")

    class Page:
        url = "https://www.joinquant.com/research"

        def __init__(self) -> None:
            self.research = Frame()

        def goto(self, *_args: object, **_kwargs: object) -> None:
            return None

        def wait_for_selector(self, *_args: object, **_kwargs: object) -> None:
            return None

        def frame(self, *, name: str) -> Frame:
            assert name == "research"
            return self.research

    with pytest.raises(
        ResearchCloudError,
        match=r"research runtime did not become ready: /user/1/tree",
    ):
        _research_frame(Page())


def test_research_fetch_reads_only_requested_attribution_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import joinquant_sync.research_cloud as research_cloud

    class Frame:
        def evaluate(self, _script: str, _payload: dict[str, object]) -> dict[str, object]:
            return {"ok": True}

    requested: list[str] = []

    def read_file(_frame: object, path: str, *, remove: bool) -> str:
        if remove:
            return json.dumps({"metadata": {}, "results": []})
        requested.append(path)
        return '{"audit_token":"run-owned"}\n'

    monkeypatch.setattr(research_cloud, "_research_frame", lambda _page: Frame())
    monkeypatch.setattr(research_cloud, "_read_research_file", read_file)

    result = research_cloud.fetch_research_backtest(
        object(),
        "simulation",
        attribution_path="audit/run-owned.jsonl",
    )

    assert requested == ["audit/run-owned.jsonl"]
    assert result["attribution"] == b'{"audit_token":"run-owned"}\n'


def test_simulation_history_fetches_each_distinct_source_code() -> None:
    from joinquant_sync.browser import (
        fetch_simulation_code_versions,
        simulation_history_cache_key,
    )

    class Page:
        def __init__(self) -> None:
            self.urls: list[str] = []

        def evaluate(self, _script: str, payload: dict[str, str]) -> dict[str, object]:
            self.urls.append(payload["url"])
            source_id = payload["url"].split("=")[-1]
            return {
                "ok": True,
                "value": {"data": {"source": f"# code {source_id}\n"}},
                "raw_text": "raw",
            }

    page = Page()
    result = fetch_simulation_code_versions(
        page,
        [
            {"sourceBacktestId": "new", "liveHistoryId": "h1", "addTime": "t1"},
            {"sourceBacktestId": "old", "liveHistoryId": "h2", "addTime": "t2"},
            {"sourceBacktestId": "new", "liveHistoryId": "h3", "addTime": "t3"},
        ],
    )

    assert [item["source_backtest_id"] for item in result] == ["new", "old", "new"]
    assert [item["history_ordinal"] for item in result] == [1, 2, 3]
    assert [item["live_history_id"] for item in result] == ["h1", "h2", "h3"]
    assert [item["code"] for item in result] == [
        "# code new\n",
        "# code old\n",
        "# code new\n",
    ]
    assert page.urls == [
        "/algorithm/backtest/source?backtestId=new",
        "/algorithm/backtest/source?backtestId=old",
    ]

    cached_page = Page()
    cached = fetch_simulation_code_versions(
        cached_page,
        [{"sourceBacktestId": "new"}, {"sourceBacktestId": "old"}],
        cached_sources={"new": "# code new\n"},
    )
    assert [item["code"] for item in cached] == ["# code new\n", "# code old\n"]
    assert cached_page.urls == ["/algorithm/backtest/source?backtestId=old"]

    rotated_alias_page = Page()
    rotated_alias = fetch_simulation_code_versions(
        rotated_alias_page,
        [
            {
                "sourceBacktestId": "rotated",
                "addTime": "t1",
                "modTime": "",
            }
        ],
        cached_history={
            simulation_history_cache_key(1, "t1", ""): "# code new\n"
        },
    )
    assert rotated_alias[0]["code"] == "# code new\n"
    assert rotated_alias_page.urls == []


def test_log_transport_captures_original_response_text() -> None:
    import joinquant_sync.browser as browser

    assert "responseText" in browser._CY_AJAX_JS
    assert "document.cookie" not in browser._CY_AJAX_JS


def test_malformed_production_log_response_is_handed_to_failure_archive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from joinquant_sync.browser import FreeLogIncomplete
    import joinquant_sync.sync_pipeline as pipeline

    captured: list[bytes] = []
    def archive_payload(content: bytes, _path: Path):
        captured.append(content)
        digest = hashlib.sha256(content).hexdigest()
        return {"sha256": digest, "compressed_sha256": digest}

    monkeypatch.setattr(pipeline, "write_raw_gzip", archive_payload)
    error = FreeLogIncomplete(
        "malformed",
        raw_pages=[{"offset": 1000, "raw_text": '{"ok":1}\nBROKEN'}],
    )
    evidence = pipeline.persist_failure_evidence(Path("unused-repository"), error, identity="run-1")
    assert evidence is not None
    payload = json.loads(captured[0])
    assert payload["identity"] == "run-1"
    assert payload["raw_pages"][0]["raw_text"] == '{"ok":1}\nBROKEN'
    assert payload["recovery"][0]["rows"] == [{"ok": 1}]
    assert payload["recovery"][0]["errors"]


def test_stage_only_sync_requires_explicit_target() -> None:
    from jq_sync import main

    assert (
        main(
            [
                "sync-backtest",
                "--strategy",
                "strategy-001",
                "--stage-only",
                ".local/poc",
            ]
        )
        == 2
    )


@pytest.mark.real
def test_persistent_context_and_download_capture(tmp_path: Path) -> None:
    from joinquant_sync.browser import capture_download, open_authenticated_context

    profile = tmp_path / "profile"
    profile.mkdir()
    (profile / "storage-state.json").write_text(
        json.dumps({"cookies": [{"name": "session", "value": "unused-export", "domain": "example.com", "path": "/"}], "origins": []}),
        encoding="utf-8",
    )
    destination = tmp_path / "export.json"
    with open_authenticated_context(profile, headless=True) as context:
        assert context.cookies("https://example.com") == []
        page = context.pages[0]
        page.set_content(
            '<a id="download" download="export.json" '
            'href="data:application/json,%7B%22ok%22%3Atrue%7D">download</a>'
        )
        captured = capture_download(
            page,
            lambda: page.click("#download"),
            destination,
        )

    assert captured == destination
    assert destination.read_bytes() == b'{"ok":true}'


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI only")
@pytest.mark.real
def test_authenticated_session_is_encrypted_and_restored(tmp_path: Path) -> None:
    from joinquant_sync.browser import (
        persist_authenticated_session,
        restore_authenticated_session,
    )

    secret = "temporary-session-secret"
    joinquant_cookie = {
        "name": "session",
        "value": secret,
        "domain": ".joinquant.com",
        "path": "/",
    }

    class FakeContext:
        def __init__(self, cookies: list[dict[str, object]] | None = None) -> None:
            self._cookies = list(cookies or [])
            self.restored: list[dict[str, object]] = []

        def cookies(self) -> list[dict[str, object]]:
            return self._cookies

        def add_cookies(self, cookies: list[dict[str, object]]) -> None:
            self.restored.extend(cookies)

    profile = tmp_path / "profile"
    persist_authenticated_session(
        FakeContext(
            [
                joinquant_cookie,
                {
                    "name": "unrelated",
                    "value": "do-not-save",
                    "domain": "example.com",
                    "path": "/",
                },
            ]
        ),
        profile,
    )

    encrypted = (profile / "joinquant-session.dpapi").read_bytes()
    assert secret.encode() not in encrypted
    restored = FakeContext()
    assert restore_authenticated_session(restored, profile) is True
    assert restored.restored == [joinquant_cookie]


def test_verify_import_stages_file(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import jq_sync

    source, stage = Path("manual.json"), Path("unused-stage")
    digest = hashlib.sha256(b'{"source":"manual"}').hexdigest()
    captured: list[tuple[Path, Path]] = []

    def stage_file(source_path: Path, stage_path: Path):
        captured.append((source_path, stage_path))
        return {"path": str(stage_path / source_path.name), "sha256": digest}

    monkeypatch.setattr(jq_sync, "stage_external_file", stage_file)

    assert (
        jq_sync.main(
            [
                "verify",
                "--import-file",
                str(source),
                "--stage-only",
                str(stage),
            ]
        )
        == 0
    )
    item = json.loads(capsys.readouterr().out)
    assert captured == [(source, stage)]
    assert item == {"path": str(stage / source.name), "sha256": digest}


def test_auth_uses_external_persistent_profile(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import jq_sync

    class FakePage:
        url = "about:blank"

        def goto(self, url: str) -> None:
            self.url = url

    class FakeContext:
        pages = [FakePage()]

        def cookies(self) -> list[dict[str, object]]:
            return [
                {
                    "name": "session",
                    "value": "test-only",
                    "domain": ".joinquant.com",
                    "path": "/",
                }
            ]

    opened: dict[str, object] = {}

    @contextmanager
    def fake_context(profile_dir: Path, *, headless: bool):
        opened.update(profile_dir=profile_dir, headless=headless)
        yield FakeContext()

    local_app_data = Path.cwd().parent / "memory-local-app-data"
    persisted: list[Path] = []
    monkeypatch.setenv("LOCALAPPDATA", str(local_app_data))
    monkeypatch.setattr(jq_sync, "open_authenticated_context", fake_context)
    monkeypatch.setattr(jq_sync, "persist_authenticated_session", lambda _context, profile: persisted.append(profile) or True)

    assert jq_sync.main(["auth", "--headless", "--timeout-seconds", "0"]) == 0
    assert opened == {
        "profile_dir": local_app_data / "QuantResearchLab" / "joinquant-playwright",
        "headless": True,
    }
    assert persisted == [opened["profile_dir"]]
    assert json.loads(capsys.readouterr().out)["status"] == "authenticated"


def test_auth_rejects_profile_inside_repository(
    repo_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import jq_sync

    @contextmanager
    def unexpected_context(*_args: object, **_kwargs: object):
        raise AssertionError("browser must not open for an unsafe profile")
        yield

    monkeypatch.setattr(jq_sync, "open_authenticated_context", unexpected_context)
    assert jq_sync.main(["auth", "--profile", str(repo_root / ".browser")]) == 2
    assert json.loads(capsys.readouterr().out) == {
        "status": "invalid_profile",
        "message": "--profile must be outside the repository",
    }


def test_full_page_without_end_evidence_is_not_complete() -> None:
    from joinquant_sync.research import PaginationIncomplete, collect_pages

    pages = iter([{"rows": [{"id": 1}], "next": None, "page_full": True}])
    with pytest.raises(PaginationIncomplete):
        collect_pages(lambda _cursor: next(pages))


def test_collect_pages_matches_real_1000_289_empty_shape() -> None:
    from joinquant_sync.research import collect_pages

    pages = {
        None: {"rows": [{"id": index} for index in range(1000)], "next": "1000"},
        "1000": {
            "rows": [{"id": index} for index in range(1000, 1289)],
            "next": "1289",
        },
        "1289": {"rows": [], "next": None},
    }

    rows, pagination = collect_pages(lambda cursor: pages[cursor])

    assert len(rows) == 1289
    assert pagination == {
        "complete": True,
        "end": "empty_page",
        "pages": 3,
        "rows": 1289,
        "cursors": [None, "1000", "1289"],
    }


def test_empty_page_cannot_override_unmet_declared_total() -> None:
    from joinquant_sync.research import PaginationIncomplete, collect_pages

    pages = {
        None: {
            "rows": [{"id": index} for index in range(1000)],
            "next": "1000",
            "total": 1289,
        },
        "1000": {"rows": [], "next": None, "total": 1289},
    }
    with pytest.raises(PaginationIncomplete):
        collect_pages(lambda cursor: pages[cursor])


def test_failed_run_accepts_verified_empty_table() -> None:
    from joinquant_sync.research import validate_fact_table

    result = validate_fact_table("risk", [], "failed", {"end": "empty_page"})
    assert result["status"] == "complete"
    assert result["verified_empty"] is True


def test_done_run_rejects_unexplained_empty_required_table() -> None:
    from joinquant_sync.research import FactValidationError, validate_fact_table

    with pytest.raises(FactValidationError):
        validate_fact_table("results", [], "done", {"end": "empty_page"})


def test_fact_table_rejects_duplicate_or_unsorted_rows() -> None:
    from joinquant_sync.research import FactValidationError, validate_fact_table

    pagination = {"end": "empty_page"}
    duplicate = [
        {"time": "2026-01-01", "returns": 0.1, "benchmark_returns": 0.0},
        {"time": "2026-01-01", "returns": 0.1, "benchmark_returns": 0.0},
    ]
    with pytest.raises(FactValidationError):
        validate_fact_table("results", duplicate, "done", pagination)
    unsorted = [
        {"time": "2026-01-02", "returns": 0.1, "benchmark_returns": 0.0},
        {"time": "2026-01-01", "returns": 0.2, "benchmark_returns": 0.0},
    ]
    with pytest.raises(FactValidationError):
        validate_fact_table("results", unsorted, "done", pagination)


def test_inventory_drift_blocks_second_unstable_batch() -> None:
    from joinquant_sync.research import InventoryChanged, sync_with_fence

    inventories = iter([{"rev": 1}, {"rev": 2}, {"rev": 2}, {"rev": 3}])
    with pytest.raises(InventoryChanged):
        sync_with_fence(lambda: next(inventories), lambda: object())


def test_inventory_drift_retries_once_and_returns_stable_result() -> None:
    from joinquant_sync.research import sync_with_fence

    inventories = iter([{"rev": 1}, {"rev": 2}, {"rev": 2}, {"rev": 2}])
    collected = iter(["first", "second"])
    assert (
        sync_with_fence(lambda: next(inventories), lambda: next(collected)) == "second"
    )


def test_research_change_diagnostics_name_only_stable_sections() -> None:
    from joinquant_sync.sync_pipeline import _research_changed_sections

    before = {
        "bundle": {
            "metadata": {"generated_at": "first", "schema_version": 1},
            "results": [{"time": "2026-01-01", "value": 1}],
        },
        "attribution": b"same",
    }
    after = {
        "bundle": {
            "metadata": {"generated_at": "second", "schema_version": 1},
            "results": [{"time": "2026-01-01", "value": 2}],
        },
        "attribution": b"same",
    }

    assert _research_changed_sections(before, after) == ["results"]


def test_research_change_diagnostics_name_metadata_field() -> None:
    from joinquant_sync.sync_pipeline import _research_changed_sections

    before = {"bundle": {"metadata": {"schema_version": 1}}}
    after = {"bundle": {"metadata": {"schema_version": 2}}}

    assert _research_changed_sections(before, after) == ["metadata.schema_version"]


def test_research_fence_ignores_rotating_backtest_alias() -> None:
    from joinquant_sync.sync_pipeline import (
        _research_changed_sections,
        _research_remote_fingerprint,
    )

    before = {
        "bundle": {
            "metadata": {"backtest_id": "alias-one", "schema_version": 1},
            "results": [{"time": "2026-01-01", "value": 1}],
        }
    }
    after = {
        "bundle": {
            "metadata": {"backtest_id": "alias-two", "schema_version": 1},
            "results": [{"time": "2026-01-01", "value": 1}],
        }
    }

    assert _research_remote_fingerprint(before) == _research_remote_fingerprint(after)
    assert _research_changed_sections(before, after) == []


def _make_log_fetcher(count: int, probe: str):
    rows = [{"seq": index} for index in range(count)]

    def fetch(offset: int):
        if offset < len(rows):
            return {"rows": rows[offset : offset + 1000], "end": False}
        if probe == "empty":
            return {"rows": [], "end": True}
        return {"rows": [], "end": False, "blocked_free": True}

    return fetch


@pytest.mark.parametrize(
    ("count", "probe", "expected"),
    [
        (999, "empty", "complete"),
        (1000, "empty", "complete"),
        (1000, "blocked", "capped_free"),
    ],
)
def test_free_log_boundary(count: int, probe: str, expected: str) -> None:
    from joinquant_sync.browser import collect_free_logs

    _, status = collect_free_logs(_make_log_fetcher(count=count, probe=probe))
    assert status == expected


def test_free_page_after_1000_continues() -> None:
    from joinquant_sync.browser import collect_free_logs

    rows, status = collect_free_logs(_make_log_fetcher(count=1001, probe="empty"))
    assert len(rows) == 1001
    assert status == "complete"


def test_simulation_log_probes_and_keeps_free_rows_after_1000() -> None:
    from joinquant_sync.browser import collect_simulation_logs

    calls: list[tuple[int, int]] = []

    def fetch_older(offset: int, limit: int) -> dict[str, object]:
        calls.append((offset, limit))
        return {"rows": [f"older-{index}" for index in range(limit)]}

    records, status = collect_simulation_logs(
        100,
        [f"latest-{index}" for index in range(1000)],
        fetch_older,
    )

    assert calls == [(0, 100)]
    assert len(records) == 1100
    assert status == "complete"


def test_simulation_log_marks_cap_only_after_blocked_probe() -> None:
    from joinquant_sync.browser import collect_simulation_logs

    calls: list[tuple[int, int]] = []

    def blocked(offset: int, limit: int) -> dict[str, object]:
        calls.append((offset, limit))
        return {"rows": [], "blocked_free": True}

    records, status = collect_simulation_logs(
        100,
        [f"latest-{index}" for index in range(1000)],
        blocked,
    )

    assert calls == [(0, 100)]
    assert len(records) == 1000
    assert status == "capped_free"


def test_simulation_log_stops_at_verified_previous_offset() -> None:
    from joinquant_sync.browser import collect_simulation_logs

    calls: list[tuple[int, int]] = []

    def fetch_older(offset: int, limit: int) -> dict[str, object]:
        calls.append((offset, limit))
        return {"rows": [f"older-{index}" for index in range(limit)]}

    records, status = collect_simulation_logs(
        1200,
        [f"latest-{index}" for index in range(100)],
        fetch_older,
        stop_offset=1230,
    )

    assert calls == []
    assert [record["offset"] for record in records] == list(range(1200, 1300))
    assert status == "incremental"


def test_simulation_log_fetches_only_gap_after_verified_offset() -> None:
    from joinquant_sync.browser import collect_simulation_logs

    calls: list[tuple[int, int]] = []

    def fetch_older(offset: int, limit: int) -> dict[str, object]:
        calls.append((offset, limit))
        return {"rows": [f"older-{index}" for index in range(limit)]}

    records, status = collect_simulation_logs(
        1300,
        [f"latest-{index}" for index in range(100)],
        fetch_older,
        stop_offset=1230,
    )

    assert calls == [(1230, 70)]
    assert [record["offset"] for record in records] == list(range(1230, 1400))
    assert status == "incremental"


def test_unchanged_simulation_code_history_reuses_verified_old_pages() -> None:
    from joinquant_sync.browser import reuse_simulation_code_history

    first = {"data": {"list": [{"id": "newest", "code": "v2"}]}}
    previous = [
        first,
        {"data": {"list": [{"id": "oldest", "code": "v1"}]}},
    ]

    history, pages, reused = reuse_simulation_code_history(first, previous, 2, 2)

    assert reused is True
    assert history == [
        {"id": "newest", "code": "v2"},
        {"id": "oldest", "code": "v1"},
    ]
    assert pages == previous


@pytest.mark.real
def test_paid_preview_is_bound_and_one_time(tmp_path: Path) -> None:
    from joinquant_sync.browser import (
        PaidConfirmationRequired, consume_paid_preview, create_paid_preview, load_paid_preview,
    )
    quote = {"credits": 3, "rows": 1200}
    preview = create_paid_preview("run-1", "normal_log", "1000:1200", quote, store_dir=tmp_path)
    assert load_paid_preview(preview["preview_id"], store_dir=tmp_path) == preview
    assert consume_paid_preview(preview, "run-1", "normal_log", "1000:1200", quote,
                                True, set(), store_dir=tmp_path) == preview
    with pytest.raises(PaidConfirmationRequired, match="already consumed"):
        consume_paid_preview(preview, "run-1", "normal_log", "1000:1200", quote,
                             True, set(), store_dir=tmp_path)


@pytest.mark.parametrize("kind", ("unconfirmed", "quote-changed", "forged"))
def test_paid_preview_rejects_invalid_confirmation_before_store(
    monkeypatch: pytest.MonkeyPatch, kind: str,
) -> None:
    import joinquant_sync.browser as browser

    monkeypatch.setattr(browser, "_paid_secret", lambda _store: b"memory-only-preview-key")
    quote = {"credits": 3, "rows": 1200}
    preview = {"preview_id": "a" * 32, "run_id": "run-1", "log_type": "normal_log",
               "range": "1000:1200", "quote": quote, "quote_sha256": browser._quote_sha256(quote)}
    preview["signature"] = browser._preview_signature(preview, None)
    run_id = "run-1"
    if kind == "forged":
        preview = dict(preview, run_id="run-2")
        run_id = "run-2"
    requested_quote = {**quote, "credits": 4} if kind == "quote-changed" else quote
    with pytest.raises(browser.PaidConfirmationRequired, match="confirmation is invalid"):
        browser.consume_paid_preview(preview, run_id, "normal_log", "1000:1200",
                                     requested_quote, kind != "unconfirmed", set())


def test_active_simulation_rows_separate_stable_identity_from_aliases() -> None:
    from joinquant_sync.browser import (
        parse_active_simulation_rows,
        parse_simulation_rows,
    )

    rows = [
        {
            "status": "1",
            "name": "etf_factor_rotation",
            "page_space_id": "2901335",
            "detail_url": "/algorithm/live/index?backtestId=rotating-detail",
            "transport_id": "rotating-result",
        },
        {
            "status": "2",
            "name": "closed",
            "page_space_id": "10",
            "detail_url": "/algorithm/live/index?backtestId=closed",
            "transport_id": "closed",
        },
    ]
    candidates = parse_active_simulation_rows(rows)
    assert candidates == [
        {
            "page_ordinal": "1",
            "name": "etf_factor_rotation",
            "page_space_id": "2901335",
            "status": "active",
            "detail_url": "https://www.joinquant.com/algorithm/live/index?backtestId=rotating-detail",
            "aliases": ["rotating-detail", "rotating-result"],
        }
    ]
    assert parse_simulation_rows(rows)[1]["status"] == "closed"


@pytest.mark.parametrize("status", ["0", "1", "3", "5"])
def test_simulation_list_accepts_only_verified_active_statuses(status: str) -> None:
    from joinquant_sync.browser import parse_simulation_rows

    candidate = parse_simulation_rows(
        [
            {
                "status": status,
                "name": "active",
                "page_space_id": "10",
                "detail_url": "/algorithm/live/index?backtestId=active",
            }
        ]
    )
    assert candidate[0]["status"] == "active"


def test_simulation_list_blocks_unknown_status_instead_of_assuming_closed() -> None:
    from joinquant_sync.browser import SimulationDiscoveryError, parse_simulation_rows

    with pytest.raises(SimulationDiscoveryError, match="unknown simulation status: 6"):
        parse_simulation_rows(
            [
                {
                    "status": "6",
                    "name": "unknown",
                    "page_space_id": "10",
                    "detail_url": "/algorithm/live/index?backtestId=unknown",
                }
            ]
        )


def test_history_rows_deduplicate_mobile_copy_by_page_ordinal() -> None:
    from joinquant_sync.browser import parse_history_rows

    row = {
        "page_ordinal": "115",
        "name": "etf_factor_rotation",
        "status_text": "完成",
        "created_at": "2026-07-09 17:35:51",
        "date_range": "2021-01-01 - 2026-04-30",
        "detail_id": "rotating-detail",
        "result_id": "rotating-result",
        "source_id": "rotating-source",
    }
    assert parse_history_rows([row, dict(row)]) == [
        {
            "page_ordinal": "115",
            "name": "etf_factor_rotation",
            "status": "done",
            "created_at": "2026-07-09 17:35:51",
            "date_range": "2021-01-01 - 2026-04-30",
            "detail_url": "https://www.joinquant.com/algorithm/backtest/detail?backtestId=rotating-detail",
            "aliases": ["rotating-detail", "rotating-result", "rotating-source"],
        }
    ]


def test_backtest_log_network_error_is_not_reported_as_free_cap() -> None:
    """Transport failure must fail closed instead of becoming a paid-log exception."""
    from joinquant_sync.browser import FreeLogIncomplete

    # Exercise the production collector through its injectable fetch contract.
    from joinquant_sync.browser import collect_free_logs

    def failed_page(_offset: int) -> dict[str, object]:
        raise FreeLogIncomplete("offline")

    with pytest.raises(FreeLogIncomplete):
        collect_free_logs(failed_page)


def test_backtest_log_collection_returns_dataset_failure_evidence() -> None:
    from joinquant_sync.browser import FreeLogIncomplete, collect_backtest_logs

    def failed_page(_offset: int) -> dict[str, object]:
        raise FreeLogIncomplete("offline")

    assert collect_backtest_logs(failed_page) == (
        [],
        "failed",
        {"type": "FreeLogIncomplete", "message": "offline"},
    )


def test_simulation_terminal_status_requires_explicit_page_evidence() -> None:
    from joinquant_sync.browser import parse_simulation_page_status

    assert parse_simulation_page_status("3", "运行中") == "active"
    assert parse_simulation_page_status("2", "模拟交易已关闭") == "closed"
    assert parse_simulation_page_status("6", "模拟交易已关闭") == "unknown"
    assert parse_simulation_page_status("", "页面不可用") == "unknown"


def _summary_archive(entries: dict[str, bytes], second: int = 0) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in entries.items():
            entry = zipfile.ZipInfo(name, (2026, 12, 25, 2, 49, second))
            archive.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED)
    return buffer.getvalue()


def test_summary_ignores_only_packaging() -> None:
    from joinquant_sync.browser import official_summary_csv
    from joinquant_sync.sync_pipeline import _backtest_browser_fingerprint

    csv = "日期,收益\r\n2026-04-30,127.57\r\n".encode("gb18030")

    def fingerprint(data: bytes) -> str:
        return _backtest_browser_fingerprint(
            {"code": "test", "normal_log": b"", "official_summary": official_summary_csv(data)}
        )

    original = fingerprint(csv)
    for second in (0, 36):
        payload = _summary_archive({"result.csv": csv}, second)
        assert official_summary_csv(payload) == csv
        assert fingerprint(payload) == original
    changed = _summary_archive({"result.csv": csv.replace(b"127.57", b"127.58")})
    assert fingerprint(changed) != original


@pytest.mark.parametrize(
    "entries",
    [{}, {"other.csv": b"x"}, {"../result.csv": b"x"},
     {"result.csv": b"x", "extra.csv": b"y"}, {"result.csv": b""}],
)
def test_summary_rejects_unexpected_or_empty_files(entries) -> None:
    from joinquant_sync.browser import TargetDiscoveryError, official_summary_csv

    with pytest.raises(TargetDiscoveryError):
        official_summary_csv(_summary_archive(entries))


@pytest.mark.parametrize("payload", [b"", b"PK\x03\x04broken"])
def test_summary_rejects_corrupt_download(payload) -> None:
    from joinquant_sync.browser import TargetDiscoveryError, official_summary_csv

    with pytest.raises(TargetDiscoveryError):
        official_summary_csv(payload)

@pytest.mark.parametrize("offset,value", [(8, 1), (24, 67108865)])
def test_summary_rejects_encrypted_or_oversized(offset, value):
    from joinquant_sync.browser import TargetDiscoveryError, official_summary_csv
    data = bytearray(_summary_archive({"result.csv": b"test"}))
    index = data.index(b"PK\x01\x02") + offset
    width = 2 if offset == 8 else 4
    data[index:index + width] = value.to_bytes(width, "little")
    with pytest.raises(TargetDiscoveryError):
        official_summary_csv(bytes(data))


def test_backtest_profile_switch():
    from scripts.joinquant_sync.browser import _performance_profile_evidence

    class Panel:
        ready = False
        clicked = False

        def locator(self, name):
            return self

        def count(self):
            return int(self.ready or self.present)

        def wait_for_function(self, script, timeout):
            self.ready = True

        def click(self):
            assert self.ready
            self.clicked = True

        def wait_for(self, state, timeout):
            assert self.clicked and state == "visible"
            self.loaded = True

        def inner_text(self):
            assert self.loaded
            return "Timer unit: 1"

    panel = Panel()
    panel.present = True
    assert not _performance_profile_evidence(panel, "pass")["performance_profile"]
    assert not panel.ready and not panel.clicked
    panel.present = False
    assert _performance_profile_evidence(panel, "enable_profile()")["performance_profile"] == b"Timer unit: 1"


@pytest.mark.parametrize("exists", [False, True])
def test_optional_profile_timeout(exists):
    from playwright.sync_api import TimeoutError as PanelTimeout
    from scripts.joinquant_sync.archive import classify_performance_profile
    from scripts.joinquant_sync.browser import _performance_profile_evidence

    class TimeoutPage:
        def locator(self, name):
            return self

        def count(self):
            return int(exists)

        def wait_for_function(self, *args, **kwargs):
            if not exists:
                raise PanelTimeout("missing tab")

        def click(self):
            pass

        def wait_for(self, **kwargs):
            raise PanelTimeout("missing body")

    code = "enable_profile()"
    info = _performance_profile_evidence(TimeoutPage(), code)
    result = classify_performance_profile(
        code, payload=info["performance_profile"],
        surface_supported=info["performance_profile_surface_supported"],
    )
    from scripts.joinquant_sync.archive import evaluate_gate

    assert info["performance_profile_surface_supported"] is (True if exists else None)
    assert result["status"] == "failed"
    assert evaluate_gate({"performance_profile": result})["status"] == "fail"
