"""Compare two offline results, keeping unmatched and ambiguous observations."""
import tempfile
import json
from pathlib import Path

import numpy as np
import pandas as pd

from scripts.research.delivery import read, save, validate
from scripts.research.parameters import condition
from scripts.research.market_data.query import open_snapshot

def event_schema(doc):
    import re
    project = doc["object"]["strategy_id"]
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", project):
        raise ValueError("invalid strategy id")
    from scripts.project_paths import project_root
    path = project_root() / "joinquant/strategies" / project / "research/events.json"
    return read(path) if path.is_file() else None


CENTS = {"gross", "gross_gain", "target_values", "target_value", "commission", "total_value", "cash", "aval_cash", "net_value"}


DIMENSIONS = {
        "orders": "ordinal action amount filled price commission status",
        "positions": "amount price",
        "balances": "cash aval_cash total_value net_value",
        "results": "returns",
    }


def dimension(key):
    keys = ["time"]
    if key in ("orders", "positions"):
        keys.extend(["security", "pindex", "side"])
    return keys, DIMENSIONS[key].split()


def equal(key, x, y):
    if x is None or y is None:
        return x is y
    if isinstance(x, (list, float, int)) and not isinstance(x, bool):
        if key in CENTS:
            return np.array_equal(np.round(x, 2), np.round(y, 2))
        if key in ("amount", "filled", "price"):
            return np.array_equal(x, y)
        return np.allclose(x, y, atol=1e-6, rtol=0)
    return x == y


def compare(left, right, keys, fields):
    def group(rows):
        result = {}
        for number, row in enumerate(rows, 1):
            result.setdefault(tuple(row[k] for k in keys), []).append((number, row))
        return result

    a, b = group(left), group(right)
    pairs = []
    for key in sorted(a.keys() | b.keys()):
        x, y = a.get(key, []), b.get(key, [])
        if len(x) != 1 or len(y) != 1:
            errors = ["ambiguous" if max(len(x), len(y)) > 1 else "unmatched"]
        else:
            u, v = x[0][1], y[0][1]
            errors = [k for k in fields if k not in u or k not in v or not equal(k, u[k], v[k])]
        pairs.append(dict(key=key, errors=errors, cloud=x, local=y))
    return pairs


def events(root, doc):
    schema = event_schema(doc)
    if not schema:
        raise ValueError("strategy signal comparison not applicable")
    if not doc.get("extensions"):
        raise ValueError("missing event evidence")
    ref, = next(iter(doc["extensions"].values()))["files"]
    frame = pd.read_parquet(root / ref["path"])
    rows = []
    for r in frame.itertuples():
        if r.event_type not in schema["fields"]:
            continue
        value = json.loads(r.details_json)
        for key, v in value.items():
            if isinstance(v, str) and v.startswith("["):
                value[key] = json.loads(v)
        for key in schema.get("nullable", []):
            value.setdefault(key, None)
        rows.append(dict({k: value[k] for k in schema["fields"][r.event_type] if k in value},
                         time=r.time, kind=r.event_type, event_id=r.event_id))
    return pd.DataFrame(rows) if rows else pd.DataFrame(columns=["kind", "time"])


def records(frame):
    frame = frame.copy()
    frame["time"] = pd.to_datetime(frame.time).dt.strftime("%Y-%m-%dT%H:%M:%S")
    frame["ordinal"] = frame.groupby("time", sort=False).cumcount()
    return frame.astype(object).where(frame.notna(), None).to_dict("records")


def performance(frames, report, package):
    analysis = report
    item, = analysis["sources"]["packages"]
    if item["content_sha256"] != package["package_sha256"]:
        raise ValueError("wrong analysis result")
    metrics = analysis["baseline"]["metrics"]
    values = 1 + frames["results"].returns.to_numpy()
    draw = values / np.maximum.accumulate(values) - 1
    end = int(draw.argmin())
    start = int(values[:end+1].argmax())
    dates = frames["results"].time.str[:10]
    result = {k: metrics[k] for k in ("cumulative_return", "cagr", "annualized_volatility",
                                     "max_drawdown", "average_invested_ratio")}
    result.update(peak=dates.iloc[start], trough=dates.iloc[end],
                  commission=float(frames["orders"].commission.round(2).sum()))
    return result


