"""Build a deterministic flat strategy from ordered, project-owned source modules."""
import ast
import hashlib
import json
import re
from datetime import date

from scripts.joinquant_sync.archive import detect_attribution_writer
from scripts.project_paths import project_root
from .parameters import condition, preview


def digest(text):
    return hashlib.sha256(text.encode("utf8")).hexdigest()


def folder_id(token):
    if not re.fullmatch("jq93[a-f0-9]{32}",token):
        raise ValueError("invalid project token")
    return str(int(token[4:],16))


def identity(base, scenario, run, study):
    values = [base, scenario, run, study]
    return "jq93"+digest(json.dumps(values, sort_keys=True))[:32]


def inspect_module(tree, protected):
    sensitive = re.compile(r"password|api_?key|authorization|bearer |webhook|token|cookie|credential|secret", re.I)
    plain = {id(line.targets[0]) for line in tree.body
             if isinstance(line, ast.Assign) and len(line.targets)==1}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            if sensitive.search(node.id) or (node.id in protected and id(node) not in plain):
                raise ValueError("unsafe source assignment: "+node.id)
        if isinstance(node, ast.keyword) and node.arg and sensitive.search(node.arg):
            raise ValueError("private source keyword")
        if isinstance(node, ast.Attribute) and isinstance(node.ctx,ast.Store) and sensitive.search(node.attr):
            raise ValueError("private source attribute")
        if isinstance(node, ast.Constant) and isinstance(node.value,str):
            if sensitive.search(node.value.replace("-", "_")) or "open.feishu.cn/open-apis/bot" in node.value:
                raise ValueError("private source setting")


def assemble(source, scenario, token):
    return _render(source, scenario, token, legacy=False)


def legacy_source(source):
    spec = json.loads(source)
    modules = json.dumps([spec["order"], spec["modules"]], sort_keys=True)
    return digest(modules) == "39a29405bdde48cd8d085240414dec304fe92095c92fcc33733ee24b65fb688e"


def archived_form(source, scenario, token):
    # Read-only reconstruction of 5a67901. Never used by prepare or submission.
    legacy = legacy_source(source)
    return _render(source, scenario, token, legacy=legacy)


def _render(source, scenario, token, *, legacy):
    if not re.fullmatch("jq93[a-f0-9]{32}", token):
        raise ValueError("invalid shared token")
    spec = json.loads(source)
    base = spec["baseline"]
    if (base["project_id"] != scenario["project_id"] or
            not re.fullmatch("case-[1-9][0-9]*", scenario["scenario_id"])):
        raise ValueError("wrong project or case")
    axes = []
    for field in base["expansion"]["fields"]:
        value = scenario
        for key in field.split("."):
            value = value[key]
        axes.append(field+"="+json.dumps([value],allow_nan=False))
    if "pool" in base["expansion"]:
        axes.append("universe="+json.dumps([scenario["universe"]]))
    row, = preview(base, axes, True)
    if condition(row["params"]) != condition(scenario):
        raise ValueError("scenario drift")
    config = {"PLATFORM_CAPITAL":int(spec["settings"]["capital"]),"SCENARIO":scenario, "JQ_AUTO_AUDIT_PATH":token+".jsonl",
              "NOTIFY":False, "BACKTEST_NOTIFY":"off"}
    if any(re.search(r"(?m)^JQ_COMPILE_LOG\s*=", module) for module in spec["modules"].values()):
        config["JQ_COMPILE_LOG"] = "jq93"+digest("compile:"+token)[:32]+".jsonl"
    if any(re.search(r"(?m)^JQ_SOURCE_SHA\s*=", module) for module in spec["modules"].values()):
        config["JQ_SOURCE_SHA"] = digest(source)
    parts, defined, assigned = ([] if legacy else ["from builtins import any, all, sum, divmod"]), set(), set()
    modules = spec["modules"]
    for name in spec["order"]:
        tree = ast.parse(modules[name])
        inspect_module(tree, config)
        lines = []
        imported = set()
        for item in tree.body:
            if isinstance(item, ast.ImportFrom) and item.module in defined:
                if any(a.asname or a.name == "*" for a in item.names):
                    raise ValueError("unsupported local import")
                continue
            if isinstance(item, ast.Import) and item.names[0].name in defined:
                if len(item.names) != 1 or item.names[0].asname:
                    raise ValueError("unsupported local import")
                imported.add(item.names[0].name)
                continue
            if isinstance(item, ast.Assign) and len(item.targets)==1:
                key = ast.unparse(item.targets[0])
                if key in config:
                    if key in assigned:
                        raise ValueError("duplicate setting: "+key)
                    assigned.add(key)
                    item.value = ast.parse(repr(config[key]),mode="eval").body
            lines.append(item)
        aliases = {}
        for item in lines:
            for node in ast.walk(item):
                if isinstance(node, ast.Attribute) and isinstance(node.value,ast.Name) and node.value.id in imported:
                    alias = "_shared_"+node.value.id+"_"+node.attr
                    aliases[alias] = node.attr
        class Bind(ast.NodeTransformer):
            def visit_Attribute(self, node):
                if isinstance(node.value, ast.Name) and node.value.id in imported:
                    return ast.Name(id="_shared_"+node.value.id+"_"+node.attr,ctx=ast.Load())
                return self.generic_visit(node)
        parts.extend(key+" = "+value for key,value in aliases.items())
        parts.extend(ast.unparse(Bind().visit(item)) for item in lines)
        defined.add(name)
    if assigned != set(config):
        raise ValueError("missing deployment settings")
    code = "\n".join(parts)+"\n"
    from scripts.joinquant_sync.readiness import check_disabled
    tree = ast.parse(code, feature_version=(3,6))
    if not legacy:
        check_disabled(tree)
    writer = detect_attribution_writer(code)
    if writer["path"] != token+".jsonl" or writer["shared"]["JQ_LIBRARY_SHA"] != spec["library"]:
        raise ValueError("shared library mismatch")
    return dict(code=code, settings=spec["settings"])


