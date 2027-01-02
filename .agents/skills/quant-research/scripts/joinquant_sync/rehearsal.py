"""Explicit, offline-only backtest actions. No authenticated context or sync writes."""

import difflib
import hashlib
import time
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from .archive import (
    ObjectLocked,
    detect_attribution_writer,
    evaluate_gate,
    object_lock,
    validate_history_target,
    verify_existing_manifest,
)
from .browser import capture_download, parse_history_rows
from . import backtest_editor as editor
from scripts.research.backtest_source import prepare_code
from .offline_page import (
    ACCOUNT,
    TARGET,
    ORIGIN,
    DETAIL,
    attach_download,
    fingerprint,
    fixture,
    job,
)

CLI = Path(__file__).resolve().parents[1] / "jq_sync.py"
from scripts.project_paths import project_root
ROOT = project_root()
LOCAL = ROOT / ".local"
SOURCE = ROOT / "joinquant/strategies/strategy-001/backtests/115"
OPS = (
    "prepare",
    "preflight",
    "upload",
    "submit",
    "status",
    "recover",
    "download",
    "verify",
    "coverage",
)
FAULTS = (
    "quota",
    "no-quota",
    "account",
    "simulation",
    "login",
    "fee",
    "layout",
    "editor-drift",
    "save-drift", "save-reject", "save-lag", "save-lost", "save-stuck", "save-auto", "save-dialog", "save-flash", "save-label",
    "timeout",
    "unknown",
    "ambiguous",
    "partial",
    "running",
    "failed",
    "receipt-drift",
)


def register(commands):
    p = commands.add_parser("offline", help="local browser only, replay archive 115")
    p.add_argument("operation", choices=OPS)
    p.add_argument("--run", required=True)
    p.add_argument("--scenario", type=Path)
    p.add_argument("--receipt", choices=["sample-115"])
    p.add_argument("--fault", choices=FAULTS)
    p.add_argument("--expect", action="append")
    p.add_argument("--observed", action="append")


def journal(run):
    if not re.fullmatch("[a-z0-9][a-z0-9-]{0,39}", run):
        raise ValueError("invalid_local_run")
    path = LOCAL / f"offline07-{run}.jsonl"
    if path.resolve() != path.absolute():
        raise ValueError("invalid_journal")
    return path


def read(path):
    return json.loads(path.read_text("utf8"))


def load(path):
    state = {"jobs": [], "uploads": 0, "submits": 0}
    if path.exists():
        for line in path.read_text("utf8").splitlines():
            event, data = json.loads(line)
            apply(state, event, data)
    return state


def apply(state, event, data):
    if event == "saved":
        state["uploads"] += 1
    if event == "clicked":
        state["submits"] += 1
    if event == "job":
        state["jobs"].append(data)
    else:
        state[event] = data


def build_form(source, scenario, token, *, allow_window=False):
    from scripts.research.delivery import check_scenario
    from scripts.research.parameters import candidate_changes

    manifest = verify_existing_manifest(source)
    if manifest["object"]["kind"] != "backtest":
        raise ValueError("requires_backtest_archive")
    raw = (source / "code.py").read_bytes()
    if hashlib.sha256(raw).hexdigest() != manifest["code"]["sha256"]:
        raise ValueError("wrong_strategy_source")
    original = raw.decode("utf8").replace("\r\n", "\n")
    base = read(source.parents[1] / "research/baseline.json")
    check_scenario(base, manifest, source)
    config = read(scenario) if scenario else base
    changes,expected=candidate_changes(base,config,allow_window=allow_window)
    base=config
    code = prepare_code(original, changes, token)
    doc = dict(
        code=code,
        settings=dict(
            start_date=base["start_date"],
            end_date=base["end_date"],
            capital=str(base["initial_cash"]),
            frequency=base["frequency"],
            py_version="3",
        ),
    )
    return doc, original, expected


