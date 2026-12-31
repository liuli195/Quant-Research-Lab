from __future__ import annotations

import json
import time
import uuid
from contextlib import contextmanager
from urllib.parse import urlsplit

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.sync_api import Frame, Page

from .browser import ensure_authenticated


class ResearchCloudError(RuntimeError):
    """Raised when the authenticated JoinQuant research kernel cannot export data."""


def build_research_export_script(
    backtest_id: str,
    export_path: str,
    *,
    after_times: dict[str, str] | None = None,
    exclusive: bool = False,
) -> str:
    write = """write_file(_path, json.dumps(payload, ensure_ascii=False), append=False)
print("joinquant archive export written: " + _path)"""
    if exclusive:
        write = """import hashlib
_full = os.path.abspath(os.path.join(os.path.expanduser('~'), _path))
if os.path.realpath(_full) != _full:
    raise ValueError("unsafe export")
_raw = json.dumps(payload, ensure_ascii=False).encode("utf8")
with open(_full, "xb") as _f:
    _f.write(_raw)
    _f.flush()
    os.fsync(_f.fileno())
    _s = os.fstat(_f.fileno())
    if _s.st_nlink != 1 or not os.path.samestat(_s, os.lstat(_full)):
        raise ValueError("export identity changed")
    print(json.dumps(dict(path=_path, dev=_s.st_dev, ino=_s.st_ino, size=_s.st_size,
                          ctime=_s.st_ctime_ns, sha256=hashlib.sha256(_raw).hexdigest())))"""
    return f"""
import datetime
import decimal
import json
import math
import os

try:
    import numpy as _np
except Exception:
    _np = None
try:
    import pandas as _pd
except Exception:
    _pd = None

def _jsonable(value):
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return None if math.isnan(value) or math.isinf(value) else value
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat()
    if _np is not None and isinstance(value, _np.generic):
        return _jsonable(value.item())
    if _pd is not None and isinstance(value, (_pd.DataFrame, _pd.Series)):
        return [_jsonable(row) for row in value.reset_index().to_dict(orient="records")]
    if isinstance(value, dict):
        return {{str(key): _jsonable(item) for key, item in value.items()}}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item) for item in value]
    if hasattr(value, "__dict__"):
        return _jsonable(vars(value))
    return str(value)

def _safe(name, call):
    try:
        return _jsonable(call())
    except Exception as error:
        return {{"__error__": str(error), "__source__": name}}

def _incremental(name, value):
    cursor = _after.get(name)
    if not cursor or not isinstance(value, list) or not value:
        return value, "full"
    if not all(isinstance(row, dict) and row.get("time") is not None for row in value):
        return value, "full_no_time_contract"
    return [row for row in value if str(row.get("time")) >= cursor], "after_time_overlap"

_id = {json.dumps(backtest_id, ensure_ascii=False)}
_path = {json.dumps(export_path, ensure_ascii=False)}
_after = {json.dumps(after_times or {}, ensure_ascii=False, sort_keys=True)}
gt = get_backtest(_id)
_values = {{
    "params": _safe("get_params", gt.get_params),
    "status": _safe("get_status", gt.get_status),
    "results": _safe("get_results", gt.get_results),
    "positions": _safe("get_positions", gt.get_positions),
    "orders": _safe("get_orders", gt.get_orders),
    "records": _safe("get_records", gt.get_records),
    "risk": _safe("get_risk", gt.get_risk),
    "period_risks": _safe("get_period_risks", gt.get_period_risks),
    "balances": _safe("get_balances", gt.get_balances),
}}
_modes = {{}}
for _name in ("results", "positions", "orders", "records", "balances"):
    _values[_name], _modes[_name] = _incremental(_name, _values[_name])
payload = {{
    "metadata": {{
        "schema_version": 1,
        "backtest_id": _id,
        "generated_at": datetime.datetime.now().isoformat(),
        "extraction_method": "joinquant_research_get_backtest",
        "incremental_after": _after,
        "transfer_modes": _modes,
    }},
    **_values,
}}
directory = os.path.dirname(_path)
if directory:
    os.makedirs(os.path.join(os.path.expanduser("~"), directory), exist_ok=True)
{write}
""".strip()


