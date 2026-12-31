"""004 成品的权益独立对照。预期来自公告、手算和已归档的旧成品。"""

from copy import deepcopy
from datetime import date
from itertools import product
import sys

import pytest

from test_deploy import Platform, prepare, setup_project, cli


@pytest.fixture
def product004(tmp_path):
    home = setup_project(tmp_path)
    path = prepare(tmp_path, home, "version01", 1)
    assert cli(tmp_path, "backtest", "rehearse", "--run", "version01")["offline"]
    return home, path.with_name("strategy.py")


def make_platform(product004, monkeypatch, **kwargs):
    monkeypatch.delitem(sys.modules, "JQAuditLog", raising=False)
    h = Platform(*product004, monkeypatch, **kwargs)
    h.future.extend(date(2024, 1, i) for i in (3, 4, 5, 8, 9))
    assert not h.app["NOTIFY"]
    return h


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
