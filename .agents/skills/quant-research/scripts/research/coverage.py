"""Reconcile only an explicit saved target list. No browser or remote side effects."""
from collections import Counter
import re
from urllib.parse import parse_qs, urlsplit

from .delivery import read, sha
from scripts.joinquant_sync.archive import (
    validate_history_target, verify_existing_manifest, verify_partial_manifest,
)


def inspect_page(folder, number, target):
    if not folder.exists():
        return "missing", None
    try:
        if folder.is_symlink() or folder.is_junction():
            return "conflict", None
        path = folder / "manifest.json"
        partial = read(path)["gate"]["status"] == "fail"
        doc = (verify_partial_manifest if partial else verify_existing_manifest)(folder)
        if doc["object"]["kind"] != "backtest" or doc["object"]["local_id"] != number:
            return "conflict", None
        def detail(url):
            return set(parse_qs(urlsplit(url).query).get("backtestId", []))

        if target.get("detail_url"):
            known = detail(doc["source"]["url"])
            known.update(a["remote_id"] for a in doc["source"]["aliases"] if a.get("remote_id"))
            offered = detail(target["detail_url"]) | set(target.get("aliases", []))
            if not known.intersection(offered):
                return "conflict", None
        return ("partial" if partial else "complete"), sha(path)
    except (KeyError, TypeError, ValueError, RuntimeError, OSError):
        return "damaged", None


def reconcile(project, targets, references, cases):
    obj = read(project / "manifest.json")["object"]
    if (obj["kind"] != "strategy" or obj["local_id"] != project.name
            or targets.get("strategy") != obj["name"] or targets.get("status") != "complete"):
        raise ValueError("wrong strategy or unsuccessful list")
    rows = targets["targets"]
    if not isinstance(rows, list) or not rows:
        raise ValueError("explicit nonempty targets required")
    numbers = []
    for target in rows:
        page = target["page_ordinal"]
        if not isinstance(page, str) or not re.fullmatch("[1-9][0-9]*", page):
            raise ValueError("explicit page ordinal required")
        if "detail_url" in target:
            url = target["detail_url"]
            validate_history_target(project.name, url)
            if not url.startswith("https://"):
                raise ValueError("expected detail URL")
            ids = parse_qs(urlsplit(url).query, keep_blank_values=True).get("backtestId", [])
            if len(ids) != 1 or not ids[0].strip():
                raise ValueError("ambiguous detail URL")
        aliases = target.get("aliases", [])
        if not isinstance(aliases, list) or any(not isinstance(a, str) or not a.strip() for a in aliases):
            raise ValueError("invalid aliases")
        numbers.append(page)

    counts = Counter(numbers)
    urls = Counter(row.get("detail_url") for row in rows)
    root = project / "backtests"
    local = {p.name for p in root.iterdir() if p.is_dir() and p.name.isdecimal()} if root.exists() else set()
    actions = dict(complete="read", partial="review_missing_data", missing="request_sync",
                   damaged="verify_files", conflict="review_identity", extra="outside_input")
    pages = {}
    for target in rows:
        page, url = target["page_ordinal"], target.get("detail_url")
        status, checksum = ("conflict", None)
        if counts[page] == 1 and (not url or urls[url] == 1):
            status, checksum = inspect_page(root / page, page, target)
        pages[page] = dict(state=status, source_hash=checksum, next=actions[status])
    for page in sorted(local - set(numbers), key=int):
        pages[page] = dict(state="extra", next=actions["extra"])

    runs = []
    for ref in references:
        if ref["strategy_id"] != project.name:
            raise ValueError("study and target strategy differ")
        page = ref.get("native_id") if ref["kind"] == "joinquant_backtest" else None
        state = "not_backtest"
        if page:
            info = pages.get(page, {})
            state = info.get("state", "outside_input")
            if state == "complete" and info["source_hash"] != ref["source_hash"]:
                state = "conflict"
                info.update(state=state, next=actions[state])
        runs.append(dict(run_id=ref["run_id"], scenario_id=ref["scenario_id"],
                         condition=ref["condition"], page=page, state=state))
    for run in runs:
        if pages.get(run["page"], {}).get("state") == "conflict":
            run["state"] = "conflict"
    scenarios = []
    for case in cases:
        matches = [run for run in runs if run["condition"] == case["condition"]]
        scenarios.append(dict(scenario=case["scenario_id"], runs=matches,
                              next="review_runs" if matches else "no_registered_execution"))
    totals = Counter(p["state"] for p in pages.values())
    return dict(scope="provided_targets_only", requested=len(rows), unique=len(counts),
                totals={key: totals[key] for key in actions}, pages=pages,
                runs=runs, scenarios=scenarios)
