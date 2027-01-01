"""Editor operations shared with the browser rehearsal. No login or navigation to production."""

import re
import math
import time
from decimal import Decimal
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from .browser import ensure_authenticated, read_editor_code

SAVE_TIMEOUT_SECONDS = 30
CONTROLS = Path(__file__).with_name("backtest_controls.js")


def call(page, expression, *args):
    script = CONTROLS.read_text("utf8")
    return page.evaluate(
        "args => {\n" + script + "\nreturn " + expression + "(...args);}", list(args)
    )


def quota(page):
    text = page.locator(".run-time-popover-html").all_text_contents()

    def minutes(label):
        values = set(re.findall(label + r"[：:]\s*([\d.]+)\s*分钟", " ".join(text)))
        if len(values) != 1:
            raise ValueError("quota_unconfirmed")
        return float(values.pop())

    used = minutes("今日已运行时长")
    limit = minutes("免费可用时长")
    if not math.isfinite(limit) or not math.isfinite(used) or limit < 0 or used < 0:
        raise ValueError("quota_unconfirmed")
    return dict(used=used, limit=limit, remaining=max(0., float(Decimal(str(limit)) - Decimal(str(used)))))


# Match the entire informational notice. Never consent to billing or change preferences.
QUOTA_NOTICE = """×提示
为了合理优化资源，在运行编译、回测时，平台将会在回测结束时计算CPU实际占用耗时，超过当前自然日免费时长的部分，每30分钟将消耗2积分。
回测开启后将运行至结束(最长3天)，没必要的运行中回测可在右下角选择关闭，避免耗费积分/免费时长。
积分为负时，回测/克隆功能可能无法正常使用，需要通过签到、分享文章等方式获取积分；
免费回测时间的使用情况，可以在回测页面右上方时钟标志、或右下角的浮标内查看。
不再提示确定"""


def overrun_rate(page):
    text = " ".join(page.locator(".run-time-popover-html").all_text_contents())
    matches = set(re.findall(r"超出部分每\s*(\d+)\s*分钟需消耗\s*(\d+)\s*积分", text))
    if len(matches) == 1:
        period, points = map(int, matches.pop())
        if period and points:
            return [period, points]
    return None


def dismiss_quota_notice(page):
    # Check and acknowledge the same visible dialog in one browser turn.
    if page.locator(".modal:visible").evaluate_all(r"""(dialogs, expected) => {
        const compact = text => text.replace(/\s/g, "");
        if (dialogs.length !== 1 || compact(dialogs[0].innerText) !== compact(expected))
            return false;
        const buttons = [...dialogs[0].querySelectorAll("button")].filter(
            b => b.getClientRects().length && !b.disabled && b.innerText.trim() === "确定");
        if (buttons.length !== 1) return false;
        buttons[0].click();
        return true;
    }""", QUOTA_NOTICE):
        page.locator(".modal:visible").wait_for(state="hidden")


def wait_for_form(page, remaining):
    # A loaded document alone does not establish that the editor and its settings are ready.
    page.wait_for_function(
        "() => {\n" + CONTROLS.read_text("utf8") + """
            if (!Object.values(readEffectiveBacktestParams()).every(Boolean)
                || !document.querySelector("#algo-save-button")?.textContent.trim()
                || !document.querySelector("#daily-new-backtest-button")) return false;
            if (document.getElementById("ide-container"))
                return !!window.ace && !!window.ace.edit("ide-container").getValue().trim();
            return !!document.getElementById("code")?.value.trim();
        }""", timeout=click_budget(remaining, 12))


def stable_editor(page):
    label = "".join(page.locator("#algo-save-button").inner_text().split())
    if label not in ("保存", "已保存") or page.locator(".modal:visible").count():
        raise ValueError("unsaved editor")


def short_settings(settings, today):
    # Same date rule as Quant-Trading jq_automation/cli.py::_compile_date_range.
    end = min(today, date.fromisoformat(settings["end_date"]))
    start = max(date.fromisoformat(settings["start_date"]), end - timedelta(days=30))
    if start >= end:
        raise ValueError("invalid compile window")
    return dict(settings, start_date=start.isoformat(), end_date=end.isoformat())


def compile_control(page):
    button = page.get_by_text(re.compile(r"^\s*编译(?:\s*运行)?\s*$")).filter(visible=True)
    if (button.count() != 1 or not button.is_enabled()
            or page.locator(".modal:visible").count()):
        raise ValueError("ambiguous compile control")
    return button


def compile_state(page):
    return page.evaluate(CONTROLS.with_name("compile.js").read_text("utf8"))


