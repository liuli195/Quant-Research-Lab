"""Validate an explicitly declared migration, never infer ownership from filenames alone."""

import ast
import hashlib
import json
import math
from datetime import date
import re
from pathlib import Path, PurePosixPath

# Direct edits may leave only the original backtest in the history list.
# Accept only the two exact reviewed sources, still bound to the live page and log.
DIRECT_EDITS = {
    "40b81dff6c0c6c148c18b8f4a6d4c58146a3d8fc95dc1a76900c57bf2e81dfd0": "2026-12-24",
    "dd5af9fd301d3792e3a2eefb3f6d225e4082f2afa53bb0a5934a33ef67a91dd0": "2026-12-24",
}


NATIVE_VERSIONS = ("M09/3", "M09/4", "M09/5", "cash/1")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def declaration(code):
    if "JQ_LOG_RELEASE" not in code:
        return None
    tree = ast.parse(code)
    meta = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id.startswith("JQ_"):
                    if target.id in meta:
                        raise ValueError("ambiguous audit declaration")
                    meta[target.id] = node.value.value
    if not any(
        isinstance(node, ast.Import)
        and any(
            a.asname == "jq_logger" and a.name in ("JQAuditLog", "JQAuditProbe_93a5f6b")
            for a in node.names
        )
        for node in ast.walk(tree)
    ):
        raise ValueError("missing shared audit import")
    if not re.fullmatch(
        "[0-9a-f]{64}", str(meta.get("JQ_LIBRARY_SHA", ""))
    ) or not meta.get("JQ_LOG_RELEASE"):
        raise ValueError("invalid shared library declaration")
    return meta


def bind(writer, history, current, start, owner):
    meta = declaration(current)
    if not meta:
        if any(declaration(str(v.get("code", ""))) for v in history):
            raise ValueError("shared writer removed without a verified transition")
        return writer
    if (
        not owner
        or meta.get("JQ_LIVE_OWNER") != owner
        or start[:10] != meta.get("JQ_ORIGINAL_START")
        or "import JQAuditLog as jq_logger" not in current
    ):
        raise ValueError("unbound live audit upgrade")
    if meta.get("JQ_NATIVE_AUDIT") in NATIVE_VERSIONS:
        path = meta.get("JQ_LIVE_LOG","")
        if (not re.fullmatch(r"jq93[a-zA-Z0-9]+\.jsonl",path) or "UNSET" in path
                or path==writer["path"] or writer.get("shared")!=meta
                or any(declaration(str(v.get("code","")))!=meta for v in history)):
            raise ValueError("unbound native simulation")
        native = dict(meta,JQ_FIXED_ROWS=0)
        return dict(writer,path=path,changed=start[:10],owner=owner,shared=native,
                    evidence=dict(writer["evidence"],token=PurePosixPath(path).stem))
    versions = [v for v in history if declaration(str(v.get("code", ""))) == meta]
    if versions:
        changed = min(str(v["add_time"]) for v in versions)[:10]
    else:
        normalized = current.replace("\r\n", "\n").rstrip("\n")
        changed = DIRECT_EDITS.get(sha(normalized.encode()))
    if not changed:
        raise ValueError("audit upgrade missing from simulation history")
    path = meta.get("JQ_LIVE_LOG", "")
    token = PurePosixPath(path).stem
    if (
        not re.fullmatch(r"jq_upgrade_93a5f6b/[\w-]+\.jsonl", path)
        or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", changed)
        or changed < start[:10]
        or path == meta.get("JQ_AUTO_AUDIT_PATH")
        or meta.get("JQ_OLD_LOG") != writer["path"]
    ):
        raise ValueError("invalid audit transition")
    if writer["writer_present"]:
        if not meta.get("JQ_FIXED_ROWS") or writer["evidence"]["token"] != token:
            raise ValueError("migration lost original identity")
    elif meta.get("JQ_FIXED_ROWS") != 0 or token != "dynamic_20260519_93a5f6b":
        raise ValueError("invalid first activation")
    return {
        "writer_present": True,
        "path": path,
        "evidence": dict(writer["evidence"], token=token),
        "shared": meta,
        "changed": changed,
        "owner": owner,
    }


