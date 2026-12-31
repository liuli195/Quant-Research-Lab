"""Editor operations shared with the browser rehearsal. No login or navigation to production."""

import re
import math
import time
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
    if not math.isfinite(limit) or not math.isfinite(used) or limit <= used:
        raise ValueError("free_time_insufficient")
    return dict(used=used, limit=limit, remaining=limit - used)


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


def compile_once(page, persist):
    button = compile_control(page)
    if compile_state(page)["running"]:
        raise ValueError("already running")
    persist()
    button.click()
    deadline = time.monotonic() + 300
    started = False
    while time.monotonic() < deadline:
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


def inspect(page, account, target):
    if callable(target):
        target(page)
    else:
        check_fixture(page, account, target)
    quota(page)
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


def save_editor(page, account, target, expected):
    """Wait for this page's save, not the navigation that loaded the editor."""
    button = page.locator("#algo-save-button")
    with watch_saves(page) as (requests, finished, failed):
        call(page, "writeStrategyCodeToAce", expected["code"])
        apply_settings(page, expected["settings"])
        if inspect(page, account, target) != expected:
            raise ValueError("fill_mismatch")
        if requests:
            raise ValueError("automatic_save_detected")
        if (
            page.locator(".modal:visible").count()
            or "".join(button.inner_text().split()) != "保存"
        ):
            raise ValueError("save_control_unconfirmed")
        if requests:
            raise ValueError("automatic_save_detected")
        deadline = time.monotonic() + SAVE_TIMEOUT_SECONDS
        button.click(timeout=SAVE_TIMEOUT_SECONDS*1000)
        accepted = False
        while time.monotonic() < deadline:
            if len(requests) > 1:
                raise ValueError("ambiguous_save")
            if failed:
                raise ValueError("save_response_lost")
            if finished and not accepted:
                response = finished[0].response()
                if not response or response.status != 200:
                    raise ValueError("save_rejected")
                try:
                    data = response.json()
                except ValueError as exc:
                    raise ValueError("save_response_invalid") from exc
                if (
                    not isinstance(data, dict)
                    or data.get("code") != "00000"
                    or str(data.get("status")) != "0"
                ):
                    raise ValueError("save_rejected")
                accepted = True
            if page.locator(".modal:visible").count():
                raise ValueError("unexpected_save_dialog")
            if (
                accepted
                and button.inner_text(
                    timeout=max(1, (deadline - time.monotonic()) * 1000)
                ).strip()
                == "已保存"
            ):
                if len(requests) != 1 or failed:
                    raise ValueError("ambiguous_save")
                return requests[0]
            page.wait_for_timeout(
                min(100, max(0, (deadline - time.monotonic()) * 1000))
            )
        raise ValueError("save_timeout")


def upload(page, account, target, before, expected):
    if inspect(page, account, target) != before:
        raise ValueError("editor_changed")
    saved = None
    if before != expected:
        saved = save_editor(page, account, target, expected)
    page.reload(wait_until="networkidle")
    stable_editor(page)
    actual = inspect(page, account, target)
    if actual["code"] != expected["code"]:
        raise ValueError("saved_content_mismatch")
    if actual["settings"] != expected["settings"]:
        if not callable(target) or actual["settings"] != before["settings"]:
            raise ValueError("saved_content_mismatch")
        # The platform may restore the previously observed defaults on reload.
        restore_settings(page, account, target, expected)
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


def submit(page, account, target, expected, persist_intent):
    if inspect(page, account, target) != expected:
        raise ValueError("submission_drift")
    button = page.locator("#daily-new-backtest-button")
    if button.count() != 1 or not button.is_visible() or not button.is_enabled():
        raise ValueError("missing_submit_control")
    persist_intent()
    button.click()
    page.wait_for_url("**/algorithm/backtest/detail?backtestId=*")
    ensure_authenticated(page)
