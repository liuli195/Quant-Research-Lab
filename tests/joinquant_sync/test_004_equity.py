"""004 成品的权益独立对照。预期来自公告、手算和已归档的旧成品。"""

from copy import deepcopy
from datetime import date
from itertools import product
import sys

import pytest

from test_deploy import Platform, prepare, setup_project, cli


@pytest.fixture(scope="module")
def product004(tmp_path_factory, real_module_temp):
    tmp_path = tmp_path_factory.mktemp("product004")
    home = setup_project(tmp_path)
    path = prepare(tmp_path, home, "version01", 1)
    return home, path.with_name("strategy.py")


@pytest.mark.real
@pytest.mark.extended_rehearsal
def test_equity_rehearsal(product004, offline_browser):
    home, _ = product004
    assert cli(home.parents[3], "backtest", "rehearse", "--run", "version01")["offline"]


def make_platform(product004, monkeypatch, **kwargs):
    monkeypatch.delitem(sys.modules, "JQAuditLog", raising=False)
    h = Platform(*product004, monkeypatch, **kwargs)
    h.future.extend(date(2024, 1, i) for i in (3, 4, 5, 8, 9))
    assert not h.app["NOTIFY"]
    return h


@pytest.mark.real
def test_observable_versions(product004, monkeypatch):
    # 两次回调之间已被覆盖、没有通知或外部迹象的版本只能列为资料限制。
    def path(changes):
        h = make_platform(product004, monkeypatch, simulation=True, files={})
        h.call("2023-12-29", "15:30")
        assert h.g.simulation and h.reads and set(h.reads) == {h.g.audit_path}
        for phase in ("open", "15:30"):
            h.call("2024-01-02", phase)
        row = dict(
            id=102,
            code="600900.XSHG",
            implementation_pub_date="2024-01-02",
            a_registration_date="2024-01-03",
            a_xr_date="2024-01-04",
            a_bonus_date="2024-01-05",
            bonus_ratio_rmb=0.08,
            plan_progress="实施方案",
        )
        h.events["stock"].append(row)
        snapshots = []
        for phase in ("open", "15:30"):
            snapshots.append(deepcopy(h.events))
            h.call("2024-01-03", phase)
        for amount in changes:
            row["bonus_ratio_rmb"] = amount
        snapshots.append(deepcopy(h.events))
        h.call("2024-01-04", "open")
        assert not h.g.plan["orders"]
        return snapshots, h.g.equity_block, sum(r[2] for r in h.g.book.rights)

    unchanged = path([])
    assert unchanged == path([0.04, 0.08])
    assert not unchanged[1] and unchanged[2] == pytest.approx(199.20)
    changed = path([0.04])
    assert changed[0] != unchanged[0] and changed[1]


def calls_on(h, day, phase):
    cutoff = day + ("T09:30:00" if phase == "open" else "T15:30:00")
    return [entry[1:] for entry in h.timeline if entry[0] == cutoff]


def assert_cycle(entries, pool, day):
    assert entries[0] == ("enter",) and entries[-1] == ("return",)
    assert [v[0] for v in entries[1:3]] == ["fund", "stock"]
    for entry, codes in zip(
        entries[1:3],
        [tuple(sorted(c[:6] for c in pool[:-1])), (pool[-1],)],
        strict=True,
    ):
        assert entry[1:4] == (codes, "2000-01-01", day)
        assert not entry[-1]
    assert all(v[0] == "order" for v in entries[3:-1])


@pytest.mark.real
def test_old_query_evidence(product004, monkeypatch):
    h = make_platform(product004, monkeypatch, simulation=True, files={})
    day = "2023-12-29"
    h.call(day, "15:30")
    cycle = calls_on(h, day, "15:30")
    assert_cycle(cycle, h.g.cfg.codes, day)
    for bad in (
        cycle[:1] + cycle[2:],
        cycle[:2] + cycle[1:],
        cycle[::-1],
        cycle[:1] + [("order",)] + cycle[1:],
        [cycle[0], cycle[-1]],
    ):
        with pytest.raises(AssertionError):
            assert_cycle(bad, h.g.cfg.codes, day)