def require_library(expected=None):
    library = project_root()/"joinquant/libraries/JQAuditLog.py"
    if library.resolve()!=library or not library.is_file():
        raise ValueError("missing audit library")
    actual = hashlib.sha256(library.read_bytes()).hexdigest()
    if expected and expected != actual:
        raise ValueError("changed audit library")
    return actual


def prepare(path, selected):
    from .delivery import read
    root = project_root()
    home = path.resolve().parent
    manifest = read(path)
    project = manifest["project_id"]
    if (not re.fullmatch("strategy-[0-9]{3,}",project)
            or home != root/"joinquant"/"strategies"/project/"research"):
        raise ValueError("wrong project root")
    def local(name):
        file = home/name
        if file.resolve() != file:
            raise ValueError("unsafe source")
        return file.read_text("utf8")
    base = json.loads(local("baseline.json"))
    order = manifest["modules"]
    if (base["project_id"] != project or not isinstance(order,list) or not order
            or len(set(order))!=len(order) or any(not n.isidentifier() for n in order)):
        raise ValueError("invalid project modules")
    start,end,capital = (manifest[x] for x in ("start_date","end_date","capital"))
    if date.fromisoformat(start)>=date.fromisoformat(end) or type(capital)!=int or capital<=0:
        raise ValueError("invalid window")
    if set(manifest) != {"project_id","modules","start_date","end_date","capital"}:
        raise ValueError("unexpected deployment settings")
    settings = dict(start_date=start,end_date=end,capital=str(capital),frequency="day",py_version="3")
    source = json.dumps(dict(order=order,modules={n:local(n+".py") for n in order},
                             baseline=base, settings=settings,
                             library=require_library()),sort_keys=True)
    if not selected:
        raise ValueError("select a scenario")
    scenario = read(selected)
    from .local_quant_research.runner import _contains_sensitive_key
    if _contains_sensitive_key(base) or _contains_sensitive_key(scenario):
        raise ValueError("sensitive configuration")
    return source, dict(project_id=project,logic_sha256=digest(source)), scenario


def history_identity(row):
    keys = ("name", "page_ordinal", "created_at", "date_range")
    if not all(isinstance(row.get(k), str) and row[k].strip() for k in keys):
        raise ValueError("missing history identity")
    return {k:row[k] for k in keys}


def history_signature(proof):
    return digest(json.dumps([proof["receipt_binding"], proof["history"]], sort_keys=True))


