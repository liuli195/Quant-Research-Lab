"""Only share the same immutable formal bytes within one experiment invocation."""
from contextvars import ContextVar
from contextlib import contextmanager
import hashlib
import json

_session = ContextVar("formal_replay", default=None)


@contextmanager
def one_run(token):
    state = dict(token=token, count=0, hits=0)
    handle = _session.set(state)
    try:
        yield state
    finally:
        _session.reset(handle)


def restore(raw, active, rebuild):
    state = _session.get()
    if state is None or active or not raw:
        return rebuild(raw, active)
    start = json.loads(raw.partition(b"\n")[0])
    if start.get("run_type") != "full_backtest" or start.get("audit_token") != state["token"]:
        return rebuild(raw, active)
    digest = hashlib.sha256(raw).hexdigest()
    if not state["count"]:
        state["count"] += 1
        tables = rebuild(raw, active)
        state.update(digest=digest, tables=json.dumps(tables, allow_nan=False))
        return tables
    if state.get("digest") != digest:
        raise ValueError("formal log changed during experiment")
    state["hits"] += 1
    return json.loads(state["tables"])
