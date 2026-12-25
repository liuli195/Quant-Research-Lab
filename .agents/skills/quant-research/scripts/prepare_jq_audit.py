"""Build offline, reviewable candidates. Never upload, edit a live strategy or overwrite a log."""

import argparse
import ast
import difflib
import hashlib
import json
from pathlib import Path
import re

if __package__:
    from .project_paths import project_root
else:
    from project_paths import project_root

ROOT = project_root()
LIBRARY = ROOT / "joinquant/libraries/JQAuditLog.py"
SOURCES = {
    "001": "c28f74bc9b82ba5626fadb3b4db5c189b18ea821377812207bceb28e882dd403",
    "002": "28a2b167d93f06a4c923e269ed518fb312072ef5ff40d10aad1c4d527eb9163a",
}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def repair(raw):
    """Only the sequence digits change. Accept this incident and a contiguous continuation."""
    if not raw.endswith(b"\n"):
        raise ValueError("incomplete last line")
    lines = raw.splitlines(keepends=True)
    rows = [json.loads(line) for line in lines]
    seqs = [row["seq"] for row in rows]
    expected = [*range(1, 78), 77, *range(78, 86), 84, 85, *range(86, len(rows) - 2)]
    if (
        len(rows) < 176
        or seqs != expected
        or any(type(v) is not int for v in seqs)
        or rows[0]["event"] != "run_start"
        or rows[0]["current_dt"][:10] != "2026-05-19"
        or len({r["audit_token"] for r in rows}) != 1
        or any(r["event"] in ("run_start", "run_end") for r in rows[1:])
        or rows[76] != rows[77]
        or rows[84:86] != rows[86:88]
    ):
        raise ValueError("unexpected historical log")
    fixed = []
    for i, (line, row) in enumerate(zip(lines, rows), 1):
        new, n = re.subn(rb'("seq"\s*:\s*)\d+', lambda m: m[1] + str(i).encode(), line)
        if n != 1 or json.loads(new) != dict(row, seq=i):
            raise ValueError("ambiguous sequence")
        fixed.append(new)
    return b"".join(fixed)


def one(s, old, new):
    if s.count(old) != 1:
        raise ValueError("strategy source changed: " + old[:38])
    return s.replace(old, new)


def replace_block(s, start, end, value):
    a = s.index(start)
    b = s.index(end, a + len(start))
    return s[:a] + value + s[b:]


BRIDGE = """
try:
    import JQAuditLog as jq_logger
    if hasattr(log, "info"):
        log.info("公共日志加载版本 %s" % jq_logger.VERSION)
except Exception as exc:
    jq_logger = None
    log.error("公共日志加载失败，保留交易流程：%s" % exc)


def audit_event(event, context=None, **payload):
    live = context.run_params.type == "sim_trade"
    try:
        if jq_logger is None or jq_logger.VERSION != JQ_LOG_RELEASE:
            raise ValueError("日志工具缺失或版本不符")
        path = JQ_LIVE_LOG if live else JQ_AUTO_AUDIT_PATH
        token = path.split("/")[-1][:-6]
        if live and str(context.run_params.start_date)[:10] != JQ_ORIGINAL_START:
            raise ValueError("模拟交易开始时间不符")
        known = getattr(g, "jq_log_count", 0)
        if live and JQ_OLD_LOG:
            if g.audit_path != JQ_OLD_LOG or g.audit_token != token:
                raise ValueError("历史日志归属不符")
            if not known:
                import hashlib
                if hashlib.sha256(read_file(JQ_OLD_LOG)).hexdigest() != JQ_OLD_SHA:
                    raise ValueError("切换前旧日志已变化")
                raw = read_file(path)
                if hashlib.sha256(raw[:JQ_FIXED_BYTES]).hexdigest() != JQ_FIXED_SHA:
                    raise ValueError("迁移副本不匹配")
                known = max(JQ_FIXED_ROWS, getattr(g, "audit_seq", 0))
        fields = dict(payload, current_dt=context.current_dt.isoformat(),
                      previous_date=str(context.previous_date), log_release=JQ_LOG_RELEASE,
                      library_sha256=JQ_LIBRARY_SHA)
        if live and not JQ_OLD_LOG and not known:
            existing = jq_logger.inspect_log(read_file(path), token)[0]
            if not existing:
                existing = jq_logger.append_event(
                    read_file, write_file, path, token, 0, "run_start",
                    dict(current_dt=fields["current_dt"], log_release=JQ_LOG_RELEASE,
                         library_sha256=JQ_LIBRARY_SHA, log_activation=True))
            known = existing
        if live and event in ("log_upgrade", "scheduled_check"):
            fields.update(pending_count=len(getattr(g, "pending_rebalances", []) or []),
                          cash_adjusted=getattr(g, "CashAdjustment20260710_700000Done", None),
                          timing=getattr(g, "ExecutionTimingMode", None),
                          saved_count=known)
        elif live:
            fields["execution_start_seq"] = getattr(g, "jq_execution_start", None)
        g.jq_log_count = jq_logger.append_event(
            read_file, write_file, path, token, known, event, _audit_jsonable(fields), live)
        if live and event in ("log_upgrade", "scheduled_check"):
            g.jq_execution_start = g.jq_log_count
    except Exception as exc:
        if not live:
            raise
        g.jq_log_failed = True
        log.error("交易日志异常，需核查记录：%s" % exc)


def after_code_changed(context):
    if context.run_params.type == "sim_trade":
        audit_event("log_upgrade", context)


"""


