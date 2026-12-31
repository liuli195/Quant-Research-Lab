"""One compile and one formal execution. Use the existing slot lock and receipts."""

import json
import math
import re
import time
from decimal import Decimal
from datetime import datetime, timedelta, timezone

from . import backtest_editor as editor, fixed, shared_log
from .archive import validate_attribution
from .browser import read_backtest_source
from .rehearsal import fingerprint, read


def today():
    return datetime.now(timezone(timedelta(hours=8))).date()


def positive(value):
    return type(value) in (float, int) and math.isfinite(value) and value > 0


def estimate(job, page, settings, review=None, *, creating=False):
    """The caller supplies a comparable measurement, not a strategy-specific constant."""
    args = job.args
    extra = {}
    if hasattr(args, "public_backup"):
        extra["permissions"] = dict(create=args.new_position, publish=args.public_backup,
                                    clean=args.exclusive_clean)
    if args.operation == "upload":
        if not positive(args.compile_minutes) or not positive(args.estimate_minutes):
            raise ValueError("compile and formal estimate minutes required")
        limit = 5 if args.max_seconds is None else args.max_seconds
        if not positive(limit) or limit > 5:
            raise ValueError("compile performance limit required")
        minutes = float(Decimal(str(args.compile_minutes)) + Decimal(str(args.estimate_minutes)))
        extra.update(compile_minutes=args.compile_minutes, formal_minutes=args.estimate_minutes,
                     short=editor.short_settings(settings, today()), builds=job.build_count)
    else:
        minutes = args.estimate_minutes
        limit = args.max_seconds if args.operation == "compile" else None
    if not positive(minutes) or not (args.basis or "").strip():
        raise ValueError("estimate minutes and basis required")
    if args.operation == "compile":
        editor.compile_control(page)
        usage = editor.quota(page)
    elif creating and args.operation == "upload":
        usage = editor.quota(page)
    else:
        usage = editor.confirm_free(page)["quota"]
    required = Decimal(str(minutes))
    if args.operation == "compile":
        required += Decimal(str(read(experiment_path(job))["report"]["formal_minutes"]))
    after = float(Decimal(str(usage["remaining"])) - required)
    rate = editor.overrun_rate(page) if after < 0 else None
    points = 0 if after >= 0 else (math.ceil(-after / rate[0]) * rate[1] if rate else None)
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
        remaining_estimate=float(required),
        estimated_points=points,
        rate=rate,
        allow_paid=False,
        warning=after < 10,
        max_seconds=limit,
        review=review,
        **extra,
        **usage,
    )
    return report


def scope(report):
    # Preserve the signed original. A fresh meter reading is not an identity.
    return {k:v for k,v in report.items() if k not in
            ("credits","used","remaining","limit","after","warning","enough","estimated_points","rate")}


def quote(job, report, path):
    snapshot = dict(report=report, issued=time.time())
    fixed.atomic_save(path, snapshot)
    job.log(**report, approval=fingerprint(snapshot), requires_user=True,
            risk="按页面费率估计，不足一档按一档预估，实际可能不同。超出免费时间可能扣分。仅预报，未点击。")


def check_quote(path, key, report):
    saved = read(path) if path.exists() else None
    if (not saved or key != fingerprint(saved)
            or scope(saved["report"]) != scope(report)
            or not 0 <= time.time() - saved["issued"] <= 600):
        raise ValueError("approval missing, expired or changed")
    if report["allow_paid"] and (not report["rate"] or report["rate"] != saved["report"]["rate"]):
        raise ValueError("paid rate unconfirmed or changed")
    return saved


def experiment_path(job):
    return job.slot / (job.token + ".experiment.json")


def authorize_upload(job, page):
    path = experiment_path(job)
    if path.exists():
        return approved(job, stage_budget(job, page, job.form["settings"]))
    report = estimate(job, page, job.form["settings"])
    if not approved(job, report):
        return False
    fixed.evidence(path, read(job.slot / (job.token + ".preview.json")))
    return True