def check_rows(raw, writer, start, *, partial_compile=False):
    meta = writer.get("shared")
    if not meta:
        return start
    lines = raw.splitlines(keepends=True)
    live = "changed" in writer
    n = meta["JQ_FIXED_ROWS"] if live else 0
    if type(n) is not int or n < 0 or not lines or len(lines) <= n:
        raise ValueError("missing shared log records")
    if n:
        prefix = b"".join(lines[:n])
        if len(prefix) != meta["JQ_FIXED_BYTES"] or sha(prefix) != meta["JQ_FIXED_SHA"]:
            raise ValueError("migrated prefix changed")
    compile_path = meta.get("JQ_COMPILE_LOG")
    compiling = not live and compile_path and writer["path"] == compile_path
    for i, line in enumerate(lines[n:]):
        row = json.loads(line)
        if compiling and isinstance(row,dict):
            token = compile_path[:-6]
            if row.get("audit_token") != token or row.get("token",token) != token:
                raise ValueError("compile log identity mismatch")
        if (
            not isinstance(row, dict)
            or row.get("library_sha256") != meta["JQ_LIBRARY_SHA"]
            or row.get("log_release") != meta["JQ_LOG_RELEASE"]
        ):
            raise ValueError("log release mismatch")
        if live and i == 0:
            day = str(row.get("current_dt", ""))[:10]
            if (
                not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day)
                or day < writer["changed"]
                or day < start[:10]
            ):
                raise ValueError("log predates upgrade")
            if not n:
                if (
                    row.get("log_activation") is not True
                    or row.get("event") != "run_start"
                ):
                    raise ValueError("missing first activation")
                start = day
    if partial_compile and (not compiling
                            or any(json.loads(line).get("event")=="run_end" for line in lines)):
        raise ValueError("invalid partial compile")
    if not live and meta.get("JQ_COMPILE_LOG"):
        expected = "simple_backtest" if writer["path"] == meta["JQ_COMPILE_LOG"] else "full_backtest"
        boundaries = lines[:1] if partial_compile else (lines[0], lines[-1])
        if any(json.loads(line).get("run_type") != expected for line in boundaries):
            raise ValueError("wrong execution type")
    if meta.get("JQ_NATIVE_AUDIT") in NATIVE_VERSIONS:
        if json.loads(lines[0]).get("schema") != meta["JQ_NATIVE_AUDIT"]:
            raise ValueError("wrong native audit version")
        if live and json.loads(lines[0]).get("owner")!=writer.get("owner"):
            raise ValueError("simulation identity mismatch")
        if partial_compile and len(lines)==1:
            # Failure before the first daily batch has no ledger to reconstruct.
            if json.loads(lines[0]).get("event") != "run_start":
                raise ValueError("missing compile start")
            return start
        try:
            restore_daily(raw, active=live or partial_compile)
        except (TypeError, KeyError, IndexError, ZeroDivisionError) as exc:
            raise ValueError("invalid strategy data") from exc
    return start


def stage_library(root, code, writer):
    meta = writer.get("shared")
    if not meta:
        return []
    from scripts.project_paths import project_root
    data = (
        project_root() / "joinquant/libraries/JQAuditLog.py"
    ).read_bytes()
    if sha(data) != meta["JQ_LIBRARY_SHA"]:
        raise ValueError("unavailable declared library revision")
    rel = "libraries/" + sha(data) + ".py"
    dest = root / rel
    dest.parent.mkdir(exist_ok=True)
    dest.write_bytes(data)
    code["audit_library"] = {
        "path": rel,
        "sha256": sha(data),
        "version": meta["JQ_LOG_RELEASE"],
        "owner": writer.get("owner", ""),
    }
    return [dest]


def replay(raw, writer, start, end, final_balance=None):
    """Restore strategy facts, keeping the platform's four original tables separate."""
    from .archive import validate_attribution
    token = writer["evidence"]["token"]
    check_rows(raw, writer, start)
    validate_attribution(raw.splitlines(), "done", True, expected_token=token,
                         expected_path=writer["path"], expected_start=start,
                         expected_end=end, expected_final_balance=final_balance)
    return restore_daily(raw)


def checked_rates(account, day, start):
    days = (date.fromisoformat(day)-date.fromisoformat(start)).days+1
    gross, net = account["protection_value"], account["performance_value"]
    before = gross**(365/days)-1 if days>=365 else None
    after = net**(365/days)-1 if days>=365 else None
    fields = dict(gross_value=gross,performance_value=net,gross_annualized=before,
                  net_annualized=after,annualized_gap_pp=100*(before-after) if days>=365 else None)
    for key,target in fields.items():
        actual = account.get(key)
        if key not in account or (actual is not None if target is None else
                type(actual) not in (int,float) or not math.isfinite(actual) or
                not math.isclose(actual,target,rel_tol=1e-12,abs_tol=1e-12)):
            raise ValueError("invalid total performance: "+key)
    return {key:account[key] for key in fields}


def restore_daily(raw, active=False):
    # The command and research modules import this file under two package names.
    from scripts.joinquant_sync.run_cache import restore
    return restore(raw, active, _restore_daily)


