"""手动运行的断网故障验收。四种独立绑定的输入经过现有准备入口。"""

from datetime import date
import json
from types import SimpleNamespace as NS
import sys
import socket

import pytest
from test_004_equity import (
    bound_product,
    scenario,
    cases,
    verify_trace,
    assert_cycle,
    calls_on,
)
from test_deploy import Platform

DAYS = ["2024-01-%02d" % i for i in (3, 4, 5, 8, 9, 10, 11)]


class Exchange(Platform):
    def order(self, symbol, qty):
        result = super().order(symbol, qty)
        px = self.quotes[symbol].day_open
        result.price = self.trades[result.order_id].price = px
        p = self.context.portfolio
        p.cash += qty * (10 - px)
        p.available_cash = p.cash
        return result


def sample(kind):
    stock = kind == "stock"
    split = kind in ("split", "merge")
    return dict(
        code="600900.XSHG" if stock else "511090.XSHG",
        source="stock" if stock else "fund",
        record=DAYS[0],
        ex=DAYS[1],
        pay=DAYS[
            2
        ],  # synthetic confirmation date, never a cash payment for unit changes
        known="2024-01-02",
        unit="ratio" if split else ("ten" if stock else "one"),
        value=dict(split="2", merge=".5", stock=".04", fund=".0004")[kind],
        status="active",
        id="125",
        ref="artificial",
    )


def native(h, kind, event):
    if kind == "stock":
        row = dict(
            id=125,
            code=event["code"],
            implementation_pub_date=event["known"],
            a_registration_date=DAYS[0],
            a_xr_date=DAYS[1],
            a_bonus_date=DAYS[2],
            bonus_ratio_rmb=0.04,
        )
    else:
        row = dict(
            id=125,
            code="511090",
            pub_date=event["known"],
            event_id=404001 if kind == "fund" else 404002,
            process_id=405002,
            record_date=event["record"],
            ex_date=DAYS[1],
            pay_date=event["pay"],
        )
        if kind == "fund":
            row["proportion"] = 0.0004
        else:
            row["split_ratio"] = float(event["value"])
    h.events[event["source"]].append(row)


def seed(h, j, qty, maturity):
    # 独立账户期初，信用账户持有10万份其他担保券，净资产80万。
    g = h.g
    book = g.book
    book.last = book.inception = date(2024, 1, 2)
    book.pos[1][2] = 100000
    book.pos[0][j], book.pos[1][j] = qty
    book.cash = [0.0, 100000.0 - 10 * sum(qty)]
    book.loans = [
        [2, 290000.0, 29000, "2024-07-02", 0.0, "2024-01-02"],
        [
            2,
            10000.0,
            1000,
            "2024-01-08" if maturity else "2024-07-02",
            0.0,
            "2023-07-07" if maturity else "2024-01-02",
        ],
    ]
    book.base = 1100000.0
    book.weights = g.weekly
    g.weekly = None
    g.index.closes = [1000.0] * 100
    g.index.level = 1000.0
    g.index.weights = list(book.weights)
    p = h.context.portfolio
    p.positions = {
        s: NS(total_amount=q) for s, q in zip(g.cfg.codes, book.quantity()) if q
    }
    p.cash = p.available_cash = g.platform_cash = 2150000.0 - 10 * sum(book.quantity())
    assert book.assets([10] * 6) - book.debt() == 800000


def restart(h, product, initialize):
    import runpy
    from copy import deepcopy

    h.api["g"] = h.g = deepcopy(h.g)
    h.app = runpy.run_path(str(product[1]), init_globals=h.api)
    env = h.app["initialize"].__globals__
    if h.g.simulation:
        env.update(
            wall_time=lambda: h.context.current_dt.strftime("%Y-%m-%dT%H:%M"),
            JQ_LIVE_LOG=h.log_path,
            JQ_LIVE_OWNER="offline",
            JQ_ORIGINAL_START="2024-01-02",
        )
    if initialize:
        h.app["initialize"](h.context)
    else:
        h.callbacks.update({"open": h.app["on_open"], "15:30": h.app["on_close"]})
    return h.g