def prepare(args, state, log):
    if state.get("history"):
        raise ValueError("run_identity_conflict")
    doc, original, expected = build_form(SOURCE, args.scenario, "offline-" + args.run)
    code = doc["code"]
    if state.get("prepared", doc) != doc:
        raise ValueError("run_identity_conflict")
    if not state.get("prepared"):
        log("prepared", doc)
    return dict(
        notification_module="disabled",
        condition=expected,
        marker=fingerprint(doc),
        settings=doc["settings"],
        diff=list(difflib.unified_diff(original.splitlines(), code.splitlines(), n=0)),
    )


def find_job(page, doc, fault):
    rows = page.locator(".job").evaluate_all(
        "links=>links.map(a=>({...JSON.parse(a.dataset.receipt),url:a.href,status:a.textContent}))"
    )
    matches = [
        r
        for r in rows
        if r["marker"] == fingerprint(doc)
        and r["account"] == ACCOUNT
        and r["target"] == TARGET
        and r["url"] == ORIGIN + DETAIL + r["id"]
    ]
    if len(matches) != 1 or fault == "receipt-drift":
        raise ValueError("receipt_unknown")
    (item,) = matches
    status = {"running": "运行中", "failed": "失败"}.get(fault, item["status"])
    (parsed,) = parse_history_rows(
        [dict(page_ordinal="1", name=TARGET, detail_id=item["id"], status_text=status)]
    )
    validate_history_target(TARGET, parsed["detail_url"])
    return dict(id=item["id"], status=parsed["status"], marker=item["marker"])


def bundle(partial):
    verify_existing_manifest(SOURCE)
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as out:
        for path in sorted(SOURCE.rglob("*")):
            if (
                not path.is_file()
                or path.name == ".sync.lock"
                or "reports" in path.parts
            ):
                continue
            data = path.read_bytes()
            if partial and path.name == "orders.parquet":
                continue
            if partial and path.name == "manifest.json":
                doc = json.loads(data)
                doc["datasets"]["orders"].update(status="failed", files=[])
                doc["gate"] = evaluate_gate(doc["datasets"])
                data = json.dumps(doc).encode()
            out.writestr(path.relative_to(SOURCE).as_posix(), data)
    return stream.getvalue()


def verify_sample(path, digest):
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("download_changed")
    with tempfile.TemporaryDirectory() as temp:
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                if (
                    not (Path(temp) / info.filename)
                    .resolve()
                    .is_relative_to(Path(temp).resolve())
                    or info.file_size > 20_000_000
                ):
                    raise ValueError("invalid_sample")
            z.extractall(temp)
        result = subprocess.run(
            [sys.executable, str(CLI), "verify", "--object", temp],
            capture_output=True,
            encoding="utf8",
            env={**os.environ, "PYTHONUTF8": "1"},
            timeout=40,
        )
        report = json.loads(result.stdout)
    if result.returncode or report.get("status") not in ("partial", "verified"):
        raise ValueError("archive_integrity_failed")
    return dict(
        verification=report["status"],
        gate=report["gate"]["status"],
        datasets=report["datasets"],
        historical_sample=115,
        synthetic_result=False,
    )


def check_download(state, log):
    entry = state["download"]
    path = LOCAL / entry["file"]
    if (
        path.resolve().parent != LOCAL.resolve()
        or entry["id"] != state["receipt"]["id"]
    ):
        raise ValueError("wrong_download")
    report = verify_sample(path, entry["sha256"])
    log("verification", report)
    if report["verification"] != "verified" or report["gate"] != "pass":
        raise ValueError("partial_archive")
    return report