def require_history(proof, target):
    url = target["detail_url"]
    if not re.fullmatch(r"https://www[.]joinquant[.]com/algorithm/backtest/detail[?]backtestId=[0-9a-fA-F]{32}", url):
        raise ValueError("invalid history URL")
    if "history" not in proof:
        if proof["receipt"] != url or "history_binding" in proof or not legacy_source(proof["source"]):
            raise ValueError("legacy receipt mismatch")
        return
    history = proof["history"]
    dates = json.loads(proof["source"])["settings"]
    if (proof.get("history_binding") != history_signature(proof)
            or history_identity(history) != history_identity(target)
            or history["name"] != proof["target"] or history["page_ordinal"] != proof["ordinal"]
            or re.findall(r"\d{4}-\d{2}-\d{2}", history["date_range"]) != [dates["start_date"], dates["end_date"]]
            or not all(re.fullmatch("[a-f0-9]{64}",history[k]) for k in ("account","audit","facts"))):
        raise ValueError("wrong history identity")


def archive_target(proof, target, code):
    require_history(proof, target)
    token,params = proof["token"],proof["scenario"]
    base = proof["baseline"]
    expected = archived_form(proof["source"],params,token)
    if (proof["offline"] is not False or target["name"]!=proof["target"]
            or not re.fullmatch(r"strategy-[0-9]{3,}",params["project_id"])
            or base["project_id"]!=params["project_id"] or proof["ordinal"]!=target["page_ordinal"]
            or not proof["run"] or not proof["study"]
            or not re.fullmatch(r"https://www[.]joinquant[.]com/algorithm/backtest/detail[?]backtestId=[0-9a-fA-F]{32}", proof["receipt"])
            or identity(base,params,proof["run"],proof["study"])!=token
            or digest(proof["source"])!=base["logic_sha256"]
            or digest(code.strip())!=proof["executed_sha256"] or expected["code"].strip()!=code.strip()
            or proof["receipt_binding"]!=digest(json.dumps([proof["receipt"],token,digest(code.strip())]))):
        raise ValueError("wrong project execution")
    return params["project_id"],folder_id(token)


def verify_archived(proof, params, doc, raw):
    import gzip
    from .delivery import read, safe
    from scripts.joinquant_sync.shared_log import replay
    token = proof["token"]
    form = archived_form(proof["source"], params, token)
    text = safe(raw, doc["code"]["path"]).read_text("utf8").strip()
    info = read(safe(raw, doc["code"]["params"]["path"]))["research_params"]
    source = doc["source"]
    if proof.get("history_binding") != source.get("history_binding"):
        raise ValueError("archive history mismatch")
    if "history" in proof and not {source["url"].split("=")[-1], proof["receipt"].split("=")[-1]} <= {
            alias["remote_id"] for alias in source["aliases"]}:
        raise ValueError("archive alias mismatch")
    archive_target(proof,dict(name=info["name"],page_ordinal=source["page_ordinal"],
                              created_at=source.get("created_at"), date_range=source.get("date_range"),
                              detail_url=source["url"]),text)
    if (doc["object"]["status"]!="done" or doc["object"]["local_id"]!=folder_id(token)
            or proof["scenario"]!=params):
        raise ValueError("wrong deployment identity")
    for key in ("start_date", "end_date", "frequency", "capital"):
        actual = info["initial_cash" if key == "capital" else key]
        if str(actual).split()[0] != form["settings"][key]:
            raise ValueError("wrong execution setting "+key)
    log = doc["datasets"]["attribution_log"]
    file, = [safe(raw,f["path"]) for f in log["files"] if f["path"].endswith(".jsonl.gz")]
    payload = gzip.decompress(file.read_bytes())
    if "history" in proof and hashlib.sha256(payload).hexdigest() != proof["history"]["audit"]:
        raise ValueError("wrong execution log")
    if "history" in proof:
        from scripts.joinquant_sync.sync_pipeline import _research_remote_fingerprint
        response = safe(raw, doc["research_response"]["path"])
        bundle = json.loads(gzip.decompress(response.read_bytes()))
        if _research_remote_fingerprint(dict(bundle=bundle, attribution=payload)) != proof["history"]["facts"]:
            raise ValueError("trial result changed")
    if log["status"] != "complete" or json.loads(json.loads(payload.splitlines()[0])["config_json"]) != params:
        raise ValueError("wrong frozen scenario")
    replay(payload, detect_attribution_writer(text), form["settings"]["start_date"],form["settings"]["end_date"])
    return digest(json.dumps([params["project_id"],token,proof["receipt"]]))