def exercise(product, data, sim, case, mp):
    kind, owner, notice, phase = case
    qty, answer, delivery, check = scenario(*case)
    event = sample(kind)
    code = event["code"]
    split = kind in ("split", "merge")
    ratio = float(event["value"]) if split else 1.0
    cash = dict(stock=0.004, fund=0.0004).get(kind, 0.0)
    h = Exchange(
        *product,
        mp,
        simulation=sim,
        files={} if sim else {"equity004.json": data},
        end="2024-01-02",
        next_day=DAYS[0],
    )
    assert not h.app["NOTIFY"]
    h.future.extend(date.fromisoformat(d) for d in DAYS[1:] + ["2024-01-12"])
    native(h, kind, event)
    h.call("2024-01-02", "15:30")
    g, p = h.g, h.context.portfolio
    j = g.cfg.codes.index(code)
    seed(h, j, qty, phase == "maturity")
    trace = []
    costs = [10.0] * 6
    stress = phase in ("exit", "recovery")
    for k, day in enumerate(DAYS):
        if k == 1:
            if split and sum(qty):
                p.positions[code].total_amount = int(sum(answer))
            costs[j] = (10.0 - cash) / ratio
        if not split and k == (2 if sim else 1):
            p.cash += sum(answer) * (0.8 if kind == "stock" and not sim else 1.0)
            p.available_cash = p.cash
        h.quotes = {}
        before = costs[:]
        closing = [10, 9, 9, 10, 11, 11.1, 11.1][k] if stress else 10
        costs = [closing] * 6
        if k:
            costs[j] = closing * (10.0 - cash) / 10.0 / ratio
        for i, s in enumerate(g.cfg.codes):
            px = before[i]
            h.price[day, s] = dict(open=px, pre_close=px, close=costs[i])
            h.quotes[s] = NS(
                day_open=px,
                pre_close=px,
                high_limit=px * 1.1,
                low_limit=px * 0.9,
                paused=False,
            )
        if notice == "duplicate" and phase == "recovery":
            g = restart(h, product, k % 2 == 0)
        h.context.current_dt = h.context.current_dt.replace(
            day=int(day[-2:]), hour=9, minute=29
        )
        h.callbacks["open"].__globals__["get_current_data"] = lambda: h.quotes
        delivered = []
        for delay in delivery:
            if k == 1 + (1 if notice == "reversed" else delay):
                stamp = DAYS[2] if notice == "reversed" and delay else DAYS[1]
                delivered.append(stamp)
                h.app["on_event"](
                    h.context,
                    NS(
                        name="Dividends",
                        security=code,
                        dividends=[
                            dict(
                                date=stamp,
                                bonus_pre_tax=cash,
                                scale_factor=ratio,
                            )
                        ],
                    ),
                )
        if notice == "reversed" and k == 2:
            assert delivered == ["2024-01-05", "2024-01-04"]
            assert {v[1] for v in g.equity_notices} == set(delivered)
        h.call(day, "open")
        assert not g.equity_block, (case, day, g.equity_block)
        if k == 1:
            if split:
                assert tuple(pos[j] for pos in g.book.pos) == answer
            else:
                assert tuple(x[-1] for x in g.book.rights) == pytest.approx(answer)
            if phase == "maturity":
                assert g.plan[
                    "reason"
                ] == "maturity" and g.book.direct_principal == pytest.approx(10000.0)
        if notice == "duplicate" and phase == "recovery":
            g = restart(h, product, k % 2 != 0)
            count = len(h.orders)
            h.app["on_open"](h.context)
            assert len(h.orders) == count
        p.total_value = p.cash + sum(
            costs[i] * v.total_amount
            for i, s in enumerate(g.cfg.codes)
            if (v := p.positions.get(s))
        )
        h.call(day, "15:30")
        if sim:
            for when in ("open", "15:30"):
                assert_cycle(calls_on(h, day, when), g.cfg.codes, day)
        row = g.last_row
        assert row["platform"]["verified"], (case, day, row["platform"]["issues"])
        if not k:
            assert tuple(pos[j] for pos in g.book.pos) == qty
        if k == 2 and not split:
            assert tuple(x[-1] for x in row["account"]["dividends"]) == pytest.approx(
                answer
            )
        if stress:
            assert (
                row["account"]["action"]
                == ["hold", "exit", "flat", "flat", "flat", "restore", "hold"][k]
            ), (case, day, row["account"]["action"])
            if 2 <= k <= 5:
                assert not any(g.book.quantity())
            if k == 6:
                assert any(g.book.quantity())
        elif k == 2:
            assert g.weekly is not None
        elif k == 3:
            assert row["scheduled"] is not None
        trace.append(
            json.loads(json.dumps(row, default=str).replace(g.audit_path, "PATH"))
        )
    assert int(trace[DAYS.index("2024-01-%02d" % check)]["day"][-2:]) == check
    h.app["on_strategy_end"](h.context)
    assert len(h.queries) == (30 if sim else 4)
    return trace


@pytest.mark.parametrize("kind", ["stock", "fund", "split", "merge"])
def test_matrix(tmp_path, kind):
    product, data = bound_product(tmp_path, lambda d: d["events"].append(sample(kind)))
    expected = {}
    passed = set()
    for sim in (False, True):
        for case in cases():
            if case[0] != kind:
                continue
            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(socket.socket, "connect", lambda *a: pytest.fail("network"))
                mp.delitem(sys.modules, "JQAuditLog", raising=False)
                trace = exercise(product, data, sim, case, mp)
            key = (sim, case[1], case[3])
            if case[2] == "on_time":
                expected[key] = trace
            else:
                verify_trace(expected[key], trace)
            assert (sim, case) not in passed
            passed.add((sim, case))
    assert len(expected) == 48 and len(passed) == 336
    assert passed == {
        (sim, c) for sim in (True, False) for c in cases() if c[0] == kind
    }
    with (tmp_path / "passed.json").open("x") as out:
        json.dump(sorted(passed), out)