def noon_versions(change):
    # 昨日公告今天午间补录，登记在今天收盘；明日才可用的更正不倒填。
    early = None if change == "add" else 8
    close = dict(add=8, correct=4, cancel=None, overnight=8, revoke=8)[change]
    return early, close, {"overnight": 4, "revoke": None}.get(change, close)


def test_noon_oracle():
    for change, claim in zip(
        ("add", "correct", "cancel", "overnight", "revoke"),
        (199.2, 99.6, 0, 199.2, 199.2),
    ):
        early, close, next_open = noon_versions(change)
        assert early == (None if change == "add" else 8)
        assert 24900 * (close or 0) / 1000 == claim
        assert (close != next_open) == (change in ("overnight", "revoke"))
    # 峰值100万，除息后未加应收时919900，8%临界在920000。
    assert 919900 + 99.6 < 920000 < 919900 + 199.2


def scenario(kind, owner, notice, phase):
    qty = (
        200 if owner in ("ordinary", "both") else 0,
        400 if owner in ("credit", "both") else 0,
    )
    unit = dict(stock=0.004, fund=0.0004, split=2, merge=0.5)[kind]
    deliveries = dict(
        on_time=(0,),
        missing=(),
        late1=(1,),
        late3=(3,),
        late5=(5,),
        duplicate=(0, 0),
        reversed=(1, 0),
    )[notice]
    check = dict(daily=4, preview=5, weekly=8, maturity=4, exit=4, recovery=10)[phase]
    return qty, tuple(v * unit for v in qty), deliveries, check


def cases():
    return product(
        ("stock", "fund", "split", "merge"),
        ("empty", "ordinary", "credit", "both"),
        ("on_time", "missing", "late1", "late3", "late5", "duplicate", "reversed"),
        ("daily", "preview", "weekly", "maturity", "exit", "recovery"),
    )


def verify_trace(expected, observed):
    assert len(expected) == len(observed)
    for original, actual in zip(expected, observed):
        assert original == actual, (
            original["day"],
            [
                k
                for k in original.keys() | actual.keys()
                if k not in actual or k not in original or actual[k] != original[k]
            ],
        )


def test_oracle_rejects_mutations():
    assert len(set(cases())) == 672
    for case in cases():
        qty, amount, sent, check = scenario(*case)
        kind, owner, notice, phase = case
        assert (
            sum(qty) == {"empty": 0, "ordinary": 200, "credit": 400, "both": 600}[owner]
        )
        assert sum(amount) == pytest.approx(
            sum(qty)
            / 200
            * {"stock": 0.8, "fund": 0.08, "split": 400, "merge": 100}[kind]
        )
        assert (
            sent
            == {
                "on_time": (0,),
                "missing": (),
                "late1": (1,),
                "late3": (3,),
                "late5": (5,),
                "duplicate": (0, 0),
                "reversed": (1, 0),
            }[notice]
        )
        assert check in (4, 5, 8, 10)
    expected = [
        dict(
            day="2024-10-25",
            orders=[100],
            action="hold",
            registered=3300,
            cash=0,
            peak=1.2,
            visible=["109993"],
            queries=2,
        ),
        dict(
            day="2024-10-28",
            orders=[],
            action="hold",
            registered=0,
            cash=4950,
            peak=1.2,
            visible=["109993"],
            queries=2,
        ),
    ]
    for key, value in (
        ("orders", []),
        ("action", "exit"),
        ("registered", 0),
        ("cash", 9900),
        ("peak", 1.21),
        ("visible", ["109993", "115271"]),
        ("queries", 3),
        ("day", "2024-10-28"),
    ):
        actual = deepcopy(expected)
        actual[int(key == "cash")][key] = value
        with pytest.raises(AssertionError):
            verify_trace(expected, actual)
    with pytest.raises(AssertionError):
        verify_trace(expected, expected[1:])


