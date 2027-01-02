"""Local page fixture. Only synthetic responses in an offline, disposable context."""

import base64
import hashlib
import json
from contextlib import contextmanager, nullcontext



ORIGIN = "https://offline.invalid"
EDITOR = "/algorithm/index/edit"
DETAIL = "/algorithm/backtest/detail?backtestId="
ACCOUNT = "offline-account"
TARGET = "offline-strategy"

HTML = """<!doctype html><meta charset="utf-8">
<main data-account="offline-account" data-target="offline-strategy" data-kind="backtest" data-fee="0">
<div id="ide-container"></div><textarea id="code"></textarea>
<input id="startTime"><input id="endTime"><input id="daily_backtest_capital_base_box">
<input type="hidden" id="frequency"><div id="edit-pyVersion"><select><option value="3">Python3</option></select></div>
<div class="run-time-popover-html">今日已运行时长：0.25分钟 免费可用时长：60分钟</div>
<button id="algo-save-button"><span class="button-label">
<span>保 存</span><span hidden>保存中</span><span hidden>已保存</span>
</span></button>
<button id="compile-button">编译运行</button><div id="daily-errors-tab"></div>
<div id="daily-logs-tab"></div><button hidden id="cancel-daily-backtest-button">取消</button><a id="full-backtest-button"><div id="daily-new-backtest-button">运行回测</div></a>
<div id="jobs"></div><a id="download" download="sample.zip">下载</a></main>
<script>
const el=id=>document.getElementById(id);
let content="";
window.ace={edit:()=>({getValue:()=>content,setValue:s=>content=s,clearSelection:()=>{}})};
function restore(doc,jobs) {
  el("code").value=content=doc.code;
  const cfg=doc.settings;
  el("startTime").value=cfg.start_date;
  el("endTime").value=cfg.end_date;
  el("daily_backtest_capital_base_box").value=cfg.capital;
  el("frequency").value=cfg.frequency;
  document.querySelector("#edit-pyVersion select").value=cfg.py_version;
  for (const job of jobs) {
    const a=document.createElement("a");
    a.className="job";
    a.href="/algorithm/backtest/detail?backtestId="+job.id;
    a.textContent=job.status;
    a.dataset.receipt=JSON.stringify(job);
    el("jobs").append(a);
  }
}
function values(){
  return {code:el("code").value,settings:{start_date:el("startTime").value,end_date:el("endTime").value,
   capital:el("daily_backtest_capital_base_box").value,frequency:el("frequency").value,py_version:document.querySelector("#edit-pyVersion select").value}}
}
el("algo-save-button").onclick=async()=>{
  const button=el("algo-save-button");
  const labels=button.querySelectorAll(".button-label > span");
  labels[0].hidden=true;
  labels[1].hidden=false;
  const r=await fetch("/algorithm/index/save",{method:"POST",body:JSON.stringify(values())});
  const result=await r.json();
  if(result.dialog) {
    const popup=document.createElement("div");
    popup.className="modal";popup.textContent="保存异常";document.body.append(popup);
    if(!result.flash) await new Promise(resolve=>setTimeout(resolve,450));
    popup.remove();
  }
  if(result.delay) await new Promise(resolve=>setTimeout(resolve,result.delay));
  if(!result.stuck){
    labels[1].hidden=true;
    if(result.badLabel) labels[2].textContent="失败，之前已保存";
    labels[2].hidden=false;
  }
};
el("compile-button").onclick=()=>{
  el("cancel-daily-backtest-button").hidden=false;
  setTimeout(()=>{el("cancel-daily-backtest-button").hidden=true;},550);
};
el("full-backtest-button").onclick=async()=>{
  const id=await startFixture(values());
  if(id) location.assign("/algorithm/backtest/detail?backtestId="+id);
};
</script>"""


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def job(identity, document):
    return dict(
        id=identity,
        account=ACCOUNT,
        target=TARGET,
        marker=fingerprint(document),
        status="完成",
    )


