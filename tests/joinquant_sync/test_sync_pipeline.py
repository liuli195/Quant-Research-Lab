from __future__ import annotations

from pathlib import Path
import json

import pytest


def test_backtest_fence_changes_when_performance_profile_changes() -> None:
    from joinquant_sync.sync_pipeline import _backtest_browser_fingerprint

    browser = {
        "code": "enable_profile()\n",
        "normal_log": b"log",
        "official_summary": b"summary",
        "params": {},
        "performance_profile": b"profile-a",
        "performance_profile_surface_supported": True,
    }

    before = _backtest_browser_fingerprint(browser)
    browser["performance_profile"] = b"profile-b"

    assert _backtest_browser_fingerprint(browser) != before


def _datasets(kind: str = "simulation") -> dict[str, dict[str, object]]:
    from joinquant_sync.archive import expected_datasets

    return expected_datasets(kind, "active" if kind == "simulation" else "done", False)


def test_missing_structured_dataset_fails_closed() -> None:
    from joinquant_sync.archive import evaluate_gate
    from joinquant_sync.sync_pipeline import _stage_structured

    datasets = _datasets()
    _stage_structured(Path("unused-stage"), {}, datasets)
    assert datasets["results"]["status"] == "failed"
    assert evaluate_gate(datasets)["status"] == "fail"


def test_fact_date_outside_result_trading_dates_fails_closed() -> None:
    from joinquant_sync.archive import IntegrityError
    from joinquant_sync.sync_pipeline import _validate_fact_relations

    bundle = {
        "results": [{"time": "2026-01-02"}],
        "orders": [{"time": "2026-01-03"}],
    }
    with pytest.raises(IntegrityError, match="orders time is outside results"):
        _validate_fact_relations(
            bundle, _datasets(), {"start_date": "2026-01-01", "end_date": "2026-01-31"}
        )


def test_simulation_attribution_mismatch_reports_date_evidence_only() -> None:
    from joinquant_sync.archive import AttributionIncomplete
    from joinquant_sync.sync_pipeline import _validate_simulation_attribution

    raw = (
        b'{"audit_token":"run-1","seq":1,"event":"run_start",'
        b'"current_dt":"2021-01-01T00:00:00"}\n'
    )
    with pytest.raises(
        AttributionIncomplete,
        match="expected_start=2026-01-01 observed_start=2021-01-01",
    ):
        _validate_simulation_attribution(raw, "2026-01-01")


def test_research_fingerprint_ignores_generation_time_but_detects_data_change() -> None:
    from joinquant_sync.sync_pipeline import _research_remote_fingerprint

    first = {
        "bundle": {
            "metadata": {"generated_at": "2026-01-01T00:00:00"},
            "results": [{"time": "2026-01-01", "returns": 0.1}],
        },
        "attribution": b"one\n",
    }
    later = {
        "bundle": {
            "metadata": {"generated_at": "2026-01-01T00:01:00"},
            "results": [{"time": "2026-01-01", "returns": 0.1}],
        },
        "attribution": b"one\n",
    }
    changed = {
        **later,
        "bundle": {
            **later["bundle"],
            "results": [{"time": "2026-01-01", "returns": 0.2}],
        },
    }
    assert _research_remote_fingerprint(first) == _research_remote_fingerprint(later)
    assert _research_remote_fingerprint(first) != _research_remote_fingerprint(changed)


def test_simulation_fingerprint_uses_code_history_content_not_rotating_alias() -> None:
    from joinquant_sync.sync_pipeline import _simulation_remote_fingerprint

    code = "def initialize(context):\n    pass\n"
    browser = {
        "code": "# current\n",
        "code_versions": ["# old\n"],
        "code_history_total": 1,
        "code_history_versions": [
            {
                "history_ordinal": 1,
                "live_history_id": "h1",
                "source_backtest_id": "source-1",
                "add_time": "t1",
                "mod_time": "t1",
                "code": "# old\n",
            }
        ],
        "normal_log": b"",
        "normal_log_records": [],
        "params": {},
    }
    alias_changed = {
        **browser,
        "code_history_versions": [
            {**browser["code_history_versions"][0], "source_backtest_id": "source-2"}
        ],
    }
    code_changed = {
        **browser,
        "code_history_versions": [
            {**browser["code_history_versions"][0], "code": "# changed\n"}
        ],
    }

    assert _simulation_remote_fingerprint(browser) == _simulation_remote_fingerprint(
        alias_changed
    )
    assert _simulation_remote_fingerprint(browser) != _simulation_remote_fingerprint(
        code_changed
    )