def realized(orders, *, net):
    """Compare gross exit gains by allocating entry fees pro rata, without repricing fills."""
    costs = {}
    for row in orders.itertuples():
        key = row.pindex, row.security, row.side
        units, fees = costs.get(key, (0, 0.0))
        if not row.filled:
            continue
        if row.action == "open":
            costs[key] = units + row.filled, fees + row.commission
        elif row.action == "close" and 0 < row.filled <= units:
            share = fees * row.filled / units
            costs[key] = units - row.filled, fees - share
            yield dict(time=pd.Timestamp(row.time).isoformat(), security=row.security,
                       raw=row.gains, allocated_fee=share + row.commission if net else None,
                       gross_gain=row.gains + (share + row.commission if net else 0))
        else:
            raise ValueError("cannot explain position from orders")


def contributions(frames, symbols):
    orders = frames["orders"]
    positions = frames["positions"]
    last = frames["balances"].time.iloc[-1]
    for symbol in symbols:
        trades = orders[orders.security == symbol]
        final = positions[(positions.time == last) & (positions.security == symbol)]
        signed = trades.filled.where(trades.action == "close", -trades.filled)
        yield dict(security=symbol, gross=round(float((signed * trades.price).sum()
            + (final.amount * final.price).sum()), 2),
            commission=float(trades.commission.round(2).sum()))


