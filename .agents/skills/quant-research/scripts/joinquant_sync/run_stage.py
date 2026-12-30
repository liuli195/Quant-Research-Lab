"""One compile and one formal execution. Use the existing slot lock and receipts."""

import json
import math
import re
import time
from datetime import datetime, timedelta, timezone

from . import backtest_editor as editor, fixed, shared_log
from .archive import validate_attribution
from .browser import read_backtest_source
from .rehearsal import fingerprint, read


def today():
    return datetime.now(timezone(timedelta(hours=8))).date()


def positive(value):
    return type(value) in (float, int) and math.isfinite(value) and value > 0


def estimate(job, page, settings, review=None):
    """The caller supplies a comparable measurement, not a strategy-specific constant."""
    args = job.args
    minutes = args.estimate_minutes
    if not positive(minutes) or not (args.basis or "").strip():
        raise ValueError("estimate minutes and basis required")
    limit = None
    if args.operation == "compile":
        editor.compile_control(page)
        limit = args.max_seconds
        if not positive(limit) or limit > 5:
            raise ValueError("compile performance limit required")
        usage = editor.quota(page)
    else:
        usage = editor.confirm_free(page)["quota"]
    after = usage["remaining"] - minutes
    report = dict(
        stage=args.operation,
        run=args.run,
        target=job.name,
        binding=job.submission_binding(),
        form=fingerprint(job.form),
        settings=settings,
        date=today().isoformat(),
        credits=job.credits,
        estimate=minutes,
        basis=args.basis.strip(),
        after=after,
        enough=after >= 0,
        warning=after < 10,
        max_seconds=limit,
        review=review,
        **usage,
    )
    if after < 0:
        job.log(**report)
        raise ValueError("free_time_insufficient")
    return report


def approved(job, report):
    # Single short-lived snapshot, replaced on each new preview. No quota ledger.
    path = job.slot / (job.token + ".preview.json")
    if not job.args.approve:
        snapshot = dict(report=report, issued=time.time())
        fixed.atomic_save(path, snapshot)
        job.log(
            **report,
            approval=fingerprint(snapshot),
            requires_user=True,
            risk="结束后按实际用时结算，超额可能扣分。仅供本次用户审核，未点击。",
        )
        return False
    saved = read(path) if path.exists() else None
    if (
        not saved
        or job.args.approve != fingerprint(saved)
        or saved["report"] != report
        or not 0 <= time.time() - saved["issued"] <= 600
    ):
        raise ValueError("approval missing, expired or changed")
    return True


def recheck_credits(job, page):
    probe = page.context.new_page()
    try:
        if job.account(probe, job.args.account) != job.credits:
            raise ValueError("credits changed")
    finally:
        probe.close()


def compile_run(job, page):
    settings = editor.short_settings(job.form["settings"], today())
    report = estimate(job, page, settings)
    if not approved(job, report):
        return
    if editor.compile_state(page)["running"]:
        raise ValueError("already running")
    editor.apply_settings(page, settings)
    actual = dict(job.form, settings=settings)
    if editor.inspect(page, None, job.guard) != actual:
        raise ValueError("compile settings changed")

    def reserve():
        before = job.recheck_slot(page, actual)
        job.check_logs(page)
        recheck_credits(job, page)
        if estimate(job, page, settings) != report or not approved(job, report):
            raise ValueError("approval changed")
        intent = dict(
            report=report,
            before=before,
            approval=job.args.approve,
            owner=fingerprint(read(job.out / "compile-ownership.json")),
        )
        if job.compile_intent.exists():
            raise ValueError("already_requested_use_status")
        fixed.evidence(job.compile_intent, intent)
        fixed.evidence(job.out / "compile-intent.json", intent)

    result = editor.compile_once(page, reserve)
    fixed.evidence(job.slot / (job.token + ".result.json"), result)
    fixed.evidence(job.out / "compile-result.json", result)
    if result["errors"] is None or result["log"] is None:
        raise ValueError("compile evidence incomplete; use compile-status")
    job.log(compile_finished=True, next="compile-status")
    if errors(result):
        raise ValueError("compile error")


def errors(result):
    return bool(
        result["errors"] or re.search(r"\bERROR\b|Traceback", result["log"] or "", re.I)
    )


