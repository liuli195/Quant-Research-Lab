"""只在验收时运行。用项目既有成品平台替身和已冻结的六券行情，不参与常规测试。"""

import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import socket
import sys
from types import SimpleNamespace as NS

import pandas as pd
from pytest import MonkeyPatch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".agents/skills/quant-research"))
from scripts.joinquant_sync.shared_log import restore_daily
from test_deploy import Platform

root = Path(os.environ.get("EQUITY_EVIDENCE", ".local/eq05v2"))
root.mkdir(exist_ok=True, parents=True)
home = Path("joinquant/strategies/strategy-004/research").resolve()
data = Path(os.environ["EQUITY_DATA"])
assert (
    hashlib.sha256((data / "prices.csv").read_bytes()).hexdigest()
    == "ee80e21944b9458807a44502f427047e12efa45daca1f27bb43c4a1f4dc5f4e1"
)
rights = (home / "equity004.json").read_bytes().replace(b"\r\n", b"\n")
assert (
    hashlib.sha256(rights).hexdigest()
    == "006f8d10e4b7e9f232acc875292e541d9ceed6297921ccad6952896518ccf77f"
)
facts = json.loads(rights)
frame = pd.read_csv(data / "prices.csv").rename(
    columns={"security": "code", "date": "time"}
)
market = {k: df.reset_index(drop=True) for k, df in frame.groupby("time")}
dates = sorted(market)
start = dates.index("2024-01-02")
days = dates[start : dates.index("2026-12-23") + 1]
assert len(days) == 721


def no_net(*args, **kwargs):
    raise AssertionError("network forbidden")


class History(Platform):
    def prices(self, codes, start_date, end_date, **kw):
        assert (
            end_date <= str(self.context.current_dt.date())
            and self.context.current_dt.hour == 15
        )
        if start_date == end_date:
            return market[start_date]
        return frame[(frame.time >= start_date) & (frame.time <= end_date)].copy()

    def order(self, symbol, qty):
        p = self.context.portfolio
        cash = p.cash
        out = super().order(symbol, qty)
        tick = 2 if symbol.startswith("6") else 3
        px = round(self.today[symbol].open * (1.0005 if qty > 0 else 0.9995), tick)
        fee = max(5.0, abs(px * qty) * 0.0001)
        if tick == 2 and qty < 0:
            fee += abs(px * qty) * 0.0005
        out.price = self.trades[out.order_id].price = px
        out.commission = fee
        p.cash = p.available_cash = cash - px * qty - fee
        return out


def baseline_file(sim):
    return root / ("clock/old-sim.json" if sim else "old-full.json")


def check_reference(results, sim, label):
    assert len(results) == 721
    assert sum(bool(x["scheduled"]) for x in results) == 154
    assert sum(bool(x["scheduled"]) and not x["orders"] for x in results) == 90
    for stamp, amount in [
        ("2024-10-25", 4950),
        ("2025-04-18", 4500),
        ("2025-11-28", 5250),
    ]:
        row = results[days.index(stamp)]
        assert sum(q[1] for q in row["account"]["positions"]) * 1.5 == amount
    assert abs(results[-1]["account"]["equity"] - 1022840.4615898486) < 1e-8
    if label != "old":
        raw = baseline_file(sim).read_bytes()
        digest = (
            "adfaadc584887702af365fabb6ba52204b28e3e93e44fc5c0706d1f8090042a3"
            if sim
            else "07c04f39edf07cdf1f9e763c41e4ebdf11c83b955d76df17921311eafa2f4718"
        )
        assert hashlib.sha256(raw).hexdigest() == digest
        for before, after in zip(json.loads(raw), results, strict=True):
            assert before == {k: v for k, v in after.items() if k != "equity_check"}, (
                before["day"],
                [k for k in before if before[k] != after.get(k)],
            )


class RestrictedArchive:
    """Shield rows beyond the external announcement cut, including discarded reads."""

    def __init__(self, rows):
        self.__rows = rows

    def __copy__(self):
        raise AssertionError("archive copy forbidden")

    def __deepcopy__(self, memo):
        raise AssertionError("archive copy forbidden")

    def __len__(self):
        raise AssertionError("archive size forbidden")

    def __iter__(self):
        raise AssertionError("unbounded archive iteration")

    def __getitem__(self, index):
        frame = sys._getframe(1)
        day = frame.f_locals["day"]
        assert day <= str(self.host.context.current_dt.date())
        ceiling = sum(e["known"] < day for e in facts["events"])
        assert (
            isinstance(index, slice)
            and index.start is None
            and index.step is None
            and index.stop is not None
            and 0 <= index.stop <= ceiling
        )
        return self.__rows[index]


