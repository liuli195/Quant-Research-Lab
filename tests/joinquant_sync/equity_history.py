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
        raw = (root / ("old-sim.json" if sim else "old-full.json")).read_bytes()
        digest = (
            "5ba14a3d52afdd74c1e3edb027cd1044c6efe3a5eedd5b5aa2b65d78d5d08002"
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


def run(source, sim, label):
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
        if sim and label!="old":
            from test_004_equity import assert_cycle,calls_on
            assert len(h.queries)==2886 and set(h.reads)=={h.g.audit_path}
            assert_cycle(calls_on(h,"2023-12-29","15:30"),facts["pool"],"2023-12-29")
            for day in days:
                for phase in ("open","15:30"):
                    assert_cycle(calls_on(h,day,phase),facts["pool"],day)
        assert len(h.orders) == 294
        check_reference(results, sim, label)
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
