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