def test_capped_normal_log_cannot_prove_failed_error_log_complete() -> None:
    from joinquant_sync.sync_pipeline import _stage_error_log

    datasets = _datasets("backtest")
    assert (
        _stage_error_log(
            Path("unused-stage"),
            "failed",
            b"2026-01-01 - ERROR - boom\n",
            "capped_free",
            datasets,
        )
        == []
    )
    assert datasets["error_log"]["status"] == "failed"
    assert datasets["error_log"]["evidence"] == {"normal_log_status": "capped_free"}


def test_done_run_rejects_all_empty_core_tables() -> None:
    from joinquant_sync.archive import IntegrityError
    from joinquant_sync.sync_pipeline import _validate_run_semantics

    datasets = _datasets("backtest")
    for name in ("results", "balances", "risk"):
        datasets[name].update(status="complete", rows=0, verified_empty=True)
    with pytest.raises(IntegrityError, match="results is empty"):
        _validate_run_semantics("backtest", "done", datasets)


def test_incremental_same_timestamp_replaces_old_and_keeps_new_orders() -> None:
    from joinquant_sync.sync_pipeline import _merge_fact_rows

    previous = [
        {
            "time": "2026-01-01 09:30:00",
            "entrust_time": "2026-01-01 09:30:00",
            "pindex": 0,
            "security": "A",
            "side": "long",
            "amount": 1,
            "price": 10,
            "status": "open",
        }
    ]
    current = [
        {**previous[0], "status": "filled"},
        {**previous[0], "amount": 2, "status": "open"},
    ]
    merged = _merge_fact_rows("orders", previous, current)
    assert len(merged) == 2
    assert [row["status"] for row in merged] == ["filled", "open"]


def test_incremental_orders_preserve_exact_duplicate_multiplicity() -> None:
    from joinquant_sync.sync_pipeline import _merge_fact_rows

    order = {
        "time": "2026-01-01 09:30:00",
        "entrust_time": "2026-01-01 09:30:00",
        "pindex": 0,
        "security": "A",
        "side": "long",
        "amount": 1,
        "price": 10,
        "status": "filled",
    }
    merged = _merge_fact_rows("orders", [dict(order)], [dict(order), dict(order)])
    assert merged == [order, order]


def test_bundle_time_cursors_never_move_backwards() -> None:
    from joinquant_sync.sync_pipeline import _bundle_time_cursors

    assert _bundle_time_cursors(
        {"results": [{"time": "2026-07-11"}], "orders": []},
        {"results": "2026-07-10", "orders": "2026-07-09"},
    ) == {"results": "2026-07-11", "orders": "2026-07-09"}