def performance(raw, job, settings, *, partial=False):
    """Validate the contract, leaving business reconstruction with the log reader."""
    lines = raw.splitlines()
    validate_attribution(
        lines,
        "running" if partial else "done",
        True,
        expected_token=job.short_path[:-6],
        expected_path=job.short_path,
        expected_start=settings["start_date"],
        expected_end=settings["end_date"],
    )
    if not raw.endswith(b"\n"):
        raise ValueError("truncated compile log")
    first, last = json.loads(lines[0]), json.loads(lines[-1])
    plan = read(job.out / "plan.json")
    if (
        first.get("source_sha256") != plan["baseline"]["logic_sha256"]
        or json.loads(first.get("config_json", "null")) != plan["scenario"]
    ):
        raise ValueError("executed configuration or source changed")
    shared_log.check_rows(
        raw,
        dict(job.writer, path=job.short_path),
        settings["start_date"],
        partial_compile=partial,
    )
    if partial:
        return None
    perf = last.get("performance") or {}
    # Runtime exposes dates, frequency and starting cash. The editor verifies the interpreter.
    if perf.get("settings") != {
        key: settings[key] for key in ("start_date", "end_date", "frequency", "capital")
    }:
        raise ValueError("compile runtime settings changed")
    timings = perf.get("timings")
    if (
        not positive(perf.get("seconds"))
        or not isinstance(timings, dict)
        or not timings
    ):
        raise ValueError("missing compile performance evidence")
    for name, (count, seconds) in timings.items():
        if (
            not name
            or type(count) is not int
            or count < 0
            or type(seconds) not in (int, float)
            or not math.isfinite(seconds)
            or seconds < 0
        ):
            raise ValueError("invalid compile performance")
    return perf


def compilation_history(job, page, intent, rows):
    before = intent["before"]
    observed = job.slot / (job.token + ".compile-history.json")
    if fixed.index(before) == fixed.index(rows):
        if observed.exists() or fixed.index(job.state["history"]) != fixed.index(
            before
        ):
            raise ValueError("compile history disappeared")
        return
    added = fixed.new_row(before, rows)
    cfg = intent["report"]["settings"]
    if (
        added["status"] not in ("done", "failed")
        or added["name"] != job.name
        or re.findall(r"\d{4}-\d{2}-\d{2}", added["date_range"])
        != [cfg["start_date"], cfg["end_date"]]
        or fixed.aliases([added]).intersection(fixed.aliases(before))
    ):
        raise ValueError("ambiguous compile history")
    probe = page.context.new_page()
    try:
        code, _ = read_backtest_source(probe, added["detail_url"])
    finally:
        probe.close()
    if code.replace("\r\n", "\n").strip() != job.form["code"].strip():
        raise ValueError("wrong compile source")
    # Once seen, require the same terminal execution. Links alone may rotate.
    fixed.evidence(
        observed,
        dict(
            created=added["created_at"],
            dates=added["date_range"],
            status=added["status"],
        ),
    )
    owners = fixed.LinkOwners(job.slot)
    owners.observe(rows)
    owners.save()
    return added


def assess(perf, minutes, limit):
    # Keep the platform quota delta distinct from the strategy clock.
    charged = round(minutes * 60, 6)
    elapsed = max(
        perf["seconds"], charged, max(pair[1] for pair in perf["timings"].values())
    )
    decision = "stop" if elapsed > limit else "investigate" if elapsed > 3 else "review"
    return dict(
        decision=decision,
        charged_seconds=charged,
        slowest=max(perf["timings"], key=lambda key: perf["timings"][key][1]),
    )


def compile_receipt(job, page, rows):
    intent = read(job.compile_intent)
    fixed.evidence(job.out / "compile-intent.json", intent)
    report = intent["report"]
    if (
        report["binding"] != job.submission_binding()
        or report["form"] != fingerprint(job.form)
        or report["stage"] != "compile"
        or report["run"] != job.args.run
        or intent["owner"] != fingerprint(read(job.out / "compile-ownership.json"))
    ):
        raise ValueError("compile identity changed")
    path = job.out / "compile-result.json"
    shared = job.slot / (job.token + ".result.json")
    if shared.exists():
        fixed.evidence(path, read(shared))
    if not shared.exists():
        raise ValueError(
            "missing compile result; never infer a clean error panel or retry"
        )
    result = read(path)
    if result["running"] or result["errors"] is None or result["log"] is None:
        raise ValueError("compile evidence incomplete")
    raw = job.check_logs(page, completed=True)
    usage = editor.quota(page)
    if (
        report["date"] != today().isoformat()
        or report["limit"] != usage["limit"]
        or job.credits != report["credits"]
        or usage["used"] <= report["used"]
    ):
        raise ValueError("compile fee unsettled or changed")
    receipt = dict(
        intent=fingerprint(intent),
        result=fingerprint(result),
        sha256=shared_log.sha(raw),
        usage=usage,
        credits=job.credits,
    )
    added = compilation_history(job, page, intent, rows)
    marker = "compile-complete " + job.short_path
    complete = marker in result["log"]
    if raw and not complete:
        # Even a failed run must own every existing row, including partial logs.
        partial = json.loads(raw.splitlines()[-1]).get("event") != "run_end"
        performance(raw, job, report["settings"], partial=partial)
    perf = performance(raw, job, report["settings"]) if complete else None
    if added and added["status"] == "failed":
        receipt["failed_row"] = added["created_at"]
        receipt["failure"] = "compile error"
    elif errors(result):
        receipt["failure"] = "compile error"
        if not added and marker not in result["log"]:
            job.log(pending_termination=True, evidence=receipt)
            raise ValueError("compile error; termination unconfirmed")
    elif perf is None:
        raise ValueError("missing compile completion marker")
    else:
        receipt["performance"] = perf
        receipt.update(
            assess(perf, usage["used"] - report["used"], report["max_seconds"])
        )
        if receipt["decision"] == "stop":
            receipt["failure"] = "compile performance exceeded"
    return receipt, raw