@pytest.mark.real
def test_formal_file(product004, monkeypatch):
    from types import SimpleNamespace as NS

    data = (product004[0] / "equity004.json").read_bytes()
    for invalid in ({}, {"equity004.json": data + b" "}):
        with pytest.raises((KeyError, ValueError)):
            h = make_platform(product004, monkeypatch, files=invalid)
            h.call("2023-12-29", "15:30")
    h = make_platform(product004, monkeypatch, files={"equity004.json": data})
    h.call("2023-12-29", "15:30")
    assert len(h.g.observed_events) == 1 and len(h.queries) == 2
    h.app["on_event"](h.context, NS(name="ForcedLiquidation", security="600900.XSHG"))
    for phase in ("open", "15:30"):
        h.call("2024-01-02", phase)
    assert len(h.queries) == 2
    assert "equity_check" in h.log and h.reads.count("equity004.json") == 1
    h.app["on_strategy_end"](h.context)
    assert len(h.queries) == 4


def bound_product(root, change):
    import json
    import hashlib

    home = setup_project(root)
    path = home / "equity004.json"
    before = path.read_bytes().replace(b"\r\n", b"\n")
    data = json.loads(before)
    change(data)
    raw = json.dumps(data, ensure_ascii=False).encode()
    path.write_bytes(raw)
    module = home / "m09_joinquant.py"
    src = module.read_text("utf8")
    digest = hashlib.sha256(before).hexdigest()
    assert src.count(digest) == 1
    module.write_bytes(src.replace(digest, hashlib.sha256(raw).hexdigest()).encode())
    return (home, prepare(root, home, "bound", 1).with_name("strategy.py")), raw


@pytest.mark.real
@pytest.mark.parametrize(
    "variant",
    [
        "active",
        "wrong_unit",
        "pool",
        "cancel",
        "wrong_code",
        "wrong_date",
        "wrong_amount",
        "duplicate",
        "reversed",
    ],
)
def test_future_version(tmp_path, monkeypatch, variant):
    def change(data):
        events = data["events"]
        row = dict(
            events[1],
            known="2024-01-02",
            record="2024-01-04",
            ex="2024-01-05",
            pay="2024-01-08",
        )
        events.append(row)
        if variant == "pool":
            data["pool"].reverse()
        if variant == "wrong_unit":
            row["unit"] = "ten"
        if variant == "cancel":
            row["status"] = "cancelled"
        if variant == "wrong_code":
            row["code"] = "UNKNOWN"
        if variant == "wrong_date":
            row["pay"] = "2023-12-31"
        if variant == "wrong_amount":
            row["value"] = "150"
        if variant == "duplicate":
            events.append(row)
        if variant == "reversed":
            events.reverse()

    product, raw = bound_product(tmp_path, change)
    h = make_platform(product, monkeypatch, files={"equity004.json": raw})
    if variant == "pool":
        with pytest.raises(ValueError):
            h.call("2023-12-29", "15:30")
        return
    h.call("2023-12-29", "15:30")
    for phase in ("open", "15:30"):
        h.call("2024-01-02", phase)
    assert len(h.g.observed_events) == 1 and not h.g.equity_block and h.orders
    assert len(h.queries) == 2 and "106691" not in h.log
    h.call("2024-01-03", "open")
    if variant in ("active", "wrong_amount", "reversed"):
        assert h.g.event_inputs[0][0][-1] == (150 if variant == "wrong_amount" else 1.5)
    else:
        assert h.g.equity_block and not h.g.requests


