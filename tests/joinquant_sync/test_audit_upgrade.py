"""Exercise the generated callbacks, not a second implementation of their logic."""

import ast
import json
import sys
from datetime import date, datetime
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from joinquant.libraries import JQAuditLog
from joinquant_sync.archive import detect_simulation_attribution_writer
from joinquant_sync import shared_log
from scripts import prepare_jq_audit as prep


def old_log():
    rows = []
    for i in [*range(1, 78), 77, *range(78, 86), 84, 85, *range(86, 174)]:
        rows.append(
            json.dumps(
                dict(
                    seq=i,
                    event="run_start" if i == 1 else "plan",
                    current_dt="2026-05-19",
                    audit_token="test",
                )
            )
        )
    return ("\n".join(rows) + "\n").encode()


def exercise(code, files, g, monkeypatch, missing=False):
    log = []

    def write(path, line, append):
        assert append
        files[path] += line.encode()

    ns = dict(
        g=g,
        log=SimpleNamespace(error=log.append),
        write_file=write,
        read_file=files.__getitem__,
        datetime=datetime,
        date=date,
        np=np,
        pd=pd,
    )
    monkeypatch.setitem(sys.modules, "JQAuditLog", None if missing else JQAuditLog)
    tree = ast.parse(code)
    tree.body = [
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef)
        or (
            isinstance(n, ast.Assign)
            and getattr(n.targets[0], "id", "").startswith("JQ_")
        )
        or (isinstance(n, ast.Try) and "import JQAuditLog" in ast.unparse(n))
    ]
    exec(compile(tree, "candidate", "exec"), ns)
    context = SimpleNamespace(
        current_dt=datetime(2026, 12, 24, 8),
        previous_date=date(2026, 12, 23),
        run_params=SimpleNamespace(start_date=date(2026, 5, 19), type="sim_trade"),
    )
    ns["after_code_changed"](context)
    return ns, context, log


@pytest.mark.parametrize("kind", ["001", "002"])
def test_live_upgrade(kind, monkeypatch):
    # Pending sync will replace current_code.py with the upgraded strategy.
    version = {
        "001": "dbdeb231f4e4dd22f1b986521e2c5cabcb056a0c1f80d5257491c710067f725f",
        "002": "e8b5376da36b47a3ff5a5e53278c5d7e68eacbd99d0fb5f794ac5c6c024fd09b",
    }[kind]
    src = (
        prep.ROOT
        / f"joinquant/strategies/strategy-{kind}/simulations/simulation-001/code_versions"
        / f"{version}.py"
    ).read_bytes()
    monkeypatch.setitem(prep.SOURCES, kind, prep.digest(src.replace(b"\r\n", b"\n")))
    raw = old_log() if kind == "001" else b""
    token = "test" if raw else "dynamic_20260519_93a5f6b"
    path = f"jq_upgrade_93a5f6b/{token}.jsonl"
    old = "jq_auto_audit/test.jsonl"
    code = prep.build(src, kind, "jq93dry", path, raw)
    windows = src.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    assert prep.build(windows, kind, "jq93dry", path, raw) == code
    with pytest.raises(ValueError, match="reviewed live source"):
        prep.build(src + b"# changed", kind, "jq93dry", path, raw)
    files = {old: raw, path: prep.repair(raw) if raw else b""}
    g = SimpleNamespace(
        audit_path=old,
        audit_token=token,
        audit_seq=173 if raw else 0,
        pending_rebalances=["pending"],
        balance=1700000,
    )
    monkeypatch.setattr(JQAuditLog, "_heads", {})
    ns, ctx, errors = exercise(code, files, g, monkeypatch)
    assert not errors and g.jq_log_count == (177 if raw else 2)
    for _ in range(2):
        ns["audit_event"]("same", ctx, x=1)
    g.jq_log_count -= 2
    monkeypatch.setattr(JQAuditLog, "_heads", {})
    exercise(code, files, g, monkeypatch)
    assert g.jq_log_count == (180 if raw else 5)
    assert g.balance == 1700000 and g.pending_rebalances == ["pending"]
    assert files[old] == raw
    first = (
        (
            'JQ_AUTO_AUDIT_TOKEN="test"\nJQ_AUTO_AUDIT_DIR="jq_auto_audit"\n'
            'def audit_event():write_file("a")'
        )
        if raw
        else "pass"
    )
    history = [
        {"code": first, "add_time": "2026-05-18"},
        {"code": code, "add_time": "2026-12-24"},
    ]
    owner = prep.owner(kind)
    writer = detect_simulation_attribution_writer(
        history, start_date="2026-05-19", current_code=code, owner=owner
    )
    assert writer["path"] == path
    initial = detect_simulation_attribution_writer(history[:1], start_date="2026-05-19")
    with pytest.raises(ValueError):
        shared_log.bind(initial, history[:1], code, "2026-05-19", owner)
    monkeypatch.setitem(shared_log.DIRECT_EDITS, prep.digest(code.rstrip("\n").encode()), "2026-12-24")
    assert shared_log.bind(initial, history[:1], code.replace("\n", "\r\n"), "2026-05-19", owner) == writer
    with pytest.raises(ValueError):
        shared_log.bind(initial, history[:1], code + "# changed", "2026-05-19", owner)
    ns["audit_event"]("scheduled_check", ctx, task="daily_check")
    ns["audit_event"]("same", ctx)
    check, event = map(json.loads, files[path].splitlines()[-2:])
    assert check["pending_count"] == 1 and event["execution_start_seq"] == check["seq"]
    start = shared_log.check_rows(files[path], writer, "2026-05-19")
    assert start == ("2026-05-19" if raw else "2026-12-24")
    with pytest.raises(ValueError):
        shared_log.bind(writer, history, code, start, "another")
    with pytest.raises(ValueError):
        shared_log.check_rows(
            files[path].replace(b"library_sha256", b"wrong"), writer, "2026-05-19"
        )
    before = files[path]
    assert exercise(code, files, g, monkeypatch, missing=True)[2]
    assert files[path] == before
    if raw:
        files[old] += b"new record\n"
        g.jq_log_count = 0
        assert exercise(code, files, g, monkeypatch)[2]
        assert files[path] == before


def test_renumber_without_deleting():
    raw = old_log()
    rows = list(map(json.loads, prep.repair(raw).splitlines()))
    assert len(rows) == 176
    assert rows == [
        dict(r, seq=i) for i, r in enumerate(map(json.loads, raw.splitlines()), 1)
    ]
    with pytest.raises(ValueError):
        prep.repair(raw.replace(b'"seq": 11,', b'"seq": 10,'))