def status(job, page, rows, doc):
    receipt, raw = compile_receipt(job, page, rows)
    intent = read(job.compile_intent)
    path = job.out / "compile-audit.jsonl"
    if not path.exists():
        with path.open("xb") as stream:
            stream.write(raw)
    if path.read_bytes() != raw:
        raise ValueError("compile log changed")
    receipt["history"] = fingerprint(fixed.index(rows))
    key = fingerprint(receipt)
    failure = receipt.get("failure")
    if failure:
        # Late platform rows create a new observation and invalidate the old close approval.
        fixed.evidence(job.slot / (job.token + ".failed." + key + ".json"), receipt)
    else:
        fixed.evidence(job.slot / (job.token + ".checked.json"), receipt)
        fixed.evidence(job.out / "compile-checked.json", receipt)
    job.log(
        review=key,
        decision=receipt.get("decision", "stop"),
        slowest=receipt.get("slowest"),
        charged_seconds=receipt.get("charged_seconds"),
        performance=receipt.get("performance"),
        actual_minutes=receipt["usage"]["used"] - intent["report"]["used"],
        failure=failure,
        max_seconds=intent["report"]["max_seconds"],
    )
    current = dict(job.state, history=rows, known_ids=fixed.remember(job, rows))
    if job.args.operation == "compile-close":
        if (
            not failure
            or job.args.confirm_failure != key
            or (job.out / "submit-intent.json").exists()
            or job.shared_intent.exists()
        ):
            raise ValueError("confirmed failed compile only")
        job.snapshot = rows
        job.recheck_slot(page, doc)
        if (
            editor.compile_state(page)["running"]
            or job.check_logs(page, completed=True) != raw
        ):
            raise ValueError("compile termination unconfirmed")
        if "failed_row" in receipt:
            current["closed_failures"] = [
                *current.get("closed_failures", []),
                receipt["failed_row"],
            ]
        fixed.evidence(job.slot / (job.token + ".closed.json"), receipt)
        current.update(pending=None, failed_form=doc)
    fixed.checkpoint(job, current)
    if failure and job.args.operation != "compile-close":
        raise ValueError(failure)


def require_review(job, page):
    path = job.slot / (job.token + ".checked.json")
    if not job.compile_intent.exists() or not path.exists():
        raise ValueError("compile required")
    saved = read(path)
    if saved.get("failure"):
        raise ValueError("compile required: " + saved["failure"])
    if job.args.review != fingerprint(saved) or job.args.assessment != "pass":
        raise ValueError("compile performance review required")
    diagnosis = (job.args.diagnosis or "").strip()
    if saved["decision"] == "investigate" and not diagnosis:
        raise ValueError("performance diagnosis required before submission")
    receipt, raw = compile_receipt(job, page, job.snapshot)
    if (
        saved != dict(receipt, history=fingerprint(fixed.index(job.snapshot)))
        or saved != read(job.out / "compile-checked.json")
        or raw != (job.out / "compile-audit.jsonl").read_bytes()
    ):
        raise ValueError("compile evidence changed")
    return dict(
        check=job.args.review, assessment=job.args.assessment, diagnosis=diagnosis
    )


def settle(job, page, intent, rows):
    path = job.out / "settlement.json"
    if path.exists():
        fixed.evidence(job.slot / (job.token + ".settled.json"), read(path))
        return
    shared = job.slot / (job.token + ".settled.json")
    if not shared.exists():
        probe = page.context.new_page()
        try:
            job.open_editor(probe, fixed.editor_row(job.rows, job.name, rows))
            usage = editor.quota(probe)
        finally:
            probe.close()
        report = intent["report"]
        delta = usage["used"] - report["used"]
        job.log(actual_minutes=delta, remaining=usage["remaining"], credits=job.credits)
        if (
            report["date"] != today().isoformat()
            or report["limit"] != usage["limit"]
            or job.credits != report["credits"]
            or delta <= 0
        ):
            raise ValueError("formal fee unsettled or changed")
        fixed.evidence(
            shared, dict(intent=fingerprint(intent), usage=usage, credits=job.credits)
        )
    fixed.evidence(path, read(shared))


def check_pair(job, intent, short):
    receipt = read(job.slot / (job.token + ".checked.json"))
    cost = read(job.slot / (job.token + ".settled.json"))
    if (
        cost != read(job.out / "settlement.json")
        or cost["intent"] != fingerprint(intent)
        or receipt.get("failure")
        or receipt != read(job.out / "compile-checked.json")
        or fingerprint(receipt) != intent["report"]["review"]["check"]
        or receipt["sha256"] != shared_log.sha(short)
        or short != (job.out / "compile-audit.jsonl").read_bytes()
    ):
        raise ValueError("compile or settlement changed")