def delivery_cases():
    cases = {}
    for e in facts["events"]:
        if e["ex"] not in days:
            continue
        start_day = days.index(e["ex"])
        for mode, at in [
            ("on_time", start_day),
            ("late1", start_day + 1),
            ("late3", start_day + 3),
            ("late5", start_day + 5),
            ("after_pay", days.index(e["pay"]) + 1),
        ]:
            cases.setdefault(days[at], []).append((mode, e))
    assert sum(map(len, cases.values())) == 50
    return cases


def notice_branch(h, day, e, expected):
    # Share only the prefix ending before the delivery. Restore the baseline
    # after replaying both decisions. The path without hints tests all omissions.
    from copy import deepcopy

    saved = {
        name: getattr(h, name)
        for name in (
            "context",
            "log",
            "orders",
            "trades",
            "g",
            "timeline",
            "queries",
            "reads",
            "writes",
            "messages",
        )
    }
    import importlib.util

    env = h.app["initialize"].__globals__
    original = env["jq_logger"]
    spec = importlib.util.spec_from_file_location("branch_logger", original.__file__)
    env["jq_logger"] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(env["jq_logger"])
    try:
        for name, obj in saved.items():
            setattr(h, name, deepcopy(obj))
        env["g"] = h.g
        h.context.current_dt = dt.datetime.fromisoformat(day + "T09:29")
        h.app["on_event"](
            h.context,
            NS(
                name="Dividends",
                security=e["code"],
                dividends=[
                    dict(
                        date=e["ex"],
                        bonus_pre_tax=float(e["value"])
                        / (10 if e["unit"] == "ten" else 1),
                    )
                ],
            ),
        )
        h.call(day, "open")
        assert h.g.equity_check["notices"] and not h.g.equity_notices
        p = h.context.portfolio
        p.total_value = p.cash + sum(
            h.today[s].close * x.total_amount for s, x in p.positions.items()
        )
        h.call(day, "15:30")
        actual = json.loads(
            json.dumps(h.g.last_row, default=str).replace(h.g.audit_path, "PATH")
        )
        assert actual == expected, (
            day,
            e["id"],
            [
                (k, str(v)[:220], str(expected.get(k))[:220])
                for k, v in actual.items()
                if expected.get(k) != v
            ][:2],
        )
    finally:
        for name, obj in saved.items():
            setattr(h, name, obj)
        env["g"] = h.g
        env["jq_logger"] = original


def verify_evidence(directory, label, sim):
    """Existing reader, independent clock and independent original audit stream."""
    import hashlib
    import json

    name = "-sim" if sim else "-full"

    def read(prefix):
        raw = (directory / (prefix + name + ".log")).read_bytes()
        lines = raw.splitlines()
        token = json.loads(lines[0])["audit_token"]
        report = restore_daily(raw)
        assert [len(report[k]) for k in ("results", "balances", "orders")] == [
            721,
            721,
            300,
        ]
        return (
            json.loads(json.dumps(report["events"]).replace(token, "RUN")),
            json.loads(lines[-1]),
            len(lines),
            len(raw),
        )

    old, _, old_count, old_size = read("clock/old" if sim else "old")
    current, end, count, size = read(label)
    timeline = json.loads((directory / (label + name + ".calls")).read_bytes())
    checks = []
    for row in current:
        if row["event"] in ("prepare", "open", "close"):
            trace = row.pop("equity_check")
            assert trace["at"] == row["simulated"] and trace["phase"] == row["event"]
            expected = hashlib.sha256(
                json.dumps(
                    row["payload"]["equity_events"], sort_keys=True, allow_nan=False
                ).encode("utf8")
            ).hexdigest()
            assert trace["version"] == expected
            checks.append(trace)
    assert len(checks) == 1443 and old == current
    decisions = len(checks)
    if not sim:
        checks.append(end["equity_check"])
    assert sum(v["reads"] for v in checks) == int(not sim)
    expected = []
    for trace in checks:
        assert trace["complete"] and trace["source"] == ("tables" if sim else "archive")
        for kind, codes, start, stop, n, lo, hi in trace["requests"]:
            assert lo is None and hi is None
            expected.append(
                [trace["at"].replace(" ", "T"), kind, codes, start, stop, n, False]
            )
    actual = [v for v in timeline if v[1] in ("stock", "fund")]
    assert expected == actual and len(actual) == (2886 if sim else 4)
    assert count == old_count
    assert len([v for v in timeline if v[1] == "order"]) == 294
    return dict(
        decisions=decisions,
        terminal_checks=len(checks)-decisions,
        events=len(current),
        requests=len(actual),
        empty=sum(v[5] == 0 for v in actual),
        rows=sum(v[5] for v in actual),
        old_size=old_size,
        size=size,
        records=count,
    )


