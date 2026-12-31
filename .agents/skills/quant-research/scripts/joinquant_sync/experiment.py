"""Orchestrate one run using the same stage handlers as the individual commands."""
import time
from argparse import Namespace
from pathlib import Path

from . import fixed, backtest_editor as editor
from .rehearsal import fingerprint, read


def options(parser):
    parser.add_argument("--target", required=True)
    parser.add_argument("--new-position", action="store_true")
    parser.add_argument("--recover-template")
    parser.add_argument("--repository", type=Path)
    parser.add_argument("--public-backup", action="store_true")
    parser.add_argument("--pr-flow", type=Path)
    parser.add_argument("--exclusive-clean", action="store_true")
    parser.add_argument("--anchor", type=Path)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--compile-minutes", type=float)
    parser.add_argument("--estimate-minutes", type=float)
    parser.add_argument("--basis")
    parser.add_argument("--approve")
    parser.add_argument("--allow-paid", action="store_true")
    parser.add_argument("--max-seconds", type=float)
    parser.add_argument("--review")
    parser.add_argument("--assessment", choices=("pass", "problem"))
    parser.add_argument("--diagnosis")


def prepare(job, args, profile):
    from scripts.research import deployment

    if (not args.project or not args.target.startswith("【测试】")
            or not args.target[4:].strip() or (args.anchor and args.new_position)):
        raise ValueError("project and test target required")
    if args.exclusive_clean and not args.public_backup:
        raise ValueError("exclusive cleanup requires public backup")
    if args.public_backup and not (args.repository and args.pr_flow and args.pr_flow.is_file()):
        raise ValueError("dedicated repository and PR Flow required")
    path = job.out / "plan.json"
    scope = dict(name=args.target, new_position=args.new_position,
                 repository=str(args.repository.resolve()) if args.repository else None,
                 publish=args.public_backup, clean=args.exclusive_clean,
                 flow=str(args.pr_flow.resolve()) if args.pr_flow else None,
                 flow_sha=fingerprint(args.pr_flow.read_text("utf8")) if args.public_backup else None,
                 anchor=fingerprint(read(args.anchor)) if args.anchor else None)
    if not path.exists():
        request = Namespace(**vars(args))
        request.operation = "prepare"
        request.experiment = scope
        if job.execute(request, profile):
            return False
    else:
        plan = read(path)
        source, base, case = deployment.prepare(args.project, args.scenario)
        base["nonce"] = plan["baseline"]["nonce"]
        if (plan.get("experiment") != scope or plan["run"] != args.run
                or plan["study"] != args.study or plan["account"] != args.account
                or plan["baseline"] != base or plan["source"] != source
                or plan["scenario"] != case):
            raise ValueError("experiment scope changed")
        job.log(prepared=args.run, offline=True, new_position=args.new_position,
                settings=plan["form"]["settings"], checks=plan["checks"])
    return True


def execute(job, args, profile):
    if not prepare(job, args, profile):
        return 2
    if not args.live:
        return
    if args.public_backup:
        from .publication import check_repository, git
        repo = args.repository.resolve()
        check_repository(repo)
        if not (job.out/"archive-base.json").exists() and (
                git(repo, "branch", "--show-current") or git(repo, "status", "--porcelain")):
            raise ValueError("dedicated clean detached archive worktree required")
    if not (job.out / "binding.json").exists():
        stage(job, args, profile, "bootstrap" if args.new_position else "bind")
        if not (job.out / "binding.json").exists():
            return
    from scripts.joinquant_sync.run_cache import one_run
    from . import publication
    plan = read(job.out/"plan.json")
    with one_run(plan["token"]) as stats:
        try:
            proof = advance(job, args, profile)
            if proof:
                publication.archive_run(job, args, profile, proof)
        finally:
            job.log(replays=stats["count"], reused=stats["hits"], digest=stats.get("digest"))


def stage(job, args, profile, op):
    request = Namespace(**vars(args))
    request.operation = op
    if op == "compile":
        request.estimate_minutes = args.compile_minutes
    step = type(job)(job.out)
    started = time.monotonic()
    if step.execute(request, profile):
        raise ValueError("stage stopped: " + op)
    job.log(stage=op, seconds=time.monotonic() - started)
    return step


