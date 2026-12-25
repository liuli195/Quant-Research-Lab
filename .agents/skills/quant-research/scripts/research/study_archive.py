"""Portable research evidence with an append-only revision sidecar."""
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from .delivery import check_tree, digest, read, safe, save, sha
from .local_quant_research.archive import _scan_tree, _validate_analysis_views


def check_text(value):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    if re.search(r'(?i)(password|cookie|secret|api.key|token|access.token|authorization|bearer)\b[" ]*[:= ]', text):
        raise ValueError("sensitive research record")


def inspect_package(path, ref, identity):
    check_tree(path)
    tree = _scan_tree(path)
    actual = identity(path)
    if actual.get("offline"):
        raise ValueError("offline receipt cannot be formal evidence")
    if actual["kind"] == "local_research":
        _validate_analysis_views(path)
    if dict(actual, path=ref["path"]) != ref:
        raise ValueError("changed execution")
    return tree.digest


def attachments(records, root=None):
    names, analyses, sources = {}, set(), {}
    roles = {"plan", "report", "conclusion", "summary"}
    for row in records:
        if row["op"] != "analysis":
            continue
        key = row["study"], row["analysis_id"]
        linked = {r["run_id"] for r in records if r["study"] == key[0] and r["op"] == "link"}
        runs, files = row["run_ids"], row["files"]
        if (not re.fullmatch("[a-z0-9][a-z0-9._-]{0,63}", key[1]) or key in analyses
                or not isinstance(runs, list) or not runs or len(set(runs)) != len(runs)
                or not set(runs) <= linked or not isinstance(row["complete"], bool)
                or not isinstance(files, list) or not files):
            raise ValueError("invalid analysis links")
        analyses.add(key)
        present = {f["role"] for f in files}
        if not present <= roles or (row["complete"] and (present != roles or set(runs) != linked)):
            raise ValueError("incomplete analysis")
        for item in files:
            name, checksum = item["name"], item["sha256"]
            if (Path(name).name != name or Path(name).suffix.lower() not in {".md", ".json", ".csv", ".txt"}
                    or ":" in name or names.setdefault((*key, name.casefold()), checksum) != checksum
                    or not re.fullmatch("[a-f0-9]{64}", checksum)):
                raise ValueError("invalid or conflicting attachment")
            relative = "attachments/" + checksum
            if root is None:
                path = item.pop("source")
                item["path"] = relative
            else:
                if item["path"] != relative:
                    raise ValueError("unexpected attachment path")
                path = safe(root, relative)
                item["path"] = str(path)
            if sha(path) != checksum:
                raise ValueError("changed attachment")
            text = path.read_text("utf-8-sig")
            check_text(text)
            if name.lower().endswith(".json"):
                check_text(json.loads(text))
            sources[checksum] = path
    if root is not None:
        folder = safe(root, "attachments")
        if folder.exists() and {p.name for p in folder.iterdir()} != set(sources):
            raise ValueError("unexpected attachments")
    return sources


def analysis(bundle):
    doc = read(safe(bundle.absolute().parent, bundle.name))
    files = []
    for entry in doc["files"]:
        source = safe(bundle.absolute().parent, entry["path"])
        if Path(entry["path"]).anchor or ":" in entry["path"]:
            raise ValueError("relative attachment required")
        files.append(dict(role=entry["role"], name=source.name, source=source, sha256=entry["sha256"]))
    return dict(op="analysis", study=doc["study"], analysis_id=doc["analysis_id"],
                complete=doc["complete"], run_ids=doc["run_ids"], files=files)


def load(root, identity, repo):
    root = root.absolute()
    for name in ("records.json", "complete.json", "revisions.jsonl"):
        safe(root, name)
    records = read(safe(root, "records.json"))
    seal = read(safe(root, "complete.json"))
    if not records or digest(records) != seal["records"]:
        raise ValueError("changed study archive")
    attachments(records, root)
    seen = set()
    for row in records:
        if row["op"] != "link":
            continue
        ref = row["reference"]
        key = ref["content"]
        if (not re.fullmatch("[a-f0-9]{64}", key) or ref["path"] != "packages/" + key
                or row["run_id"] != ref["run_id"]):
            raise ValueError("invalid archive reference")
        path = safe(root, ref["path"])
        if inspect_package(path, ref, identity) != seal["packages"][key]:
            raise ValueError("changed evidence")
        seen.add(key)
        ref["path"] = str(path)
        row["verified"] = True
        row["replay"] = "cloud_required"
        if ref["kind"] == "local_research":
            from .market_data.query import open_snapshot
            try:
                open_snapshot(ref["snapshot"], root=repo / ".local/market-data")
            except (ValueError, OSError, RuntimeError, KeyError):
                row["replay"] = "missing_or_invalid_market"
            else:
                row["replay"] = "market_available_runtime_unchecked"
    if set(seen) != set(seal["packages"]):
        raise ValueError("unreferenced evidence")
    return records


def export(rows, ids, target, identity, repo, bundles=()):
    if not target or not ids or not ids <= {r["study"] for r in rows}:
        raise ValueError("need known studies and --archive")
    target = target.absolute()
    if target.resolve() != target or not target.parent.is_dir():
        raise ValueError("unsafe archive destination")
    records = [r for r in rows if r["study"] in ids]
    sources = {}
    for row in records:
        if row["op"] != "link":
            continue
        ref = row["reference"]
        path = Path(ref["path"])
        if not path.is_dir():
            raise ValueError("missing evidence for " + row["run_id"])
        if target.is_relative_to(path):
            raise ValueError("archive inside source")
        checksum = inspect_package(path, ref, identity)
        key = ref["content"]
        if key in sources and sources[key][1] != checksum:
            raise ValueError("conflicting source trees")
        sources[key] = (path, checksum)
        ref["path"] = "packages/" + key
    records.extend(analysis(bundle) for bundle in bundles)
    documents = attachments(records)
    check_text(records)
    seal = dict(records=digest(records), packages={k: v[1] for k, v in sources.items()})
    reused = target.exists()
    if reused:
        load(target, identity, repo)
        if read(target / "complete.json") != seal:
            raise ValueError("conflicting archive")
    else:
        with TemporaryDirectory(dir=target.parent) as tmp:
            stage = Path(tmp) / "study"
            for key, (path, _) in sources.items():
                shutil.copytree(path, stage / "packages" / key, symlinks=True)
            if documents:
                (stage / "attachments").mkdir(parents=True)
                for checksum, source in documents.items():
                    shutil.copyfile(source, stage / "attachments" / checksum)
            save(stage / "records.json", records)
            save(stage / "complete.json", seal)
            load(stage, identity, repo)
            from .market_data.storage import publish_directory
            publish_directory(stage, target)
    return dict(packages=len(sources), attachments=len(documents), records=len(records), reused=reused, archive=str(target))
