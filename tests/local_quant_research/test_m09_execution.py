"""Offline M09 entry points on synthetic data only."""
import pytest

from test_allocation import allocation
from test_gold import LOCAL, SCRIPTS
from test_guard import snapshot as mixed_snapshot
from test_multiyear import START, alter

pytestmark = pytest.mark.real


def local_worker(command, **kwargs):
    """Run the guard's staged strategy with fresh modules and the same JSON inputs."""
    import json
    import subprocess
    import sys
    from scripts.research.local_quant_research.strategy_loader import load_strategy

    work = kwargs["cwd"]
    request = json.loads(kwargs["input"])
    code = work / "strategy"
    names = {path.stem for path in code.glob("*.py")}
    previous = {name: sys.modules.pop(name) for name in names if name in sys.modules}
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.chdir(work)
            patch.syspath_prepend(str(code))
            if request.get("m09") != "accounts":
                strategy = load_strategy(work, dict(root="strategy", module="guard_engine", symbol="MODULE"))
            if "m09" in request:
                from scripts.research.guard_cli import run_m09
                result = run_m09(request)
            else:
                result = strategy.module.diagnostic(request)
            return subprocess.CompletedProcess(command, 0, json.dumps(result, allow_nan=False), "")
    finally:
        for name in names:
            sys.modules.pop(name, None)
        sys.modules.update(previous)


def cli(root, script, *args, ok=True):
    """Keep parsing, source checks, calculations and replay, reusing library imports."""
    import json
    import subprocess
    import sys
    from contextlib import redirect_stdout, redirect_stderr
    from io import StringIO
    from scripts.research import actions
    from scripts.research.local_quant_research import cli as research
    from scripts.research.market_data import cli as market_data

    entry = {LOCAL: research.main, SCRIPTS + "research/market_data/cli.py": market_data.main}
    original = subprocess.run

    def run(command, *positional, **kwargs):
        if command == [sys.executable, "-B", "-m", "scripts.research.guard_cli"]:
            return local_worker(command, **kwargs)
        return original(command, *positional, **kwargs)

    output, errors = StringIO(), StringIO()
    with pytest.MonkeyPatch.context() as patch, redirect_stdout(output), redirect_stderr(errors):
        patch.chdir(root)
        patch.setenv("QUANT_PROJECT_ROOT", str(root))
        patch.setattr(research, "REPO_ROOT", root)
        patch.setattr(actions, "ROOT", root)
        patch.setattr(subprocess, "run", run)
        result = entry[script](list(map(str, args)))
    assert (result == 0) == ok, errors.getvalue() + output.getvalue()
    return json.loads(output.getvalue()) if ok else errors.getvalue() + output.getvalue()


def snapshot(root):
    return mixed_snapshot(root, command=cli)


@pytest.fixture
def market(allocation):
    root, _ = allocation
    return root, snapshot(root)


