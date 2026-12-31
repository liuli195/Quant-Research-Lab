"""Sent via the existing research kernel. Never operate on a directory or a selection."""

import hashlib
import json
import os
import re
import stat
import time
from urllib.parse import unquote


def _snapshot(path):
    before = os.lstat(path)
    if not stat.S_ISREG(before.st_mode):
        raise ValueError("not a regular file")
    with open(path, "rb") as stream:
        if os.name != "nt" and not os.path.samestat(before, os.fstat(stream.fileno())):
            raise ValueError("file replaced")
        raw = stream.read()
        end = os.lstat(path)
    if (
        not stat.S_ISREG(end.st_mode)
        or end.st_nlink != 1
        or not end.st_ino
        or not os.path.samestat(before, end)
        or before.st_ctime_ns != end.st_ctime_ns
        or len(raw) != end.st_size
    ):
        raise ValueError("unstable file")
    blocks = getattr(end, "st_blocks", None)
    return dict(
        dev=end.st_dev,
        ino=end.st_ino,
        size=end.st_size,
        ctime=end.st_ctime_ns,
        mtime=end.st_mtime_ns,
        allocated=None if blocks is None else blocks * 512,
        sha256=hashlib.sha256(raw).hexdigest(),
    )


def operate(source, action, expected, until=None):
    if not re.fullmatch(
        r"jq93[a-f0-9]{32}\.jsonl|jq_auto_exports/archive_sync_[a-f0-9]{32}\.json",
        source,
    ):
        raise ValueError("invalid source")
    home = os.path.abspath(os.path.expanduser("~"))
    path = os.path.abspath(os.path.join(home, source))
    name = os.path.basename(path)
    root = os.path.join(home, ".local", "share", "Trash")
    files, infos = [os.path.join(root, part) for part in ("files", "info")]
    item = os.path.join(files, name)
    meta = os.path.join(infos, name + ".trashinfo")

    def exists(target):
        try:
            os.lstat(target)
        except FileNotFoundError:
            return False
        return True

    def inspect():
        for p in (path, item, meta):
            if os.path.realpath(p) != p:
                raise ValueError("redirected path")
        for directory, exact in ((files, name), (infos, name + ".trashinfo")):
            if exists(directory):
                for entry in os.listdir(directory):
                    if entry.startswith(name) and entry != exact:
                        raise ValueError("ambiguous trash")
        live, isolated, marker = map(exists, (path, item, meta))
        if isolated != marker or (isolated and live):
            raise ValueError("conflicting locations")
        if isolated:
            info = _snapshot(meta)
            with open(meta, encoding="utf8") as stream:
                rows = stream.read().splitlines()
            paths = [unquote(x[5:]) for x in rows if x.startswith("Path=")]
            if rows[:1] != ["[Trash Info]"] or paths != [path]:
                raise ValueError("wrong original path")
            return dict(location="trash", name=name, file=_snapshot(item), info=info)
        return (
            dict(location="source", file=_snapshot(path))
            if live
            else dict(location="missing")
        )

    current = inspect()
    if action == "inspect":
        return current
    if expected != current:
        raise ValueError("changed since preview")
    def check_time():
        if until is not None and not 0 < time.time() < until:
            raise ValueError("expired cleanup permission")

    if action == "trash" and current["location"] == "source":
        from send2trash import send2trash

        check_time()
        send2trash(path)
    elif action in ("purge", "restore") and current["location"] == "trash":
        if action == "restore":
            check_time()
            os.link(item, path)  # atomic no-overwrite restore on the same filesystem
        # Only the verified pair in Trash, never the original or a directory.
        check_time()
        os.unlink(item)
        if _snapshot(meta) != current["info"]:
            raise ValueError("trash metadata changed")
        check_time()
        os.unlink(meta)
    else:
        raise ValueError("wrong cleanup stage")
    return inspect()


def usage(source=None):
    """Observe allocation independently of path disappearance. Never return user names."""

    def fail(error):
        raise error

    count = size = blocks = remaining = 0
    home = os.path.expanduser("~")
    trash = os.path.join(home, ".local", "share", "Trash")
    watched = {home, os.path.join(home, "jq_auto_exports"),
               os.path.join(trash, "files"), os.path.join(trash, "info")}
    if isinstance(source, list):
        skip = {os.path.join(home, name) for name in source}
        for name in source:
            skip.add(os.path.join(trash, "files", os.path.basename(name)))
            skip.add(os.path.join(trash, "info", os.path.basename(name)+".trashinfo"))
    else:
        name = os.path.basename(source or "")
        skip = {os.path.join(folder,n) for folder in watched for n in (name,name+".trashinfo")}
    neighbors = []
    try:
        for root, _, names in os.walk(
            os.path.expanduser("~"), onerror=fail, followlinks=False
        ):
            for name in names:
                entry = os.lstat(os.path.join(root, name))
                if os.path.join(root,name) in skip:
                    remaining += 1
                if stat.S_ISREG(entry.st_mode):
                    if root in watched and os.path.join(root,name) not in skip:
                        neighbors.append((root,name,entry.st_ino,entry.st_size,entry.st_ctime_ns))
                    count += 1
                    size += entry.st_size
                    if blocks is not None and hasattr(entry, "st_blocks"):
                        blocks += entry.st_blocks * 512
                    else:
                        blocks = None
    except OSError:
        return None
    return dict(count=count, bytes=size, allocated=blocks, remaining=remaining,
                neighbors=hashlib.sha256(repr(sorted(neighbors)).encode()).hexdigest())
