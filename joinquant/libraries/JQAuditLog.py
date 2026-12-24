# -*- coding: utf-8 -*-
"""Shared JoinQuant writer. One owner per path. Provision empty files before use."""
import json
import threading

VERSION = "2.0.0"
_lock = threading.RLock()
_heads = {}


def inspect_log(raw, token):
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    if not isinstance(raw, str) or (raw and not raw.endswith("\n")):
        raise ValueError("truncated log")
    count = 0
    day = ""
    ended = False
    for count, line in enumerate(raw.split("\n")[:-1], 1):
        item = json.loads(line)
        if (not isinstance(item, dict) or type(item.get("seq")) is not int
                or item["seq"] != count or item.get("audit_token") != token
                or item.get("token", token) != token):
            raise ValueError("log identity or sequence mismatch")
        event = item.get("event")
        if ended or not event or (event == "run_start") != (count == 1):
            raise ValueError("invalid run boundary")
        stamp = str(item.get("current_dt", ""))[:10]
        if stamp and stamp < day:
            raise ValueError("log date went backwards")
        day = stamp or day
        ended = event == "run_end"
    return count, day, ended


def append_event(read, write, path, token, known, event, fields, live=True):
    """Serialize local calls. Never retry uncertain appends or filter business events."""
    if (not token or "/" in token or "\\" in token or ".." in path.split("/")
            or path.startswith("/") or path.split("/")[-1] != token + ".jsonl"):
        raise ValueError("bad log path")
    if not event or set(fields).intersection(("seq", "audit_token", "token", "event")):
        raise ValueError("reserved field or missing event")
    with _lock:
        key = (path, token)
        previous = _heads.get(key)
        if live or previous is None or previous[0] != known:
            head = inspect_log(read(path), token)
        else:
            head = previous
        n, day, ended = head
        if n < known or (previous and n < previous[0]):
            raise ValueError("log behind saved state")
        if ended or (event == "run_start") != (n == 0):
            raise ValueError("unexpected run boundary")
        stamp = str(fields.get("current_dt", ""))[:10]
        if stamp and stamp < day:
            raise ValueError("event date went backwards")
        row = dict(fields, seq=n + 1, audit_token=token, event=event)
        line = json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n"
        try:
            write(path, line, append=True)
        except Exception:
            _heads.pop(key, None)
            # The server might have accepted the write before the connection failed.
            if not _confirmed(read(path), token, n, line):
                raise
        else:
            if live and not _confirmed(read(path), token, n, line):
                raise ValueError("concurrent append or unconfirmed write")
        _heads[key] = (n + 1, stamp or day, event == "run_end")
        return n + 1


def _confirmed(raw, token, before, line):
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    return raw.endswith(line) and inspect_log(raw, token)[0] == before + 1