def _research_frame(page: Page) -> Frame:
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

    page.goto("https://www.joinquant.com/research", wait_until="domcontentloaded")
    ensure_authenticated(page)
    page.wait_for_selector("iframe#research, iframe[name='research']", timeout=60_000)
    last_path = ""
    for _ in range(120):
        frame = page.frame(name="research")
        if frame is not None:
            last_path = urlsplit(frame.url).path
            if last_path.startswith("/user/") and not last_path.startswith(
                "/hub/user/"
            ):
                try:
                    frame.wait_for_load_state("load", timeout=60_000)
                    frame.wait_for_function(
                        '''() => document.readyState === "complete"
                        && typeof require === "function"
                        && typeof requirejs === "function"''',
                        timeout=60_000,
                    )
                except PlaywrightTimeoutError as error:
                    raise ResearchCloudError(
                        f"research runtime did not become ready: {last_path}"
                    ) from error
                return frame
        page.wait_for_timeout(500)
    raise ResearchCloudError(
        f"research workspace did not load: {last_path or 'unknown'}"
    )


_EXECUTE_JS = r"""
async ({ code, lifecycle, owned, timeout = 240000, deadline }) => {
  const expired = () => deadline !== undefined && Date.now() >= deadline;
  const unsent = {ok:false, unsent:true, error:"research execution timeout"};
  if (expired()) return unsent;
  const match = location.pathname.match(/^\/user\/[^/]+\//);
  if (!match) return {ok: false, error: `unexpected workspace path: ${location.pathname}`};
  const base = match[0];
  const ajax = (url, options = {}) => new Promise((resolve, reject) => {
    require(["base/js/utils"], utils => {
      if (expired()) return reject(unsent);
      utils.ajax(url, options)
        .done((data, _status, response) => resolve({data, status: response.status}))
        .fail(response => reject(new Error(`${response.status} ${url}`)));
    }, reject);
  });
  const api = async (path, options = {}) => {
    const response = await ajax(`${base}api/${path}`, {
      type: options.method || "GET",
      data: options.body,
      contentType: options.body ? "application/json" : undefined,
      processData: false,
    });
    return response.status === 204 ? null : response.data;
  };
  const session = (crypto.randomUUID && crypto.randomUUID()) || `archive-${Date.now()}`;
  let kernel;
  try {
    if (lifecycle === "absent") {
      const response = await ajax(base+"api/kernels", {type:"GET", cache:false});
      return {ok:response.status===200 && Array.isArray(response.data) &&
        response.data.every(k=>k && typeof k.id==="string" && k.id && k.id!==owned)};
    }
    if (lifecycle === "stop") {
      const closed = await ajax(base+"api/kernels/"+encodeURIComponent(owned), {type:"DELETE"});
      return {ok:closed.status===204, status:closed.status};
    }
    kernel = lifecycle === "use" ? {id:owned} :
      await api("kernels", {method: "POST", body: JSON.stringify({name: "python3"})});
    if (lifecycle === "start") return {ok:true,kernel:kernel.id};
    const messageId = session + "-" + Date.now();
    const protocol = location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${protocol}//${location.host}${base}api/kernels/${kernel.id}/channels?session_id=${encodeURIComponent(session)}`;
    const result = await new Promise((resolve, reject) => {
      if (expired()) return reject(unsent);
      const ws = new WebSocket(url);
      let reply = null, idle = false, stdout = "", stderr = "";
      const end = Math.min(deadline ?? Infinity, Date.now() + timeout);
      const expire = () => {
        clearTimeout(timer);
        ws.onopen = ws.onmessage = ws.onerror = null;
        ws.close();
        reject(new Error("research execution timeout"));
      };
      const timer = setTimeout(expire, Math.max(0,end-Date.now()));
      const finish = () => {
        if (!reply || !idle) return;
        clearTimeout(timer); ws.close(); resolve({reply, stdout, stderr});
      };
      ws.onerror = () => {
        clearTimeout(timer);
        ws.onopen = null;
        ws.close();
        reject(new Error("research websocket error"));
      };
      ws.onopen = () => {
        const payload = JSON.stringify({
          header: {msg_id: messageId, username: "archive", session,
            date: new Date().toISOString(), msg_type: "execute_request", version: "5.3"},
          parent_header: {}, metadata: {}, channel: "shell", buffers: [],
          content: {code, silent: false, store_history: false, user_expressions: {},
            allow_stdin: false, stop_on_error: true},
        });
        if (Date.now() >= end) return expire();
        ws.send(payload);
      };
      ws.onmessage = event => {
        let message; try { message = JSON.parse(event.data); } catch (_) { return; }
        if (lifecycle && message.parent_header?.msg_id !== messageId) return;
        const type = message.header && message.header.msg_type;
        const content = message.content || {};
        if (type === "stream") {
          if (content.name === "stderr") stderr += content.text || "";
          else stdout += content.text || "";
        }
        if (type === "error") stderr += `${content.ename || "Error"}: ${content.evalue || ""}`;
        if (message.channel === "shell" && type === "execute_reply") reply = content;
        if (type === "status" && content.execution_state === "idle") idle = true;
        finish();
      };
    });
    if (!result.reply || result.reply.status !== "ok") {
      return {ok: false, error: result.stderr || "research execute failed", stdout: result.stdout};
    }
    return {ok: true, stdout: result.stdout, stderr: result.stderr};
  } catch (error) {
    if (error === unsent) return unsent;
    return {ok: false, error: error && error.message ? error.message : String(error)};
  } finally {
    if (!lifecycle && kernel && kernel.id) { try { await api(`kernels/${kernel.id}`, {method: "DELETE"}); } catch (_) {} }
  }
}
"""