def coverage(expected, observed):
    if not expected:
        raise ValueError("explicit_expected_set_required")
    groups = {
        k: []
        for k in (
            "verified",
            "missing",
            "partial",
            "failed",
            "unknown",
            "duplicates",
            "extra",
        )
    }
    if observed is not None:
        for name in observed:
            journal(name)
            if observed.count(name) > 1 and name not in groups["duplicates"]:
                groups["duplicates"].append(name)
        groups["extra"] = sorted(set(observed) - set(expected))
    ids = set()
    for run in expected:
        if run in ids:
            if run not in groups["duplicates"]:
                groups["duplicates"].append(run)
            continue
        ids.add(run)
        if observed is not None and run not in observed:
            groups["missing"].append(run)
            continue
        s = load(journal(run))
        if "download" in s:
            try:
                report = check_download(s, lambda *_: None)
                key = report["verification"]
            except (OSError, ValueError, zipfile.BadZipFile) as exc:
                key = "partial" if str(exc) == "partial_archive" else "failed"
        elif s.get("last_status") == "failed":
            key = "failed"
        elif s.get("intent") and not s.get("receipt"):
            key = "unknown"
        else:
            key = "missing"
        groups[key].append(run)
    return dict(expected=len(expected), unique=len(ids), **groups)


def condition_mismatch(state):
    if "prepared" not in state:
        return False
    # A historical archive may only be replayed against the original economic settings.
    return state["prepared"]["code"] != prepare_code(
        (SOURCE / "code.py").read_text("utf8"),
        {},
        detect_attribution_writer(state["prepared"]["code"])["evidence"]["token"],
    )


def action(args, state, log, stats, *, browser=None):
    op = args.operation
    if (
        args.scenario
        and op != "prepare"
        or args.receipt
        and op != "status"
        or (args.expect or args.observed)
        and op != "coverage"
    ):
        raise ValueError("unexpected_arguments")
    if op == "prepare":
        return prepare(args, state, log)
    if op == "coverage":
        return coverage(args.expect, args.observed)
    if op == "verify":
        if not state.get("download"):
            raise ValueError("no_download")
        return check_download(state, log)
    if args.receipt:
        if state.get("prepared") or state.get("intent"):
            raise ValueError("run_identity_conflict")
        if not state["jobs"]:
            sample = dict(code="history-sample-115", settings={})
            log("history", sample)
            log("job", job(args.receipt, sample))
    doc = state.get("prepared") or state.get("history")
    if not doc or (state.get("history") and op not in ("status", "download")):
        raise ValueError("prepare_or_receipt_required")
    if op == "submit" and state.get("intent"):
        raise ValueError("already_requested_use_recover")
    if op == "upload" and state.get("intent"):
        raise ValueError("already_submitted")
    with fixture(state, args.fault, log, stats, browser=browser) as page:
        current = editor.inspect(page, ACCOUNT, TARGET)
        if op == "preflight":
            if current["code"] != "# offline placeholder" and current != doc:
                raise ValueError("unexpected_editor_contents")
            log("prior_jobs", [r["id"] for r in state["jobs"]])
            log("preflight", current)
            return dict(
                before=fingerprint(current),
                account=ACCOUNT,
                target=TARGET,
                fee=0,
                history=len(state["jobs"]),
            )
        if op == "upload":
            if not state.get("preflight"):
                raise ValueError("preflight_required")
            reused = current == doc
            if not reused:
                editor.upload(page, ACCOUNT, TARGET, state["preflight"], doc)
            log("confirmed", fingerprint(doc))
            return dict(
                readback=fingerprint(doc), reused=reused, settings=doc["settings"]
            )
        if op == "compile":
            from datetime import date
            if current != doc or state.get("confirmed") != fingerprint(doc):
                raise ValueError("unverified_upload")
            short = editor.short_settings(doc["settings"], date.today())
            editor.apply_settings(page, short)
            result = editor.compile_once(page, lambda: log("compiled", short))
            if result["errors"] != "":
                raise ValueError("compile error")
            editor.apply_settings(page, doc["settings"])
            return
        if op == "submit":
            if state.get("confirmed") != fingerprint(doc):
                raise ValueError("unverified_upload")
            if state.get("prior_jobs") != [r["id"] for r in state["jobs"]]:
                raise ValueError("history_changed")
            editor.submit(
                page, ACCOUNT, TARGET, doc, lambda: log("intent", fingerprint(doc))
            )
        elif op == "recover" and state.get("intent") != fingerprint(doc):
            raise ValueError("no_matching_intent")
        elif op in ("status", "download") and not (
            state.get("receipt") or args.receipt
        ):
            raise ValueError("receipt_required")
        receipt = find_job(page, doc, args.fault)
        if receipt["id"] in state.get("prior_jobs", []):
            raise ValueError("preexisting_receipt")
        if state.get("receipt", receipt)["id"] != receipt["id"]:
            raise ValueError("receipt_mismatch")
        url = ORIGIN + DETAIL + receipt["id"]
        if op == "submit" and page.url != url:
            raise ValueError("wrong_detail")
        if page.url != url:
            page.locator(f'.job[href="{DETAIL}{receipt["id"]}"]').click()
            page.wait_for_url(url)
        editor.inspect(page, ACCOUNT, TARGET)
        if find_job(page, doc, args.fault) != receipt:
            raise ValueError("receipt_mismatch")
        log("receipt", receipt)
        log("last_status", receipt["status"])
        if op != "download":
            return dict(receipt=receipt)
        if receipt["status"] != "done":
            raise ValueError("not_completed")
        if (
            state.get("download")
            and state.get("verification", {}).get("verification") == "verified"
        ):
            return dict(reused=True, **check_download(state, log))
        if condition_mismatch(state):
            raise ValueError("sample_does_not_match_candidate")
        payload = bundle(args.fault == "partial")
        expected = hashlib.sha256(payload).hexdigest()
        dest = LOCAL / f"offline07-{args.run}-{expected[:16]}.zip"
        if dest.is_symlink():
            raise ValueError("destination_conflict")
        if not dest.exists():
            attach_download(page, payload)
            capture_download(page, lambda: page.locator("#download").click(), dest)
        if hashlib.sha256(dest.read_bytes()).hexdigest() != expected:
            raise ValueError("download_mismatch")
        log("download", dict(file=dest.name, sha256=expected, id=receipt["id"]))
        return dict(reused=False, **check_download(state, log))