def dynamic(s):
    s = one(
        s,
        "    set_parameter(context)\n",
        "    set_parameter(context)\n    audit_event('run_start', context)\n",
    )
    s = one(
        s,
        "    deviation = np.sum(np.abs(raw_weights - current_weights))",
        """    deviation = np.sum(np.abs(raw_weights - current_weights))
    audit_event("rebalance_signals", context, raw_weights=raw_weights,
                current_weights=current_weights, deviation=deviation,
                factor_scores=factor_scores, threshold=g.rebalance_threshold)""",
    )
    for msg, reason in [
        ("部分 ETF 无价格数据", "missing_prices"),
        ("有效数据不足", "short_history"),
        ("偏离度 %.4f <=", "within_threshold"),
    ]:
        pos = s.index(msg)
        i = s.index("        return", pos)
        s = s[:i] + f'        audit_event("skip", context, reason="{reason}")\n' + s[i:]
    s = one(
        s,
        "        order = order_target_value(etf, target_value)",
        """        order = order_target_value(etf, target_value)
        audit_event("rebalance_order", context, etf=etf, target_value=target_value,
                    target_weight=final_weights[i], order=order,
                    action="order_failed" if order is None else "order_sent")""",
    )
    return (
        s
        + """
def on_strategy_end(context):
    audit_event("run_end", context, total_value=context.portfolio.total_value,
                cash=context.portfolio.cash)
"""
    )


