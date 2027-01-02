"""Isolated one-shot backtests. Preparing and rehearsing never open a signed-in session."""

import hashlib
import difflib
import json
import os
import re
import time
import uuid
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

from . import backtest_editor as editor, rehearsal, readiness, fixed, run_stage
from .archive import object_lock, detect_attribution_writer
from .browser import (
    open_authenticated_context,
    open_strategy_list,
    page_timeout,
    ensure_authenticated,
    TargetDiscoveryError,
    discover_history_targets,
    discover_active_simulations,
    read_backtest_source,
)
from .rehearsal import read, fingerprint
from .offline_page import offline_browser

BASE = "https://www.joinquant.com"
LIST = BASE + "/algorithm/index/list"
REMOTE = ("preflight", "create", "bind", "inspect", "upload", "compile", "compile-status", "compile-close", "submit", "status", "collect")


def register(commands):
    p = commands.add_parser("backtest", help="独立回测，默认离线，线上须明确授权")
    sub = p.add_subparsers(dest="operation", required=True)
    from . import pending
    pending.options(sub)
    sub.add_parser("check", help="仅离线检查策略文件").add_argument("--source", type=Path, required=True)
    finish = sub.add_parser("finish", help="本地核实单场归档后释放固定测试位置")
    finish.add_argument("--run",required=True)
    finish.add_argument("--target",required=True)
    finish.add_argument("--repository",type=Path,required=True)
    for op in ("prepare", "experiment", "rehearse", *REMOTE):
        a = sub.add_parser(op)
        a.add_argument("--run", required=True)
        if op in ("prepare", "experiment"):
            if op == "experiment":
                from .experiment import options
                options(a)
            source = a.add_mutually_exclusive_group(required=True)
            source.add_argument("--archive", type=Path)
            source.add_argument("--project", type=Path)
            a.add_argument("--scenario", type=Path)
            a.add_argument("--study", required=True)
            a.add_argument("--account", required=True)
        elif op in REMOTE:
            if op in ("upload","compile","submit"):
                a.add_argument("--estimate-minutes", type=float)
                a.add_argument("--basis")
                a.add_argument("--approve")
                a.add_argument("--allow-paid", action="store_true",
                               help="仅在用户明确批准本场超时积分预报后使用，不含付费日志")
            if op == "upload":
                a.add_argument("--compile-minutes", type=float)
            if op in ("upload","compile"):
                a.add_argument("--max-seconds", type=float)
            if op == "submit":
                a.add_argument("--review")
                a.add_argument("--assessment", choices=("pass", "problem"))
                a.add_argument("--diagnosis")
            if op == "compile-close":
                a.add_argument("--confirm-failure", required=True)
            if op == "bind":
                a.add_argument("--anchor", type=Path, required=True)
            a.add_argument("--live", action="store_true", required=True)
            a.add_argument("--account", required=True)
            if op not in ("preflight", "create"):
                a.add_argument("--target", required=True)


def run(args, profile):
    try:
        if args.operation in ("approve-push", "cleanup-pending", "prepare-hooks"):
            from . import pending
            return pending.run(args, profile())
        if args.operation == "check":
            checks = readiness.check(args.source.read_text(encoding="utf-8-sig"))
            print(json.dumps(dict(offline=True, checks=checks), ensure_ascii=False))
            return 2 if readiness.blocked(checks) else 0
        rehearsal.journal(args.run)
        out = rehearsal.LOCAL / ("backtest-" + args.run)
        if out.resolve() != out.absolute() or (out / ".sync.lock").is_symlink():
            raise ValueError("unsafe_run_path")
        if args.operation not in ("prepare", "experiment") and not (out / "plan.json").is_file():
            raise ValueError("prepare_required")
        with object_lock(out):
            job = Trial(out)
            if args.operation == "experiment":
                from .experiment import execute
                return execute(job, args, profile) or 0
            return job.execute(args, profile) or 0
        return 0
    except Exception as exc:
        reason = str(exc).splitlines()[0][:160] if str(exc) else type(exc).__name__
        if args.operation == "prepare":
            key, action = {
                "unknown notification dependency": ("notice", "核对通知禁用声明"),
                "cannot isolate audit output": ("audit", "核对独立日志路径"),
                "missing_account": ("account", "填写账号显示名"),
                "existing_run": ("run", "使用新的独立编号"),
            }.get(reason, ("inputs", "核对来源、研究归属和场景"))
            print(json.dumps(dict(stopped="prepare", error=type(exc).__name__,
                                  reason=reason, next=action, checks={key: dict(
                                      status="failed", evidence=reason, next=action)}),
                             ensure_ascii=False))
            return 2
        print(
            json.dumps(
                dict(
                    stopped=args.operation,
                    next="核对输入与记录，不重复提交",
                    error=type(exc).__name__,
                    reason=str(exc).splitlines()[0][:160] if str(exc) else "",
                ),
                ensure_ascii=False,
            )
        )
        return 2


