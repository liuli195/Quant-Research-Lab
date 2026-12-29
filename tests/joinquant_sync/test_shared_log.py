import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from joinquant.libraries import JQAuditLog as audit


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setattr(audit, "_heads", {})
    return {"a.jsonl": "", "b.jsonl": ""}


def send(store, event="same", known=0, name="a", writer=None, live=True):
    def write(path, line, append):
        assert append
        store[path] += line

    return audit.append_event(
        store.__getitem__,
        writer or write,
        name + ".jsonl",
        name,
        known,
        event,
        {},
        live,
    )


def test_keep_repeated_business_events(store):
    send(store, "run_start")
    for i in range(1, 1000):
        assert send(store, known=i, live=False) == i + 1
    assert audit.inspect_log(store["a.jsonl"], "a")[0] == 1000
    assert send(store, known=83) == 1001


def test_reload_stale_state(store):
    send(store, "run_start")
    for i in range(1, 85):
        send(store, known=i)
    audit._heads.clear()
    assert send(store, known=83) == 86
    with pytest.raises(ValueError):
        send(store, known=88)


def test_serial_writes(store):
    for name in "ab":
        send(store, "run_start", name=name)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda n: send(store, name=n), "ab" * 100))
    for name in "ab":
        rows = list(map(json.loads, store[name + ".jsonl"].splitlines()))
        assert [r["seq"] for r in rows] == list(range(1, 102))
        assert all(r["audit_token"] == name for r in rows)


def test_uncertain_writes(store):
    def before(path, line, append):
        raise IOError("offline")

    def after(path, line, append):
        store[path] += line
        raise IOError("lost reply")

    send(store, "run_start")
    with pytest.raises(IOError):
        send(store, writer=before)
    assert send(store, writer=after) == 2
    assert send(store) == 3
    assert send(store, "run_end") == 4
    with pytest.raises(ValueError):
        send(store)


@pytest.mark.parametrize("bad", ["partial", "bad\n", "\n", '{"seq":1}\n'])
def test_no_overwrite(store, bad):
    store["a.jsonl"] = bad
    with pytest.raises(ValueError):
        send(store, "run_start")
    assert store["a.jsonl"] == bad


def test_detect_independent_writer(store):
    send(store, "run_start")

    def racing_write(path, line, append):
        store[path] += line + line

    with pytest.raises(ValueError):
        send(store, writer=racing_write)
    with pytest.raises(ValueError):
        send(store)


def test_zipped_summary():
    import io
    import zipfile
    from joinquant_sync.browser import official_summary_csv, TargetDiscoveryError

    data = b"date,return\n1,0\n"
    assert official_summary_csv(data) == data
    for name in ("result.csv", "../result.csv", "unrelated.csv"):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as z:
            z.writestr(name, data)
        if name == "result.csv":
            assert official_summary_csv(stream.getvalue()) == data
        else:
            with pytest.raises(TargetDiscoveryError):
                official_summary_csv(stream.getvalue())
    with pytest.raises(TargetDiscoveryError):
        official_summary_csv(b"PKbroken")


def test_replay_partial_recovery_and_withheld_buy(store):
    """A plan for two lots, one partially filled, the other never submitted."""
    from joinquant_sync.shared_log import restore_daily

    day = "2026-01-06"
    schema = "M09/4"
    config = dict(universe=["a","b"],parameters={"Own":10000})
    header = dict(schema=schema,config_json=json.dumps(config))
    first,second = [dict(owner=1,symbol=s,qty=500,method="collateral") for s in ("a","b")]
    close = dict(day=day,quotes=[[10]*3,[10]*3],
                 account=dict(cash=[0,8995],positions=[[0,0],[100,0]],pending=0,
                              assets=9995,opening_assets=10000,equity=9995,debt=0,
                              protection_value=.9995,performance_value=.9995,interest=[0,0]),
                 requests=[[first,1],[second,None]],
                 outcomes=[dict(order_id=1,requested=500,filled=100),
                           dict(order_id=None,requested=500,filled=0)],
                 orders=[dict(first,qty=100,price=10,amount=1000,fee=5)])
    payload = "".join(json.dumps(dict(event=name,version=schema,sequence=i,simulated=day,
                                      payload=close if name=="close" else {}))+"\n"
                      for i,name in enumerate(("prepare","open","close")))
    for index,(name,body) in enumerate([
            ("run_start",header),("day",dict(current_dt=day,data=payload)),
            ("run_end",dict(event_count=3,days=[day]))]):
        audit.append_event(store.__getitem__,
                           lambda path,line,append: store.__setitem__(path,store[path]+line),
                           "a.jsonl","a",index,name,body,True)
    restored = restore_daily(store["a.jsonl"].encode())
    assert [(o["security"],o["requested"],o["qty"],o["fee"]) for o in restored["orders"]] == [
        ("a",500,100,5),("b",500,0,0)]
    assert [p["amount"] for p in restored["positions"]] == [100]
    assert restored["balances"][0]["cash"] == 8995
    assert restored["results"][0]["returns"] == pytest.approx(-.0005)