def creation_estimate(job, page, rows):
    from . import run_stage

    if page.locator(".run-time-popover-html").count():
        return run_stage.estimate(job, page, job.form["settings"], creating=True)
    # The strategy list can omit the account meter. Use a validated history link
    # in this session and leave the creation page untouched.
    url = next((link for row in rows if (link := fixed.build_url(row))), None)
    if not url:
        raise ValueError("quota_unconfirmed")
    probe = page.context.new_page()
    try:
        probe.goto(url, wait_until="networkidle")
        if probe.url != url:
            raise ValueError("quota_unconfirmed")
        return run_stage.estimate(job, probe, job.form["settings"], creating=True)
    finally:
        probe.close()


def bootstrap(job, page, rows):
    from . import run_stage

    if (job.slot / "creation.json").exists() or (job.out / "create-intent.json").exists():
        return recover_creation(job, page, rows)
    if any(r["name"] == job.name for r in rows):
        raise ValueError("target already exists")
    job.args.operation = "upload"
    job.build_count = 0
    report = creation_estimate(job, page, rows)
    if not run_stage.approved(job, report):
        return
    fixed.evidence(job.out / "before.json", rows)
    job.create(page, rows)


def bind_created(job, page, rows):
    row = fixed.editor_row(rows, job.name, [])
    before = read(job.out / "before.json")
    if (row["counts"] != ["0", "0"] or job.requested == job.name
            or inventory(rows, job.name) != inventory(before)):
        raise ValueError("unexpected creation")
    job.guard(page)
    editor.dismiss_quota_notice(page)
    editor.stable_editor(page)
    original = editor.read_form(page)
    fixed.evidence(job.out / "template.json", original)
    fixed.evidence(job.slot / "created.json", dict(token=job.token, row=row,
                   template=fingerprint(original), target=job.requested))
    rename_created(job, page, before, original)


def rename_created(job, page, before, original):
    title = page.get_by_text(job.name, exact=True).filter(visible=True)
    if title.count() != 1:
        raise ValueError("ambiguous strategy title")
    title.click()
    field = page.locator("input:visible:focus")
    if field.count() != 1 or field.input_value() != job.name:
        raise ValueError("rename field not confirmed")
    field.fill(job.requested)
    field.press("Tab")
    page.get_by_text(job.requested, exact=True).filter(visible=True).wait_for()
    job.name = job.requested
    job.guard(page)
    confirm_created(job, page, before, original)


def recover_template(job, page, rows, intent):
    """Reconcile an interrupted first page only against independently observed evidence."""
    from datetime import datetime, timezone, timedelta
    from . import run_stage

    before = read(job.out/"before.json")
    added = [r for r in rows if r["name"] not in {v["name"] for v in before}]
    if (intent != dict(read(job.out/"create-intent.json"), token=job.token,
                       target=job.name, before=fingerprint(before))
            or len(added) != 1 or job.state or job.reservation.exists()
            or inventory(rows, added[0]["name"]) != inventory(before)
            or any(r["name"] == job.name for r in rows)):
        raise ValueError("creation inventory changed")
    name = added[0]["name"]
    row = fixed.editor_row(rows, name, [])
    texts = page.locator("tr.algorithm_list").filter(has_text=name).all_inner_texts()
    if len(texts) != 1 or row["counts"] != ["0","0"]:
        raise ValueError("creation history changed")
    import re
    stamps = re.findall(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", texts[0])
    if len(stamps) != 1:
        raise ValueError("creation time missing")
    stamp = stamps[0]
    observed = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone(timedelta(hours=8)))
    if not -2 <= observed.timestamp() - intent["time"] <= 30:
        raise ValueError("creation time mismatch")
    job.args.operation = "upload"
    job.build_count = 0
    if not run_stage.approved(job, creation_estimate(job, page, rows)):
        return
    job.name = name
    job.open_editor(page, row)
    editor.stable_editor(page)
    original = editor.read_form(page)
    if fingerprint([name,stamp,original]) != job.args.recover_template:
        raise ValueError("creation snapshot mismatch")
    fixed.evidence(job.out/"template.json", original)
    job.log(recovered_template=job.args.recover_template, timestamp=stamp)
    bind_created(job, page, rows)


