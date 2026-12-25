import json


def normal_log_coverage(root, manifest):
    """The end of free pagination does not certify the full run."""
    import gzip
    import re

    if manifest.get("object", {}).get("kind") != "backtest":
        return {}
    log = manifest["datasets"].get("normal_log", {})
    paging = log.get("pagination") or {}
    pages = paging.get("pages")
    evidence = {
        "pages": len(pages) if isinstance(pages, list) else pages,
        "rows": log.get("rows"),
        "pagination_end": paging.get("terminal"),
        "period": "limited" if log.get("status") == "capped_free" else "unknown",
        "first": None, "last": None, "reason": "no_independent_total",
    }
    if evidence["period"] == "limited":
        evidence["reason"] = "free_limit"
    elif log.get("status") != "complete":
        evidence["reason"] = "incomplete_pages"
    if log.get("status") in ("complete", "capped_free"):
        params = json.loads((root / manifest["code"]["params"]["path"]).read_text("utf8"))["research_params"]
        evidence.update(start=params["start_date"][:10], until=params["end_date"][:10])
        for item in log["files"]:
            if item.get("format") != "jsonl.gz":
                continue
            with gzip.open(root / item["path"], "rt", encoding="utf8") as stream:
                for line in stream:
                    if not line.strip():
                        continue
                    match = re.match(r"^(\d{4}-\d{2}-\d{2})", str(json.loads(line).get("text")))
                    if match:
                        day = match[1]
                        evidence["first"] = min(evidence["first"] or day,day)
                        evidence["last"] = max(evidence["last"] or day,day)
    return {"normal_log_coverage": evidence}