class Trial:
    def __init__(self, out):
        self.out = out
        self.session = None
        self.shared = False
        self.slot = None

    def remaining(self):
        from .experiment import check_time
        return check_time(self)

    def execute(self, args, profile):
        op = args.operation
        if op == "prepare":
            if not args.study.strip():
                raise ValueError("missing_study")
            if not args.account.strip():
                raise ValueError("missing_account")
            if (self.out / "plan.json").exists():
                raise ValueError("existing_run")
            if args.project:
                from scripts.research import deployment
                original, base, scenario = deployment.prepare(args.project,args.scenario)
                base["nonce"] = uuid.uuid4().hex
                token = deployment.identity(base,scenario,args.run,args.study)
                form = deployment.assemble(original, scenario, token)
                condition = deployment.condition(scenario)
            else:
                token = "bt-" + uuid.uuid4().hex
                form, original, condition = rehearsal.build_form(
                    args.archive, args.scenario, token, allow_window=True
                )
                base=read(args.archive.parents[1]/"research/baseline.json")
                scenario = read(args.scenario) if args.scenario else base
            from scripts.research.actions import require_study
            require_study(rehearsal.LOCAL, args.study, base["project_id"])
            if args.archive and args.archive.parents[1].name!=base["project_id"]:
                raise ValueError("baseline_project_mismatch")
            checks = readiness.check(form["code"])
            if readiness.blocked(checks):
                print(json.dumps(dict(stopped=op, checks=checks, next="按失败项修复后重新准备"),
                                 ensure_ascii=False))
                return 2
            checks["inputs"].update(status="verified", evidence=[base["project_id"], condition])
            if not args.project:
                checks["notice"].update(status="verified", evidence="旧版禁发副本已移除通知依赖")
            if args.project:
                with (self.out/"strategy.py").open("xb") as stream:
                    stream.write(form["code"].encode())
            self.save(
                "plan.json",
                dict(
                    checks=checks, run=args.run,
                    **(dict(experiment=args.experiment) if hasattr(args,"experiment") else {}),
                    study=args.study,
                    account=args.account,
                    archive=str(args.archive.resolve()) if args.archive else None,
                    token=token,
                    baseline=base,source=original,
                    scenario=scenario,
                    condition=condition,
                    form=form,
                    marker=fingerprint(form),
                ),
            )
            self.log(
                prepared=args.run, checks=checks,
                    **(dict(offline=True, new_position=args.new_position,
                            delivery="immediate" if args.experiment["publish"] else "local")
                   if hasattr(args, "new_position") else {}),
                condition=condition,
                settings=form["settings"],
                marker=fingerprint(form),
                diff=[] if args.project else list(
                    difflib.unified_diff(
                        original.splitlines(), form["code"].splitlines(), n=0
                    )
                ),
            )
            return
        plan = read(self.out / "plan.json")
        self.form = plan["form"]
        self.token = plan["token"]
        self.shared = plan.get("archive") is None
        if self.shared:
            from scripts.research.actions import require_study
            require_study(rehearsal.LOCAL, plan["study"],plan["baseline"]["project_id"])
            from scripts.research import deployment
            file = self.out/"strategy.py"
            if file.resolve()!=file or file.read_bytes()!=self.form["code"].encode():
                raise ValueError("strategy artifact changed")
            deployment.require_library(json.loads(plan["source"])["library"])
            if (deployment.identity(plan["baseline"],plan["scenario"],args.run,plan["study"]) != self.token
                    or deployment.digest(plan["source"]) != plan["baseline"]["logic_sha256"]
                    or deployment.condition(plan["scenario"]) != plan["condition"]
                    or plan["baseline"]["project_id"] != plan["scenario"]["project_id"]
                    or deployment.assemble(plan["source"],plan["scenario"],self.token) != self.form):
                raise ValueError("plan_changed")
        self.args = args
        self.writer = detect_attribution_writer(self.form["code"])
        self.short_path = (self.writer.get("shared") or {}).get("JQ_COMPILE_LOG")
        self.path = ("" if self.shared else "jq_auto_audit/") + self.token + ".jsonl"
        if (
            plan["run"] != args.run
            or fingerprint(self.form) != plan["marker"]
            or self.writer["path"] != self.path
            or (not self.shared and not re.fullmatch("bt-[a-f0-9]{32}", self.token))
        ):
            raise ValueError("plan_changed")
        if op == "rehearse":
            return self.rehearse()
        if op!="finish" and (not args.live or args.account != plan["account"]):
            raise ValueError("account_mismatch")
        if op=="create" and self.shared:
            raise ValueError("project requires fixed test strategy")
        if op not in ("preflight", "create","bind","bootstrap"):
            if (
                op in ("submit", "upload")
                and (self.out / "submit-intent.json").exists()
            ):
                raise ValueError("already_requested_use_status")
            binding = read(self.out / "binding.json")
            self.name = binding["name"]
            if self.shared and binding.get("identity") != fingerprint([self.token,self.name]):
                raise ValueError("mixed target")
            if args.target != self.name:
                raise ValueError("wrong_target")
            if binding.get("fixed"):
                return fixed.dispatch(self,args,plan,profile())
        if op == "create" and (self.out / "create-intent.json").exists():
            raise ValueError("creation_already_requested")
        if op in ("bind","bootstrap"):
            self.requested=args.target
            return fixed.dispatch(self,args,plan,profile())
        if op in ("finish","upload","compile","compile-status","compile-close","submit"):
            raise ValueError("fixed binding required")
        return self.remote(args,profile())

    def connection(self, profile):
        if self.session is None:
            return open_authenticated_context(profile, headless=True)
        if self.session.context is None:
            self.session.profile = profile
            self.session.context = self.session.stack.enter_context(
                open_authenticated_context(profile, headless=True))
            self.session.clock.count("connections")
        if profile != self.session.profile:
            raise ValueError("experiment profile changed")
        return nullcontext(self.session.context)

    def remote(self,args,profile):
        op=args.operation
        with self.connection(profile) as context:
            page = context.pages[0]
            page.set_default_timeout(12000)
            if op=="status" and self.session and getattr(self.session,"history",None):
                try:
                    targets = discover_history_targets(page,self.name,**self.history_options(None))
                except (TargetDiscoveryError, TimeoutError):
                    raise
                except Exception as exc:
                    self.log(poll_stopped=type(exc).__name__)
                    self.session.history = {}
                else:
                    self.history(page,op,poll=targets)
                    if not self.completed or not args.public_backup:
                        return
            credits=self.account(page,args.account)
            self.log(request=op, credits=credits)
            self.credits = credits
            if self.slot:
                names = {self.name}
                if op == "bind" and self.anchor:
                    names.add(self.anchor["target"])
                options = {}
                if self.session and not args.new_position:
                    inventory = self.session.simulations
                    options = dict(inventory=inventory, quick=bool(inventory), allow_empty=True,
                                   account=fingerprint(args.account), remaining=self.remaining)
                self.active_names = {row["name"] for row in discover_active_simulations(page, **options)}
                if self.active_names & names:
                    raise ValueError("active simulation present")
            rows = self.listing(page)
            if op == "status" and self.session:
                self.session.history = {}
            if op == "preflight":
                if not (self.out / "before.json").exists():
                    self.save("before.json", rows)
                self.log(strategies=len(rows))
            elif op == "bootstrap":
                from .experiment import bootstrap
                existing = tuple(context.pages)
                bootstrap(self, page, rows)
                # A template editor left open can auto-save over the next upload.
                for tab in tuple(context.pages):
                    if tab not in existing:
                        tab.close()
            elif self.slot:
                if op in ("status","collect"):
                    self.rows=rows
                    self.history(page,op)
                else:
                    self.fixed_editor(page,rows,op)
            elif op == "create":
                self.create(page, rows)
            else:
                matches = [r for r in rows if r["name"] == self.name]
                self.handle(page, op, matches)
            self.log(complete=op)

    def rehearse(self):
        state = {"prepared": self.form, "jobs": [], "uploads": 0, "submits": 0}
        stats = dict(intercepted=0, blocked=0)

        def emit(event, data):
            rehearsal.apply(state, event, data)

        writer = detect_attribution_writer(self.form["code"])
        short = (writer.get("shared") or {}).get("JQ_COMPILE_LOG")
        steps = ["preflight", "upload"]
        if short:
            steps.append("compile")
        with offline_browser() as browser:
            for op in [*steps, "submit", "status"]:
                rehearsal.action(
                    SimpleNamespace(
                        operation=op,
                        scenario=None,
                        receipt=None,
                        expect=None,
                        observed=None,
                        fault=None,
                    ),
                    state,
                    emit,
                    stats,
                    browser=browser,
                )
        if (
            stats["blocked"]
            or state["uploads"] != 1
            or state["submits"] != 1
            or state["last_status"] != "done"
        ):
            raise ValueError("rehearsal_incomplete")
        self.log(
            offline=True,
            network=stats,
            compiles=int("compiled" in state),
            paths=[self.path,short] if short else [self.path],
            uploads=state["uploads"],
            submits=state["submits"],
            status=state["last_status"],
            marker=fingerprint(self.form),
        )

    def create(self, page, rows):
        before = read(self.out / "before.json")
        names = [r["name"] for r in before]
        if (
            not names
            or sorted(names) != sorted(r["name"] for r in rows)
            or len(set(names)) != len(names)
        ):
            raise ValueError("strategy_list_changed")
        page.locator("#new-algo-button").click()
        choice = page.get_by_text("股票策略", exact=True).filter(visible=True)
        if choice.count() != 1:
            raise ValueError("no_unique_template")
        intent = dict(time=time.time())
        if self.slot:
            fixed.evidence(self.slot / "creation.json", dict(intent, token=self.token,
                           target=self.requested, before=fingerprint(before)))
        self.save("create-intent.json", intent)
        self.remaining()
        choice.click()
        probe = page.context.new_page()
        for _ in range(6):
            refreshed = self.listing(probe)
            if any(r["name"] not in names for r in refreshed):
                break
            page.wait_for_timeout(500)
        new = [r for r in refreshed if r["name"] not in names]
        if (
            len(new) != 1
            or len(refreshed) != len(names) + 1
            or new[0]["counts"] != ["0", "0"]
        ):
            raise ValueError("ambiguous_created_strategy")
        self.name = new[0]["name"]
        tabs = [
            t
            for t in page.context.pages
            if t.url.startswith(BASE + "/algorithm/index/edit")
            and self.name
            and self.name
            in [
                line.strip()
                for line in t.locator("body").inner_text()[:170].splitlines()
            ]
        ]
        if len(tabs) != 1:
            raise ValueError("unconfirmed_created_editor")
        if self.slot:
            from .experiment import bind_created
            return bind_created(self, tabs[0], refreshed)
        self.save("template.json", editor.read_form(tabs[0]))
        self.save("binding.json", dict(name=self.name, identity=fingerprint([self.token,self.name])))
        self.log(target=self.name)

    def save(self, name, value):
        with (self.out / name).open("x", encoding="utf8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())

    def log(self, **fields):
        clock = getattr(self.session, "clock", None)
        if clock:
            if fields.get("approval"):
                clock.wait = dict(kind="approve", key=fields["approval"])
            if fields.get("paused") == "compile-review":
                clock.wait = dict(kind="review", key=fields["review"])
        with (self.out / "actions.jsonl").open("a", encoding="utf8") as stream:
            stream.write(
                json.dumps(dict(time=time.time(), **fields), ensure_ascii=False) + "\n"
            )
        print(json.dumps(fields, ensure_ascii=False), flush=True)

    def account(self, page, expected, *, hashed=False, quick=False):
        remaining = self.remaining if getattr(self, "session", None) else None
        url = BASE + "/view/user/floor?type=creditsdesc"
        page.goto(url, wait_until="domcontentloaded", **page_timeout(remaining))
        ensure_authenticated(page)
        if remaining and not hashed:
            if page.url != url:
                raise ValueError("account_not_verified")
            page.wait_for_function(
                r"""name => {
                    const text = document.body.innerText;
                    return /可用积分[：:]\s*-?\d+/.test(text)
                        && text.split("\n").some(line => line.trim() === name);
                }""", arg=expected, timeout=editor.click_budget(self.remaining, 12))
            if page.url != url:
                raise ValueError("account_not_verified")
        elif not quick:
            page.wait_for_load_state("networkidle", **page_timeout(remaining))
        text = page.locator("body").inner_text(**page_timeout(remaining))

        names = [line.strip() for line in text.splitlines()]
        if expected not in ([fingerprint(n) for n in names] if hashed else names):
            raise ValueError("account_not_verified")
        points = re.search(r"可用积分[：:]\s*(-?\d+)", text)
        return int(points[1]) if points else None

    def listing(self, page):
        remaining = self.remaining if getattr(self, "session", None) else None
        open_strategy_list(page, quick=bool(remaining and not self.args.new_position), remaining=remaining)
        rows = page.locator("tr.algorithm_list").evaluate_all("""els=>els.map(row=>{
            const titles = [...row.closest('table').querySelectorAll('thead th,thead td')]
                .map(cell => cell.innerText.trim());
            const count = title => {
                const i = titles.indexOf(title);
                return i >= 0 && i === titles.lastIndexOf(title) ? row.cells[i]?.innerText.trim() : null;
            };
            return {
                name:row.querySelector('a.file_name')?.innerText.trim(),
                url:row.querySelector('a.file_name')?.href,
                builds:row.querySelector('a[href*="/algorithm/backtest/buildList?"]')?.href,
                counts:[count('历史编译运行'),count('历史回测')]};
        })""")
        if any(not (n or "").isdecimal() for row in rows for n in row["counts"]):
            raise ValueError("strategy table changed")
        if not rows or any(not r["name"] for r in rows):
            raise ValueError("account_mismatch")
        return rows

    def guard(self, page):
        ensure_authenticated(page)
        if not page.url.startswith(
            BASE + "/algorithm/index/edit?"
        ) or self.name not in [
            x.strip() for x in page.locator("body").inner_text()[:170].splitlines()
        ]:
            raise ValueError("not_the_trial")
        if "正在模拟交易" in page.locator("body").inner_text()[:170]:
            raise ValueError("simulation_not_allowed")

    def history_options(self, listing):
        options = dict(listed=True) if listing is not None else {}
        if self.session:
            options.update(quick=True, remaining=self.remaining)
            if self.args.operation in ("status", "collect"):
                options["before"] = fixed.index(self.state["history"])
            if self.args.operation == "status":
                options.update(location=self.session.history)
        return options

    def fixed_history(self, page, name, *, listing=None):
        from scripts.research import deployment

        anchor = self.anchor if self.state is None else self.state["anchor"]
        if anchor is None:
            created = read(self.slot / "creation.json")
            original = read(self.slot / "created.json")
            if (created["target"] != name or original["target"] != name
                    or created["token"] != original["token"]
                    or self.state["pending"] not in (None, self.token)):
                raise ValueError("missing first-run proof")
            if self.state.get("failed_token"):
                key = self.state["failed_token"]
                closed = read(self.slot / (key + ".closed.json"))
                if (not closed.get("failure") or key == self.token
                        or fingerprint([closed, self.state["failed_form"]]) != self.state["failure_digest"]):
                    raise ValueError("invalid failed compile proof")
            elif created["token"] != self.token or self.state["pending"] != self.token:
                raise ValueError("missing first-run proof")
            rows = self.listing(page) if listing is None else listing
            matches = [r for r in rows if r["name"] == name]
            if len(matches) == 1 and matches[0]["counts"][1] == "0":
                fixed.editor_row(rows, name, [])
                return []
            history = discover_history_targets(page, name, **self.history_options(listing))
            fixed.editor_row(rows, name, history)
            fixed.index(history)
            fixed.observe(self, history)
            return history
        history = discover_history_targets(page, name, **self.history_options(listing))
        fixed.index(history)
        found = [
            row
            for row in history
            if row["created_at"] == anchor["history"]["created_at"]
        ]
        if (
            len(found) != 1
            or found[0]["name"] not in (name, anchor["target"])
            or found[0]["status"] != "done"
        ):
            raise ValueError("missing anchor")
        row = found[0]
        code = self.history_source(page,history,row)
        deployment.archive_target(
            anchor,
            dict(row, name=anchor["target"], page_ordinal=anchor["ordinal"]),
            code.replace("\r\n", "\n"),
        )
        fixed.observe(self,history)
        return history

    def history_source(self, page, history, row):
        if self.session:
            from .browser import fetch_simulation_code_versions
            source = row.get("source_id")
            if not source or sum(r.get("source_id") == source for r in history) != 1:
                raise ValueError("missing or ambiguous history source")
            self.remaining()
            version, = fetch_simulation_code_versions(page, [dict(sourceBacktestId=source)])
            if version["source_backtest_id"] != source or not version["code"].strip():
                raise ValueError("invalid history source")
            return version["code"]
        return read_backtest_source(page, row["detail_url"])[0]

    def fixed_editor(self, page, rows, op):
        from scripts.research import deployment

        binding = self.out / "binding.json"
        if op == "bind" and not self.state and self.anchor["target"] != self.name:
            if any(r["name"] == self.name for r in rows):
                raise ValueError("new name already in use")
            name = self.anchor["target"]
        else:
            name = self.name
        if op == "bind" and self.session and not self.args.approve:
            if name != self.requested:
                raise ValueError("fixed name changed")
            target, = [r for r in rows if r["name"] == name]
            count = target["counts"][1]
            if not count.isdecimal() or (self.state and int(count) != len(self.state["history"])):
                raise ValueError("slot history changed")
            row = fixed.editor_row(rows, name, range(int(count)))
            self.build_count = int(row["counts"][0])
            self.open_editor(page, row)
            self.args.operation = "upload"
            run_stage.approved(self, run_stage.estimate(self, page, self.form["settings"]))
            page.goto("about:blank")
            return
        history = (self.fixed_history(page, name, listing=rows) if self.session
                   else self.fixed_history(page, name))
        row = fixed.editor_row(rows, name, history)
        self.build_count = int(row["counts"][0])
        self.build_url = fixed.build_url(row)
        previous = self.state["previous"] if self.state else self.anchor
        if (
            not self.state
            and len(history) != 1
            or self.state
            and op not in ("compile-status","compile-close")
            and fixed.index(history) != fixed.index(self.state["history"])
            or any(r["status"] != "done" and not (
                r["status"] == "failed" and (op in ("compile-status","compile-close")
                or r["created_at"] in (self.state or {}).get("closed_failures", []))
            ) for r in history)
        ):
            raise ValueError("slot history changed")
        if op in ("compile","compile-status","compile-close","submit") and not (self.out / "readback.json").is_file():
            raise ValueError("upload required")
        self.name = name
        self.open_editor(page, row)
        self.guard(page)
        editor.stable_editor(page)
        doc = editor.read_form(page)
        if op == "bind":
            expected = (self.state or {}).get("failed_form") or deployment.archived_form(
                previous["source"], previous["scenario"], previous["token"]
            )
            if doc["code"] != expected["code"]:
                raise ValueError("previous editor changed")
            if self.state and doc["settings"] not in (expected["settings"],self.state.get("defaults")):
                raise ValueError("previous settings changed")
            self.snapshot = history
            self.recheck_slot(page, doc)
            if hasattr(self.args, "new_position"):
                if self.requested != self.name:
                    raise ValueError("fixed name changed")
                self.args.operation = "upload"
                report = run_stage.estimate(self, page, self.form["settings"])
                if not run_stage.approved(self, report):
                    return
            fixed.evidence(self.out / "template.json", doc)
            self.reservation.parent.mkdir(exist_ok=True)
            fixed.evidence(self.reservation, dict(token=self.token))
            if not self.state or not self.state["pending"]:
                receipts = [x["receipt"] for x in (self.anchor, previous) if x]
                state = dict(
                    self.state if not self.anchor else {},
                    anchor=self.anchor,
                    known_ids=sorted(set(fixed.remember(self,history,*receipts)) | set(getattr(self,"initial_ids",[]))),
                    previous=previous,
                    history=history,
                    name=self.requested,
                    pending=self.token, defaults=doc["settings"],
                    closed_failures=(self.state or {}).get("closed_failures",[]),
                )
                fixed.checkpoint(self, state)
            if self.name != self.requested:
                self.log(
                    backup_verified=True,
                    next="rename separately after approval, then repeat bind",
                )
                raise ValueError("rename_required")
            fixed.evidence(
                binding,
                dict(
                    name=name,
                    identity=fingerprint([self.token, name]),
                    fixed=self.slot.name,
                    template=fingerprint(doc),
                ),
            )
            self.log(bound=name, history_count=len(history))
            return
        if (
            read(binding)["fixed"] != self.slot.name
            or fingerprint(read(self.out / "template.json"))
            != read(binding)["template"]
        ):
            raise ValueError("wrong slot binding")
        if (
            op == "upload"
            and not (self.out / "upload.json").exists()
            and doc != self.editor_template()
        ):
            raise ValueError("editor changed")
        if op == "upload" and not run_stage.authorize_upload(self, page):
            return
        self.snapshot = history
        self.saved_settings = doc["settings"]
        if op in ("compile","compile-status","compile-close","submit"):
            allowed = [self.form["settings"], self.editor_template()["settings"]]
            if self.compile_intent.exists():
                allowed.append(read(self.compile_intent)["report"]["settings"])
            if (doc["code"] != self.form["code"] or doc["settings"] not in allowed
                    or read(self.out/"readback.json") != self.form):
                raise ValueError("saved form changed")
            if op in ("compile-status","compile-close"):
                return run_stage.status(self,page,history,doc)
            if op == "compile":
                return run_stage.compile_run(self,page)
            review = run_stage.review_evidence(self) if self.session else run_stage.require_review(self,page)
            self.budget = run_stage.stage_budget(self,page,self.form["settings"],review)
            if not run_stage.approved(self,self.budget):
                return
        return self.apply_operation(page, op, doc)

    def read_slot(self, page, *, verify_upload=False):
        probe = page.context.new_page()
        with editor.watch_saves(probe) as (requests, _, _):
            try:
                rows = self.listing(probe)
                current = (self.fixed_history(probe, self.name, listing=rows) if self.session
                           else self.fixed_history(probe, self.name))
                row = fixed.editor_row(rows, self.name, current)
                if int(row["counts"][0]) != self.build_count:
                    raise ValueError("compile history changed")
                # Both links rotate on each read. Use the fresh link from the same verified row.
                self.build_url = fixed.build_url(row)
                if fixed.index(current) != fixed.index(self.snapshot):
                    raise ValueError("concurrent history change")
                self.open_editor(probe, row)
                fresh = editor.read_form(probe)
                editor.stable_editor(probe)
                if verify_upload and fresh["code"] == self.form["code"] and fresh != self.form:
                    # Only a known default may be restored on the independent page.
                    if fresh["settings"] != self.editor_template()["settings"]:
                        raise ValueError("independent settings changed")
                    fresh = editor.restore_settings(probe, None, self.guard, self.form)
            finally:
                probe.close()

            if requests:
                raise ValueError("unexpected_save_request")
            return current, fresh

    def recheck_slot(self, page, expected=None):
        current, fresh = self.read_slot(page, verify_upload=expected is None and self.args.operation=="upload")
        expected_form = expected or self.form
        settings = [expected_form["settings"]]
        if self.compile_intent.exists():
            settings.append(read(self.compile_intent)["report"]["settings"])
        if hasattr(self,"saved_settings"):
            settings.append(self.saved_settings)
        if expected is None:
            settings.append(self.editor_template()["settings"])
        editor.stable_editor(page)
        if (
            fresh["code"] != expected_form["code"]
            or fresh["settings"] not in settings
            or editor.inspect(page, None, self.guard) != expected_form
        ):
            raise ValueError("concurrent editor change")
        return current

    def handle(self, page, op, matches):
        if (
            len(matches) != 1
            or not (self.out / "create-intent.json").exists()
            or any(r["name"] == self.name for r in read(self.out / "before.json"))
        ):
            raise ValueError("not_isolated")
        (row,) = matches
        self.log(counts=row["counts"])
        if op in ("status", "collect"):
            return self.history(page, op)
        if (self.out / "submit-intent.json").exists():
            raise ValueError("already_requested_use_status")
        if (
            not row["url"].startswith(BASE + "/algorithm/index/edit?")
            or "backtest=0" not in row["url"]
        ):
            raise ValueError("prior_run")
        if row["counts"] != ["0", "0"]:
            raise ValueError("unexpected_history")
        self.open_editor(page,row)
        return self.apply_operation(page,op,editor.read_form(page))

    def open_editor(self,page,row):
        page.goto(row["url"], wait_until="load" if self.session else "networkidle",
                  **page_timeout(self.remaining if self.session else None))
        if self.session:
            ensure_authenticated(page)
            editor.wait_for_form(page, self.remaining)
            self.remaining()
        self.guard(page)
        editor.dismiss_quota_notice(page)

    def apply_operation(self,page,op,doc):
        self.log(settings=doc["settings"], size=len(doc["code"]))
        if op == "inspect":
            self.log(
                template_matches=doc["code"]
                == self.editor_template()["code"],
                source_matches=doc["code"] == self.form["code"],
            )
            return
        if op != "upload":
            return self.write_trial(page, op, doc)
        self.upload_and_verify(page, doc)

    def editor_template(self):
        original = read(self.out / "template.json")
        binding = self.out / "binding.json"
        proof = read(binding) if binding.exists() else {}
        if "reopened" not in proof:
            return original
        current = dict(original, settings=self.state["defaults"])
        created = read(self.slot / "created.json")
        if (created["token"] != self.token or created["template"] != fingerprint(original)
                or fingerprint(current) != proof["reopened"]):
            raise ValueError("wrong reopened template")
        return current

    def upload_and_verify(self, page, doc):
        recovering = (self.out / "upload.json").exists()
        with editor.watch_saves(page) as (requests, _, _):
            if recovering:
                expected = self.form
                if (
                    doc["code"] != expected["code"]
                    or read(self.out / "upload.json") != expected
                ):
                    raise ValueError("auto_save_mismatch")
                if self.slot:
                    self.check_upload_logs(page, doc, create=False)
                if requests:
                    raise ValueError("unexpected_save_request")
                if doc != expected:
                    if doc["settings"] != self.editor_template()["settings"]:
                        raise ValueError("saved settings changed")
                    editor.restore_settings(page, None, self.guard, expected)
                saved = None
            else:
                if doc["settings"] != self.editor_template()["settings"]:
                    raise ValueError("saved settings changed")
                saved = self.write_trial(page, "upload", doc, requests)
            actual = editor.inspect(page, None, self.guard)
            if actual != self.form:
                raise ValueError("not_verified")
            if self.slot:
                self.recheck_slot(page)
            if requests != ([] if saved is None else [saved]):
                raise ValueError("unexpected_save_request")
            if (self.out / "readback.json").exists():
                if read(self.out / "readback.json") != actual:
                    raise ValueError("readback_conflict")
            else:
                self.save("readback.json", actual)
            if recovering:
                self.log(recovered=True, settings=actual["settings"])

    def check_upload_logs(self, page, doc, *, create):
        if not self.slot:
            return self.check_logs(page, create=create)
        # The idle editor auto-saves even untouched code during slow workspace checks.
        url = page.url
        page.goto("about:blank")
        self.check_logs(page, create=create)
        run_stage.recheck_credits(self, page)
        self.open_editor(page, {"url": url})
        editor.stable_editor(page)
        if editor.read_form(page) != doc:
            raise ValueError("editor changed during log check")

    def check_logs(self, page,create=False, completed=False, formal=None, fresh=False):
        from .research_cloud import _research_frame, _FILE_JS

        other = None
        try:
            if self.session and self.slot:
                from .experiment import research
                frame, self.research_request = research(self, page)
            else:
                other = page.context.new_page()
                frame = _research_frame(other)
            if self.slot:
                if not self.short_path:
                    raise ValueError("missing isolated compile path")
                if fresh:
                    fixed.log_file(self,frame,create,completed=True,sample=formal)
                else:
                    actual = fixed.log_file(self,frame,create,completed=formal is not None)
                    if formal is not None and actual != formal:
                        raise ValueError("formal log changed")
                return fixed.log_file(self,frame,create,short=True,completed=completed)
            result = frame.evaluate(_FILE_JS, {"path": self.path, "remove": False})
            if self.shared:
                if not result.get("ok") or result.get("content") != "":
                    raise ValueError("need unique precreated empty log")
                self.log(empty_shared_log=self.path)
                return
            if result.get("ok") or not str(result.get("error")).startswith("404 "):
                raise ValueError("audit_destination_not_confirmed_empty")
            self.log(log_absent=self.path)
        finally:
            if other:
                other.close()

    def submission_binding(self):
        plan = read(self.out/"plan.json")
        fields = [self.name, self.token, plan["account"]]
        if "experiment" in plan:
            fields.append(plan["experiment"])
        return fingerprint(fields)

    def write_trial(self, page, op, doc, requests=None):
        expected = self.form
        if (self.out / "submit-intent.json").exists():
            raise ValueError("never_resubmit")
        self.log(quota=editor.quota(page))
        if op=="upload":
            self.check_upload_logs(page, doc, create=True)
        if op == "upload":
            if doc["code"] != self.editor_template()["code"]:
                raise ValueError("unexpected_template")
            if self.slot:
                self.recheck_slot(page,doc)
                if not run_stage.approved(self, run_stage.stage_budget(self, page, self.form["settings"])):
                    raise ValueError("approval changed")
            if requests:
                raise ValueError("unexpected_save_request")
            self.remaining()
            self.save("upload.json", expected)
            try:
                options = dict(remaining=self.remaining) if self.session else {}
                return editor.upload(page, None, self.guard, doc, expected, **options)
            except Exception:
                # Diagnose on a fresh page. Never resend or grant a receipt on failure.
                if self.slot:
                    try:
                        _, remote = self.read_slot(page)
                    except Exception as exc:
                        self.log(server_matches=None, read_error=type(exc).__name__)
                    else:
                        self.log(server_matches=remote == expected, original_matches=remote == doc)
                raise
        elif op == "submit":
            if (
                doc["code"] != expected["code"]
                or read(self.out / "readback.json") != expected
            ):
                raise ValueError("not_verified")
            editor.apply_settings(page, expected["settings"])
            page.wait_for_timeout(800)
            doc = editor.inspect(page, None, self.guard)
            self.log(
                actual=doc["settings"],
                dates=page.locator("#startTime,#endTime").evaluate_all(
                    "els=>els.map(e=>e.value)"
                ),
            )
            if doc != expected or page.locator(".modal:visible").count():
                raise ValueError("not_verified")
            page.set_default_timeout(max(1,min(60000,int(self.remaining()*1000))))
            editor.submit(
                page,
                None,
                self.guard,
                expected,
                lambda: self.record_intent(page),
                **(dict(remaining=self.remaining) if self.session else {}),
            )
            executed = hashlib.sha256(self.form["code"].replace("\r\n", "\n").strip().encode()).hexdigest()
            self.record_receipt(dict(url=page.url,
                      binding=fingerprint([page.url, self.token, executed])))
            self.log(detail=page.url.split("?")[0])

    def record_receipt(self, receipt):
        if self.slot:
            fixed.evidence(self.shared_receipt,receipt)
        self.save("receipt.json",receipt)

    def record_intent(self,page):
        self.remaining()
        intent=dict(strategy=self.name,time=time.time(),binding=self.submission_binding())
        if self.slot:
            rows=self.recheck_slot(page)
            run_stage.recheck_credits(self,page)
            intent["free"]=editor.confirm_free(page)
            review = run_stage.require_review(self,page)
            report = self.budget
            if review != report["review"]:
                raise ValueError("review changed")
            run_stage.recheck_budget(self, page, report)
            intent.update(report=report, approval=self.args.approve,
                          before=rows,count=len(rows),slot=self.slot.name,
                          owner=fingerprint(read(self.out/"ownership.json")))
            self.remaining()
            # Reserve the click before the local journal. A copied worktree
            # cannot repeat it, even if the browser loses its redirect.
            with self.shared_intent.open("x",encoding="utf8") as stream:
                json.dump(intent,stream)
                stream.flush()
                os.fsync(stream.fileno())
        self.save("submit-intent.json",intent)

    def history(self, page, op, *, poll=None):
        if not (self.out / "submit-intent.json").exists():
            raise ValueError("missing_trial")
        if self.slot:
            intent=fixed.submission(self)
            if poll is None:
                targets = (self.fixed_history(page,self.name,listing=self.rows) if self.session
                           else self.fixed_history(page,self.name))
                fixed.editor_row(self.rows,self.name,targets)
            else:
                targets = poll
            item=fixed.current_row(self,intent,targets)
            if item["status"] not in ("running","done","unknown"):
                raise ValueError("trial failed or unknown")
        else:
            targets = discover_history_targets(page, self.name)
            if len(targets) != 1 or targets[0]["page_ordinal"] != "1":
                raise ValueError("unconfirmed_history")
            (item,) = targets
        dates = self.form["settings"]
        if (
            re.findall(r"\d{4}-\d{2}-\d{2}", item["date_range"])
            != [dates["start_date"], dates["end_date"]]
            or item["name"] != self.name
        ):
            raise ValueError("history_mismatch")
        from scripts.research import deployment
        identity = deployment.history_identity(item)
        previous = self.out/"target.json"
        if previous.exists() and deployment.history_identity(read(previous)) != identity:
            raise ValueError("receipt_mismatch")
        if self.shared and not self.slot:
            intent = read(self.out/"submit-intent.json")
            if not intent.get("binding") or intent["binding"] != self.submission_binding():
                raise ValueError("unbound submission receipt")
            if intent["strategy"] != self.name:
                raise ValueError("wrong target receipt")
        if self.shared:
            if (self.out/"receipt.json").exists():
                saved = read(self.out/"receipt.json")
                executed = hashlib.sha256(self.form["code"].replace("\r\n","\n").strip().encode()).hexdigest()
                if saved.get("binding") != fingerprint([saved["url"],self.token,executed]):
                    raise ValueError("receipt_mismatch")
        if self.slot and item["status"] == "unknown":
            self.log(status="unknown", ordinal=item["page_ordinal"],
                     status_evidence=item.get("status_evidence"))
            if (op != "status" or not self.session or poll is not None or previous.exists()
                    or not self.shared_receipt.is_file()):
                raise ValueError("trial failed or unknown")
            # Pin this first observation and recheck the account and listing after the normal wait.
            self.session.history = {}
        else:
            self.log(
                status=item["status"],
                strategy=self.name,
                detail_url=item["detail_url"], aliases=item["aliases"],
                ordinal=item["page_ordinal"],
                dates=item["date_range"],
                created_at=item["created_at"],
            )
        if not previous.exists() and item["status"] != "done":
            self.save("target.json", item)
        self.completed = item["status"] == "done"
        self.status_row = item
        if op == "status" and self.session:
            fixed.confirm(self,item)
            if self.completed and not self.args.public_backup:
                # Pin the row even on immediate completion. Collection verifies the full source.
                if not previous.exists():
                    self.save("target.json", item)
                self.session.completed_row = item
                return
        if op == "status" and (not self.completed or poll is not None):
            return
        if item["status"] != "done":
            raise ValueError("not_completed")
        initial = op == "collect" and self.session and not self.args.public_backup
        if initial:
            completed = self.session.completed_row
            if deployment.history_identity(completed) != identity:
                raise ValueError("receipt_mismatch")
            if completed.get("duration") != item.get("duration"):
                raise ValueError("formal platform duration changed")
        fresh = initial and not (self.out/"collect-intent.json").exists()
        if fresh:
            from .browser import fetch_backtest_browser_evidence
            from .sync_pipeline import _backtest_browser_fingerprint, experiment_log_status
            from .experiment import check_time
            import base64
            check_time(self)
            browser = fetch_backtest_browser_evidence(page, item["detail_url"])
            experiment_log_status(browser)
            code = browser["code"]
            evidence = {k:base64.b64encode(v).decode("ascii") if isinstance(v,bytes) else v
                        for k,v in browser.items()}
            fixed.evidence(self.out/"first-page.json", dict(
                token=self.token, identity=identity, url=item["detail_url"],
                digest=_backtest_browser_fingerprint(browser), data=evidence))
        else:
            code, _ = read_backtest_source(page, item["detail_url"])
        if code.replace("\r\n", "\n").strip() != self.form["code"].strip():
            raise ValueError("executed_source_mismatch")
        self.log(source_match=True)
        if self.slot and "report" in intent:
            run_stage.validate_submission(self, intent)
        if not previous.exists():
            self.save("target.json", item)
        if op == "status":
            if self.slot and not self.session:
                fixed.confirm(self,item)
            return
        plan=read(self.out/"plan.json")
        if not (self.out / "receipt.json").exists():
            # A timeout can lose the redirect. Only recover from the single
            # completed history row after matching its executed source and token.
            url = item["detail_url"]
            if (read(self.out / "submit-intent.json")["strategy"] != self.name or
                    not url.startswith(BASE + "/algorithm/backtest/detail?backtestId=")):
                raise ValueError("missing_submission_receipt")
            recovered = hashlib.sha256(self.form["code"].strip().encode()).hexdigest()
            self.record_receipt(dict(url=url, recovered=True,
                      binding=fingerprint([url, self.token, recovered])))
        saved = read(self.out / "receipt.json")
        receipt = saved["url"]
        proof={key:plan[key] for key in ("study","run","source","baseline","scenario","token")}
        executed=hashlib.sha256(code.replace("\r\n","\n").strip().encode()).hexdigest()
        if saved.get("binding") != fingerprint([receipt, self.token, executed]):
            raise ValueError("receipt_mismatch")
        if not self.slot:
            self.collect(page, item["aliases"][0])
        else:
            origin = dict(token=self.token, history=identity, id=item["aliases"][0],
                          links=sorted(fixed.aliases([item])))
            if initial:
                origin["page"] = fingerprint(read(self.out/"first-page.json"))
            collected = self.collect(page, item["aliases"][0], origin)
            if initial and collected["page"] != origin["page"]:
                raise ValueError("first page changed")
            current=self.fixed_history(page,self.name)
            final=fixed.current_row(self,intent,current)
            latest = (self.history_source(page,current,final) if fresh else
                      read_backtest_source(page,final["detail_url"])[0])
            if (final["status"]!="done" or deployment.history_identity(final)!=identity
                    or latest.replace("\r\n","\n").strip()!=code.replace("\r\n","\n").strip()):
                raise ValueError("history changed during collection")
            frozen=self.out/"execution.json"
            prior=read(frozen)["history"] if frozen.exists() else None
            links=set(collected["links"]) | set(origin["links"])
            links.update((prior or {}).get("observed_ids", []))
            submitted=self.out/"submitted-history.json"
            if submitted.exists():
                saved_item=fixed.current_row(self,intent,read(submitted))
                if deployment.history_identity(saved_item)!=identity:
                    raise ValueError("receipt_mismatch")
                links.update(fixed.aliases([saved_item]))
            _, checked=fixed.check_links(self, final, links)
            if "report" in intent:
                raw = (self.out/"audit.jsonl").read_bytes()
                short = self.check_logs(page, completed=True, formal=raw, fresh=fresh)
                run_stage.check_pair(self, intent, short)
                if getattr(self, "log_seal", None):
                    fixed.evidence(self.out / "log-seal.json", self.log_seal)
        if "experiment" in plan:
            proof["experiment"] = fingerprint(plan["experiment"])
        proof.update(target=self.name,ordinal=item["page_ordinal"],receipt=receipt,offline=False,
            executed_sha256=executed,receipt_binding=saved["binding"])
        if self.shared:
            from .sync_pipeline import _research_remote_fingerprint
            raw = (self.out/"audit.jsonl").read_bytes()
            facts = _research_remote_fingerprint(dict(bundle=read(self.out/"facts.json"),attribution=raw))
            proof["history"] = dict(identity, account=fingerprint(plan["account"]),
                                    audit=hashlib.sha256(raw).hexdigest(), facts=facts)
            if initial:
                proof["history"]["first_page"] = collected["page"]
            if self.slot:
                observed = prior or dict(prior_ids=self.state["known_ids"], observed_ids=checked)
                proof["history"]["prior_ids"]=observed["prior_ids"]
                if "observed_ids" in observed:
                    proof["history"]["observed_ids"]=observed["observed_ids"]
            proof["history_binding"] = deployment.history_signature(proof)
            deployment.archive_target(proof, item, code.replace("\r\n","\n"))
        if self.slot and not submitted.exists():
            self.save("submitted-history.json",current)
        path=self.out/"execution.json"
        if not path.exists():
            self.save("execution.json",proof)
        elif read(path)!=proof:
            raise ValueError("execution_conflict")
        if self.slot:
            fixed.confirm(self,final,checked)
            if "experiment" in plan:
                fixed.evidence(self.slot / (self.token + ".collected.json"), fingerprint(proof))

    def collect(self, page, identity, origin=None):
        from .research_cloud import fetch_research_backtest
        from .archive import validate_attribution

        if not (self.out / "facts.json").exists():
            if (self.out / "collect-intent.json").exists():
                raise ValueError("partial_collection_review_required")
            intent = dict(time=time.time())
            if self.slot:
                intent["origin"] = origin
            self.save("collect-intent.json", intent)
            options = {}
            if self.session:
                from .experiment import research
                options["research"] = research(self, page)
            result = fetch_research_backtest(
                page, identity, attribution_path=self.path, retain_export=True, **options
            )
            self.save(
                "research.json",
                dict(export=result["export_path"], attribution=self.path,
                     export_owner=result.get("export_owner")),
            )
            with (self.out / "audit.jsonl").open("xb") as stream:
                stream.write(result["attribution"])
            with (self.out / "facts.json").open("xb") as stream:
                stream.write(result["raw"])
        bundle = read(self.out / "facts.json")
        if self.slot:
            # Cached results belong to the original fetch even after a URL rotation.
            collected = read(self.out / "collect-intent.json")["origin"]
            if (collected["token"] != self.token or collected["history"] != origin["history"]
                    or collected["id"] not in collected["links"]
                    or bundle["metadata"]["backtest_id"] != collected["id"]):
                raise ValueError("receipt_mismatch")
        params = bundle["params"]
        if params["name"] != self.name or bundle["status"] != "done":
            raise ValueError("wrong_result")
        settings = self.form["settings"]
        for key, field in (
            ("start_date", "start_date"),
            ("end_date", "end_date"),
            ("initial_cash", "capital"),
            ("frequency", "frequency"),
        ):
            if str(params[key]).split()[0] != settings[field]:
                raise ValueError("result_settings_mismatch")
        if self.shared:
            from .shared_log import replay
            daily = replay((self.out/"audit.jsonl").read_bytes(),
                           detect_attribution_writer(self.form["code"]),
                           settings["start_date"], settings["end_date"], bundle["balances"][-1])
            if self.writer["shared"].get("JQ_NATIVE_AUDIT") == "cash/1":
                from .cash_log import reconcile
                reconcile(daily, bundle)
            self.log(audit="complete",rows=len(daily["results"]))
            return collected if self.slot else None
        audit = validate_attribution(
            (self.out / "audit.jsonl").read_bytes().splitlines(),
            "done",
            True,
            expected_token=self.token,
            expected_path=self.path,
            expected_end=params["end_date"],
            expected_final_balance=bundle["balances"][-1],
        )
        self.log(
            files=read(self.out / "research.json"),
            audit=audit["status"],
            counts={
                key: len(bundle[key])
                for key in ("orders", "positions", "balances", "results")
            },
            rows=audit["rows"],
            asset=bundle["balances"][-1]["total_value"],
        )