def _restore_daily(raw, active=False):
    rows = [json.loads(x) for x in raw.splitlines()]
    first, last = rows[0], rows[-1]
    running = active and last["event"] != "run_end"
    if first.get("schema") not in NATIVE_VERSIONS or (not running and last["event"] != "run_end") or not raw.endswith(b"\n"):
        raise ValueError("incomplete daily log")
    if first["schema"] == "cash/1":
        from .cash_log import restore
        return restore(rows, running)
    cfg = json.loads(first["config_json"])
    codes = cfg["universe"]
    initial = cfg["parameters"]["Own"]
    events, results, balances, positions, orders = [], [], [], [], []
    opened, stamp = None, ""
    prepared = False
    waiting = ""
    previous_nav = net = 1.
    previous_interest = [0., 0.]
    identity = dict(schema=first["schema"], return_basis=(
        "own_equity" if first["schema"] == "M09/3" else "total_after_interest"))
    for batch in rows[1:] if running else rows[1:-1]:
        if batch["event"] != "day" or not batch["data"].endswith("\n"):
            raise ValueError("missing daily batch")
        for line in batch["data"].splitlines():
            item = json.loads(line)
            day = item["simulated"][:10]
            if (item["sequence"] != len(events) or item["simulated"] < stamp
                    or batch["current_dt"][:10] != day or item["version"] != first["schema"]):
                raise ValueError("invalid business sequence or date")
            stamp = item["simulated"]
            events.append(item)
            event, body = item["event"], item["payload"]
            if not prepared:
                if day <= waiting:
                    raise ValueError("duplicate preparation day")
                if event == "calendar_wait" and body.get("calendar"):
                    waiting = day
                    continue
                if event != "prepare":
                    raise ValueError("missing prepare")
                prepared = True
                continue
            if event=="pending_equity" and opened==day and body.get("reason"):
                continue
            if event == "notice":
                continue
            if event == "open" and opened is None and len(events)>1:
                opened = day
                continue
            if event != "close" or opened != day or body["day"] != day:
                raise ValueError("missing opening or closing record")
            if results and day <= results[-1]["time"]:
                raise ValueError("duplicate or unordered close")
            opened = None
            account = body["account"]
            amounts = [account[k] for k in ("assets", "equity", "debt", "pending")] + account["cash"]
            if (any(type(v) not in (float,int) or not math.isfinite(v) for v in amounts)
                    or account["assets"] <= 0 or account["equity"] <= 0 or account["debt"] < 0
                    or account["pending"] < 0 or min(account["cash"]) < -.005):
                raise ValueError("invalid settlement amount")
            cash = sum(account["cash"])
            marked = cash + account["pending"]
            for owner, quantities in enumerate(account["positions"]):
                for code, qty, quote in zip(codes, quantities, body["quotes"], strict=True):
                    if qty:
                        marked += qty*quote[2]
                        positions.append(dict(time=day, security=code, pindex=owner,
                                              amount=qty, price=quote[2], side="long"))
            if not math.isfinite(marked) or abs(marked-account["assets"])>.01:
                raise ValueError("position value mismatch")
            if first["schema"] == "M09/3":
                net = account["equity"]/initial
            else:
                required = ("opening_assets", "protection_value", "performance_value", "interest")
                if not all(key in account for key in required) or len(account["interest"]) != 2:
                    raise ValueError("missing performance evidence")
                opening = account["opening_assets"]
                nav = account["protection_value"]
                if any(not math.isfinite(v) or v < prior
                       for v, prior in zip(account["interest"], previous_interest, strict=True)):
                    raise ValueError("invalid cumulative interest")
                cost = sum(account["interest"]) - sum(previous_interest)
                if not (math.isfinite(opening) and 0 <= cost < opening and nav > 0):
                    raise ValueError("invalid performance inputs")
                expected = net * (nav / previous_nav) * (1 - cost / opening)
                net = account["performance_value"]
                if not (math.isfinite(net) and net > 0 and math.isclose(net, expected, rel_tol=1e-12)):
                    raise ValueError("performance value mismatch")
                previous_nav, previous_interest = nav, account["interest"]
            fields = {}
            if first["schema"]=="M09/5":
                fields = checked_rates(account,day,results[0]["time"] if results else day)
            elif any(k in account for k in ("gross_value","gross_annualized","net_annualized","annualized_gap_pp")):
                raise ValueError("mixed performance versions")
            results.append(dict(time=day, returns=net-1, **fields, **identity))
            balances.append(dict(time=day,total_value=account["assets"],net_value=net,
                                 equity=account["equity"],cash=cash,debt=account["debt"], **fields, **identity))
            fills = iter(body["orders"])
            for (leg, oid), outcome in zip(body["requests"],body["outcomes"],strict=True):
                size = outcome["filled"]
                fill = next(fills,None) if size else dict(qty=0,amount=0,fee=0,price=None)
                if (not fill or oid != outcome["order_id"] or abs(leg["qty"]) != outcome["requested"]
                        or abs(fill["qty"]) != size or size > outcome["requested"]
                        or size and (fill["qty"]*leg["qty"] <= 0
                                     or any(type(fill[k]) not in (float,int) or not math.isfinite(fill[k])
                                            or fill[k]<0 for k in ("price","fee","amount"))
                                     or fill["price"]<=0 or abs(fill["amount"]-size*fill["price"])>.005)
                        or size and any(fill[k]!=leg[k] for k in ("owner","symbol","method"))):
                    raise ValueError("order mismatch")
                orders.append(dict(fill,**outcome,time=day,pindex=leg["owner"],security=leg["symbol"],
                                   method=leg["method"],planned=leg))
            if next(fills,None) is not None:
                raise ValueError("unexpected fill")
    if not events or not (prepared or waiting):
        raise ValueError("missing prepare")
    if not running and (opened or len(events)!=last["event_count"]
            or [x["time"] for x in results] != last["days"]
            or last["days"] != sorted(set(last["days"]))):
        raise ValueError("incomplete daily coverage")
    return dict(results=results,balances=balances,positions=positions,orders=orders,events=events)
