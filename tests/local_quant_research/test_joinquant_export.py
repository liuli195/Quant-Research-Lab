from __future__ import annotations

import hashlib
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from scripts.research.market_data.contracts import (
    CORPORATE_ACTION_FIELDS,
    MARKET_DATA_FIELDS as FIELDS,
)

def _manifest() -> dict[str, object]:
    return {
        "schema_version": 1,
        "source": {"name": "joinquant", "environment": "research"},
        "asset_type": "etf",
        "frequency": "1d",
        "fields": list(FIELDS),
        "price_semantics": {"fq": None, "skip_paused": False},
        "export_code_sha256": "a" * 64,
        "corporate_actions": {
            "source": {
                "name": "joinquant",
                "dataset": "finance.FUND_DIVIDEND",
            },
            "knowledge_cutoff_date": "2026-07-15",
            "status": "complete",
        },
    }


def _write_actions(path: Path) -> Path:
    path.write_text(
        ",".join(CORPORATE_ACTION_FIELDS)
        + "\n"
        + ",".join(
            (
                "FUND_DIVIDEND:101",
                "000001.XSHG",
                "cash_dividend",
                "2026-01-05",
                "2026-01-05",
                "2026-01-06",
                "2026-01-06",
                "2026-01-08",
                "active",
                "2026-07-15",
                "",
                "0.1",
                "joinquant.finance.FUND_DIVIDEND",
                "b" * 64,
            )
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def test_rendered_program_uses_verified_joinquant_research_contract() -> None:
    from scripts.research.market_data.joinquant_export import (
        ExportRequest,
        render_export_program,
    )

    program = render_export_program(
        ExportRequest(
            securities=("510300.XSHG", "159915.XSHE"),
            fields=FIELDS,
            snapshot_end_date="2026-07-13",
        )
    )

    compile(program, "<joinquant-export>", "exec")
    assert "security_info = get_security_info(security)" in program
    assert "start_date = security_info.start_date" in program
    assert "get_price(" in program
    assert "fq=None" in program
    assert "skip_paused=False" in program
    assert "panel=False" in program
    assert repr(list(FIELDS)) in program
    assert "line_terminator='\\n'" in program
    assert "write_file(" in program
    assert "read_file(" in program
    assert "finance.FUND_DIVIDEND" in program
    assert "from jqdata import finance, query" in program
    assert "corporate-actions.csv" in program
    for field in CORPORATE_ACTION_FIELDS:
        assert repr(field) in program
    assert "hashlib.sha256(remote_bytes).hexdigest()" in program
    assert "def cleanup_export(delete_file):" in program
    assert "from jqdata import get_price" not in program
    for credential_name in ("PASSWORD", "ACCESS_TOKEN", "COOKIE", "SECRET"):
        assert credential_name not in program.upper()


def test_rendered_program_executes_with_injected_research_apis() -> None:
    from scripts.research.market_data.joinquant_export import (
        ExportRequest,
        render_export_program,
    )

    calls: list[dict[str, object]] = []
    remote_files: dict[str, bytes] = {}

    class SecurityInfo:
        start_date = date(2026, 1, 5)

    def get_security_info(security: str) -> SecurityInfo:
        assert security == "510300.XSHG"
        return SecurityInfo()

    def get_price(security: str, **kwargs):
        calls.append({"security": security, **kwargs})
        return pd.DataFrame(
            [
                [10, 11, 9, 10.5, 10, 100, 1050, 1, 0.0, 11, 9],
                [10.5, 12, 10, 11, 10.5, 110, 1210, 1, 1.0, 11.55, 9.45],
            ],
            index=pd.to_datetime(["2026-01-05", "2026-01-06"]),
            columns=FIELDS[2:],
        )

    def write_file(path: str, content: bytes, append: bool = False) -> None:
        assert append is False
        remote_files[path] = content

    def read_file(path: str) -> bytes:
        return remote_files[path]

    class Column:
        def __eq__(self, value):
            return ("eq", value)

    class FundDividend:
        code = Column()

    class Query:
        def filter(self, *conditions):
            return self

        def limit(self, value: int):
            assert value == 5000
            return self

    class Finance:
        FUND_DIVIDEND = FundDividend()

        @staticmethod
        def run_query(_query):
            return pd.DataFrame(
                [
                    {
                        "id": 101,
                        "code": "510300",
                        "pub_date": date(2026, 1, 5),
                        "event_id": 404001,
                        "event": "基金分红",
                        "process_id": 405003,
                        "process": "取消分红",
                        "proportion": 0.1,
                        "split_ratio": None,
                        "record_date": date(2026, 1, 5),
                        "ex_date": pd.NaT,
                        "fund_paid_date": date(2026, 1, 8),
                        "dividend_cancel_date": date(2026, 1, 7),
                        "otc_ex_date": date(2026, 1, 6),
                        "pay_date": pd.NaT,
                    }
                ]
            )

    namespace = {
        "get_security_info": get_security_info,
        "get_price": get_price,
        "write_file": write_file,
        "read_file": read_file,
        "finance": Finance(),
        "query": lambda _table: Query(),
    }
    program = render_export_program(
        ExportRequest(
            securities=("510300.XSHG",),
            fields=FIELDS,
            snapshot_end_date="2026-01-06",
        )
    )

    exec(compile(program, "<joinquant-export>", "exec"), namespace)

    payload = remote_files["market-data.csv"]
    action_payload = remote_files["corporate-actions.csv"]
    assert payload.decode("utf-8").splitlines()[0] == ",".join(FIELDS)
    assert action_payload.decode("utf-8").splitlines()[0] == ",".join(
        CORPORATE_ACTION_FIELDS
    )
    assert namespace["export_result"]["market_data"]["sha256"] == hashlib.sha256(
        payload
    ).hexdigest()
    assert namespace["export_result"]["market_data"]["rows"] == 2
    assert namespace["export_result"]["market_data"]["securities"] == [
        {
            "security": "510300.XSHG",
            "official_start_date": "2026-01-05",
            "first_market_date": "2026-01-05",
            "last_market_date": "2026-01-06",
            "market_rows": 2,
        }
    ]
    assert namespace["export_result"]["corporate_actions"]["sha256"] == (
        hashlib.sha256(action_payload).hexdigest()
    )
    assert namespace["export_result"]["corporate_actions"]["rows"] == 1
    assert b"cash_dividend" in action_payload
    action_row = action_payload.decode("utf-8").splitlines()[1].split(",")
    assert action_row[5] == "2026-01-06"
    assert action_row[7] == "2026-01-08"
    assert action_row[8] == "active"
    status_at_cutoff = namespace["_status_at_cutoff"]
    with pytest.raises(ValueError, match="status"):
        status_at_cutoff(None, None)
    assert status_at_cutoff(405003, date(2026, 1, 6)) == "cancelled"
    with pytest.raises(ValueError, match="cancellation date"):
        status_at_cutoff(405003, None)
    assert calls == [
        {
            "security": "510300.XSHG",
            "start_date": date(2026, 1, 5),
            "end_date": "2026-01-06",
            "frequency": "daily",
            "fields": list(FIELDS[2:]),
            "fq": None,
            "skip_paused": False,
            "panel": False,
        }
    ]

    namespace["cleanup_export"](lambda path: remote_files.pop(path))
    assert remote_files == {}


def test_export_request_contains_no_strategy_universe_or_rules() -> None:
    from scripts.research.market_data.joinquant_export import ExportRequest

    request = ExportRequest(
        securities=("510300.XSHG",),
        fields=FIELDS,
        snapshot_end_date="2026-07-13",
    )

    assert request.fq is None
    assert request.skip_paused is False
    assert not hasattr(request, "strategy")
    assert not hasattr(request, "entry_window")
    assert not hasattr(request, "risk_budget")


def test_verify_transfer_requires_matching_bytes_and_confirmed_cleanup(
    repo_root: Path,
) -> None:
    from scripts.research.market_data.joinquant_export import verify_transfer

    local_file = repo_root / "tests/local_quant_research/fixtures/daily-bars.csv"
    digest = hashlib.sha256(local_file.read_bytes()).hexdigest()

    complete = verify_transfer(
        local_file=local_file,
        remote_sha256=digest,
        remote_cleaned=True,
    )
    digest_mismatch = verify_transfer(
        local_file=local_file,
        remote_sha256="0" * 64,
        remote_cleaned=True,
    )
    not_cleaned = verify_transfer(
        local_file=local_file,
        remote_sha256=digest,
        remote_cleaned=False,
    )

    assert complete.status == "complete"
    assert complete.local_sha256 == digest
    assert complete.reasons == ()
    assert digest_mismatch.status == "failed"
    assert "SHA256 mismatch" in digest_mismatch.reasons
    assert not_cleaned.status == "failed"
    assert "remote cleanup is not confirmed" in not_cleaned.reasons


def test_verify_transfer_fails_when_local_file_is_missing() -> None:
    from scripts.research.market_data.joinquant_export import verify_transfer

    evidence = verify_transfer(
        local_file=Path(__file__).with_name("unused-missing-transfer.csv"),
        remote_sha256="0" * 64,
        remote_cleaned=True,
    )

    assert evidence.status == "failed"
    assert evidence.local_sha256 is None
    assert "local transfer file is missing" in evidence.reasons


@pytest.mark.real
def test_verified_transfer_snapshot_query_smoke(
    repo_root: Path,
    tmp_path: Path,
) -> None:
    from scripts.research.market_data.joinquant_export import import_verified_transfer
    from scripts.research.market_data.contracts import SnapshotSelection
    from scripts.research.market_data.query import open_snapshot
    from scripts.research.market_data.storage import create_snapshot

    source = repo_root / "tests/local_quant_research/fixtures/daily-bars.csv"
    local_file = tmp_path / "transfer" / "market-data.csv"
    local_file.parent.mkdir()
    local_file.write_bytes(source.read_bytes())
    digest = hashlib.sha256(local_file.read_bytes()).hexdigest()
    action_file = _write_actions(local_file.with_name("corporate-actions.csv"))
    action_digest = hashlib.sha256(action_file.read_bytes()).hexdigest()

    events: list[str] = []

    def cleanup_remote() -> bool:
        assert (tmp_path / "store" / "batches").is_dir()
        assert local_file.exists()
        events.append("remote-cleaned")
        return True

    record = import_verified_transfer(
        local_file=local_file,
        remote_sha256=digest,
        corporate_actions_file=action_file,
        corporate_actions_remote_sha256=action_digest,
        cleanup_remote=cleanup_remote,
        manifest=_manifest(),
        root=tmp_path / "store",
    )

    assert events == ["remote-cleaned"]
    assert not local_file.exists()
    assert not action_file.exists()
    assert (record.path / "market-data.parquet").is_file()
    assert not (record.path / "market-data.csv").exists()
    manifest = _manifest()
    snapshot = create_snapshot(
        batch_ids=[record.batch_id],
        selection=SnapshotSelection(
            source=manifest["source"], asset_type="etf", frequency="1d",
            securities=("000001.XSHG", "000002.XSHE"),
            start_date="2026-01-05", end_date="2026-01-06", fields=FIELDS,
            price_semantics=manifest["price_semantics"],
        ),
        root=tmp_path / "store",
    )
    view = open_snapshot(snapshot.snapshot_id, root=tmp_path / "store")
    assert len(view.rows) == 4
    assert view.corporate_action_fields == CORPORATE_ACTION_FIELDS
    assert len(view.corporate_actions) == 1
    assert view.corporate_actions[0]["cash_per_share"] == 0.1
    with pytest.raises(TypeError):
        view.corporate_actions[0]["cash_per_share"] = 1.0
    assert not tuple(tmp_path.rglob("*.duckdb"))


@pytest.mark.real
def test_offline_receipt_rejects_damage_and_publishes_once(tmp_path, repo_root, capsys):
    import json
    from scripts.research.market_data.cli import main

    source = tmp_path / "source"
    root = tmp_path / "store"
    assert main(["prepare", "--security", "000001.XSHG", "--security", "000002.XSHE",
                 "--end", "2026-01-06", "--out", str(source)]) == 0
    request = json.loads(capsys.readouterr().out)
    bars = source / "market-data.csv"
    bars.write_bytes((repo_root / "tests/local_quant_research/fixtures/daily-bars.csv").read_bytes())
    actions = _write_actions(source / "corporate-actions.csv")
    original = actions.read_text().replace("2026-07-15", "2026-01-06")
    cmd = ["receive", "--source", str(source), "--root", str(root)]

    def send(text, status="complete", cleaned=True):
        actions.write_text(text)
        receipt = dict(remote_cleaned=cleaned)
        for path in [bars, actions]:
            receipt[path.stem.replace("-", "_")] = dict(
                bytes=path.stat().st_size, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                rows=len(path.read_text().splitlines()) - 1, remote_path=request["prefix"] + path.name)
        receipt["market_data"]["securities"] = [
            dict(security=key, first_market_date="2026-01-05",
                 last_market_date="2026-01-06", market_rows=2)
            for key in request["securities"]
        ]
        if status:
            receipt["corporate_actions"]["status"] = status
        (source / "receipt.json").write_text(json.dumps(receipt))
        code = main(cmd)
        return code, json.loads(capsys.readouterr().out)

    assert send(original, status=None)[0] == 2
    assert send(original, cleaned=False)[0] == 2
    duplicate = original.splitlines()[1].replace(":101", ":102")
    assert send(original + duplicate + "\n")[0] == 2
    assert send(original.replace(",active,", ",cancelled,").replace(
        "2026-01-06,2026-01-06,2026-01-08", ",,2026-01-08"))[0] == 2
    assert not (root / "snapshots").exists()
    (root / "snapshots").touch()
    assert send(original)[0] == 2
    assert len(list((root / "batches").iterdir())) == 1
    (root / "snapshots").unlink()
    code, result = send(original)
    assert code == 0, result
    assert send(original) == (0, result)
    actions.write_text("broken")
    assert main(cmd) == 2
    capsys.readouterr()
    assert len(list((root / "snapshots").glob("*.json"))) == 1
    assert send(original) == (0, result)
    assert main(["audit", "--root", str(root)]) == 0
    assert json.loads(capsys.readouterr().out)["snapshot_ids"] == [result["snapshot"]]