_FILE_JS = r"""
async ({ path, remove }) => {
  const match = location.pathname.match(/^\/user\/[^/]+\//);
  if (!match) return {ok: false, error: `unexpected workspace path: ${location.pathname}`};
  const base = match[0];
  const encoded = String(path).split("/").map(encodeURIComponent).join("/");
  const ajax = (url, options = {}) => new Promise((resolve, reject) => {
    require(["base/js/utils"], utils => {
      utils.ajax(url, options).done(resolve).fail(response => {
        reject(Object.assign(new Error(`${response.status} ${url}`), {status:response.status, detail:response.responseJSON && response.responseJSON.message}));
      });
    }, reject);
  });
  let data;
  try {
    data = await ajax(`${base}api/contents/${encoded}?content=1&type=file`, {cache: false});
  } catch (error) {
    return {ok: false, status:error && error.status, message:error && error.detail, error: error && error.message ? error.message : String(error)};
  }
  if (data.format !== "text" || typeof data.content !== "string") {
    return {ok: false, error: `unexpected file format: ${data.format}`};
  }
  if (remove) {
    await ajax(`${base}api/contents/${encoded}`, {type: "DELETE"});
  }
  return {ok: true, content: data.content};
}
"""


class ResearchFileMissing(ResearchCloudError):
    """Only the file service's explicit missing-file response."""


def _read_research_file(frame: Frame, path: str, *, remove: bool) -> str:
    result = frame.evaluate(_FILE_JS, {"path": path, "remove": remove})
    if not result.get("ok"):
        if result.get("status")==404 and result.get("message")=="No such file or directory: "+path:
            raise ResearchFileMissing("file missing")
        raise ResearchCloudError(
            str(result.get("error") or "research file read failed")
        )
    return str(result["content"])


def workspace(frame):
    parts=urlsplit(frame.url).path.split("/")
    if len(parts)<4 or parts[1]!="user" or not parts[2]:
        raise ResearchCloudError("unknown workspace")
    return parts[2]


def confirm_shutdown(frame, marker):
    from . import fixed
    identity = fixed.fingerprint(frame.url)
    if marker and marker.exists():
        prior = fixed.read(marker)
        if prior["owned"] is not None:
            if (prior["workspace"]!=identity or not prior["owned"]
                    or not frame.evaluate(_EXECUTE_JS,dict(lifecycle="absent",owned=prior["owned"])).get("ok")):
                raise ResearchCloudError("previous private kernel shutdown unconfirmed")
            fixed.atomic_save(marker,dict(workspace=identity,owned=None))