def click_budget(remaining, seconds):
    if remaining:
        seconds = min(seconds,remaining())
    if seconds < 0.001:
        raise TimeoutError("experiment click deadline reached")
    return int(seconds*1000)


def compile_once(page, persist, *, remaining=None):
    button = compile_control(page)
    if compile_state(page)["running"]:
        raise ValueError("already running")
    persist()
    button.click(**({"timeout":click_budget(remaining,12)} if remaining else {}))
    deadline = time.monotonic() + 300
    started = False
    while time.monotonic() < deadline:
        if remaining:
            remaining()
        state = compile_state(page)
        if page.locator(".modal:visible").count():
            raise ValueError("unexpected compile dialog")
        if state["running"]:
            started = True
        elif started:
            return state
        page.wait_for_timeout(250)
    raise ValueError("unknown compile status; do not retry")


def confirm_free(page):
    # The daily time allowance alone says nothing about a paid run option.
    button = page.locator("#daily-new-backtest-button")
    label = button.inner_text().strip()
    if (page.locator(".modal:visible").count() or
            not re.fullmatch(r"(?:运行回测|免费回测|免费运行回测|运行回测[（(]免费[）)]|回测[（(]0积分[）)])",label)):
        raise ValueError("cost_not_confirmed_free")
    return dict(label=label,quota=quota(page))


def check_target(page, account, target):
    if callable(target):
        target(page)
    else:
        check_fixture(page, account, target)


def inspect(page, account, target):
    check_target(page, account, target)
    if not callable(target) and quota(page)["remaining"] <= 0:
        raise ValueError("free_time_insufficient")
    return read_form(page)


def check_fixture(page, account, target):
    ensure_authenticated(page)
    if page.locator("[data-account]").count() != 1:
        raise ValueError("account_unconfirmed")
    identity = page.locator("[data-account]").evaluate(
        "el => [el.dataset.account,el.dataset.target,el.dataset.kind,el.dataset.fee]"
    )
    if identity[:3] != [account, target, "backtest"]:
        raise ValueError("wrong_account_or_target")
    if identity[3] != "0":
        raise ValueError("cost_not_confirmed_free")


def read_form(page):
    for selector in (
        "#startTime",
        "#endTime",
        "#daily_backtest_capital_base_box",
        "#frequency",
        "#edit-pyVersion select",
        "#algo-save-button",
        "#daily-new-backtest-button",
    ):
        if page.locator(selector).count() != 1:
            raise ValueError("editor_layout_changed")
    cfg = call(page, "readEffectiveBacktestParams")
    for k, suffix in [("start_date", " 00:00:00"), ("end_date", " 23:59:59")]:
        cfg[k] = cfg[k].removesuffix(suffix)
    cfg["frequency"] = call(page, "normalizeFrequency", cfg["frequency"])
    return dict(code=read_editor_code(page), settings=cfg)


@contextmanager
def watch_saves(page):
    """Observe only save requests from this editor for the duration of one action."""
    requests = []
    finished = []
    failed = []

    def observe(request):
        if (
            request.method == "POST"
            and urlsplit(request.url)._replace(query="", fragment="").geturl()
            == urljoin(page.url, "/algorithm/index/save")
            and request.frame == page.main_frame
        ):
            requests.append(request)

    def finish(request):
        if request in requests:
            finished.append(request)

    def fail(request):
        if request in requests:
            failed.append(request)

    listeners = [
        ("request", observe),
        ("requestfinished", finish),
        ("requestfailed", fail),
    ]
    for event, callback in listeners:
        page.on(event, callback)
    try:
        yield requests, finished, failed
    finally:
        for event, callback in listeners:
            page.remove_listener(event, callback)


def restore_settings(page, account, target, expected):
    with watch_saves(page) as (requests, _, _):
        apply_settings(page, expected["settings"])
        actual = inspect(page, account, target)
        stable_editor(page)
        if requests:
            raise ValueError("automatic_save_detected")
        if actual != expected:
            raise ValueError("independent settings not restored")
        return actual


@contextmanager
def watch_save_dialog(page):
    # A transient dialog can open and close between two browser reads.
    watcher = page.evaluate_handle("""() => {
        const state = {seen: false};
        const modal = node => node.nodeType === 1 && node.matches(".modal");
        state.observer = new MutationObserver(records => {
            for (const r of records) {
                if (modal(r.target) || [...r.addedNodes].some(
                    node => modal(node) || node.querySelector?.(".modal")
                )) state.seen = true;
            }
        });
        state.observer.observe(document.body, {subtree:true, childList:true,
            attributes:true, attributeFilter:["class","style","hidden","aria-hidden"]});
        // A real click may wait for an enabled button after the preflight read.
        state.guard = event => {
            if (state.seen && event.target.closest?.("#algo-save-button")) {
                event.preventDefault();
                event.stopImmediatePropagation();
            }
        };
        window.addEventListener("click", state.guard, true);
        return state;
    }""")
    try:
        yield watcher
    finally:
        try:
            seen = watcher.evaluate("""s => {
                window.removeEventListener("click", s.guard, true);
                s.observer.disconnect();
                return s.seen;
            }""")
        finally:
            watcher.dispose()
    if seen:
        raise ValueError("unexpected_save_dialog")