def verify_supplement(job, report, approval):
    if report.get("expired"):
        key = report.get("additional_approval", "")
        if not re.fullmatch("[a-f0-9]{64}", key):
            raise ValueError("missing renewed approval")
        path = job.slot / (job.token + "." + key + ".renewed.json")
    else:
        path = job.slot / (job.token + ".remaining-preview.json")
    saved = read(path) if path.is_file() else None
    if (not saved or fingerprint(saved) != report.get("additional_approval")
            or saved["report"].get("experiment") != approval
            or saved["report"].get("allow_paid") != report["allow_paid"]
            or saved["report"]["rate"] != report["rate"]
            or scope(saved["report"]) != {k: v for k, v in scope(report).items()
                                          if k != "additional_approval"}):
        raise ValueError("supplement missing or changed")


def renewal(job, key, approval, stage):
    if not re.fullmatch("[a-f0-9]{64}", key):
        raise ValueError("invalid renewal")
    path = job.slot / (job.token + "." + key + ".renewed.json")
    saved = read(path) if path.is_file() else None
    if (not saved or fingerprint(saved) != key or not saved["report"].get("expired")
            or saved["report"]["experiment"] != approval
            or stage not in saved["report"]["remaining_stages"]):
        raise ValueError("renewal evidence missing or changed")
    return saved


def remaining_permission(stage, previous, renewed):
    if stage == "submit" and previous.get("allow_paid"):
        return previous
    return renewed


def verify_stage(job, record, approval, original):
    if record.get("renewed_from"):
        source = renewal(job, record["renewed_from"], approval, record["stage"])
        original = remaining_permission(record["stage"], original, source["report"])
    if record.get("expired") or (record.get("allow_paid") and not original.get("allow_paid")):
        verify_supplement(job, record, approval)


def stage_budget(job, page, settings, review=None):
    """Recheck the approved envelope without granting another run or changing inputs."""
    path = experiment_path(job)
    args = job.args
    if not path.exists():
        # A previously submitted compile carries no consent for a formal submission.
        if args.operation == "submit" and "builds" not in read(job.compile_intent):
            return estimate(job, page, settings, review)
        raise ValueError("experiment approval required")
    grant = read(path)
    original = grant["report"]
    expired = not 0 <= time.time() - grant["issued"] <= 600 or original["date"] != today().isoformat()
    approval = fingerprint(grant)
    if grant != read(job.slot / (job.token + ".preview.json")):
        raise ValueError("experiment approval evidence changed")
    if args.operation == "submit" and read(job.compile_intent)["approval"] != approval:
        raise ValueError("compile approval changed")
    stage = args.operation
    expected = original["short"] if stage == "compile" else original["settings"]
    minutes = original["formal_minutes"] if stage == "submit" else (
        original["compile_minutes"] if stage == "compile" else original["estimate"])
    if (original["stage"] != "upload"
            or original["binding"] != job.submission_binding()
            or original["target"] != job.name or original["run"] != args.run
            or original["form"] != fingerprint(job.form) or expected != settings
            or original["builds"] + int(stage == "submit") != job.build_count
            or args.estimate_minutes not in (None, original["formal_minutes"] if stage=="upload" else minutes)
            or args.basis not in (None, original["basis"])
            or getattr(args,"compile_minutes",None) not in (None, original["compile_minutes"])
            or getattr(args,"max_seconds",None) not in (None, original["max_seconds"])):
        raise ValueError("experiment approval changed")
    if stage == "upload":
        args.compile_minutes = original["compile_minutes"]
        args.estimate_minutes = original["formal_minutes"]
    else:
        args.estimate_minutes = minutes
    args.basis = original["basis"]
    args.max_seconds = original["max_seconds"]
    report = estimate(job, page, settings, review)
    report["experiment"] = approval
    permission = original
    if stage == "submit":
        compiled = read(job.compile_intent)["report"]
        verify_stage(job, compiled, approval, original)
        permission = compiled
    if expired:
        pointer = job.slot / (job.token + ".renewed-key.json")
        stages = ["upload", "compile", "submit"]
        if pointer.is_file():
            key = read(pointer)
            saved = renewal(job, key, approval, stage)
            if (saved["report"]["stage"] != stage and 0 <= time.time() - saved["issued"] <= 600
                    and saved["report"]["date"] == today().isoformat()):
                report["renewed_from"] = key
                if args.approve == key:
                    args.approve = approval
                permission = remaining_permission(stage, permission, saved["report"])
        if "renewed_from" not in report:
            report.update(expired=True, remaining_stages=stages[stages.index(stage):])
            return report
    if permission.get("allow_paid"):
        if not report["enough"] and report["rate"] != permission["rate"]:
            raise ValueError("paid rate unconfirmed or changed")
        report["allow_paid"] = True
        report["rate"] = permission["rate"]
    if args.approve not in (None, approval) and not args.allow_paid:
        raise ValueError("experiment approval changed")
    return report


