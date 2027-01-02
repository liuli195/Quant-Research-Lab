"""Isolated research diagnostics. Never promote simulated financing to archived results."""
import hashlib
import json
from pathlib import Path


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def save(path, data):
    encoded = json.dumps(dict(data, digest=digest(data)), allow_nan=False)
    import os
    from tempfile import NamedTemporaryFile
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
    try:
        tmp.write_text(encoded, encoding="utf8")
        os.link(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def verified(path):
    def unique(pairs):
        fields = dict(pairs)
        if len(fields)!=len(pairs):
            raise ValueError("duplicate guard field")
        return fields
    record = json.loads(path.read_text(encoding="utf8"),object_pairs_hook=unique)
    if record.pop("digest", None) != digest(record):
        raise ValueError("invalid guard digest")
    return record


def code_files():
    scripts = Path(__file__).resolve().parents[1]
    base = scripts.parents[3] / "joinquant/strategies/strategy-002"
    return base, [base/"research/allocation.py", *sorted((base/"guard").glob("*.py"))]


def diagnostic(request, timeout=120, worker="scripts.research.guard_cli", checkpoint=None):
    import subprocess
    import sys
    import tempfile
    from scripts.project_paths import project_root
    from .local_quant_research.runner import _v2_environment

    scripts = Path(__file__).resolve().parents[1]
    if request.get("jq_fill_precision") and (
            request.get("m09") != "accounts" or request.get("scenario", {}).get("project_id") != "strategy-004"):
        raise ValueError("成交精度对照需要 strategy-004 分户场景")
    base, files = (None, []) if request.get("m09") == "accounts" else code_files()
    if "m09" in request:
        home = project_root() / "joinquant/strategies/strategy-004/research"
        if not home.is_dir() and request.get("scenario", {}).get("project_id") != "strategy-004":
            home = scripts.parents[3] / "joinquant/strategies/strategy-004/research"
        if base is None:
            base = home
        files.extend(home / name for name in ("m09_config.py", "m09.py", "m09_local.py"))
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        code = work / "strategy"
        code.mkdir()
        sources = {}
        for file in files:
            if file.is_symlink() or not file.resolve().is_relative_to((home if file.name.startswith("m09") else base).resolve()):
                raise ValueError("unsafe guard source")
            raw = file.read_bytes()
            (code/file.name).write_bytes(raw)
            sources[file.name] = hashlib.sha256(raw).hexdigest()
        env = _v2_environment(project_root(), work)
        env["PYTHONPATH"] = str(scripts.parent)
        command = [sys.executable, "-B", "-m", worker]
        if checkpoint:
            import threading
            with tempfile.TemporaryFile() as errors, subprocess.Popen(
                    command,cwd=work,env=env,encoding="utf8",stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,stderr=errors) as process:
                timer = threading.Timer(timeout,process.kill)
                timer.start()
                try:
                    process.stdin.write(json.dumps(dict(request,stream=True)))
                    process.stdin.close()
                    for line in process.stdout:
                        message = json.loads(line)
                        if "checkpoint" in message:
                            checkpoint(message["checkpoint"],sources)
                        else:
                            result = message
                    if process.wait():
                        errors.seek(0)
                        raise ValueError(errors.read().decode(errors="replace")[-5000:])
                    return dict(result,sources=sources,request=request)
                finally:
                    timer.cancel()
                    if process.poll() is None:
                        process.kill()
        proc = subprocess.run(command,
                              cwd=work, input=json.dumps(request), encoding="utf8",
                              env=env, capture_output=True, timeout=timeout)
        if proc.returncode:
            raise ValueError(proc.stderr[-5000:])
        return dict(json.loads(proc.stdout), sources=sources, request=request)


def funding_amount(scheme):
    if scheme in ("D", "F"):
        return 350000
    if scheme in ("E", "G"):
        return 0
    if scheme.startswith("fixed-"):
        value = int(scheme[6:])
        if 0 <= value <= 700000 and scheme == f"fixed-{value}":
            return value
    raise ValueError("invalid funding")


def run(args):
    if args.jq_fill_precision and args.m09 != "accounts":
        raise ValueError("成交精度对照只适用于004分户账")
    if args.calendar is not None and args.m09 != "accounts":
        raise ValueError("calendar needs M09 accounts")
    if args.scenario is not None and (args.m09 != "accounts" or args.ordinary is not None or args.limits is not None):
        raise ValueError("M09 scenario cannot be combined with overrides")
    if (args.ordinary is not None or args.limits is not None) and args.m09 != "accounts":
        raise ValueError("ordinary needs m09")
    if args.m09:
        if (not args.until or args.ma or args.facility or args.seed is not None or args.first_cut
                or args.rule or args.line or args.confirm or args.wait is not None
                or args.defer is not None or args.cost != "normal"):
            raise ValueError("m09 needs dates only")
        request = dict(m09=args.m09, snapshot=args.snapshot, start=args.start, until=args.until)
        if args.m09 == "accounts":
            if args.scenario is not None:
                from .delivery import read
                config = read(args.scenario)
                if (not isinstance(config, dict) or config.get("project_id") not in ("m09","strategy-004")
                        or not isinstance(config.get("scenario_id"), str) or not config["scenario_id"]):
                    raise ValueError("expected selected M09 scenario")
                request["scenario"] = config
            if args.calendar is not None:
                from .delivery import read
                request["releases"] = read(args.calendar)
            if args.jq_fill_precision:
                request["jq_fill_precision"] = True
            request["ordinary"] = args.ordinary
            request["limits"] = {} if args.limits is None else args.limits
        result = diagnostic(request)
        save(args.out, result)
        return result["summary"]
    if args.ma:
        if len(args.ma)!=1:
            raise ValueError("duplicate ma")
        args.ma = args.ma[0]
    if args.ma and (not args.until or args.first_cut or args.pure_index or args.rule or args.line
                    or args.confirm or args.wait is not None or args.defer is not None
                    or (args.funding,args.facility,args.cost)!=("C","capacity","normal")):
        raise ValueError("ma needs continuous capacity:C without other protection")
    args.wait, args.defer = args.wait or 0, args.defer or 0
    if args.pure_index:
        if (not args.until or args.facility or args.seed is not None or args.cost != "normal"
                or args.rule or args.line or args.first_cut or args.confirm or args.wait or args.defer):
            raise ValueError("pure index needs dates only")
        result = diagnostic(dict(pure_index=True, snapshot=args.snapshot, start=args.start, until=args.until))
        save(args.out, result)
        return result["summary"]
    if args.first_cut and (not args.until or args.rule or args.line or args.confirm or args.wait or args.defer
                           or (args.funding,args.facility,args.cost)!=("C","capacity","normal")):
        raise ValueError("first-cut requires continuous capacity:C normal without recovery options")
    if args.confirm and (not args.until or args.rule not in (2,6) or args.line!=8 or args.wait or args.defer):
        raise ValueError("confirmation requires continuous rule 2/6 at 8 without waits")
    if args.seed is not None and (not (args.rule or args.first_cut or args.ma) or not args.until):
        raise ValueError("seed requires continuous protection")
    if args.until:
        if not args.funding or not args.facility:
            raise ValueError("continuous funding needs scheme and facility")
        request = {k:getattr(args,k) for k in ("snapshot","start","until","funding","facility","cost")}
        if args.ma:
            request["ma"] = args.ma
        elif args.first_cut:
            request["guard"] = [args.first_cut]
        elif any((args.rule, args.line, args.wait, args.defer)):
            if (args.funding,args.facility,args.cost) != ("C","capacity","normal") or not (args.rule and args.line):
                raise ValueError("continuous protection requires capacity:C normal, rule and line")
            request["guard"] = [args.rule, args.line, args.wait, args.defer]
            if args.confirm:
                request["guard"].append(args.confirm)
        if args.seed is not None:
            request["seed"] = args.seed
        result = diagnostic(request)
        save(args.out, result)
        return result["summary"]
    if args.facility:
        raise ValueError("facility requires until")
    if args.funding:
        if args.rule or args.line or args.wait or args.defer:
            raise ValueError("funding excludes protection")
        args.broker = funding_amount(args.funding)
    elif args.broker not in (0, 350000, 700000):
        raise ValueError("invalid fixed broker")
    request = dict(snapshot=args.snapshot, start=args.start, broker=args.broker, cost=args.cost)
    if bool(args.rule) != bool(args.line) or (not args.rule and (args.wait or args.defer)) or (not args.broker and args.defer):
        raise ValueError("inapplicable protection settings")
    request.update(rule=args.rule, line=args.line, wait=args.wait, defer=args.defer)
    if args.funding:
        request["funding"] = args.funding
    result = diagnostic(request)
    save(args.out, result)
    return result["summary"]


def check_funding(data):
    from datetime import date

    initial = funding_amount(data["funding"])
    limit = initial if data["funding"].startswith("fixed-") else 700000
    if data["broker"] != initial or data["limit"] != limit:
        raise ValueError("invalid funding balance")
    start = expected = date.fromisoformat(data["start"])
    debt_days = 0.
    previous = initial
    for row in data["daily"]:
        day = date.fromisoformat(row["day"])
        until = date.fromisoformat(row["through"])
        if (day != expected or until < day or row["bank"] != 300000
                or not -.005 <= row["broker"] <= limit+.005 or not 0 <= row["target"] <= limit
                or abs(row["excess"] - max(0., row["broker"] - row["target"])) > .005
                or row["excess_reason"] not in (None, "blocked", "rounding")
                or (row["excess"] > .005) != (row["excess_reason"] in ("blocked", "rounding"))
                or not 0 <= row["repaid"] <= previous+.005
                or not 0 <= row["drawn"] <= row["bought"]+.005):
            raise ValueError("invalid financing balance")
        debt_days += row["broker"] * (until-day).days
        if (row["broker_interest"] != round(debt_days * .04/365, 2)
                or row["bank_interest"] != round(12000 * (until-start).days/365, 2)):
            raise ValueError("financing interest mismatch")
        expected, previous = until, row["broker"]


def check_settlement(settlement, bank, broker, detailed):
    liquid = settlement["liquid"]
    paid = min(liquid, broker)
    bank_paid = min(bank, liquid - paid)
    unpaid = round(bank + broker - bank_paid - paid, 2)
    if (liquid < 0 or broker < 0
            or abs(settlement["bank_due"] - bank) > .005
            or abs(settlement["broker_due"] - broker) > .005
            or abs(settlement["broker_paid"] - paid) > .005
            or abs(settlement["bank_paid"] - bank_paid) > .005
            or settlement["unpaid"] != unpaid
            or detailed and (settlement["bank_unpaid"] != round(bank - bank_paid, 2)
                             or settlement["broker_unpaid"] != round(broker - paid, 2))):
        raise ValueError("terminal balance mismatch")
    return unpaid


def check(data):
    if "funding" in data:
        check_funding(data)
    previous = data["broker"]
    for d in data["daily"]:
        debt = d["bank"] + d["broker"] + d["bank_interest"] + d["broker_interest"]
        if (abs(d["assets"] - d["cash"] - d["held"] - d["pending"]) > .005
                or abs(d["assets"] - debt - d["equity"]) > .005
                or abs(previous - d["repaid"] + d["drawn"] - d["broker"]) > .005
                or abs(d["reference"] - data["broker"] + d["broker"] - d["assets"]) > .005):
            raise ValueError("guard balance mismatch")
        previous = d["broker"]
    summary = data["summary"]
    settlement = summary["settlement"]
    liquid = settlement["liquid"]
    broker = d["broker"] + d["broker_interest"]
    bank = d["bank"] + d["bank_interest"]
    unpaid = check_settlement(settlement, bank, broker, "funding" in data)
    net = round(d["equity"] - summary["exit_cost"], 2)
    if "funding" in data and (
            summary["pending_claim"] != (d["pending"] > .005)
            or summary["blocked"] != (summary["pending_claim"] or summary["blocked_sale"])):
        raise ValueError("terminal balance mismatch")
    if (liquid < 0 or liquid > d["assets"] + .005
            or (not summary["blocked"] and abs(max(0., d["assets"] - summary["exit_cost"]) - liquid) > .005)
            or summary["net"] != net
            or summary["success"] is not (net >= 500000 and not summary["blocked"] and not unpaid)
            or any(abs(d[key] - summary[key]) > .005
                   for key in ("equity", "bank_interest", "broker_interest"))):
        raise ValueError("terminal balance mismatch")


def replay_single(data):
    replay = diagnostic(data["request"])
    # Last released strategy before the grid. Never admit new periods under an old source.
    from .continuous_paths import MA
    if (digest(data["sources"])=="bf2ed61dc902e640b287584c6ab0ee912b91cd86de7b2d89ffb41eb5e4b635a9"
            and ("ma" not in data["request"] or data["request"]["ma"] in MA)):
        replay["sources"] = data["sources"]
    return replay


def inspect(args):
    data = verified(args.source)
    if data.get("kind") in ("M09-accounts/1", "M09-accounts/2", "M09-accounts/3") and args.action == "guard-read":
        markers = {"initial_calendar","calendar","open_calendar","calendar_warning"}
        if ("releases" in data.get("request",{}) or not data.get("daily")
                or any(markers.intersection(row) or not row.get("account") or
                       "gross_annualized" in row["account"] for row in data["daily"])):
            raise ValueError("mixed M09 result versions")
        return dict(data, legacy=True, verified=False)
    if data.get("kind") in ("M09-index/1", "M09-signals/1", "M09-accounts/4"):
        if digest(replay_single(data)) != digest(data):
            raise ValueError("index replay mismatch")
        return data if args.action == "guard-read" else {"verified": True, "summary": data["summary"]}
    if data.get("kind") == "M09-continuous/1":
        replay = replay_single(data)
        # Only reviewed source versions with their original request layouts.
        previous = {
            "8130e26c0e541ffce1b56b7894ebbe08ffe698b113c221d3c52a0f4490d72a96": (0,2),
            "164a3dca5fc2d92df4c5c5ea6fdbc19d58dc744df9704ed9d8adaefa726989c1": (0,2,4,5,1),
            "7616e3f64d9b856c60d44daba6a3bf3db565af5c3605360c6b96ddfaa46eb1e1": (0,2,4),
            "eb1b2fbdaeef0bf5aaf941205879ff580193c43d8c9109ef737ab574f9c06266": (0,2,4,5),
        }
        if "ma" not in data["request"] and len(data["request"].get("guard", [])) in previous.get(digest(data["sources"]), ()):
            replay["sources"] = data["sources"]
        if digest(replay) != digest(data):
            raise ValueError("continuous replay mismatch")
        return data if args.action == "guard-read" else {"verified": True, "summary": data["summary"]}
    if data.get("kind") != "M09-year/1" or not data["daily"]:
        raise ValueError("unexpected guard result")
    check(data)
    if args.action == "guard-read":
        return data
    return {"verified": True, "summary": data["summary"]}


def register_guard(commands):
    cmd = commands.add_parser("guard-run")
    cmd.add_argument("--snapshot", required=True)
    cmd.add_argument("--until")
    cmd.add_argument("--seed", type=int)
    cmd.add_argument("--facility", choices=("fixed", "capacity"))
    cmd.add_argument("--start", required=True)
    source = cmd.add_mutually_exclusive_group(required=True)
    source.add_argument("--broker", type=int)
    source.add_argument("--m09", dest="m09", action="store_const", const="accounts")
    cmd.add_argument("--jq-fill-precision", action="store_true", help="实验用，基金成交三位、股票两位，半档暂按取偶")
    cmd.add_argument("--scenario", type=Path)
    cmd.add_argument("--calendar", type=Path)
    cmd.add_argument("--ordinary", type=int)
    cmd.add_argument("--limits", type=json.loads)
    source.add_argument("--m09-signals", dest="m09", action="store_const", const="signals")
    source.add_argument("--pure-index", action="store_true")
    source.add_argument("--funding")
    cmd.add_argument("--cost", choices=("normal", "commission", "slippage", "delay"), default="normal")
    cmd.add_argument("--rule", type=int, choices=range(7), default=0)
    cmd.add_argument("--line", type=int, choices=(5,6,7,8), default=0)
    cmd.add_argument("--first-cut", choices=tuple("ABCDEF"))
    from .continuous_paths import MA, GRID
    cmd.add_argument("--ma", choices=tuple(MA)+tuple(GRID), action="append")
    cmd.add_argument("--confirm",type=int,choices=(10,20))
    for flag in ("--wait", "--defer"):
        cmd.add_argument(flag, type=int, choices=(0,20))
    cmd.add_argument("--out", type=Path, required=True)
    cmd.set_defaults(handler=run)
    for name in ("guard-verify", "guard-read"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--source", type=Path, required=True)
        cmd.set_defaults(handler=inspect)

def run_m09(request):
    import m09_local
    if request.get("m09") == "signals":
        from .market_data.query import decision_snapshots
        with decision_snapshots():
            return m09_local.run(request)
    return m09_local.run(request)


if __name__ == "__main__":
    import sys
    from .local_quant_research.strategy_loader import load_strategy
    request = json.load(sys.stdin)
    if request.get("m09") != "accounts":
        strategy = load_strategy(Path.cwd(), dict(root="strategy", module="guard_engine", symbol="MODULE"))
    if "m09" in request:
        sys.path.insert(0, str(Path.cwd() / "strategy"))
        result = run_m09(request)
    else:
        result = strategy.module.diagnostic(request)
    print(json.dumps(result, allow_nan=False))
