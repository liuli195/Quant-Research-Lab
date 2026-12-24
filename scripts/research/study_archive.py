"""Portable research evidence with an append-only revision sidecar."""
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from .delivery import check_tree, digest, read, safe, save
from .local_quant_research.archive import _scan_tree, _validate_analysis_views


def check_text(value):
    text = json.dumps(value, ensure_ascii=False)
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


def load(root, identity, repo):
    root = root.absolute()
    for name in ("records.json", "complete.json", "revisions.jsonl"):
        safe(root, name)
    records = read(safe(root, "records.json"))
    seal = read(safe(root, "complete.json"))
    if not records or digest(records) != seal["records"]:
        raise ValueError("changed study archive")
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


def export(rows, ids, target, identity, repo):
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
            save(stage / "records.json", records)
            save(stage / "complete.json", seal)
            load(stage, identity, repo)
            from .market_data.storage import publish_directory
            publish_directory(stage, target)
    return dict(packages=len(sources), records=len(records), reused=reused, archive=str(target))