def save_editor(page, account, target, expected, events, dialogs, *, remaining=None):
    from playwright.sync_api import TimeoutError as PageTimeout

    requests, finished, failed = events
    button = page.locator("#algo-save-button")
    call(page, "writeStrategyCodeToAce", expected["code"])
    apply_settings(page, expected["settings"])
    if inspect(page, account, target) != expected:
        raise ValueError("fill_mismatch")
    label = "".join(button.inner_text().split())
    modal = page.locator(".modal:visible")
    if dialogs.evaluate("s => s.seen"):
        raise ValueError("unexpected_save_dialog")
    if modal.count() or label != "保存":
        raise ValueError("save_control_unconfirmed")
    if requests:
        raise ValueError("automatic_save_detected")

    timeout = click_budget(remaining, SAVE_TIMEOUT_SECONDS)
    deadline = time.monotonic() + timeout / 1000
    button.click(timeout=timeout)
    while not finished and not failed:
        if modal.count() or dialogs.evaluate("s => s.seen"):
            raise ValueError("unexpected_save_dialog")
        if time.monotonic() >= deadline:
            raise ValueError("save_timeout")
        page.wait_for_timeout(50)
    if failed:
        raise ValueError("save_response_lost")
    if len(requests) != 1:
        raise ValueError("ambiguous_save")
    response = finished[0].response()
    if not response or response.status != 200:
        raise ValueError("save_rejected")
    data = response.json()
    if not isinstance(data, dict) or data.get("code") != "00000" or str(data.get("status")) != "0":
        raise ValueError("save_rejected")

    # Keep the original editor confirmation. Network idle can precede the POST.
    try:
        # The live button contains three labels at once. Only innerText excludes
        # the two hidden states. Text selectors also match the hidden "已保存".
        page.wait_for_function(
            """dialogs => {
                const button = document.getElementById("algo-save-button");
                return dialogs.seen || (button?.getClientRects().length &&
                    button.innerText.trim() === "已保存");
            }""",
            arg=dialogs, timeout=max(1, (deadline - time.monotonic()) * 1000),
        )
    except PageTimeout as exc:
        raise ValueError("save_timeout") from exc
    if modal.count() or dialogs.evaluate("s => s.seen"):
        raise ValueError("unexpected_save_dialog")
    if not button.is_visible() or button.inner_text().strip() != "已保存" or len(requests) != 1:
        raise ValueError("ambiguous_save")
    return requests[0]


def upload(page, account, target, before, expected, *, remaining=None):
    with watch_saves(page) as events:
        if inspect(page, account, target) != before:
            raise ValueError("editor_changed")
        saved = None
        if before != expected:
            with watch_save_dialog(page) as dialogs:
                saved = save_editor(page, account, target, expected, events, dialogs, remaining=remaining)
        page.reload(wait_until="networkidle")
        check_target(page, account, target)
        dismiss_quota_notice(page)
        stable_editor(page)
        actual = inspect(page, account, target)
        if actual["code"] != expected["code"]:
            raise ValueError("saved_content_mismatch")
        if actual["settings"] != expected["settings"]:
            if not callable(target) or actual["settings"] != before["settings"]:
                raise ValueError("saved_content_mismatch")
            restore_settings(page, account, target, expected)
        if events[0] != ([] if saved is None else [saved]):
            raise ValueError("unexpected_save_request")
        return saved


def apply_settings(page, cfg):
    call(
        page,
        "applyBacktestParams",
        cfg["start_date"],
        cfg["end_date"],
        cfg["capital"],
        cfg["frequency"],
        cfg["py_version"],
    )
    if read_form(page)["settings"] != cfg:
        raise ValueError("settings_not_effective")


def submit(page, account, target, expected, persist_intent, *, remaining=None):
    if inspect(page, account, target) != expected:
        raise ValueError("submission_drift")
    button = page.locator("#daily-new-backtest-button")
    if button.count() != 1 or not button.is_visible() or not button.is_enabled():
        raise ValueError("missing_submit_control")
    persist_intent()
    button.click(**({"timeout":click_budget(remaining,60)} if remaining else {}))
    page.wait_for_url("**/algorithm/backtest/detail?backtestId=*")
    ensure_authenticated(page)