def market_evidence(config, snapshot, frames):
    prices = {(str(r["date"]), r["security"]): r for r in snapshot.rows}
    rule = config.get("quote_unit")
    for table, field in (("orders", "open"), ("positions", "close")):
        for row, entry in enumerate(frames[table].itertuples(), 1):
            day = entry.time[:10]
            raw = prices[day, entry.security][field]
            price = raw
            if rule and entry.security == rule["security"] and day < rule["boundary"]:
                price = (round(raw * 1000) // rule["ratio"]) / 1000
            yield dict(table=table, row=row, day=day, security=entry.security,
                       raw=raw, expected=price, actual=entry.price, match=price == entry.price)


def compare_runs(cloud, local, out, reports, market):
    a, b = validate(cloud), validate(local)
    if a["object"]["kind"] != "joinquant_backtest" or b["object"]["kind"] != "local_research":
        raise ValueError("expected formal and local results")
    def analysis_basis(report):
        return (report["formula_version"], report["sources"]["benchmark"],
                report["analysis_configuration"]["analysis_plan"]["sha256"])
    if analysis_basis(reports[0]) != analysis_basis(reports[1]):
        raise ValueError("different benchmark, formula or plan")
    if condition(read(cloud / "config/scenario.json")) != condition(read(local / "config/scenario.json")):
        raise ValueError("different experimental conditions")
    out.mkdir(parents=True, exist_ok=False)
    summary = dict(version=1, cloud=a["object"], local=b["object"],
                   inputs=[a["package_sha256"], b["package_sha256"]], condition=a["condition"])
    checks = {}
    def check(name, x, y, keys, fields):
        rows = compare(x, y, keys, fields)
        errors = [row for row in rows if row["errors"]]
        save(out / (name + ".json"), rows)
        checks[name] = dict(cloud=len(x), local=len(y), equal=len(rows)-len(errors),
                            differences=len(errors), first=errors[0]["key"] if errors else None,
                            last=errors[-1]["key"] if errors else None)
        checks[name]["unmatched"] = [r["key"] for r in errors if "unmatched" in r["errors"]]
        if name == "orders":
            checks[name].update(order_differences(errors))

    schema = event_schema(a)
    if a["object"]["strategy_id"] != b["object"]["strategy_id"]:
        raise ValueError("different strategies")
    summary["events"] = "applicable" if schema else "not_applicable"
    if schema:
        logs = [events(cloud, a), events(local, b)]
    for name, fields in (schema or {}).get("fields", {}).items():
        if not any(log.kind.eq(name).any() for log in logs):
            checks[name] = dict(status="missing", differences=1)
            continue
        x, y = [records(log[log.kind == name]) for log in logs]
        check(name, x, y, ["time", "ordinal"], fields)
    frames = [{k: pd.read_parquet(root / "data" / (k+".parquet"))
               for k in ("orders", "positions", "balances", "results")} for root in (cloud, local)]
    for key in DIMENSIONS:
        keys, fields = dimension(key)
        x, y = [records(f[key]) for f in frames]
        check(key, x, y, keys, fields)
    config = read(local / "config/scenario.json")
    project = read(local / "config/project-run.json")
    snapshot = open_snapshot(project["snapshot_id"], root=market)
    prices = list(market_evidence(config, snapshot, frames[0]))
    save(out / "market.json", prices)
    summary["market"] = dict(snapshot=snapshot.snapshot_id, raw_differences=sum(
        r["raw"] != r["actual"] for r in prices), errors=sum(not r["match"] for r in prices))
    check("realized", list(realized(frames[0]["orders"], net=False)),
          list(realized(frames[1]["orders"], net=True)), ["time", "security"], ["gross_gain"])
    symbols = [item["security"] for item in config["universe"]]
    x, y = [list(contributions(f, symbols)) for f in frames]
    check("contributions", x, y, ["security"], ["gross", "commission"])
    x, y = [dict(series="daily", **performance(f, r, doc))
            for f, r, doc in zip(frames, reports, (a,b))]
    check("performance", [x], [y], ["series"], list(x))
    summary["checks"] = checks
    summary["analysis_ids"] = [report["analysis_id"] for report in reports]
    summary["source_measures"] = [
        {key: report["baseline"]["metrics"][key] for key in ("fees", "closed_order_realized_gains")}
        for report in reports]
    summary["coverage_gaps"] = [{k: len(v) for k,v in report["coverage_gaps"].items()}
                                  for report in reports]
    summary["excluded_dates"] = [report["coverage_gaps"] for report in reports]
    differing = [name for name, check in checks.items() if check["differences"]]
    if summary["market"]["errors"]:
        differing.append("market")
    summary["status"] = "differences" if differing else "indirect_market_evidence"
    from .log_coverage import normal_log_coverage
    source = cloud / "source"
    summary.update(normal_log_coverage(source, read(source / "manifest.json")))
    summary["review"] = "not_reviewed"
    summary["authority"] = "joinquant"
    summary["differences"] = differing
    save(out / "summary.json", summary)
    return summary


def order_differences(errors):
    order_only = [row["key"] for row in errors if row["errors"] == ["ordinal"]]
    return dict(order_only=order_only, other_differences=len(errors) - len(order_only))


def compare_deployment(args):
    """One frozen execution and one local ledger. Never promote a rehearsal."""
    import time
    from scripts.joinquant_sync import backup, shared_log, query
    from .guard_cli import verified
    from .deployment import identity, archived_form, verify_archived, folder_id
    start = time.perf_counter()
    offline = args.plan is not None
    proof = read(args.plan or args.execution)
    local = verified(args.local)
    scenario = proof["scenario"]
    token = proof["token"]
    if local.get("kind")!="M09-accounts/4" or scenario!=local["config"]:
        raise ValueError("wrong local ledger or scenario")
    from .deployment import digest
    modules=json.loads(proof["source"])["modules"]
    for name in ("m09","m09_config"):
        text=modules[name]
        if local["sources"][name+".py"] not in (digest(text),digest(text.replace("\n","\r\n"))):
            raise ValueError("wrong local source "+name)
    if token!=identity(proof["baseline"],scenario,proof["run"],proof["study"]):
        raise ValueError("wrong run")
    if (args.out.resolve().is_relative_to(args.cloud.resolve()) or args.out.exists()
            or args.out.is_symlink()):
        raise ValueError("output must be new and outside archive")
    folder=args.cloud
    if (folder.parent.name!="backtests" or folder.name!=folder_id(token)
            or folder.parent.parent.name!=scenario["project_id"]):
        raise ValueError("wrong project or archive number")
    manifest=folder/"manifest.json"
    doc=read(manifest)
    info, raw, _ = backup.inspect(folder)
    if not offline:
        verify_archived(proof,scenario,doc,folder)
    else:
        if (archived_form(proof["source"],scenario,token)!=proof["form"]
                or digest(proof["source"])!=proof["baseline"]["logic_sha256"]
                or (folder/doc["code"]["path"]).read_text("utf8").strip()!=proof["form"]["code"].strip()):
            raise ValueError("wrong rehearsal artifact")
    rows=shared_log.restore_daily(raw)
    if json.loads(json.loads(raw.splitlines()[0])["config_json"])!=scenario:
        raise ValueError("audit config differs")
    import duckdb
    from collections import defaultdict
    platform = defaultdict(lambda:defaultdict(list))
    with duckdb.connect(":memory:") as db:
        views = query.open_views(manifest,db,manifest=doc)
        for table in ("orders","positions","balances","results"):
            if table not in views:
                continue
            cursor = db.execute("SELECT * FROM "+table)
            keys = [col[0] for col in cursor.description]
            for values in cursor.fetchall():
                record = dict(zip(keys,values))
                platform[str(record["time"])[:10]][table].append(record)
    report = compare_records(local, rows, platform, json.loads(proof["source"])["settings"]["capital"])
    result=dict(offline=offline,run=proof["run"],token=token,rows=info["rows"],
                source=dict(local=str(args.local),cloud=str(folder),audit=info["sha256"]),
                seconds=time.perf_counter()-start, **report["summary"])
    save(args.out,dict(result, differences=report["differences"], normalized=report["normalized"],
                       unconfirmed=report["unconfirmed"]))
    return {"comparison":result,"out":str(args.out)}


def compare_records(local, rows, platform, capital):
    """Compare observations only. Provenance is checked separately by compare_deployment."""
    from decimal import Decimal
    scenario = local["config"]
    cloud=[e["payload"] for e in rows["events"] if e["event"]=="close"]
    differences=[]
    def compare(day,key,x,y):
        if isinstance(x,dict) and isinstance(y,dict):
            for name in sorted(x.keys()|y.keys()):
                compare(day,key+"."+name,x.get(name,"<missing>"),y.get(name,"<missing>"))
        elif isinstance(x,list) and isinstance(y,list):
            if len(x)!=len(y):
                compare(day,key+".count",len(x),len(y))
            from itertools import zip_longest
            for i,(a,b) in enumerate(zip_longest(x,y,fillvalue="<missing>")):
                compare(day,key+"["+str(i)+"]",a,b)
        elif type(x) in (int,float) and type(y) in (int,float) and x == y:
            return
        elif x!=y or type(x)!=type(y):
            if key.startswith("platform."):
                differences.append(dict(day=day,field=key,strategy_log=x,platform_table=y))
            else:
                differences.append(dict(day=day,field=key,local=x,cloud=y))
    for row in cloud:
        if row["platform"]["verified"] is not True:
            raise ValueError("unverified platform "+row["day"])
    left={v["day"]:v for v in local["daily"]}
    right={v["day"]:v for v in cloud}
    if not left or list(left)!=sorted(left) or len(left)!=len(local["daily"]):
        raise ValueError("invalid local dates")
    def calendar(day,key,expected,actual):
        value=dict(actual or {})
        if "sessions" in value:
            release=next((v for v in local["request"].get("releases",[])
                          if v["known_at"]==value["known_at"]),{})
            compare(day,key+".sessions",[d for d in release.get("days",[]) if d>day],value.pop("sessions"))
        compare(day,key,expected,value or None)
    def preview(event):
        data=event.get("preview")
        return {k:v for k,v in data.items() if k!="plan_id"} if data else data
    prepare,=[e["payload"] for e in rows["events"] if e["event"]=="prepare"]
    opens={e["payload"]["day"]:e["payload"] for e in rows["events"] if e["event"]=="open"}
    initial=next(iter(left.values()))
    before=initial["initial"]["signal_date"]
    compare(before,"initial",initial["initial"],preview(prepare))
    calendar(before,"initial_calendar",initial.get("initial_calendar"),prepare.get("calendar"))
    for day in sorted(left.keys()|right.keys()):
        if day not in left or day not in right:
            compare(day,"present",day in left,day in right)
            continue
        compare(day,"quotes",[bar[:3] for bar in left[day]["quotes"]],[bar[1:4] for bar in right[day]["raw_quotes"]])
        calendar(day,"open_calendar",left[day].get("open_calendar"),opens[day].get("calendar"))
        calendar(day,"calendar",left[day].get("calendar"),right[day].get("calendar"))
        compare(day,"preview",left[day].get("preview"),preview(right[day]))
        for key in ("orders","account","plan","rejected","scheduled","value","weights","target","traded",
                    "volatility","portfolio_vol","ma"+str(scenario["parameters"]["FastWindow"]),
                    "ma"+str(scenario["parameters"]["SlowWindow"])):
            compare(day,key,left[day].get(key),right[day].get(key))
    codes=scenario["universe"]
    normalized, unconfirmed = [], []
    def displayed(day, key, value, table):
        if value != table and round(value, 2) == table:
            normalized.append(dict(day=day, field=key, strategy_log=value, platform_table=table))
            return table
        return value

    for day in sorted(set(right) - set(platform)):
        compare(day,"platform.present",True,False)
    for day,data in sorted(platform.items()):
        event=right.get(day)
        native=event["platform"] if event else dict(cash=float(capital),total_value=float(capital),
                                                    quantities=[0]*len(codes),fees={})
        balance,=data["balances"]
        for name in ("total_value","cash"):
            key = "platform."+name
            compare(day,key,displayed(day,key,native[name],balance[name]),balance[name])
        compare(day,"platform.returns",round(native["total_value"]/float(capital)-1,6),
                round(data["results"][0]["returns"],6))
        def ordered(records):
            return sorted(records,key=lambda row:tuple(row.values()))
        expected=[dict(security=s,amount=q,price=event["raw_quotes"][i][2],pindex=0,side="long")
                  for i,(s,q) in enumerate(zip(codes,native["quantities"])) if q]
        positions=[{name:row[name] for name in ("security","amount","price","pindex","side")}
                   for row in data["positions"] if row["amount"]]
        compare(day,"platform.positions",ordered(expected),ordered(positions))
        expected=[]
        if event:
            for index, ((leg,oid),outcome) in enumerate(zip(event["requests"],event["outcomes"],strict=True)):
                if oid is None:
                    unconfirmed.append(dict(day=day, index=index, leg=leg, outcome=outcome))
                    continue
                fills=[t for t in native["trades"] if t["order"]==oid]
                value=sum(abs(t["quantity"])*Decimal(str(t["price"])) for t in fills)
                expected.append(dict(security=leg["symbol"],action="open" if leg["qty"]>0 else "close",
                                     amount=abs(leg["qty"]),filled=outcome["filled"],pindex=0,side="long",
                                     match_time=max((t["time"] for t in fills),default=None),
                                     status=outcome["status"],commission=native["fees"][str(oid)],
                                     price=float(value/outcome["filled"]) if outcome["filled"] else None))
        actual=[{name:o[name] for name in ("security","action","amount","filled","pindex","side",
                                            "match_time","status","commission","price")} for o in data["orders"]]
        for order in actual:
            if not order["filled"]:
                order["price"]=None
                order["match_time"]=None
        expected, actual = ordered(expected), ordered(actual)
        for index,(log,table) in enumerate(zip(expected,actual)):
            prefix = "platform.orders["+str(index)+"]"
            if (log["status"] == "held" and table["status"] == "done"
                    and log["amount"] == log["filled"] > 0 and log["match_time"]
                    and all(log[k] == table[k] for k in ("match_time","security","action","amount","filled","side","pindex"))):
                normalized.append(dict(day=day,field=prefix+".status",strategy_log="held",platform_table="done"))
                log["status"] = "done"
            log["commission"] = displayed(day,prefix+".commission",log["commission"],table["commission"])
        compare(day,"platform.orders",expected,actual)
    differences.sort(key=lambda x:x["day"])
    def stats(series):
        peak,dd=1.,0.
        annual={}
        for row in series:
            a=row["account"]
            peak=max(peak,a["performance_value"])
            dd=max(dd,1-a["performance_value"]/peak)
            annual[row["day"][:4]]=dict(asof=row["day"],equity=a["equity"],
                                        preserved=a["equity"]>=scenario["parameters"]["Own"])
        return dict(annual=annual,drawdown=dd,**{k:a[k] for k in (
            "performance_value","gross_annualized","net_annualized","protection_value","equity")})
    summary = dict(first=next(iter(differences),None), count=len(differences), strategy=stats(cloud),
                   local=stats(local["daily"]), completed=True, unconfirmed_orders=len(unconfirmed),
                   platform_verified=not any(d["field"].startswith("platform.") for d in differences),
                   consistent=not differences and not unconfirmed,
                   jq_fill_precision=local["request"].get("jq_fill_precision",False))
    return dict(summary=summary,differences=differences,normalized=normalized,unconfirmed=unconfirmed)


def evidence_failure(args,error):
    from scripts.joinquant_sync.backup import CoverageError
    reason=str(error)
    from scripts.joinquant_sync.archive import EvidenceMismatch
    if isinstance(error,(CoverageError,EvidenceMismatch)):
        return dict(error.difference,reason=reason)
    from .deployment import identity, folder_id
    from .delivery import safe, sha
    from scripts.joinquant_sync.archive import _manifest_references
    first=dict(day=None,field="evidence",reason=reason,expected="verified",actual="unverified",
               date_reason="场次或文件完整性未通过，无法由该证据确定首个受影响交易日")
    try:
        data=read(args.plan or args.execution)
        token=identity(data["baseline"],data["scenario"],data["run"],data["study"])
        if token!=data["token"]:
            first.update(field="token",expected=token,actual=data["token"])
        elif reason=="wrong project or archive number":
            first.update(field="archive",expected=[data["scenario"]["project_id"],folder_id(token)],
                         actual=[args.cloud.parent.parent.name,args.cloud.name])
        else:
            doc=read(safe(args.cloud,"manifest.json"))
            for key,name in (("ordinal","page_ordinal"),("receipt","url")):
                if key == "receipt" and "history" in data:
                    from .deployment import digest
                    if (data.get("history_binding") == doc["source"].get("history_binding")
                            and data["receipt_binding"] == digest(json.dumps(
                                [data[key], token, data["executed_sha256"]]))):
                        continue
                if args.execution and data[key]!=doc["source"][name]:
                    return dict(first,field="source."+name,expected=data[key],actual=doc["source"][name])
            for name in ("results","balances","positions","orders","normal_log"):
                dataset=doc["datasets"][name]
                page=dataset.get("pagination") or {}
                if page.get("terminal") is not True and dataset["status"]=="complete":
                    return dict(first,field=name+".pagination.terminal",expected=True,actual=page.get("terminal"))
                if name!="normal_log" and page.get("source")!="get_backtest."+name:
                    return dict(first,field=name+".pagination.source",expected="get_backtest."+name,actual=page.get("source"))
            for path,expected in _manifest_references(doc).items():
                file=safe(args.cloud,path)
                actual=sha(file) if file.is_file() else None
                if actual!=expected:
                    first.update(field=path,expected=expected,actual=actual)
                    break
    except (OSError,KeyError,TypeError,AttributeError,ValueError):
        # An unreadable manifest cannot establish the affected trading date.
        pass
    return first


def parity_action(args):
    options=[args.cloud_report,args.local_report,args.cloud_sha256,args.local_sha256,args.market]
    if getattr(args,"plan",None) or getattr(args,"execution",None):
        if any(options):
            raise ValueError("choose one comparison mode")
        sources=dict(local=str(args.local),cloud=str(args.cloud),proof=str(args.plan or args.execution))
        if (args.out.is_symlink() or args.out.exists() or any(
                args.out.resolve().is_relative_to(Path(path).resolve()) for path in sources.values())):
            raise ValueError("unsafe report path")
        try:
            return compare_deployment(args)
        except Exception as exc:
            if not args.out.exists():
                first=evidence_failure(args,exc)
                save(args.out,dict(status="unverified",source=sources,first=first))
            raise ValueError(str(exc)) from exc
    if not all(options):
        raise ValueError("missing standard comparison inputs")
    from .market_data.storage import publish_directory

    import hashlib

    sources = [args.cloud, args.local, args.cloud_report, args.local_report, args.market]
    if any(args.out.resolve().is_relative_to(path.resolve()) for path in sources):
        raise ValueError("output cannot modify comparison inputs")
    reports = []
    for folder, expected in [(args.cloud_report, args.cloud_sha256),
                             (args.local_report, args.local_sha256)]:
        payload = (folder / "deterministic-analysis.json").read_bytes()
        if hashlib.sha256(payload).hexdigest() != expected.lower():
            raise ValueError("analysis digest mismatch")
        reports.append(json.loads(payload))
    if args.out.exists():
        raise FileExistsError(args.out)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.out.parent) as temp:
        stage = Path(temp) / "evidence"
        summary = compare_runs(args.cloud, args.local, stage, reports, args.market)
        publish_directory(stage, args.out)
    return {"comparison": summary, "out": str(args.out)}
