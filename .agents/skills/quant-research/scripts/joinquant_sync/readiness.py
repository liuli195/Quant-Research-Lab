"""Static evidence never substitutes for runtime observations."""
import ast

from .archive import detect_attribution_writer


def direct_calls(func):
    nodes = list(func.body)
    while nodes:
        node = nodes.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        if isinstance(node, ast.Call):
            yield node
        nodes.extend(ast.iter_child_nodes(node))


class IgnoreAnnotations(ast.NodeTransformer):
    def visit_AnnAssign(self, node):
        return node if node.value is not None else None


def check_disabled(tree):
    expected = {"NOTIFY": False, "BACKTEST_NOTIFY": "off", "FeishuRelayTools": None}
    forbidden = {"__import__", "exec", "eval", "send_message"}
    for node in ast.walk(tree):
        if isinstance(node, ast.alias) and (node.name in forbidden or node.name == "*"
                                           or (node.asname or node.name) in expected):
            raise ValueError("unknown notification dependency")
        if isinstance(node, ast.Attribute) and node.attr in forbidden:
            raise ValueError("unknown notification dependency")
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in forbidden:
            raise ValueError("unknown notification dependency")
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in expected:
            raise ValueError("unsafe notification setting")
        if isinstance(node, ast.ImportFrom):
            if node.module == "jqdata" and any(x.name not in {"get_all_trade_days", "finance", "query"}
                                                for x in node.names):
                raise ValueError("unverified dependency")
            if node.module == "builtins" and ast.unparse(node) == "from builtins import any, all, sum, divmod":
                continue
            if node.level or node.module not in {
                    "bisect","copy","datetime","decimal","fractions","jqdata","math","heapq"}:
                raise ValueError("unverified dependency")
        if isinstance(node, ast.Import) and any(x.name not in {
                "calendar","numpy","pandas","datetime","json","math","hashlib","re",
                "JQAuditLog"} for x in node.names):
            raise ValueError("unverified dependency")
        if isinstance(node, ast.Name) and node.id in forbidden:
            raise ValueError("unknown notification dependency")
    for key, value in expected.items():
        stores = [n for n in ast.walk(tree) if isinstance(n, ast.Name)
                  and n.id == key and not isinstance(n.ctx, ast.Load)]
        if len(stores) != 1 or not any(
                isinstance(n, ast.Assign) and n.targets == stores and isinstance(n.value, ast.Constant)
                and type(n.value.value) is type(value) and n.value.value == value for n in tree.body):
            raise ValueError("unsafe notification setting: "+key)


def check(code):
    rows = {}

    def mark(key, status, evidence, action):
        rows[key] = dict(status=status, evidence=evidence, next=action)

    try:
        compile(code, "<strategy>", "exec")
        tree = IgnoreAnnotations().visit(ast.parse(code))
    except SyntaxError as error:
        mark("syntax", "failed", str(error), "修复后重新准备")
        return rows
    mark("syntax", "verified", "本地编译通过", "另验平台版本")
    names = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
    mark("entry", "verified" if "initialize" in names else "failed",
         sorted(names & {"initialize", "on_strategy_end"}), "核对聚宽入口")
    try:
        writer = detect_attribution_writer(code)
        path = writer.get("path")
        methods = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
        todo, seen = ["audit_event"], set()
        sink = None
        while todo:
            name = todo.pop()
            if name in seen or name not in methods:
                continue
            seen.add(name)
            for node in direct_calls(methods[name]):
                if not isinstance(node, ast.Call):
                    continue
                call = ast.unparse(node.func)
                if call in methods:
                    todo.append(call)
                if ((call == "write_file" and any(
                        k.arg == "append" and isinstance(k.value, ast.Constant)
                        and k.value.value is True for k in node.keywords))
                        or (call == "jq_logger.append_event" and writer.get("shared"))):
                    offset = 2 if call == "jq_logger.append_event" else 0
                    if len(node.args) <= offset:
                        raise ValueError("missing log destination")
                    dest = node.args[offset]
                    if isinstance(dest, ast.Name):
                        for stmt in methods[name].body:
                            if (stmt.lineno, stmt.col_offset) >= (node.lineno, node.col_offset):
                                break
                            targets = (stmt.targets if isinstance(stmt, ast.Assign) else
                                       [stmt.target] if isinstance(stmt, ast.AnnAssign) and stmt.value else [])
                            if any(isinstance(x, ast.Name) and x.id == node.args[offset].id
                                   for x in targets):
                                dest = stmt.value
                            elif any(isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store)
                                     and x.id == node.args[offset].id for x in ast.walk(stmt)):
                                dest = node.args[offset]  # Conditional assignment needs runtime evidence.
                    if isinstance(dest, ast.Constant) and dest.value != path:
                        raise ValueError("wrong log destination")
                    sink = call
        why = ("missing isolated path" if not path or "UNSET" in path else
               "missing append from audit_event" if not sink else None)
        mark("audit", "failed" if why else "pending", why or [path, sink],
             "核对日志追加路径及完整回放")
    except (ValueError, RuntimeError) as exc:
        writer = {}
        mark("audit", "failed", str(exc), "修复日志声明")
    native = (writer.get("shared") or {}).get("JQ_NATIVE_AUDIT")
    if native:
        mark("ledger", "pending", native, "逐日核对分户和平台账")
    else:
        mark("ledger", "not_applicable", "未声明分户日志协议", "仅核对适用的账户记录")
    for key, action in (
        ("inputs", "核对核心来源、参数场景及成品摘要"),
        ("market", "核对预热、行情截止、交易日历与动态权益"),
        ("timing", "核对周末、首单、延迟模拟及重启"),
        ("fills", "对照委托、逐笔成交、真实持仓和现金"),
        ("notice", "核对开关、时效和通知留档，禁止无授权外发"),
        ("platform", "另行授权后确认公共库、权限、运行耗时与回读"),
        ("archive", "核验日志、四表和双端首个差异"),
    ):
        mark(key, "pending", "单份源码无法证明", action)
    if native:
        try:
            check_disabled(ast.parse(code))
        except ValueError as error:
            mark("notice", "failed", str(error), "移除通知依赖并重新准备")
        else:
            mark("notice", "verified", "禁发成品无通知库导入，两个开关关闭", "另验运行行为")
    return rows


def blocked(rows):
    return any(row["status"] == "failed" for row in rows.values())