def approved(job, report):
    args = job.args
    experiment = report.get("experiment")
    key = getattr(job, "quote_key", args.approve)
    if report.get("expired"):
        path = job.slot / (job.token + "." + report["stage"] + ".renewal.json")
    elif experiment:
        if report["allow_paid"] or (report["enough"] and not args.allow_paid):
            if key not in (None, experiment) or (args.allow_paid and not report["allow_paid"]):
                raise ValueError("experiment approval changed")
            args.approve = experiment
            return True
        path = job.slot / (job.token + ".remaining-preview.json")
    else:
        path = job.slot / (job.token + ".preview.json")
    if args.allow_paid:
        if report["enough"] and key and path.is_file():
            report["rate"] = read(path)["report"]["rate"]
        if not report["rate"]:
            raise ValueError("paid approval requires a current rate and shortfall")
        report["allow_paid"] = True
    if not key or (experiment and key == experiment):
        quote(job, report, path)
        return False
    snapshot = check_quote(path, key, report)
    if report.get("expired"):
        if not report["enough"] and not report["allow_paid"]:
            raise ValueError("free_time_insufficient")
        fixed.evidence(job.slot / (job.token + "." + key + ".renewed.json"), snapshot)
        fixed.atomic_save(job.slot / (job.token + ".renewed-key.json"), key)
    elif not report["enough"] and not report["allow_paid"]:
        raise ValueError("free_time_insufficient")
    if experiment:
        report["additional_approval"] = key
        job.quote_key = key
        args.approve = experiment
    return True


def recheck_budget(job, page, report):
    current = stage_budget(job, page, report["settings"], report["review"])
    if not approved(job, current) or scope(current) != scope(report):
        raise ValueError("approval changed")


def recheck_credits(job, page):
    probe = page.context.new_page()
    try:
        job.credits = job.account(probe, job.args.account)
    finally:
        probe.close()


def compile_run(job, page):
    settings = editor.short_settings(job.form["settings"], today())
    report = stage_budget(job, page, settings)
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
        recheck_budget(job, page, report)
        intent = dict(
            report=report,
            before=before,
            builds=job.build_count,
            approval=job.args.approve,
            owner=fingerprint(read(job.out / "compile-ownership.json")),
        )
        if job.compile_intent.exists():
            raise ValueError("already_requested_use_status")
        if getattr(job,"session",None):
            job.remaining()
        fixed.evidence(job.compile_intent, intent)
        fixed.evidence(job.out / "compile-intent.json", intent)

    options = dict(remaining=job.remaining) if getattr(job,"session",None) else {}
    result = editor.compile_once(page, reserve, **options)
    fixed.evidence(job.slot / (job.token + ".result.json"), result)
    fixed.evidence(job.out / "compile-result.json", result)
    if result["errors"] is None or result["log"] is None:
        raise ValueError("compile evidence incomplete; use compile-status")
    job.log(compile_finished=True, next="compile-status")
    if errors(result):
        raise ValueError("compile error")