@pytest.fixture
def offline_simulation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    repository = tmp_path / "repository"
    repository.mkdir()
    monkeypatch.chdir(repository)
    from contextlib import contextmanager
    from types import SimpleNamespace
    import jq_sync
    import joinquant_sync.sync_pipeline as pipeline

    candidate = {
        "page_ordinal": "1",
        "name": "strategy",
        "page_space_id": "space-1",
        "status": "active",
        "detail_url": "https://www.joinquant.com/algorithm/live/index?backtestId=alias",
        "aliases": ["alias"],
    }
    browser = {
        "normal_log": b'{"offset":0,"text":"line"}\n',
        "normal_log_records": [{"offset": 0, "text": "line"}],
        "normal_log_raw_pages": [
            {"cursor": 0, "response": {"data": {"logArr": ["line"]}}}
        ],
        "normal_log_status": "complete",
        "normal_log_rows": 1,
        "log_pages": [{"cursor": 0, "rows": 1}],
        "code": "def initialize(context):\n    pass\n",
        "params": {"start_date": "2026-01-01"},
        "source_backtest": "source-alias",
        "research_id": "research-alias",
        "code_versions": ["def initialize(context):\n    pass\n"],
        "code_history_versions": [
            {
                "history_ordinal": 1,
                "live_history_id": "history-1",
                "source_backtest_id": "source-1",
                "add_time": "2026-01-01 00:00:00",
                "mod_time": "2026-01-01 00:00:00",
                "code": "def initialize(context):\n    pass\n",
            }
        ],
        "code_version_cache": {
            "source-1": "def initialize(context):\n    pass\n"
        },
        "code_history_pages": [
            {
                "data": {
                    "totalCount": 1,
                    "list": [
                        {
                            "liveHistoryId": "history-1",
                            "sourceBacktestId": "source-1",
                            "addTime": "2026-01-01 00:00:00",
                            "modTime": "2026-01-01 00:00:00",
                            "code": 0,
                        }
                    ],
                }
            }
        ],
        "code_history_total": 1,
    }
    calls: list[dict[str, str]] = []
    object_dir = (
        repository
        / "joinquant"
        / "strategies"
        / "strategy-001"
        / "simulations"
        / "simulation-001"
    )
    tables = {}

    def research(
        _page: object,
        _backtest_id: str,
        *,
        attribution_path: str = "",
        after_times: dict[str, str] | None = None,
    ) -> dict[str, object]:
        results = [
            {"time": "2026-01-01 16:00:00", "returns": 0.1},
            {"time": "2026-01-01 17:00:00", "returns": 0.1},
        ]
        rows = {
            "params": {"start_date": "2026-01-01"},
            "status": "running",
            "results": results,
            "balances": [{"time": "2026-01-01", "cash": 1.0}],
            "positions": [
                {
                    "time": "2026-01-01",
                    "pindex": 0,
                    "security": "A",
                    "side": "long",
                }
            ],
            "orders": [
                {
                    "time": "2026-01-01",
                    "pindex": 0,
                    "security": "A",
                    "side": "long",
                }
            ],
            "records": [],
            "risk": {"sharpe": 1.0},
            "period_risks": {},
            "metadata": {
                "schema_version": 1,
                "backtest_id": "research-alias",
                "generated_at": "2026-01-01T00:00:00",
                "extraction_method": "joinquant_research_get_backtest",
                "incremental_after": {},
                "transfer_modes": {
                    name: "full"
                    for name in (
                        "results",
                        "positions",
                        "orders",
                        "records",
                        "balances",
                    )
                },
            },
        }
        rows.update({k: v() if callable(v) else v for k, v in tables.items()})
        calls.append(dict(after_times or {}))
        rows["metadata"]["incremental_after"] = calls[-1]
        for name, start in calls[-1].items():
            if rows[name]:
                rows[name] = [row for row in rows[name] if row["time"] >= start]
                rows["metadata"]["transfer_modes"][name] = "after_time_overlap"
        return {
            "bundle": rows,
            "raw": json.dumps(rows, separators=(",", ":")).encode(),
            "attribution": b"",
            "attributions": {},
        }

    monkeypatch.setattr(
        pipeline, "discover_active_simulations", lambda _page: [dict(candidate)]
    )
    monkeypatch.setattr(
        pipeline, "discover_all_simulations", lambda _page: [dict(candidate)]
    )
    monkeypatch.setattr(
        pipeline,
        "fetch_strategy_default_code",
        lambda _page, _name: {
            "name": "strategy",
            "edit_url": "https://www.joinquant.com/algorithm/index/edit?algorithmId=s",
            "code": browser["code"],
        },
    )
    def browser_evidence(
        _page: object,
        _candidate: dict[str, object],
        incremental: dict[str, object] | None = None,
    ) -> dict[str, object]:
        return dict(browser)

    monkeypatch.setattr(pipeline, "fetch_simulation_browser_evidence", browser_evidence)
    monkeypatch.setattr(pipeline, "fetch_research_backtest", research)

    @contextmanager
    def offline_context(_profile: Path, *, headless: bool):
        assert headless is True
        yield SimpleNamespace(pages=[object()])

    monkeypatch.setattr(jq_sync, "open_authenticated_context", offline_context)
    command = ["sync-active-simulations", "--repository", str(repository),
               "--profile", str(tmp_path / "unused-sync-profile")]

    def sync(expected_exit=0):
        code = jq_sync.main(command)
        result = json.loads(capsys.readouterr().out)["results"][0]
        assert code == expected_exit, result
        return result

    def query(name):
        assert jq_sync.main(["query", "--object", str(object_dir / "manifest.json"),
                             "--dataset", name, "--limit", "10000"]) == 0
        return json.loads(capsys.readouterr().out)

    def verify():
        assert jq_sync.main(["verify", "--object", str(object_dir)]) == 0
        capsys.readouterr()

    return SimpleNamespace(tables=tables, calls=calls, sync=sync, path=object_dir,
                           query=query, verify=verify)