def run(source, sim, label):
    import time

    started = time.perf_counter()
    with MonkeyPatch.context() as mp:
        mp.setattr(socket.socket, "connect", no_net)
        mp.delitem(sys.modules, "JQAuditLog", raising=False)
        h = History(
            home,
            source,
            mp,
            simulation=sim,
            days=list(map(dt.date.fromisoformat, dates[:-1])),
            next_day=dates[-1],
            files={"equity004.json": rights},
        )
        assert not h.app["NOTIFY"] and h.g.cfg.FacilityLimit == 700000
        h.events = {"fund": [], "stock": []}
        for e in facts["events"]:
            if e["source"] == "stock":
                row = dict(
                    id=int(e["id"]),
                    code=e["code"],
                    implementation_pub_date=e["known"],
                    a_registration_date=e["record"],
                    a_xr_date=e["ex"],
                    a_bonus_date=e["pay"],
                    bonus_ratio_rmb=float(e["value"]),
                    plan_progress="实施方案",
                )
            else:
                row = dict(
                    id=int(e["id"]),
                    code=e["code"][:6],
                    event_id=404001,
                    pub_date=e["known"],
                    process_id=405002,
                    record_date=e["record"],
                    ex_date=e["ex"],
                    pay_date=e["pay"],
                    proportion=float(e["value"]),
                )
            h.events[e["source"]].append(row)
        p = h.context.portfolio

        seen = []
        if not sim and label != "old":
            # Observe the assembled file without changing any strategy function.
            watch = sys.monitoring
            tool = watch.PROFILER_ID
            watch.use_tool_id(tool, "equity visibility")

            def checked(code, offset, result):
                if code.co_name == "load_equity":
                    if label.startswith("shield"):
                        archive = RestrictedArchive(h.g.equity_archive)
                        archive.host = h
                        h.g.equity_archive = archive
                        day = dates[start - 1]
                        import copy

                        assert not hasattr(archive, "copy")
                        for probe in (len, iter, copy.copy, copy.deepcopy):
                            try:
                                probe(archive)
                            except AssertionError:
                                pass
                            else:
                                raise AssertionError("unbounded read")
                        try:
                            archive[:0:-1]
                        except AssertionError:
                            pass
                        else:
                            raise AssertionError("reverse read")
                        try:
                            archive[:2]
                        except AssertionError:
                            pass
                        else:
                            raise AssertionError("future read passed")
                    return
                if code.co_name == "observe":
                    day = h.g.previous_day
                    rows = list(h.g.observed_events.values())
                else:
                    day = sys._getframe(1).f_locals["day"]
                    rows = result
                expected = {
                    (
                        e["code"],
                        e["id"],
                        e["known"],
                        e["ex"],
                        float(e["value"]) / (10 if e["unit"] == "ten" else 1),
                    )
                    for e in facts["events"]
                    if e["known"] < day
                }
                assert {
                    (x["code"], x["id"], x["known"], x["ex"], x["cash"]) for x in rows
                } == expected
                seen.append((code.co_name, day))

            watch.register_callback(tool, watch.events.PY_RETURN, checked)
            for name in ("load_equity", "observe", "public_events"):
                watch.set_local_events(
                    tool, h.app[name].__code__, watch.events.PY_RETURN
                )
        h.call("2023-12-29", "15:30")
        due = {}
        results = []
        singles = [e for e in facts["events"] if e["ex"] in days]
        skipped = (
            singles[int(label.split("x")[-1])] if label.startswith("omit") else None
        )
        sent = []
        delivered_cases = []
        deliveries = delivery_cases() if label.startswith("hints") else {}
        if deliveries:
            baseline = json.loads(baseline_file(sim).read_bytes())
        for day in days:
            h.today = {v.code: v for v in market[day].itertuples()}
            h.callbacks["open"].__globals__["get_current_data"] = lambda: {
                s: NS(
                    day_open=v.open,
                    high_limit=v.high_limit,
                    low_limit=v.low_limit,
                    pre_close=v.pre_close,
                    paused=v.paused,
                )
                for s, v in h.today.items()
            }
            p.cash += due.pop(day, 0.0)
            p.available_cash = p.cash
            for mode, e in deliveries.get(day, []):
                mark = len(seen)
                notice_branch(h, day, e, baseline[len(results)])
                delivered_cases.append((singles.index(e), mode))
                del seen[mark:]
            if skipped:
                for e in singles:
                    if e["ex"] == day and e != skipped:
                        h.context.current_dt = dt.datetime.fromisoformat(day + "T09:29")
                        h.app["on_event"](
                            h.context,
                            NS(
                                name="Dividends",
                                security=e["code"],
                                dividends=[dict(date=day)],
                            ),
                        )
                        sent.append(e["id"])
            h.call(day, "open")
            for e in facts["events"]:
                if e["record"] == day:
                    when = e["pay"] if sim else e["ex"]
                    value = float(e["value"]) / (10 if e["source"] == "stock" else 1)
                    if not sim and e["source"] == "stock":
                        value *= 0.8
                    due[when] = (
                        due.get(when, 0.0)
                        + getattr(p.positions.get(e["code"]), "total_amount", 0) * value
                    )
            p.total_value = p.cash + sum(
                h.today[s].close * x.total_amount for s, x in p.positions.items()
            )
            h.call(day, "15:30")
            a = h.g.last_row
            assert a["platform"]["verified"], (day, a["platform"]["issues"])
            results.append(
                json.loads(json.dumps(a, default=str).replace(h.g.audit_path, "PATH"))
            )
        if skipped:
            assert len(sent) == 9 and set(sent) == {e["id"] for e in singles} - {
                skipped["id"]
            }
        h.app["on_strategy_end"](h.context)
        target = root / (label + ("-sim" if sim else "-full"))
        from contextlib import ExitStack

        with ExitStack() as stack:
            outputs = {
                suffix: stack.enter_context(target.with_suffix(suffix).open("xb"))
                for suffix in (".log", ".json", ".calls")
            }
            outputs[".log"].write(h.log.encode())
            outputs[".json"].write(json.dumps(results, ensure_ascii=False).encode())
            outputs[".calls"].write(json.dumps(h.timeline).encode())
        if not sim and label != "old":
            watch.free_tool_id(tool)
            assert [d for name, d in seen if name == "observe"] == dates[: start + 721]
            assert [d for name, d in seen if name == "public_events"] == [
                dates[start - 1]
            ] + dates[:start] + [d for d in days for _ in range(2)]
            assert len(h.queries) == 4 and h.reads.count("equity004.json") == 1
        if sim and label != "old":
            from test_004_equity import assert_cycle, calls_on

            assert len(h.queries) == 2886 and set(h.reads) == {h.g.audit_path}
            assert_cycle(
                calls_on(h, "2023-12-29", "15:30"), facts["pool"], "2023-12-29"
            )
            for day in days:
                for phase in ("open", "15:30"):
                    assert_cycle(calls_on(h, day, phase), facts["pool"], day)
        assert len(h.orders) == 294
        elapsed = time.perf_counter() - started
        if deliveries:
            required = {(i, k) for i in range(10) for k in ("on_time","late1","late3","late5","after_pay")}
            assert len(delivered_cases) == len(required) and set(delivered_cases) == required
        check_reference(results, sim, label)
        if label != "old":
            proof = verify_evidence(root, label, sim)
            proof["notice_cases"] = delivered_cases
            proof.update(seconds=elapsed, measured=h.g.timings, writes=len(h.writes))
            with target.with_suffix(".proof").open("x", encoding="utf8") as out:
                json.dump(proof, out)
        print(
            target,
            len(results),
            len(h.orders),
            len(h.queries),
            len(h.writes),
            h.reads.count("equity004.json"),
            results[-1]["account"]["equity"],
            flush=True,
        )


if __name__ == "__main__":
    if (
        not __debug__
        or len(sys.argv) < 4
        or set(sys.argv[3:]) - {"full", "sim"}
        or not sys.argv[2].isalnum()
    ):
        raise SystemExit("python equity_history.py <source> <label> full sim")
    for mode in sys.argv[3:]:
        run(Path(sys.argv[1]).resolve(), mode == "sim", sys.argv[2])