def errors(result):
    return bool(
        result["errors"] or re.search(
            r"\bERROR\b|Traceback|\bCRITICAL\b",
            re.sub(r"\berror=\s*(?=\))", "", result["log"] or ""), re.I
        )
    )


class MissingTiming(ValueError):
    """The attributable log lacks a usable measurement, never a passing result."""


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
        raise MissingTiming("missing compile performance evidence")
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


def build_record(job, page, intent):
    """Only the single new compilation of the exact artifact can supply its clock."""
    from .browser import ensure_authenticated

    if job.build_count != intent.get("builds", 0) + 1:
        raise ValueError("unexpected compile history count")
    probe = page.context.new_page()
    try:
        probe.goto(job.build_url, wait_until="networkidle")
        ensure_authenticated(probe)
        total = re.search(r"共有\s*(\d+)\s*个编译运行", probe.locator("body").inner_text())
        if not total or int(total[1]) != job.build_count:
            raise ValueError("ambiguous compile history")
        rows = probe.locator("tr.backtest-tr")
        items = rows.evaluate_all("""els=>els.map(row=>{
            const keys = [...row.closest('table').rows[0].cells].map(c=>c.innerText.trim());
            const field = k => keys.indexOf(k) === keys.lastIndexOf(k)
                ? row.cells[keys.indexOf(k)]?.innerText.trim() : null;
            return ['名称','创建时间','时间范围','编译用时','状态'].map(field);
        })""")
        cfg = intent["report"]["settings"]
        for i, (name, created, dates, duration, status) in enumerate(items):
            created = " ".join(created.split())
            if (name != job.name or not created.startswith(intent["report"]["date"] + " ")
                    or re.findall(r"\d{4}-\d{2}-\d{2}", dates) != [cfg["start_date"],cfg["end_date"]]):
                continue
            rows.nth(i).locator("a.view-code-button").click()
            probe.wait_for_function("""()=>window.ace && document.getElementById('code-view')
                && window.ace.edit('code-view').getValue().length > 0""", timeout=12000)
            code = probe.evaluate("()=>window.ace.edit('code-view').getValue()")
            if code.replace("\r\n","\n").strip() != job.form["code"].strip():
                probe.locator(".code-dialog:visible .close").first.click()
                probe.locator(".code-dialog:visible").wait_for(state="hidden")
                continue
            match = re.fullmatch(r"(?:(\d+)时)?(\d+)分([0-5]?\d)秒", duration)
            if status not in ("完成","失败") or not match:
                raise ValueError("compile status or clock missing")
            h,m,s = map(int, match.groups("0"))
            return dict(created=created, seconds=h*3600+m*60+s, status=status)
        raise ValueError("matching compile history missing")
    finally:
        probe.close()