@contextmanager
def research_session(frame, marker=None, *, remaining=None):
    """Own only the new kernel returned by this frame. Never attach to a listed one."""
    from . import fixed
    origin = frame.url
    identity = fixed.fingerprint(origin)
    confirm_shutdown(frame, marker)
    budget = dict(deadline=int((time.time()+remaining())*1000)) if remaining else {}
    if marker:
        # No trustworthy identifier if the start response itself is lost.
        fixed.atomic_save(marker,dict(workspace=identity,owned=""))
    try:
        if remaining:
            remaining()
    except Exception:
        if marker:
            fixed.atomic_save(marker,dict(workspace=identity,owned=None))
        raise
    started = frame.evaluate(_EXECUTE_JS, dict(lifecycle="start", **budget))
    if started.get("unsent") is True and not started.get("kernel") and not started.get("ok"):
        if marker:
            fixed.atomic_save(marker,dict(workspace=identity,owned=None))
        raise TimeoutError("research start deadline reached")
    owned = started.get("kernel")
    if not started.get("ok") or not isinstance(owned,str) or not owned.replace("-","").isalnum():
        raise ResearchCloudError("research start unconfirmed")

    def call(action, code=None):
        if frame.url != origin:
            raise ResearchCloudError("workspace changed, check owned kernel")
        options = {}
        if action=="use" and remaining:
            options.update(budget,timeout=max(1,int(remaining()*1000)))
        result = frame.evaluate(_EXECUTE_JS, dict(lifecycle=action,owned=owned,code=code,**options))
        if result.get("error")=="research execution timeout":
            raise ResearchCloudError("research execution timeout")
        if not result.get("ok") or (action=="stop" and result.get("status")!=204):
            raise ResearchCloudError("research "+action+" unconfirmed")
        return result.get("stdout")

    try:
        if marker:
            fixed.atomic_save(marker,dict(workspace=identity,owned=owned))
        yield lambda code: call("use",code)
    finally:
        call("stop")
        if marker:
            fixed.atomic_save(marker,dict(workspace=identity,owned=None))


def fetch_research_backtest(
    page: Page,
    backtest_id: str,
    *,
    attribution_path: str = "",
    after_times: dict[str, str] | None = None,
    retain_export: bool = False,
    recover=None,
    research=None,
) -> dict[str, object]:
    export_path = f"jq_auto_exports/archive_sync_{uuid.uuid4().hex}.json"
    code = build_research_export_script(
        backtest_id, export_path, after_times=after_times, exclusive=retain_export)
    if research:
        frame, request = research
        execution = dict(ok=True, stdout=request(code))
    else:
        frame = _research_frame(page)
        execution = frame.evaluate(_EXECUTE_JS, {"code":code})
    if not execution.get("ok"):
        raise ResearchCloudError(
            str(execution.get("error") or "research execution failed")
        )
    raw_text = _read_research_file(frame, export_path, remove=not retain_export)
    try:
        bundle = json.loads(raw_text)
    except json.JSONDecodeError as error:
        raise ResearchCloudError("research export is invalid JSON") from error
    if not isinstance(bundle, dict):
        raise ResearchCloudError("research export root is not an object")
    if retain_export:
        from . import backup, fixed
        owner = json.loads(execution["stdout"].splitlines()[-1])
        raw = raw_text.encode()
        if (owner["path"] != export_path or not owner["ino"]
                or owner["size"] != len(raw) or owner["sha256"] != backup.digest(raw)
                or bundle["metadata"]["backtest_id"] != backtest_id):
            raise ResearchCloudError("export changed")
        owner.update(space=fixed.fingerprint(workspace(frame)))
    attribution = b""
    if attribution_path:
        try:
            attribution = _read_research_file(frame, attribution_path, remove=False).encode("utf-8")
        except ResearchFileMissing:
            if not recover:
                raise
            attribution = recover(workspace(frame),None)
        else:
            if recover:
                attribution = recover(workspace(frame),attribution)
    return {
        "bundle": bundle,
        "raw": raw_text.encode("utf-8"),
        "attribution": attribution,
        "execution": execution,
        **({"export_path":export_path, "export_owner":owner} if retain_export else {}),
    }
