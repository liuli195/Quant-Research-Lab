"""Isolated research diagnostics. Never promote simulated financing to archived results."""
import hashlib
import json
from pathlib import Path


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def save(path, data):
    encoded = json.dumps(dict(data, digest=digest(data)), allow_nan=False)
    with path.open("x", encoding="utf8") as stream:
        stream.write(encoded)


def verified(path):
    record = json.loads(path.read_text(encoding="utf8"))
    if record.pop("digest", None) != digest(record):
        raise ValueError("invalid guard digest")
    return record


def run(args):
    from .guard_engine import history, evaluate
    market = history(args.snapshot, args.start)
    result = evaluate(market, args.broker, args.cost)
    save(args.out, result)
    return result["summary"]


def inspect(args):
    data = verified(args.source)
    if data.get("kind") != "M09-year/1" or not data["daily"]:
        raise ValueError("unexpected guard result")
    if args.action == "guard-read":
        return data
    return {"verified": True, "summary": data["summary"]}


def register_guard(commands):
    cmd = commands.add_parser("guard-run")
    cmd.add_argument("--snapshot", required=True)
    cmd.add_argument("--start", required=True)
    cmd.add_argument("--broker", type=int, required=True, choices=(0, 350000, 700000))
    cmd.add_argument("--cost", choices=("normal", "commission", "slippage", "delay"), default="normal")
    cmd.add_argument("--out", type=Path, required=True)
    cmd.set_defaults(handler=run)
    for name in ("guard-verify", "guard-read"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--source", type=Path, required=True)
        cmd.set_defaults(handler=inspect)