def assess(perf, limit, platform_seconds):
    elapsed = max(perf["seconds"], platform_seconds,
                  max(pair[1] for pair in perf["timings"].values()))
    decision = "stop" if elapsed > limit else "investigate" if elapsed > 3 else "review"
    return dict(
        decision=decision,
        platform_seconds=platform_seconds,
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
    if job.args.operation == "compile-status":
        # The editor auto-saves on idle. Leave it before reading files/history.
        page.goto("about:blank")
    raw = job.check_logs(page, completed=True)
    receipt = dict(
        intent=fingerprint(intent),
        result=fingerprint(result),
        sha256=shared_log.sha(raw),
    )
    added = compilation_history(job, page, intent, rows)
    marker = "compile-complete " + job.short_path
    complete = marker in result["log"]
    missing = "missing compile completion marker"
    perf = None
    try:
        if complete:
            perf = performance(raw, job, report["settings"])
        elif raw:
            # Even a failed run must own every existing row, including partial logs.
            partial = json.loads(raw.splitlines()[-1]).get("event") != "run_end"
            performance(raw, job, report["settings"], partial=partial)
    except MissingTiming as exc:
        missing = str(exc)
    if complete or job.build_count != intent.get("builds", 0):
        receipt["build"] = build_record(job, page, intent)
    if added and added["status"] == "failed":
        receipt["failed_row"] = added["created_at"]
        receipt["failure"] = "compile error"
    elif errors(result) or receipt.get("build", {}).get("status") == "失败":
        receipt["failure"] = "compile error"
        if not added and not complete and receipt.get("build", {}).get("status") != "失败":
            job.log(pending_termination=True, evidence=receipt)
            raise ValueError("compile error; termination unconfirmed")
    elif perf is None:
        # Only an independently matched terminal build can close as failed.
        if not raw or receipt.get("build", {}).get("status") != "完成":
            raise ValueError(missing)
        receipt["failure"] = missing
    else:
        receipt["performance"] = perf
        receipt.update(
            assess(perf, report["max_seconds"], receipt["build"]["seconds"])
        )
        if receipt["decision"] == "stop":
            receipt["failure"] = "compile performance exceeded"
    # Preserve signed legacy observations on both status and review.
    path = job.slot / (job.token + ".checked.json")
    if path.exists():
        saved = read(path)
        for key in ("usage", "credits", "charged_seconds"):
            if key in saved:
                receipt[key] = saved[key]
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
        platform_seconds=receipt.get("platform_seconds"),
        performance=receipt.get("performance"),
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
        validate_submission(job, intent)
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
        current.update(pending=None, failed_form=doc, failed_token=job.token,
                       failure_digest=fingerprint([receipt, doc]))
    fixed.checkpoint(job, current)
    if failure and job.args.operation != "compile-close":
        raise ValueError(failure)


def review_evidence(job):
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
    if saved != read(job.out / "compile-checked.json") or saved["decision"] not in ("review","investigate"):
        raise ValueError("compile evidence changed")
    return dict(check=job.args.review, assessment=job.args.assessment, diagnosis=diagnosis)


def require_review(job, page):
    review = review_evidence(job)
    saved = read(job.out / "compile-checked.json")
    receipt, raw = compile_receipt(job, page, job.snapshot)
    if (
        saved != dict(receipt, history=fingerprint(fixed.index(job.snapshot)))
        or saved != read(job.out / "compile-checked.json")
        or raw != (job.out / "compile-audit.jsonl").read_bytes()
    ):
        raise ValueError("compile evidence changed")
    return review


def validate_submission(job, intent):
    compile_intent = read(job.compile_intent)
    if compile_intent != read(job.out / "compile-intent.json"):
        raise ValueError("compile evidence changed")
    validate_stage_records(job, intent, compile_intent)


def validate_stage_records(job, intent, compile_intent):
    # Determine the approval mode from the two pre-click records, never from
    # the continued presence of a file that might have gone missing.
    whole_run = "builds" in compile_intent
    if whole_run:
        permit = experiment_path(job)
        if (not permit.is_file() or fingerprint(read(permit)) != intent["approval"]
                or compile_intent["approval"] != intent["approval"]):
            raise ValueError("experiment approval missing or changed")
        verify_stage(job, compile_intent["report"], intent["approval"], read(permit)["report"])
        verify_stage(job, intent["report"], intent["approval"], compile_intent["report"])


def check_pair(job, intent, short):
    receipt = read(job.slot / (job.token + ".checked.json"))
    validate_submission(job, intent)
    if (
        receipt.get("failure")
        or receipt != read(job.out / "compile-checked.json")
        or fingerprint(receipt) != intent["report"]["review"]["check"]
        or receipt["sha256"] != shared_log.sha(short)
        or short != (job.out / "compile-audit.jsonl").read_bytes()
    ):
        raise ValueError("compile evidence changed")