@pytest.mark.real
def test_notice_conflict(product004, monkeypatch):
    from types import SimpleNamespace as NS

    h = make_platform(
        product004,
        monkeypatch,
        files={"equity004.json": (product004[0] / "equity004.json").read_bytes()},
    )
    h.call("2023-12-29", "15:30")
    notify = h.app["on_event"]
    for stamp, amount in [("2023-07-21", 0.8533), ("2024-01-02", 0.8533)]:
        notify(
            h.context,
            NS(
                name="Dividends",
                security="600900.XSHG",
                dividends=[dict(date=stamp, bonus_pre_tax=amount)],
            ),
        )
    h.call("2024-01-02", "open")
    assert h.g.equity_block and not h.orders and len(h.queries) == 3
    assert h.queries[-1][0] == "stock"
    assert h.g.blocked_codes == {"600900.XSHG"}


@pytest.mark.real
@pytest.mark.parametrize("source", ["stock", "fund"])
@pytest.mark.parametrize("later", ["single", "removed", "revised", "cancelled"])
def test_verified_overwrite(tmp_path, monkeypatch, source, later):
    stock = source == "stock"
    symbol = "600900.XSHG" if stock else "511090.XSHG"
    early = dict(
        source=source,
        code=symbol,
        known="2023-12-27",
        id="12",
        record="2024-01-04",
        ex="2024-01-05",
        pay="2024-01-08",
        cash=0.1,
        ratio=None,
    )

    def change(data):
        item = {k: v for k, v in early.items() if k not in ("ratio", "cash")}
        item.update(
            unit="ten" if stock else "one",
            value="1" if stock else ".1",
            ref="original",
            status="active",
        )
        data["events"].extend(
            [
                item,
                dict(
                    item,
                    value="2" if stock else ".2",
                    known="2024-01-02",
                    replaces=item["known"],
                    ref="revision",
                ),
            ]
        )
        data["later_snapshots"] = [
            dict(
                original=early,
                snapshot=dict(early, cash=0.2) if later == "single" else None,
                known="2024-01-02",
                ref="revision",
            )
        ]

        if later != "single":
            latest = (
                dict(early, cash=0.3 if later == "revised" else 0.2)
                if later != "removed"
                else None
            )
            data["events"].append(
                dict(
                    item,
                    known="2024-01-03",
                    replaces="2024-01-02",
                    ref="later",
                    status="active" if later == "revised" else "cancelled",
                    value="3" if stock else ".3",
                )
            )
            data["later_snapshots"] = [
                dict(original=r, snapshot=latest, known="2024-01-03", ref="later")
                for r in (early, dict(early, known="2024-01-02", cash=0.2))
            ]

    product, raw = bound_product(tmp_path, change)
    h = make_platform(product, monkeypatch, files={"equity004.json": raw})
    if stock:
        item = dict(
            id=12,
            code=symbol,
            implementation_pub_date=early["known"],
            a_registration_date=early["record"],
            a_xr_date=early["ex"],
            a_bonus_date=early["pay"],
            bonus_ratio_rmb=2,
        )
    else:
        item = dict(
            id=12,
            code="511090",
            pub_date=early["known"],
            record_date=early["record"],
            ex_date=early["ex"],
            pay_date=early["pay"],
            event_id=404001,
            process_id=405002,
            proportion=0.2,
        )
    if later == "revised":
        item["bonus_ratio_rmb" if stock else "proportion"] = 3 if stock else 0.3
    if later != "removed" and later != "cancelled":
        h.events[source].append(item)
    elif later == "cancelled":
        item["bonus_cancel_pub_date" if stock else "dividend_cancel_date"] = (
            "2024-01-03"
        )
        h.events[source].append(item)
        # Prior to the effective date the row itself is still present.
        item["bonus_ratio_rmb" if stock else "proportion"] = 2 if stock else 0.2
    h.call("2023-12-29", "15:30")
    for day, want in [("2024-01-02", 0.1), ("2024-01-03", 0.2)]:
        for phase in ("open", "15:30"):
            h.call(day, phase)
            assert h.g.observed_events[symbol, early["ex"], True]["cash"] == want
    for phase in ("open", "15:30"):
        h.call("2024-01-04", phase)
        claim = h.g.observed_events.get((symbol, early["ex"], True))
        if later in ("cancelled", "removed"):
            assert claim is None
        else:
            assert claim["cash"] == (0.3 if later == "revised" else 0.2)
    h.app["on_strategy_end"](h.context)
    assert len(h.queries) == 4