def check_total_path(rows):
    """Reconstruct each day from cash, quantities and settlements, without using guard NAV."""
    from datetime import date
    from collections import defaultdict
    prior_assets, prior_debt, prior_paid, value = 800000., 0., 0., 1.
    net_values = [value]
    before = 1.
    previous = None
    sold = collected = cleared = False
    accrued = 0.
    for row in rows:
        day = date.fromisoformat(row["day"])
        elapsed = (day-previous).days if previous else 0
        cost = (elapsed or 1)*12000/365 + elapsed*prior_debt*.04/360
        account, opening = row["account"], row["plan"]["opening"]
        quotes = row["quotes"]
        accrued += elapsed*prior_debt*.04/360
        assert account["interest"][1] == pytest.approx(accrued, abs=1e-6)
        if row["day"] == "2024-01-19":
            assert opening["due"][1] < accrued
        if row["day"] == "2024-01-22":  # Saturday the 20th rolls forward
            assert opening["due"][1] == pytest.approx(accrued)
        unbilled = sum(contract[4] for contract in account["contracts"])
        assert account["paid"][1] + account["arrears"] + unbilled == pytest.approx(accrued,abs=1e-6)
        if accrued > .005 and not account["contracts"] and account["arrears"] < .005:
            assert account["paid"][1] == pytest.approx(accrued,abs=.005)
            cleared = True
        capital = sum(opening["cash"]) + account["pending"] + sum(x[2] for x in account["dividends"])
        for holdings in opening["positions"]:
            capital += sum(n*p[0] for n,p in zip(holdings,quotes,strict=True))
        paid = opening["paid"][1] - prior_paid
        collected |= paid > .005
        gross = capital + prior_debt - opening["debt"] + paid
        assert gross == pytest.approx(account["opening_assets"],abs=.00001)
        before *= gross/prior_assets
        value *= (gross-cost)/prior_assets
        owed = defaultdict(float)
        for j, principal, _, _, interest, _ in opening["contracts"]:
            owed[j] += principal + interest
        unpaid = opening["due"][1]-opening["paid"][1]
        for trade in row["orders"]:
            j = trade["j"]
            if trade["method"] == "finance":
                capital += trade["amount"]
            loss = (trade["price"]-quotes[j][0])*trade["qty"] + trade["fee"]
            before *= (capital-loss)/capital
            value *= (capital-loss)/capital
            capital -= loss
            if trade["qty"] < 0 and trade["owner"] == 1:
                proceeds = trade["amount"]-trade["fee"]
                sweep = min(unpaid,proceeds)
                unpaid -= sweep
                capital -= sweep
                # Ordinary sales repay the same security. Dedicated repayment
                # sales draw down the combined balance until the last fill.
                dedicated = trade["method"] == "repay"
                available = sum(owed.values()) if dedicated else owed[j]
                repayment = min(proceeds-sweep,available)
                if dedicated:
                    owed.clear()
                    owed[None] = available-repayment
                else:
                    owed[j] -= repayment
                sold |= repayment > .005
                capital -= repayment
        change = sum(n*(p[1]-p[0]) for holdings in account["positions"]
                     for n,p in zip(holdings,quotes,strict=True))
        before *= (capital+change)/capital
        value *= (capital+change)/capital
        net_values.append(value)
        assert account["gross_value"] == pytest.approx(before,abs=1e-9)
        span = (day-date.fromisoformat(rows[0]["day"])).days+1
        if span>=365:
            a,b=before**(365/span)-1,value**(365/span)-1
            assert account["gross_annualized"]==pytest.approx(a,abs=1e-9)
            assert account["net_annualized"]==pytest.approx(b,abs=1e-9)
            assert account["annualized_gap_pp"]==pytest.approx(100*(a-b),abs=1e-8)
        else:
            assert all(account[k] is None for k in ("gross_annualized","net_annualized","annualized_gap_pp"))
        assert account["performance_value"] == pytest.approx(value,abs=1e-9), day
        prior_assets, prior_debt, prior_paid = account["assets"], account["debt"], account["paid"][1]
        previous = day
    assert sold and collected and cleared
    return net_values


def check_risk_metrics(net_values, metrics):
    """Use the independently reconstructed path, including the initial unit value."""
    import math
    import statistics
    from itertools import accumulate, pairwise

    returns = [end / start - 1 for start, end in pairwise(net_values)]
    assert len(returns) == 100 and min(returns) < 0 < max(returns)
    peaks = accumulate(net_values, max)
    drawdown = max(1 - value / peak for value, peak in zip(net_values, peaks, strict=True))
    volatility = statistics.stdev(returns) * math.sqrt(252)
    downside = math.sqrt(statistics.mean(min(change, 0) ** 2 for change in returns) * 252)
    mean = statistics.mean(returns) * 252
    assert metrics["max_drawdown"] == pytest.approx(drawdown)
    assert metrics["annualized_volatility"] == pytest.approx(volatility)
    assert metrics["sharpe"] == pytest.approx(mean / volatility)
    assert metrics["sortino"] == pytest.approx(mean / downside)


def calendar_args(root):
    import csv,json
    with (root/"prices.csv").open(encoding="utf-8-sig") as stream:
        days=sorted({r["date"] for r in csv.DictReader(stream)})
    path=root/"known.json"
    path.write_text(json.dumps([dict(source="fixture",known_at="2000-01-01T00:00",
                                      days=days,through=days[-1])]))
    return ["--calendar",path]


def run(root, source, mode, *options, end="2024-06-28"):
    out = root / (mode + ".json")
    cli(root, LOCAL, "guard-run", "--snapshot", source, "--start", START,
        "--until", end, mode, *(calendar_args(root) if mode=="--m09" else []), *options, "--out", out)
    from scripts.research.guard_cli import verified
    return verified(out)


@pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)
def test_decisions(market, monkeypatch):
    from scripts.research.market_data import query
    opened = []
    original = query.validate_snapshot

    def track(*args, **kwargs):
        view = original(*args, **kwargs)
        opened.append(view.snapshot_id)
        return view

    monkeypatch.setattr(query, "validate_snapshot", track)
    root, source = market
    prior = run(root, source, "--pure-index", end="2024-04-10")
    opened.clear()
    result = run(root, source, "--m09-signals", end="2024-04-10")
    initial = len(opened)
    for row, old in zip(result["daily"], prior["daily"], strict=True):
        assert row["value"] == pytest.approx(old["value"])
        assert row["weights"] == pytest.approx(old["weights"])
        assert row["traded"] == old["traded"]
    assert result["daily"][0]["action"] == "hold"
    assert result["daily"][0]["peak"] >= 1500000
    assert result["daily"][62]["ma100"] is None
    assert result["daily"][63]["ma100"] is not None
    out = root / "--m09-signals.json"
    assert cli(root, LOCAL, "guard-verify", "--source", out)["verified"]
    verified_count = len(opened)
    alter(out, lambda x: x["daily"][0].update(value=42))
    assert "mismatch" in cli(root, LOCAL, "guard-verify", "--source", out, ok=False)
    assert (initial, verified_count, len(opened)) == (1, 2, 3)


@pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)
def test_pause_in_history(allocation):
    import csv
    import json
    root, _ = allocation
    path = root / "prices.csv"
    with path.open() as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        if row["date"] == "2023-06-15":
            row["paused"] = "1"
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    source = snapshot(root)
    out = root / "pause.json"
    cli(root, LOCAL, "guard-run", "--snapshot", source, "--start", "2024-01-15",
        "--until", "2026-05-29", "--m09-signals", "--out", out)
    days = json.loads(out.read_bytes())["daily"]
    jan = next(i for i, d in enumerate(days) if d["day"].startswith("2026"))
    assert days[jan]["peak"] >= days[jan-1]["peak"]
    assert days[0]["portfolio_vol"] >= 0
    assert any(d["action"] == "exit" for d in days)
    assert any(d["action"] == "restore" for d in days)
    assert all(d["peak"] >= d["protection_value"] for d in days)


@pytest.fixture
def shock_market(allocation):
    # Two successive declines followed by recovery on an otherwise unchanged path.
    import pandas as pd
    root, _ = allocation
    path = root / "prices.csv"
    data = pd.read_csv(path)
    for day, factor in (("2024-01-18", .93), ("2024-01-19", .93), ("2024-04-11", 1.20)):
        after = data.date > day
        data.loc[after, ["open", "pre_close", "high", "low"]] *= factor
        data.loc[data.date >= day, "close"] *= factor
    data["high"] = data[["open", "close"]].max(axis=1) + .01
    data["low"] = data[["open", "close"]].min(axis=1) - .01
    data.to_csv(path, index=False)
    return root, snapshot(root)


@pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)
def test_accounts(shock_market):
    import os
    from test_gold import cli as public_cli
    from scripts.research.guard_cli import verified

    root, source = shock_market
    out = root / "--m09.json"
    command = public_cli if os.environ.get("M09_EXTERNAL_ACCOUNTS") == "1" else cli
    summary = command(root, LOCAL, "guard-run", "--snapshot", source, "--start", START,
                      "--until", "2024-01-22", "--m09", *calendar_args(root),
                      "--ordinary", "2000", "--out", out)
    record = verified(out)
    assert record["request"]["ordinary"] == 2000 and record["request"]["m09"] == "accounts"
    assert summary == {"status": "complete", **record["summary"]}
    rows = record["daily"]
    assert cli(root, LOCAL, "guard-verify", "--source", root/"--m09.json")["verified"]
    first = rows[0]["account"]
    assert all(sum(wallet) > 0 for wallet in first["positions"])
    assert 0 < first["debt"] < 1350000
    assert rows[-1]["account"]["paid"][0] == 0
    # The closing balance includes interest on both Jan 2 and Jan 22.
    assert len(rows) == 15 and rows[-2]["day"] == "2024-01-19" and rows[-1]["day"] == "2024-01-22"
    assert rows[-1]["account"]["interest"][0] == pytest.approx(21*12000/365)
    friday, monday = rows[-2:]
    assert friday["account"]["action"] == "exit"
    assert monday["plan"]["reason"] == "exit" and monday["orders"]
    assert not any(map(sum, monday["account"]["positions"]))
    assert friday["plan"]["opening"]["due"][1] < friday["account"]["interest"][1]
    assert monday["plan"]["opening"]["due"][1] == pytest.approx(monday["account"]["interest"][1])
    assert monday["account"]["paid"][1] > friday["account"]["paid"][1]
    for row in rows:
        book = row["account"]
        assert min(book["cash"]) >= -.005 and 0 <= book["debt"] <= 1350000
        assert book["equity"] == pytest.approx(book["assets"]-300000-book["debt"]-sum(book["interest"])+sum(book["paid"]))
        assert all(x["symbol"] != "159985.XSHE" for x in row["orders"] if x["method"] == "finance")


@pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)
def test_no_market_exposure(market):
    from test_m09_revision import baseline
    root, source = market
    selected = root/"cash.json"
    cli(root,LOCAL,"expand","--baseline",baseline(root, Own=1, Bank=0),
        "--axis","parameters.FacilityLimit=[0]","--select","case-1","--out",selected)
    data = run(root, source, "--m09", "--scenario", selected, end="2024-01-05")
    assert all(not row["orders"] for row in data["daily"])
    metrics = data["summary"]
    assert metrics["gross_annualized"] is metrics["net_annualized"] is None
    assert metrics["annualized_gap_pp"] is None and metrics["gross_return"]==0.
    assert all(r["account"]["gross_value"]==1. for r in data["daily"])
    year=metrics["annual"]["2024"]
    assert year["gross_value"]==year["performance_value"]==1.
    assert metrics["max_drawdown"] == metrics["net_return"] == metrics["annualized_volatility"] == 0.
    assert all(metrics[k] is None for k in ("annualized","sharpe","sortino","calmar"))


@pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)
def test_limits(market):
    root, source = market
    rows = run(root, source, "--m09", "--limits",
               '{"broker":300000,"frozen":10000,"per_symbol":{"600900.XSHG":0}}')["daily"]
    assert 0 < rows[0]["account"]["debt"] <= 290000
    assert not any(o["method"] == "finance" and o["j"] == 5 for r in rows for o in r["orders"])
    assert any(r["account"]["dividends"] for r in rows)
    out = root/"--m09.json"
    alter(out, lambda data: data.update(kind="M09-accounts/2"))
    assert "mixed" in cli(root, LOCAL, "guard-read", "--source", out, ok=False)
    def mixed_initial(data):
        data["request"].pop("releases")
        for row in data["daily"]:
            for k in ("calendar","open_calendar","calendar_warning"):
                row.pop(k,None)
    alter(out,mixed_initial)
    assert "mixed" in cli(root, LOCAL, "guard-read", "--source", out, ok=False)
    assert "unexpected" in cli(root, LOCAL, "guard-verify", "--source", out, ok=False)
    # Minimal read-only projection from the original 70w v3 archive.
    from scripts.research.guard_cli import save
    old=root/"original-v3.json"
    save(old,dict(kind="M09-accounts/3",request={"m09":"accounts"},
                  daily=[dict(day="2024-01-02",account={"calendar_incomplete":False,
                                                        "maturity_gap":0.0})]))
    legacy=cli(root, LOCAL, "guard-read", "--source", old)
    assert legacy["legacy"] and not legacy["verified"]


@pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)
@pytest.mark.parametrize("ceiling",[700000,1350000])
def test_same_market(shock_market, repo_root, monkeypatch,ceiling):
    """Same synthetic corporate actions and mock fills, actual command and callbacks."""
    import json
    import pandas as pd
    from test_m09_platform import Host
    root, source = shock_market
    from time import perf_counter
    created = perf_counter()
    host = Host(repo_root, monkeypatch)
    startup = perf_counter()-created
    base = root/"inputs/base.json"
    base.parent.mkdir(exist_ok=True)
    base.write_text(json.dumps(dict(project_id="m09")))
    selected = root/"selected.json"
    cli(root,LOCAL,"expand","--baseline",base,"--axis","parameters.FacilityLimit=[700000,1350000]",
        "--select","case-1" if ceiling==700000 else "case-2","--out",selected)
    host.callbacks["open"].__globals__["SCENARIO"] = json.loads(selected.read_bytes())
    created = perf_counter()
    host.start_experiment()
    startup += perf_counter()-created
    data = pd.read_csv(root/"prices.csv", parse_dates=["date"], float_precision="round_trip").rename(
        columns={"date":"time", "security":"code"})
    host.frame = data[data.code.isin(host.codes)]
    host.g.calendar = sorted(set(host.frame.time.dt.strftime("%Y-%m-%d")))
    host.dates = pd.DatetimeIndex(host.g.calendar)
    for event in pd.read_csv(root/"actions.csv").itertuples():
        if event.security not in host.codes:
            continue
        j = event.security
        if event.event_type == "split":
            # Split is applied on the first resumed quote in this fixture.
            effective = host.frame[(host.frame.code == event.security) &
                                   (host.frame.time >= event.ex_date) & (host.frame.paused == 0)]
            applied = str(effective.time.min().date())
            host.app["SPLITS"].setdefault(applied, {})[j] = event.split_ratio
            host.app["SPLIT_ANNOUNCEMENTS"].setdefault(event.effective_date, {})[j] = (event.announcement_date, event.split_ratio)
        else:
            host.app["DIVIDENDS"].append((j, event.record_date, event.ex_date, event.pay_date,
                                          event.cash_per_share))
    original = host.order

    def simulated(code, qty):
        result = original(code, qty)
        result.price *= 1.0005 if qty > 0 else .9995
        return result

    host.callbacks["open"].__globals__["order"] = simulated
    start=perf_counter()
    end = "2024-06-04" if ceiling == 700000 else START
    cli(root,LOCAL,"guard-run","--snapshot",source,"--start",START,"--until",end,
        "--m09",*calendar_args(root),"--scenario",selected,"--out",root/"--m09.json")
    elapsed=perf_counter()-start
    started_read = perf_counter()
    from scripts.research.guard_cli import verified
    report=verified(root/"--m09.json")
    read = perf_counter()-started_read
    rows=report["daily"]
    assert report["kind"]=="M09-accounts/4"
    metrics=report["summary"]
    assert metrics["net_return"]==pytest.approx(rows[-1]["account"]["performance_value"]-1)
    assert rows[-1]["day"] == end
    assert (rows[0]["account"]["debt"] > 700000) == (ceiling > 700000)
    assert metrics["annualized"] is None and metrics["annual"]["2024"]["partial"]
    if ceiling > 700000:
        assert len(rows) == 1 and rows[0]["orders"]
        return
    check_risk_metrics(check_total_path(rows), metrics)
    start=perf_counter()
    assert cli(root,LOCAL,"guard-verify","--source",root/"--m09.json")["verified"]
    verify=perf_counter()-start
    def compare(x, y, key):
        if isinstance(y, dict):
            assert set(x) == set(y), key
            for k in y:
                compare(x[k], y[k], key+"."+k)
        elif isinstance(y, list):
            assert len(x) == len(y), key
            for i, (v, w) in enumerate(zip(x, y, strict=True)):
                compare(v, w, key+"."+str(i))
        elif ".solution.exact." in key or key.endswith(".solution.exact_budget"):
            # Text encodes rational amounts. Different input price tails
            # may shift an endpoint by one float, never a lot or closure.
            from fractions import Fraction
            assert abs(Fraction(x)-Fraction(y)) < Fraction(1,10**8), key
        elif isinstance(y, float):
            assert x == pytest.approx(y, rel=0, abs=1e-9 if abs(y)<1 else 1e-6), key
        else:
            assert x == y, key

    delivered = []
    api = host.callbacks["open"].__globals__
    api["BACKTEST_NOTIFY"]="all"
    host.context.run_params.type="full_backtest"
    from types import SimpleNamespace
    api["FeishuRelayTools"] = SimpleNamespace(report_signal_plan=lambda msg: delivered.append(msg) or True)
    from test_m09_platform import OfflineProfile
    # Exercise actual disk appends and final reads in the isolated repository.
    journal = root/"offline.jsonl"
    journal.touch(exist_ok=False)
    write = api["write_file"]
    def append(path,text,append):
        write(path,text,append)
        with journal.open("a",encoding="utf8",newline="") as log:
            log.write(text)
    api["write_file"] = append
    api["read_file"] = lambda path: journal.read_bytes().decode("utf8")
    profile=OfflineProfile(host)
    profile.start(START)
    previous_day = host.g.closed
    previous_id = host.g.forecast["plan_id"]
    first = rows[0]["initial"]
    compare(host.g.forecast["notice"], first["notice"], "initial")
    for row in rows:
        host.logs.clear()
        delivered.clear()
        day = row["day"]
        offset=len(host.files[host.g.audit_path])
        # This fixture injects confirmed units directly on resumption. Its
        # synthetic announcement is only available that same day.
        for ex, events in host.app["SPLIT_ANNOUNCEMENTS"].items():
            for code in events:
                if events[code][0] == day and code in host.app["SPLITS"].get(day, {}):
                    host.g.confirmed.add((ex, code))
        profile.day(day)
        logs=[json.loads(line) for batch in host.files[host.g.audit_path][offset:].splitlines()
              for line in json.loads(batch)["data"].splitlines()]
        assert [x["event"] for x in logs[:2]] == ["open", "close"], day
        actual = logs[1]["payload"]
        compare(logs[0]["payload"]["plan"], row["plan"], day+".opening")
        messages = [x["payload"]["content"] for x in logs[2:] if x["event"]=="notice"]
        compare(messages, json.loads(json.dumps(delivered)), day+".delivered")
        receipts = [x for x in messages if x["phase"]=="receipt"]
        account = row["account"]
        expected = bool(previous_id or row["orders"] or row["plan"]["blocked"]
                        or account["alert"] or account["arrears"]>.005)
        assert len(receipts) == int(expected), day+".receipt"
        if receipts:
            receipt = receipts[0]
            assert receipt["trade_date"] == day and receipt["plan_id"] == previous_id, day
            assert receipt["signal_date"] == (previous_day if previous_id else day), day
            compare(receipt["orders"], row["orders"], day+".receipt.orders")
            assert "勿重复" in receipt["text"], day
        previous_day, previous_id = day, None
        plans = [x for x in messages if x["phase"]=="plan"]
        assert len(plans) == int(bool(row["preview"])), day+".planned"
        if plans:
            msg = plans[0]
            assert msg["signal_date"] == day and msg["trade_date"] == row["preview"]["trade_date"], day
            previous_id = msg["batch_id"]
            assert day in previous_id and msg["trade_date"] in previous_id, day
            for k,v in row["preview"]["notice"].items():
                value=msg[k].split("\n",1)[1] if k=="text" else msg[k]
                compare(value, v, day+".sent."+k)
        for field in ("day","traded","orders","target","weights","value","ma40","ma100","account","plan"):
            compare(actual[field], row[field], day+"."+field)
        compare((actual["preview"] or {}).get("notice"), (row["preview"] or {}).get("notice"), day+".notice")
    signals = [row["account"]["action"] for row in rows]
    assert signals.index("exit") < signals.index("restore")
    assert rows[signals.index("restore")+1]["orders"]
    assert any(row["account"]["dividends"] for row in rows)
    assert host.g.closed == rows[-1]["day"]
    # Platform settlement fixture is separate from the strategy account.
    host.context.portfolio=SimpleNamespace(total_value=100.,cash=12.)
    stats,tables=profile.finish()
    assert journal.read_bytes() == host.files[host.g.audit_path].encode()
    assert len(rows) == 100
    stats["startup"] = startup
    print(json.dumps(dict(limit=ceiling,days=len(rows),local=elapsed+read,read=read,
                          local_bytes=(root/"--m09.json").stat().st_size,verify=verify,
                          platform=stats["total"]+startup,offline=stats)))
    for row,balance,result in zip(rows,tables["balances"],tables["results"],strict=True):
        account=row["account"]
        for key in ("gross_value","performance_value","gross_annualized","net_annualized","annualized_gap_pp"):
            compare(balance[key],account[key],row["day"]+"."+key)
            compare(result[key],account[key],row["day"]+"."+key)
        compare(balance["equity"],account["equity"],row["day"])
        compare(result["returns"],account["performance_value"]-1,row["day"])
        compare(balance["cash"],sum(account["cash"]),row["day"])
    assert [(p["time"],p["pindex"],p["security"],p["amount"]) for p in tables["positions"]]==[
        (r["day"],i,c,n) for r in rows for i,qs in enumerate(r["account"]["positions"])
        for c,n in zip(host.g.cfg.codes,qs,strict=True) if n]
    assert [(p["time"],p["pindex"],p["security"],p["qty"]) for p in tables["orders"]]==[
        (r["day"],o["owner"],o["symbol"],o["qty"]) for r in rows for o in r["orders"]]
    from test_m09_platform import archive_and_query
    dest=root/"archive"
    dest.mkdir()
    raw=journal.read_bytes()
    start=json.loads(raw.splitlines()[0])["current_dt"][:10]
    archive_and_query(repo_root,dest,host,raw,[start]+[r["day"] for r in rows])
