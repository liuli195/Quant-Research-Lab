"""Orchestrate one run using the same stage handlers as the individual commands."""
import re
import time
from argparse import Namespace
from contextlib import ExitStack, contextmanager
from pathlib import Path

from . import fixed, backtest_editor as editor
from .rehearsal import fingerprint, read

FORMAL_LIMIT = 50


def options(parser):
    parser.add_argument("--target", required=True)
    parser.add_argument("--new-position", action="store_true")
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
    plan = read(path) if path.exists() else None
    scope = dict(name=args.target, new_position=args.new_position,
                 repository=str(args.repository.resolve()) if args.repository else None,
                 publish=args.public_backup, clean=args.exclusive_clean,
                 flow=str(args.pr_flow.resolve()) if args.pr_flow else None,
                 flow_sha=fingerprint(args.pr_flow.read_text("utf8")) if args.public_backup else None,
                 anchor=fingerprint(read(args.anchor)) if args.anchor else None)
    if not args.public_backup and (plan is None or "local_archive" in plan.get("experiment", {})):
        from . import rehearsal
        scope["local_archive"] = str((args.repository or rehearsal.LOCAL.parent).resolve())
    if plan is None:
        request = Namespace(**vars(args))
        request.operation = "prepare"
        request.experiment = scope
        if job.execute(request, profile):
            return False
    else:
        source, base, case = deployment.prepare(args.project, args.scenario)
        base["nonce"] = plan["baseline"]["nonce"]
        if (plan.get("experiment") != scope or plan["run"] != args.run
                or plan["study"] != args.study or plan["account"] != args.account
                or plan["baseline"] != base or plan["source"] != source
                or plan["scenario"] != case):
            raise ValueError("experiment scope changed")
        job.log(prepared=args.run, offline=True, new_position=args.new_position,
                delivery="immediate" if args.public_backup else "local",
                settings=plan["form"]["settings"], checks=plan["checks"])
    return True


class Timing:
    def __init__(self, job, args):
        self.path = job.out / "timing.json"
        self.data = read(self.path) if self.path.exists() else dict(
            start=args.started, waits=[], commands=[], token=None)
        data = self.data
        if data["token"] and read(job.out/"plan.json")["token"] != data["token"]:
            raise ValueError("experiment clock mismatch")
        wait = data.pop("pending", None)
        if (wait and args.started >= wait["start"] and getattr(args, wait["kind"]) == wait["key"]
                and (wait["kind"] != "review" or args.assessment == "pass")):
            data["waits"].append(dict(wait, end=args.started))
        self.command = dict(start=args.started, reason="interrupted", steps=[])
        data["commands"].append(self.command)
        self.wait = None
        self.save()

    def count(self,key):
        self.data[key] = self.data.get(key,0)+1
        self.command[key] = self.command.get(key,0)+1

    def save(self):
        fixed.atomic_save(self.path, self.data)

    def check(self):
        data = self.data
        if "end" not in data:
            now = time.time()
            if now < data.get("last", data["start"]):
                self.fail("experiment clock moved backwards")
            data.update(last=now, natural=now-data["start"])
            data["elapsed"] = data["natural"] - sum(w["end"]-w["start"] for w in data["waits"])
            if data["elapsed"] > 180:
                self.fail("experiment exceeded 180 seconds")
        if "limit_failure" in data:
            raise TimeoutError(data["limit_failure"]["reason"])
        return max(0, 180 - data["elapsed"])

    def fail(self, reason):
        self.data.setdefault("limit_failure", dict(at=time.time(), reason=reason))
        self.save()
        raise TimeoutError(reason)


def check_time(job):
    clock = getattr(getattr(job, "session", None), "clock", None)
    return clock.check() if clock is not None else 180


def research(job, page):
    from .research_cloud import _research_frame, research_session
    session = job.session
    check_time(job)
    if not hasattr(session, "research"):
        other = page.context.new_page()
        session.stack.callback(other.close)
        frame = _research_frame(other)
        check_time(job)
        @contextmanager
        def owned():
            with ExitStack() as engine:
                execute = engine.enter_context(research_session(
                    frame, job.out/"research.kernel", remaining=session.clock.check))
                session.clock.count("starts")
                job.log(research="started")
                try:
                    yield execute
                finally:
                    engine.close()
                    session.clock.count("stops")
                    job.log(research="closed")

        execute = session.stack.enter_context(owned())

        def request(code):
            session.clock.check()
            session.clock.count("requests")
            result = execute(code)
            job.log(research="request")
            return result
        session.research = frame, request
    return session.research