@pytest.mark.real
def test_warm_split(tmp_path, monkeypatch):
    def change(data):
        data["events"].append(
            dict(
                id="97",
                source="fund",
                code="513100.XSHG",
                known="2023-11-01",
                ex="2023-11-03",
                record=None,
                pay=None,
                value="2",
                unit="ratio",
                status="active",
                ref="sample",
            )
        )

    product, raw = bound_product(tmp_path, change)
    h = make_platform(product, monkeypatch, files={"equity004.json": raw})
    h.events["fund"].append(
        dict(
            id=97,
            code="513100",
            pub_date="2023-11-01",
            event_id=404002,
            process_id=405002,
            ex_date="2023-11-03",
            split_ratio=2.0,
        )
    )
    for d in h.days:
        if str(d) < "2023-11-03":
            h.price[str(d), "513100.XSHG"] = dict(open=20.0, close=20.0, pre_close=20.0)
    h.call("2023-12-29", "15:30")
    assert h.g.confirmed == {("2023-11-03", "513100.XSHG")}
    h.call("2024-01-02", "open")
    assert not h.g.equity_block and len(h.queries) == 2


@pytest.mark.real
@pytest.mark.parametrize("change", ("add", "correct", "cancel", "overnight", "revoke"))
def test_decision_rounds(product004, monkeypatch, change):
    h = make_platform(product004, monkeypatch, simulation=True, files={})
    h.call("2023-12-29", "15:30")
    for phase in ("open", "15:30"):
        h.call("2024-01-02", phase)
    row = dict(
        id=102,
        code="600900.XSHG",
        implementation_pub_date="2024-01-02",
        a_registration_date="2024-01-03",
        a_xr_date="2024-01-04",
        a_bonus_date="2024-01-05",
        bonus_ratio_rmb=0.08,
        plan_progress="实施方案",
    )
    if change == "correct":
        row["implementation_pub_date"] = "2023-12-29"
    early, close, tomorrow = noon_versions(change)
    if early:
        h.events["stock"].append(row)
    h.call("2024-01-03", "open")
    assert not h.g.plan["orders"]
    if early is None:
        h.events["stock"].append(row)
    if close is None:
        row["bonus_cancel_pub_date"] = "2024-01-02"
    else:
        row["bonus_ratio_rmb"] = close / 100
    if change == "correct":
        row["implementation_pub_date"] = "2024-01-02"
    if change == "revoke":
        row["bonus_cancel_pub_date"] = "2024-01-03"
    h.call("2024-01-03", "15:30")
    for d in ("2024-01-02", "2024-01-03"):
        for phase in ("open", "15:30"):
            assert_cycle(calls_on(h, d, phase), h.g.cfg.codes, d)
    assert sum(x[-1] for _, x in h.g.book.registered) == pytest.approx(
        24900 * (close or 0) / 1000
    )
    if change == "overnight":
        row["bonus_ratio_rmb"] = 0.04
    h.call("2024-01-04", "open")
    assert bool(h.g.equity_block) == (tomorrow != close)
    assert h.reads and set(h.reads) == {h.g.audit_path}