def build(source, kind, test_id, live_log, history=b"", probe=False, control=False):
    source = source.replace(b"\r\n", b"\n")
    if digest(source) != SOURCES[kind]:
        raise ValueError("use reviewed live source bytes")
    if not re.fullmatch(r"jq93[a-zA-Z0-9]+", test_id):
        raise ValueError("isolated test identity required")
    s = source.decode()
    if probe:
        s = replace_block(
            s, "try:\n    import FeishuRelayTools", '"""', "FeishuRelayTools = None\n"
        )
        s = s.replace("FeishuRelayTools", "notice_disabled")
    elif control:
        raise ValueError("control is backtest-only")
    if kind == "001":
        s = replace_block(s, "def after_code_changed(", "def on_strategy_end(", "")
        s = replace_block(
            s,
            "JQ_AUTO_AUDIT_TOKEN =",
            "PARAM_DEFAULTS =",
            f'JQ_AUTO_AUDIT_TOKEN = "{test_id}"\nJQ_AUTO_AUDIT_DIR = "."\n',
        )
        s = one(
            s,
            'g.audit_path = "%s/%s.jsonl" % (JQ_AUTO_AUDIT_DIR, g.audit_token)',
            'g.audit_path = JQ_AUTO_AUDIT_TOKEN + ".jsonl"',
        )
    if control:
        return s
    fixed = repair(history) if history else b""
    if not re.fullmatch(r"[\w-]+/[\w-]+\.jsonl", live_log):
        raise ValueError("invalid live path")
    old = ""
    if kind == "001":
        token = json.loads(history.splitlines()[0])["audit_token"]
        old = "jq_auto_audit/" + token + ".jsonl"
        if live_log == old or Path(live_log).stem != token:
            raise ValueError("log identity mismatch")
        s = replace_block(s, "def audit_event(", "def _copy_runtime_default(", "")
        s = one(s, '    write_file(g.audit_path, "", append=False)\n', "")
    else:
        s = dynamic(s)
        s += SERIALIZER
    scheduled = (
        ("prepare_weekend_close_rebalance", "execute_weekend_close_rebalance")
        if kind == "001" else ("daily_check",)
    )
    for name in scheduled:
        signature = f"def {name}(context):\n"
        s = one(s, signature, signature + '    if context.run_params.type == "sim_trade":\n'
                + f'        audit_event("scheduled_check", context, task="{name}")\n')
    constants = {
        "JQ_AUTO_AUDIT_PATH": test_id + ".jsonl",
        "JQ_LIVE_OWNER": owner(kind),
        "JQ_LIVE_LOG": live_log,
        "JQ_OLD_LOG": old,
        "JQ_ORIGINAL_START": "2026-05-19",
        "JQ_OLD_SHA": digest(history),
        "JQ_FIXED_SHA": digest(fixed),
        "JQ_FIXED_BYTES": len(fixed),
        "JQ_FIXED_ROWS": len(fixed.splitlines()),
        "JQ_LOG_RELEASE": "2.0.0",
        "JQ_LIBRARY_SHA": digest(LIBRARY.read_bytes()),
    }
    bridge = (
        BRIDGE.replace("import JQAuditLog as", "import JQAuditProbe_93a5f6b as")
        if probe
        else BRIDGE
    )
    s += (
        "\n"
        + "\n".join(k + " = " + repr(v) for k, v in constants.items())
        + "\n"
        + bridge
    )
    ast.parse(s)
    return s


SERIALIZER = """
def _audit_jsonable(v):
    if isinstance(v, dict):
        return {str(k): _audit_jsonable(x) for k,x in v.items()}
    if isinstance(v, (list,tuple,np.ndarray)):
        return [_audit_jsonable(x) for x in v]
    if isinstance(v, np.generic):
        return v.item()
    if v is None or isinstance(v,(str,int,float,bool)):
        return v
    return str(v)
"""


def owner(kind):
    index = (
        ROOT
        / "joinquant"
        / "strategies"
        / ("strategy-" + kind)
        / "simulations"
        / "index.json"
    )
    (obj,) = [
        o
        for o in json.loads(index.read_bytes())["objects"]
        if o["local_id"] == "simulation-001"
    ]
    return digest(obj["page_space_id"].encode())


def prepare(d, suffix):
    if not re.fullmatch("[a-z0-9]+", suffix):
        raise ValueError("invalid suffix")
    raw = (d / "historical.jsonl").read_bytes()
    fixed = repair(raw)
    with (d / ("fixed" + suffix + ".jsonl")).open("xb") as target:
        target.write(fixed)
    for kind in SOURCES:
        src = (d / ("strategy-" + kind + ".py")).read_bytes()
        token = (
            json.loads(raw.splitlines()[0])["audit_token"]
            if kind == "001"
            else "dynamic_20260519_93a5f6b"
        )
        live = "jq_upgrade_93a5f6b/" + token + ".jsonl"
        for mode in ("control", "candidate", "review"):
            label = "jq93" + kind + mode + suffix
            s = build(
                src,
                kind,
                label,
                live,
                raw if kind == "001" else b"",
                mode != "review",
                mode == "control",
            )
            with (d / (label + ".py")).open("x", encoding="utf8", newline="\n") as f:
                f.write(s)
            if mode == "review":
                delta = difflib.unified_diff(
                    src.decode().replace("\r\n", "\n").splitlines(True),
                    s.splitlines(True),
                    "online",
                    "review",
                )
                with (d / (label + ".diff")).open(
                    "x", encoding="utf8", newline="\n"
                ) as f:
                    f.write("".join(delta))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("suffix")
    args = parser.parse_args()
    prepare(args.directory, args.suffix)