def execute(args):
    page_timeouts = ()
    if args.operation not in {"prepare", "coverage", "verify"}:
        from playwright.sync_api import TimeoutError as PageTimeout
        page_timeouts = (PageTimeout,)

    stats = dict(intercepted=0, blocked=0)
    report = dict(
        offline=True,
        run=args.run,
        action=args.operation,
        network=stats,
        source="local-fixture",
    )
    try:
        path = journal(args.run)
        with object_lock(LOCAL):
            state = load(path)

            def log(event, data):
                if event in {"request", "result"}:
                    data["time_ns"] = time.time_ns()
                with path.open("a", encoding="utf8") as out:
                    out.write(json.dumps([event, data], ensure_ascii=False) + "\n")
                    out.flush()
                    os.fsync(out.fileno())
                apply(state, event, data)

            log(
                "request",
                dict(
                    operation=args.operation,
                    fault=args.fault,
                    receipt=args.receipt,
                    expect=args.expect,
                    observed=args.observed,
                ),
            )
            try:
                result = action(args, state, log, stats)
                if stats["blocked"]:
                    raise ValueError("unexpected_request")
                report.update(status="complete", **result)
            except Exception as exc:
                reason = (
                    "page_timeout"
                    if isinstance(exc, page_timeouts)
                    else (
                        str(exc) if isinstance(exc, ValueError) else type(exc).__name__
                    )
                )
                report.update(status="stopped", reason=reason)
            report.update(
                uploads=state["uploads"],
                submits=state["submits"],
                unresolved=bool(state.get("intent") and not state.get("receipt")),
            )
            log("result", report)
    except ObjectLocked:
        report.update(status="stopped", reason="ObjectLocked")
        with (LOCAL / "offline07-busy.jsonl").open("a", encoding="utf8") as log_file:
            log_file.write(json.dumps(dict(report, time_ns=time.time_ns())) + "\n")
    except Exception as exc:
        report.update(status="stopped", reason=type(exc).__name__)
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["status"] == "complete" else 2