@pytest.mark.real
def test_paging_and_restart(product004, monkeypatch):
    import runpy
    import json

    h = make_platform(product004, monkeypatch, simulation=True, files={})
    # Already settled before START, same announcement day, different ids.
    row = dict(
        code="511090",
        pub_date="2023-01-02",
        event_id=404001,
        process_id=405002,
        record_date="2023-01-03",
        ex_date="2023-01-04",
        pay_date="2023-01-05",
        proportion=1.0,
    )
    for n in (2999, 3000, 3001):
        h.events["fund"] = [dict(row, id=i + 1) for i in range(n)]
        if n == 2999:
            h.call("2023-12-29", "15:30")
        else:
            h.call("2024-01-02", "open" if n == 3000 else "15:30")
        assert len(h.g.event_history) == n + 1
        assert len(h.g.equity_check["requests"]) == (2 if n == 2999 else 4)
        assert h.g.equity_check["complete"]
    before = len(h.queries), len(h.orders)
    h.api["g"] = h.g = deepcopy(h.g)
    app = runpy.run_path(str(product004[1]), init_globals=h.api)
    with pytest.raises(ValueError, match="来源"):
        app["initialize"](h.context)
    app["initialize"].__globals__.update(
        wall_time=lambda: h.context.current_dt.strftime("%Y-%m-%dT%H:%M"),
        JQ_LIVE_LOG=h.log_path,
        JQ_LIVE_OWNER="offline",
        JQ_ORIGINAL_START="2023-12-29",
    )
    app["initialize"](h.context)
    app["on_open"](h.context)
    app["on_close"](h.context)
    assert before == (len(h.queries), len(h.orders))
    assert h.g.closed == "2024-01-02"
    h.events["fund"].pop()
    h.context.current_dt = h.context.current_dt.replace(day=3, hour=9, minute=30)
    app["on_open"](h.context)
    assert h.g.equity_block and not h.g.equity_check["complete"]
    assert len(h.g.event_history) == 3002 and len(h.orders) == before[1]
    assert "消失" in h.g.equity_block
    assert all(json.loads(x) for x in h.log.splitlines())


@pytest.mark.real
def test_early_late_and_cash(product004, monkeypatch):
    for minute in ("09:29", "12:00"):
        h = make_platform(product004, monkeypatch, simulation=True, files={})
        h.call("2023-12-29", "15:30")
        h.callbacks["open"].__globals__["wall_time"] = lambda: "2024-01-02T" + minute
        with pytest.raises(ValueError, match="偏离"):
            h.call("2024-01-02", "open")
        assert not h.orders and len(h.queries) == 2
    h = make_platform(product004, monkeypatch, simulation=True, files={})
    h.call("2023-12-29", "15:30")
    h.context.portfolio.cash -= 9.96
    h.call("2024-01-02", "open")
    assert not h.orders and "现金" in h.g.equity_block
    api = h.callbacks["open"].__globals__
    api["JQ_LIVE_LOG"] = "jq93other.jsonl"
    with pytest.raises(ValueError, match="场次"):
        h.call("2024-01-02", "open")
    api["JQ_LIVE_LOG"] = h.log_path
    saved = h.g.prepared
    del h.g.prepared
    with pytest.raises(ValueError, match="预备状态缺失"):
        h.call("2024-01-02", "open")
    h.g.prepared = saved
    h.g.equity_ready = None
    with pytest.raises(ValueError, match="不完整"):
        h.call("2024-01-02", "open")