def confirm_previous(job, profile, account):
    from .research_cloud import _research_frame, confirm_shutdown
    marker = job.out/"research.kernel"
    if marker.exists() and read(marker)["owned"] is not None:
        with job.connection(profile()) as context:
            job.account(context.pages[0], account)
            page = context.pages[0].context.new_page()
            try:
                confirm_shutdown(_research_frame(page), marker)
            finally:
                page.close()


def inspect_outstanding(job, args, profile):
    if not args.live or not prepare(job, args, profile):
        return
    confirm_previous(job, profile, args.account)
    plan = read(job.out/"plan.json")
    slot = fixed.slot_path(profile(), fingerprint(plan["account"]), plan["baseline"]["project_id"])
    if ((slot/(plan["token"]+".submit.json")).is_file()
            and not (slot/(plan["token"]+".collected.json")).exists()):
        query = Namespace(**vars(args))
        query.operation = "status"
        job.execute(query, profile)
        job.log(timeout_check="status", completed=job.completed)


def execute(job, args, profile):
    if (job.out/"plan.json").exists() and not (job.out/"timing.json").is_file():
        inspect_outstanding(job, args, profile)
        raise ValueError("experiment timing missing; verify original run")
    clock = Timing(job, args)
    job.clock = clock
    entering = True
    try:
        clock.check()
        entering = False
        result = run(job, args, profile)
        clock.check()
        clock.command["reason"] = "stopped" if result else "returned"
        if clock.wait:
            clock.data["pending"] = dict(clock.wait, start=time.time())
            clock.command["reason"] = clock.wait["kind"]
        return result
    except Exception as exc:
        try:
            clock.check()
        except TimeoutError:
            pass
        clock.command["reason"] = str(exc).splitlines()[0][:160] if str(exc) else type(exc).__name__
        clock.data.setdefault("first_failure", dict(at=time.time(), reason=clock.command["reason"]))
        if (clock.data["token"] and "limit_failure" in clock.data
                and (entering or clock.data.get("platform_seconds", 0) > FORMAL_LIMIT)):
            # run() has closed its session and released the slot. Persist the stop
            # before using the standalone status path, which never collects.
            clock.save()
            try:
                inspect_outstanding(job, args, profile)
            except Exception as error:
                job.log(timeout_check="unconfirmed", error=type(error).__name__)
            finally:
                try:
                    clock.check()
                except TimeoutError:
                    pass
        raise
    finally:
        clock.command["end"] = time.time()
        clock.save()
        if args.live:
            job.log(natural=clock.data.get("natural"), elapsed=clock.data.get("elapsed"),
                    outcome=clock.command["reason"])


def run(job, args, profile):
    if not prepare(job, args, profile):
        return 2
    job.clock.data["token"] = read(job.out/"plan.json")["token"]
    job.clock.save()
    if not args.live:
        return
    if args.public_backup:
        from .publication import check_repository, git
        repo = args.repository.resolve()
        check_repository(repo)
        if not (job.out/"archive-base.json").exists() and (
                git(repo, "branch", "--show-current") or git(repo, "status", "--porcelain")):
            raise ValueError("dedicated clean detached archive worktree required")
    from scripts.joinquant_sync.run_cache import one_run
    from . import publication
    plan = read(job.out/"plan.json")
    with one_run(plan["token"]) as stats, ExitStack() as stack:
        job.session = Namespace(stack=stack, context=None, clock=job.clock, simulations={})
        try:
            confirm_previous(job, profile, args.account)
            if not (job.out / "binding.json").exists():
                stage(job, args, profile, "bootstrap" if args.new_position else "bind")
                if not (job.out / "binding.json").exists():
                    return
            proof = advance(job, args, profile)
            if proof:
                check_time(job)
                publication.archive_run(job, args, profile, proof)
        finally:
            job.session = None
            job.clock.data.update(replays=stats["count"]+job.clock.data.get("replays",0))
            job.log(replays=stats["count"], reused=stats["hits"], digest=stats.get("digest"))