@pytest.mark.real
def test_public_simulation_archive_query_smoke(offline_simulation, capsys):
    import jq_sync

    object_dir = offline_simulation.path
    repository = Path.cwd()
    for expected in ("committed", "unchanged"):
        assert offline_simulation.sync()["status"] == expected
    assert jq_sync.main(["verify", "--object", str(object_dir)]) == 0
    capsys.readouterr()
    manifest = str(object_dir / "manifest.json")
    assert jq_sync.main(["query", "--object", manifest, "--dataset", "results"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [row["time"] for row in rows] == ["2026-01-01 16:00:00", "2026-01-01 17:00:00"]
    destination = repository / "results.csv"
    assert jq_sync.main(["export-csv", "--object", manifest, "--dataset", "results",
                         "--fields", "time,returns", "--destination", str(destination)]) == 0
    assert destination.read_text(encoding="utf-8").splitlines()[0] == "time,returns"
    assert len(destination.read_text(encoding="utf-8").splitlines()) == 3


@pytest.mark.real
@pytest.mark.parametrize("changed", ["balances", "positions"])
def test_temporary_observation_disappears(offline_simulation, changed):
    sim = offline_simulation
    prior, early, close = "2026-12-23 16:10:00", "2026-12-24 08:10:00", "2026-12-24 16:10:00"
    sim.tables["results"] = [{"time": t, "returns": 0.1} for t in ("2026-01-01", prior, early)]
    fields = {"cash": 1.0} if changed == "balances" else {"security": "A", "side": "long", "pindex": 0}
    sim.tables[changed] = [dict(fields, time=t) for t in (prior, early)]
    sim.sync()
    sim.tables["results"][-1]["time"] = close
    sim.tables[changed][-1]["time"] = close
    sim.sync()
    assert sim.calls[-1][changed] == prior
    assert sorted(row["time"] for row in sim.query(changed)) == [prior, early, close]


@pytest.mark.real
def test_single_observation_full_refresh_requires_coverage(offline_simulation):
    sim = offline_simulation
    sim.sync()
    manifest = sim.path / "manifest.json"
    before = manifest.read_bytes()
    sim.tables["positions"] = [dict(sim.query("positions")[0], security="B")]
    sim.sync(expected_exit=1)
    assert "positions" not in sim.calls[-1]
    assert manifest.read_bytes() == before
    sim.verify()
    sim.tables["positions"].extend(sim.query("positions"))
    sim.sync()
    assert sorted(row["security"] for row in sim.query("positions")) == ["A", "B"]


@pytest.mark.real
def test_distinct_starts_missing_overlap_and_recovery(offline_simulation):
    sim = offline_simulation
    friday = "2026-12-18 16:00:00"
    monday = "2026-12-21 16:00:00"
    early = "2026-12-22 08:00:00"
    close = "2026-12-22 16:00:00"
    sim.tables["orders"] = []
    sim.tables["results"] = [{"time": t, "returns": 0.2} for t in (friday, monday, early)]
    sim.tables["balances"] = [{"time": t, "cash": 1.0} for t in (monday, early)]

    def holdings(t):
        return [{"time": t, "security": code, "pindex": 0, "side": "long"} for code in ("A", "B")]

    sim.tables["positions"] = holdings(friday) + holdings(early)
    sim.sync()
    manifest = sim.path / "manifest.json"
    before = manifest.read_bytes()
    sim.tables["results"][-1]["time"] = close
    sim.tables["balances"][-1]["time"] = close
    sim.tables["positions"] = holdings(close)
    assert "positions" in sim.sync(expected_exit=1)["message"]
    assert sim.calls[-1] == {"results": monday, "balances": monday, "positions": friday}
    assert manifest.read_bytes() == before
    sim.verify()
    sim.tables["positions"] = holdings(friday) + holdings(close)
    sim.sync()
    expected = holdings(friday) + holdings(early) + holdings(close)
    for _ in range(2):
        sim.sync()
        sim.verify()
        assert sorted(sim.query("positions"), key=lambda r: (r["time"], r["security"])) == expected
        assert sorted(row["time"] for row in sim.query("balances")) == [monday, early, close]
        assert set(json.loads(manifest.read_bytes())["streams"]["data"]["cursors"].values()) == {close}

    # Merging an incomplete response could otherwise look identical to the archive.
    before = manifest.read_bytes()
    sim.tables["balances"] = [sim.tables["balances"][-1]]
    assert "balances" in sim.sync(expected_exit=1)["message"]
    assert manifest.read_bytes() == before
    sim.verify()


@pytest.mark.real
def test_drift_and_corrupt_source_cannot_advance(offline_simulation):
    sim = offline_simulation
    sim.sync()
    manifest = sim.path / "manifest.json"
    before = manifest.read_bytes()
    observations = iter([{"sharpe": 1.0}, {"sharpe": 2.0}])
    sim.tables["risk"] = lambda: next(observations)
    assert "changed during synchronization" in sim.sync(expected_exit=1)["message"]
    assert manifest.read_bytes() == before
    del sim.tables["risk"]
    source = sim.path / json.loads(before)["research_response"]["path"]
    original = source.read_bytes()
    source.write_bytes(b"broken")
    sim.sync(expected_exit=1)
    assert manifest.read_bytes() == before
    source.write_bytes(original)
    sim.sync()
    sim.verify()