@pytest.mark.real
@pytest.mark.parametrize("fund", [True, False])
def test_late_registration(product004, monkeypatch, fund):
    h = make_platform(product004, monkeypatch, simulation=True, files={})
    h.call("2023-12-29", "15:30")
    for phase in ("open", "15:30"):
        h.call("2024-01-02", phase)
    if fund:
        # Swap equal-price positions at the independent initial snapshot.
        p = h.context.portfolio.positions
        for owner in h.g.book.pos:
            owner[1], owner[-1] = owner[-1], owner[1]
        p["511090.XSHG"], p["600900.XSHG"] = p["600900.XSHG"], p["511090.XSHG"]
    for phase in ("open", "15:30"):
        h.call("2024-01-03", phase)
    assert not h.g.book.registered
    if fund:
        h.events["fund"].append(
            dict(
                id=777,
                code="511090",
                pub_date="2024-01-02",
                event_id=404001,
                process_id=405002,
                record_date="2024-01-03",
                ex_date="2024-01-04",
                pay_date="2024-01-05",
                proportion=0.0004,
            )
        )
    else:
        h.events["stock"].append(
            dict(
                id=777,
                code="600900.XSHG",
                implementation_pub_date="2024-01-02",
                a_registration_date="2024-01-03",
                a_xr_date="2024-01-04",
                a_bonus_date="2024-01-05",
                bonus_ratio_rmb=0.04,
                plan_progress="实施方案",
            )
        )
    h.call("2024-01-04", "open")
    assert not h.g.equity_block
    assert sum(v[-1] for v in h.g.book.rights) == pytest.approx(9.96 if fund else 99.60)
    h.call("2024-01-04", "open")
    h.call("2024-01-04", "15:30")
    h.call("2024-01-05", "open")
    assert "现金" in h.g.equity_block and not h.g.requests
    prior = (h.g.next_day, h.g.closed, h.g.book.cash[:], deepcopy(h.g.book.rights))
    with pytest.raises(ValueError, match="到账未核实"):
        h.call("2024-01-05", "15:30")
    assert prior == (h.g.next_day, h.g.closed, h.g.book.cash, h.g.book.rights)
    p = h.context.portfolio
    p.cash += 9.96 if fund else 99.60
    p.total_value += 9.96 if fund else 99.60
    p.available_cash = p.cash
    h.call("2024-01-05", "15:30")
    assert h.g.last_row["platform"]["verified"] and not h.g.book.rights


@pytest.mark.real
def test_failure_and_retry(product004, monkeypatch):
    from types import SimpleNamespace as NS

    for permanent in (False, True):
        h = make_platform(product004, monkeypatch, simulation=True, files={})
        h.call("2023-12-29", "15:30")
        finance = sys.modules["jqdata"].finance
        original = finance.run_query
        seen = []

        def fail(q):
            if q.table.kind == "stock" and (not seen or permanent):
                seen.append(q)
                raise RuntimeError("stock unavailable")
            return original(q)

        monkeypatch.setattr(finance, "run_query", fail)
        h.call("2024-01-02", "open")
        assert bool(h.g.equity_block) == permanent and bool(h.orders) != permanent
        assert h.g.equity_check["complete"] != permanent
        if permanent:
            before = deepcopy(h.g.event_history)
            with pytest.raises(RuntimeError, match="stock unavailable"):
                h.call("2024-01-02", "15:30")
            assert before == h.g.event_history and h.g.closed == "2023-12-29"
            monkeypatch.setattr(finance, "run_query", original)
        h.call("2024-01-02", "15:30")
        assert h.g.closed == "2024-01-02"
    h = make_platform(product004, monkeypatch, simulation=True, files={})
    h.call("2023-12-29", "15:30")
    h.app["on_event"](
        h.context,
        NS(
            name="Dividends",
            security="511090.XSHG",
            dividends=[dict(date="2024-01-02")],
        ),
    )
    h.call("2024-01-02", "open")
    assert not h.orders and not h.g.equity_check["complete"]
    with pytest.raises(ValueError, match="511090"):
        h.call("2024-01-02", "15:30")


@pytest.mark.real
def test_order_interrupted(product004, monkeypatch):
    h = make_platform(product004, monkeypatch, simulation=True, files={})
    h.call("2023-12-29", "15:30")

    def interrupt(symbol, qty):
        h.order(symbol, qty)
        raise RuntimeError("no receipt")

    h.callbacks["open"].__globals__["order"] = interrupt
    with pytest.raises(RuntimeError, match="no receipt"):
        h.call("2024-01-02", "open")
    for phase in ("open", "15:30"):
        with pytest.raises(ValueError, match="重放|中断"):
            h.call("2024-01-02", phase)
    assert len(h.orders) == 1


