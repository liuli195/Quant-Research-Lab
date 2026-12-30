"""Editor operations shared with the browser rehearsal. No login or navigation to production."""

import re
from pathlib import Path

from .browser import ensure_authenticated, read_editor_code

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
    if limit - used < 10:
        raise ValueError("free_time_insufficient")
    return dict(used=used, limit=limit, remaining=limit - used)


def confirm_free(page):
    # The daily time allowance alone says nothing about a paid run option.
    button = page.locator("#daily-new-backtest-button")
    label = button.inner_text().strip()
    if (page.locator(".modal:visible").count() or
            not re.fullmatch(r"(?:免费回测|免费运行回测|运行回测[（(]免费[）)]|回测[（(]0积分[）)])",label)):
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


def upload(page, account, target, before, expected):
    if inspect(page, account, target) != before:
        raise ValueError("editor_changed")
    call(page, "writeStrategyCodeToAce", expected["code"])
    apply_settings(page, expected["settings"])
    if inspect(page, account, target) != expected:
        raise ValueError("fill_mismatch")
    if "已保存" not in page.locator("#algo-save-button").inner_text():
        page.locator("#algo-save-button").click()
    page.locator("#algo-save-button").filter(has_text="已保存").wait_for(
        state="visible"
    )
    page.reload()
    actual = inspect(page, account, target)
    if actual["code"] != expected["code"]:
        raise ValueError("saved_content_mismatch")
    if actual["settings"] != expected["settings"]:
        if not callable(target) or actual["settings"] != before["settings"]:
            raise ValueError("saved_content_mismatch")
        # The platform may restore the previously observed defaults on reload.
        apply_settings(page, expected["settings"])
        if inspect(page,account,target)!=expected:
            raise ValueError("saved_content_mismatch")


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