@contextmanager
def offline_browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as engine:
        browser = engine.chromium.launch(
            headless=True,
            args=[
                "--disable-background-networking",
                "--host-resolver-rules=MAP * ~NOTFOUND",
            ],
        )
        try:
            yield browser
        finally:
            browser.close()


@contextmanager
def fixture(state, fault, log, stats, *, browser=None):
    def save(doc):
        if fault == "save-drift":
            doc["settings"]["capital"] = "1"
        log("saved", doc)

    def start(doc):
        doc["settings"]["start_date"] = doc["settings"]["start_date"].removesuffix(
            " 00:00:00"
        )
        doc["settings"]["end_date"] = doc["settings"]["end_date"].removesuffix(
            " 23:59:59"
        )
        receipt = job("mock-" + fingerprint(doc)[:20], doc)
        log("clicked", receipt)
        if fault == "unknown":
            return None
        log("job", receipt)
        if fault == "ambiguous":
            log("job", dict(receipt, id="mock-duplicate"))
        if fault in ("ambiguous", "timeout"):
            return None
        return receipt["id"]

    def render(route):
        url = route.request.url
        if url == ORIGIN + "/algorithm/index/save" and route.request.method == "POST":
            stats["intercepted"] += 1
            if fault == "save-reject":
                route.fulfill(json=dict(code="10001",status="1"))
                return
            save(route.request.post_data_json)
            if fault == "save-lost":
                route.abort()
                return
            route.fulfill(json=dict(code="00000",status="0",delay=750 if fault=="save-lag" else 0,
                                    stuck=fault=="save-stuck",dialog=fault in ("save-dialog","save-flash"),
                                    flash=fault=="save-flash",badLabel=fault=="save-label"))
            return
        if not (
            url == ORIGIN + EDITOR
            or url == ORIGIN + "/login"
            or url.startswith(ORIGIN + DETAIL)
        ):
            stats["blocked"] += 1
            route.abort()
            return
        stats["intercepted"] += 1
        doc = state.get(
            "saved",
            {
                "code": "# offline placeholder",
                "settings": {
                    "start_date": "",
                    "end_date": "",
                    "capital": "",
                    "frequency": "",
                    "py_version": "3",
                },
            },
        )
        if fault == "editor-drift":
            doc = dict(doc, code="# external edit")
        jobs = state.get("jobs", [])
        if DETAIL in url:
            jobs = [j for j in jobs if url == ORIGIN + DETAIL + j["id"]]
        body = HTML
        if fault == "save-auto":
            body += """<script>
            el("daily_backtest_capital_base_box").addEventListener("input", () => {
              queueMicrotask(()=>fetch("/algorithm/index/save",{method:"POST",body:JSON.stringify(values())}));
            },{once:true});
            </script>"""
        if fault == "account":
            body = body.replace(ACCOUNT, "other")
        if fault == "simulation":
            body = body.replace('data-kind="backtest"', 'data-kind="simulation"')
        if fault == "quota":
            body = body.replace("0.25分钟", "60分钟")
        if fault == "no-quota":
            body = body.replace("免费可用时长", "未知")
        if fault == "fee":
            body = body.replace('data-fee="0"', 'data-fee="1"')
        if fault == "layout":
            body = body.replace('id="startTime"', 'id="changed"')
        data = json.dumps([doc, jobs]).replace("<", "\\u003c")
        route.fulfill(
            content_type="text/html; charset=utf-8",
            body=body + f"<script>restore(...{data})</script>",
        )

    with offline_browser() if browser is None else nullcontext(browser) as browser:
        context = browser.new_context(
            offline=True, service_workers="block", accept_downloads=True
        )
        try:
            context.route("**/*", render)
            page = context.new_page()
            page.set_default_timeout(1800)
            page.expose_function("startFixture", start)
            page.goto(ORIGIN + ("/login" if fault == "login" else EDITOR))
            yield page
        finally:
            context.close()


def attach_download(page, payload):
    page.evaluate(
        """b64=>{
        const bytes=Uint8Array.from(atob(b64), c=>c.charCodeAt(0));
        document.querySelector('#download').href=URL.createObjectURL(new Blob([bytes]));
    }""",
        base64.b64encode(payload).decode(),
    )