def recover_creation(job, page, rows):
    intent = job.slot / "creation.json"
    if intent.exists() and not (job.slot/"created.json").exists() and getattr(job.args, "recover_template", None):
        return recover_template(job, page, rows, read(intent))
    if not intent.exists() or not (job.slot/"created.json").exists():
        raise ValueError("creation pending, cannot prove original template")
    saved = read(intent)
    proof = read(job.slot/"created.json")
    before = read(job.out/"before.json")
    original = read(job.out/"template.json")
    if (saved != dict(read(job.out/"create-intent.json"), token=job.token,
                      target=job.name, before=fingerprint(before))
            or proof["token"] != job.token or proof["target"] != job.name
            or proof["template"] != fingerprint(original)
            or proof["row"]["counts"] != ["0","0"]):
        raise ValueError("creation identity unconfirmed")
    if inventory(rows, job.name) == inventory(before):
        return confirm_created(job, page, before, original)
    old = proof["row"]["name"]
    row = fixed.editor_row(rows, old, [])
    if (inventory(rows, old) != inventory(before) or row["counts"] != ["0", "0"]
            or job.state or job.reservation.exists()):
        raise ValueError("creation list changed")
    from . import run_stage
    job.args.operation = "upload"
    job.build_count = 0
    report = creation_estimate(job, page, rows)
    if not run_stage.approved(job, report):
        return
    job.name = old
    job.open_editor(page, row)
    editor.stable_editor(page)
    if editor.read_form(page) != original:
        raise ValueError("creation template changed")
    rename_created(job, page, before, original)


def confirm_created(job, page, before, original):
    probe = page.context.new_page()
    try:
        current = job.listing(probe)
        renamed = fixed.editor_row(current, job.name, [])
        if (renamed["counts"] != ["0", "0"]
                or inventory(current, job.name) != inventory(before)):
            raise ValueError("rename changed inventory")
        job.open_editor(probe, renamed)
        job.guard(probe)
        editor.stable_editor(probe)
        if editor.read_form(probe) != original:
            raise ValueError("new editor content changed")
    finally:
        probe.close()
    job.reservation.parent.mkdir(exist_ok=True)
    fixed.evidence(job.reservation, dict(token=job.token))
    state = dict(name=job.name, pending=job.token, anchor=None, previous=None,
                 known_ids=[], history=[], defaults=original["settings"])
    if getattr(job, "state", None) and job.state != state:
        raise ValueError("creation state changed")
    fixed.checkpoint(job, state)
    fixed.evidence(job.out / "binding.json", dict(name=job.name, fixed=job.slot.name,
                   identity=fingerprint([job.token, job.name]), template=fingerprint(original)))
    job.log(bound=job.name, history_count=0)


def inventory(rows, skip=None):
    return sorted((r["name"], r["counts"]) for r in rows if r["name"] != skip)


def advance(job, args, profile):
    plan = read(job.out / "plan.json")
    slot = fixed.slot_path(profile(), fingerprint(plan["account"]), plan["baseline"]["project_id"])
    def exists(name):
        return (job.out / (name + ".json")).is_file()
    def requested(name):
        return (slot / (plan["token"] + "." + name + ".json")).is_file()
    seal = slot / (plan["token"] + ".collected.json")
    if not seal.exists():
        if not requested("submit"):
            if not requested("compile"):
                if not exists("readback"):
                    stage(job, args, profile, "upload")
                    if not exists("readback"):
                        return
                stage(job, args, profile, "compile")
                if not requested("compile"):
                    return
            if not exists("compile-checked"):
                stage(job, args, profile, "compile-status")
            checked = read(job.out / "compile-checked.json")
            if not args.review:
                job.log(paused="compile-review", review=fingerprint(checked),
                        decision=checked["decision"], performance=checked["performance"])
                return
            stage(job, args, profile, "submit")
            if not requested("submit"):
                return
        deadline = time.monotonic() + 180
        while not stage(job, args, profile, "status").completed:
            if time.monotonic() >= deadline:
                raise TimeoutError("resume pending run by original identifier")
            time.sleep(3)
        stage(job, args, profile, "collect")
    proof = read(job.out / "execution.json")
    if (not seal.is_file() or read(seal) != fingerprint(proof) or proof["token"] != plan["token"]
            or proof.get("experiment") != fingerprint(plan["experiment"])
            or proof["run"] != args.run or proof["target"] != args.target or proof["offline"] is not False):
        raise ValueError("unconfirmed execution")
    job.log(collected=args.run)
    return proof