@pytest.mark.real
def test_open_discrepancy(product004, monkeypatch):
    from types import SimpleNamespace as NS

    for mode in ("missing", "inside", "outside", "unexpected", "maturity"):
        h = make_platform(
            product004,
            monkeypatch,
            files={"equity004.json": (product004[0] / "equity004.json").read_bytes()},
        )
        h.call("2023-12-29", "15:30")
        code = "511090.XSHG"
        quotes = h.api["get_current_data"]()
        if mode in ("inside", "outside"):
            quotes[code].pre_close = 10 + (0.0005 if mode == "inside" else 0.00051)
        if mode == "unexpected":
            h.context.portfolio.positions[code] = NS(total_amount=100)
        if mode == "maturity":
            from equity_matrix import seed

            seed(h, 1, (0, 0), True)
            h.g.book.last = date(2023, 12, 29)
            h.g.book.loans[1][3:] = ["2024-01-04", 0.0, "2023-07-04"]
            h.app["on_event"](
                h.context,
                NS(
                    name="Dividends", security=code, dividends=[dict(date="2024-01-02")]
                ),
            )
        h.callbacks["open"].__globals__["get_current_data"] = lambda: quotes
        h.call("2024-01-02", "open")
        if mode in ("outside", "unexpected", "maturity"):
            assert h.g.blocked_codes == {code} and not h.orders
            assert len(h.queries) == 3 and h.queries[-1][0] == "fund"
            if mode == "maturity":
                assert h.g.book.direct_principal == 10000.0
        else:
            assert not h.g.equity_block and h.orders and len(h.queries) == 2


@pytest.mark.real
def test_notice_inside_failed_round(product004, monkeypatch):
    from types import SimpleNamespace as NS

    h = make_platform(product004, monkeypatch, simulation=True, files={})
    h.call("2023-12-29", "15:30")
    h.call("2024-01-02", "open")
    finance = sys.modules["jqdata"].finance
    original = finance.run_query

    def broken(q):
        h.app["on_event"](
            h.context,
            NS(
                name="Dividends",
                security="511090.XSHG",
                dividends=[dict(date="2024-01-02")],
            ),
        )
        raise RuntimeError("partial")

    monkeypatch.setattr(finance, "run_query", broken)
    with pytest.raises(RuntimeError, match="partial"):
        h.call("2024-01-02", "15:30")
    assert h.g.equity_notices and h.g.closed == "2023-12-29"
    monkeypatch.setattr(finance, "run_query", original)
    with pytest.raises(ValueError, match="511090"):
        h.call("2024-01-02", "15:30")
    assert h.g.equity_notices and h.g.closed == "2023-12-29"


@pytest.mark.real
def test_risk_lines(product004, monkeypatch):
    h = make_platform(product004, monkeypatch, simulation=True, files={})
    p = h.app["Protection"]
    for value, expected in ((0.919999, "exit"), (0.92, "exit"), (0.920001, "hold")):
        assert p().check(value, True, {}) == expected
    for delta, expected in ((-1.0e-6, "flat"), (0.0, "flat"), (1.0e-6, "restore")):
        guard = p()
        assert guard.check(0.90, True, {}) == "exit"
        assert guard.check(0.90, False, dict(ma40=100, ma100=100)) == "flat"
        assert guard.check(0.90, False, dict(ma40=100 + delta, ma100=100)) == expected
    for ratio, alert in (
        (1.299999, "risk"),
        (1.3, "risk"),
        (1.300001, "warning"),
        (1.499999, "warning"),
        (1.5, "warning"),
        (1.500001, None),
    ):
        book = h.app["Accounts"](cfg=h.g.cfg)
        book.cash = [1100000.0 - ratio * 300000, ratio * 300000]
        book.loans = [[2, 300000.0, 30000, "2024-07-02", 0.0, "2024-01-02"]]
        book.calendar = ("2024-01-02", "2024-01-03", "2024-01-04", "2024-07-02")
        book.base = 1100000.0
        book.begin("2024-01-02", [1.0] * 6)
        book.open([10.0] * 6)
        assert book.finish([10.0] * 6, dict(day="2024-01-02"))["alert"] == alert