def stage(job, args, profile, op):
    request = Namespace(**vars(args))
    check_time(job)
    request.operation = op
    if op == "compile":
        request.estimate_minutes = args.compile_minutes
    step = type(job)(job.out)
    step.session = job.session
    started = time.monotonic()
    clock = job.session.clock
    event = dict(stage=op, start=time.time())
    clock.command["steps"].append(event)
    clock.save()
    try:
        if step.execute(request, profile):
            raise ValueError("stage stopped: " + op)
        check_time(job)
        return step
    except Exception as exc:
        event["failure"] = type(exc).__name__
        raise
    finally:
        event.update(end=time.time(), seconds=time.monotonic()-started)
        clock.save()
        job.log(**event)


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

    if any(p.exists() for p in (job.slot / "creation.json", job.out / "create-intent.json",
                                job.out / "before.json", job.slot / "created.json")):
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
    if job.name in job.active_names:
        raise ValueError("active simulation present")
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


def rename_created(job, page, before, original, reopened=None):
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
    confirm_created(job, page, before, original, reopened)


def recover_creation(job, page, rows):
    intent = job.slot / "creation.json"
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
    if old in job.active_names:
        raise ValueError("active simulation present")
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
    current = reopen_created(job, page, row, original)
    rename_created(job, page, before, original, current)


def created_form(original, fresh, day):
    if fresh == original:
        return original
    # New-editor placeholder versus the rolling six months on independent open.
    settings = original["settings"]
    def first(months):
        year, month = divmod(day.month - 1 - months, 12)
        return day.replace(year=day.year + year, month=month + 1, day=1).isoformat()

    if (settings.get("start_date") != "2019-01-01" or settings.get("end_date") != "2019-06-30"
            or fresh != dict(original, settings=dict(settings, start_date=first(7), end_date=first(1)))):
        raise ValueError("new editor content changed")
    return fresh


def reopen_created(job, page, row, original):
    from .run_stage import today
    job.open_editor(page, row)
    editor.stable_editor(page)
    current = created_form(original, editor.read_form(page), today())
    if current != original:
        job.open_editor(page, row)
        editor.stable_editor(page)
        if editor.read_form(page) != current:
            raise ValueError("unstable new editor content")
        job.log(initial_dates=original["settings"], reopened_dates=current["settings"])
    return current


def confirm_created(job, page, before, original, reopened=None):
    probe = page.context.new_page()
    try:
        current = job.listing(probe)
        renamed = fixed.editor_row(current, job.name, [])
        if (renamed["counts"] != ["0", "0"]
                or inventory(current, job.name) != inventory(before)):
            raise ValueError("rename changed inventory")
        current_form = reopen_created(job, probe, renamed, original)
        if reopened is not None and current_form != reopened:
            raise ValueError("new editor content changed across rename")
    finally:
        probe.close()
    job.reservation.parent.mkdir(exist_ok=True)
    fixed.evidence(job.reservation, dict(token=job.token))
    state = dict(name=job.name, pending=job.token, anchor=None, previous=None,
                 known_ids=[], history=[], defaults=current_form["settings"])
    if getattr(job, "state", None) and job.state != state:
        raise ValueError("creation state changed")
    fixed.checkpoint(job, state)
    fixed.evidence(job.out / "binding.json", dict(name=job.name, fixed=job.slot.name,
                   identity=fingerprint([job.token, job.name]), template=fingerprint(original),
                   **({"reopened": fingerprint(current_form)} if current_form != original else {})))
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
        while True:
            status = stage(job, args, profile, "status")
            if status.completed:
                break
            time.sleep(min(3, check_time(job)))
        if getattr(job, "clock", None):
            row = status.status_row
            match = re.fullmatch(r"(?:(\d+)时)?(\d+)分([0-5]?\d)秒", row.get("duration", ""))
            if not match:
                raise ValueError("formal platform duration missing")
            h, m, s = map(int, match.groups("0"))
            seconds = h*3600 + m*60 + s
            job.clock.data.update(platform_seconds=seconds, created_at=row["created_at"])
            job.log(platform_seconds=seconds, created_at=row["created_at"])
            if seconds > FORMAL_LIMIT:
                job.clock.fail(f"formal run exceeded {FORMAL_LIMIT} seconds")
        stage(job, args, profile, "collect")
    proof = read(job.out / "execution.json")
    if (not seal.is_file() or read(seal) != fingerprint(proof) or proof["token"] != plan["token"]
            or proof.get("experiment") != fingerprint(plan["experiment"])
            or proof["run"] != args.run or proof["target"] != args.target or proof["offline"] is not False):
        raise ValueError("unconfirmed execution")
    job.log(collected=args.run)
    return proof
