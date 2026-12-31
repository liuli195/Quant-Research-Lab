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
        assert original == actual, (original["day"], set(original) ^ set(actual))


def test_oracle_rejects_mutations():
    assert len(set(cases())) == 672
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
