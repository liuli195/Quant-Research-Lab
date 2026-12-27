"""Paired diagnostic scenarios, separate from archived research packages."""
from itertools import product
from pathlib import Path

from .guard_cli import diagnostic, digest, save, verified

FAMILIES = ("normal", "fast", "slow", "two", "three", "all", "stocks_bond",
            "drift", "locked", "rebound", "false", "repeat", "late")


def scenario(seed):
    if not 0 <= seed < 11000:
        raise ValueError("invalid path seed")
    index = seed % 1000
    family = 0 if index < 100 else 1 + (index-100)//75
    offset = index if not family else (index-100) % 75
    return dict(seed=seed, family=FAMILIES[family], period=offset % 3,
                rotation=(offset//3 + seed//1000) % 6)


def matrix():
    cases, original = {}, []
    for broker in (70, 35, 0):
        key = f"{broker}-base"
        cases[key] = [broker*10000, 0, 0, 0, 0]
        original.append(key)
        for rule, line, wait, defer in product(range(1, 7), range(5, 9), [20, 0], [20, 0] if broker else [0]):
            key = f"{broker}-{rule}-{line}-{wait}-{defer if broker else 'na'}"
            cases[key] = [broker*10000, rule, line, wait, defer]
            if wait and (defer or not broker):
                original.append(key)
    return cases, original


def plan(args):
    cases, original = matrix()
    return dict(cases=cases, original=original, paths=[scenario(i) for i in range(1000)])


def register(commands):
    from .guard_report import report
    cmd = commands.add_parser("guard-report")
    cmd.add_argument("--workspace", type=Path, required=True)
    cmd.add_argument("--out", type=Path, required=True)
    cmd.add_argument("--seed", type=int, action="append")
    cmd.add_argument("--sample", action="store_true")
    cmd.set_defaults(handler=report)
    commands.add_parser("guard-plan").set_defaults(handler=plan)

    cmd = commands.add_parser("guard-batch")
    cmd.add_argument("--start", required=True)
    cmd.add_argument("--snapshot", required=True)
    cmd.add_argument("--cost", choices=("normal", "slippage", "commission", "delay"), default="normal")
    cmd.add_argument("--workspace", type=Path, required=True)
    cmd.add_argument("--seed", action="append", type=int, required=True)
    cmd.add_argument("--case", action="append")
    cmd.set_defaults(handler=run)
    replay = commands.add_parser("guard-replay")
    replay.add_argument("--workspace", type=Path, required=True)
    replay.add_argument("--case", required=True)
    replay.add_argument("--seed", type=int, required=True)
    replay.set_defaults(handler=reproduce)


def identity():
    from .guard_cli import code_files
    from hashlib import sha256
    files = code_files()[1]
    folder = Path(__file__).resolve().parent
    files += [folder/"guard_paths.py", Path(__file__), folder/"guard_cli.py", *sorted((folder/"local_quant_research").glob("*.py"))]
    return {file.name: sha256(file.read_bytes()).hexdigest() for file in files}


def description(seed):
    return dict(seed=-1, family="history") if seed == -1 else scenario(seed)


def load_row(folder, manifest, seed):
    record = verified(folder/f"{seed}.json")
    if (record["batch"] != digest(manifest) or record["path"] != description(seed)
            or set(record["rows"]) != set(manifest["cases"])):
        raise ValueError("path or case mismatch")
    return record


def reproduce(args):
    folder = args.workspace
    manifest = verified(folder/"manifest.json")
    if manifest["sources"] != identity():
        raise ValueError("source mismatch")
    record = load_row(folder, manifest, args.seed)
    cases = {args.case: manifest["cases"][args.case]}
    result = diagnostic(dict(manifest, cases=cases, paths=[record["path"]], detail=True),
                        worker="scripts.research.guard_batch")
    expected = dict(record, rows={args.case: record["rows"][args.case]})
    del expected["batch"]
    if result["evidence"] != expected:
        raise ValueError("replay mismatch")
    return result


def run(args):
    import time
    folder, seeds = args.workspace, args.seed
    all_cases, _ = matrix()
    keys = args.case or list(all_cases)
    if len(set(seeds)) != len(seeds) or len(set(keys)) != len(keys):
        raise ValueError("duplicate seed or case")
    if min(seeds) < 1000 <= max(seeds):
        raise ValueError("separate screening and validation")
    if -1 in seeds and len(seeds) > 1:
        raise ValueError("separate history and simulated paths")
    stage = "history" if seeds == [-1] else ("validation" if seeds[0] >= 1000 else "screening")
    if stage == "validation" and any(sum(k.startswith(prefix) and not k.endswith("base")
                                         for k in keys)>2 for prefix in ("70-", "35-", "0-")):
        raise ValueError("at most two finalists per financing level")
    paths = [description(seed) for seed in seeds]
    manifest = dict(start=args.start, snapshot=args.snapshot, cost=args.cost,
                    sources=identity(), stage=stage, cases={k:all_cases[k] for k in keys})
    folder.mkdir(parents=True, exist_ok=True)
    header = folder/"manifest.json"
    if header.exists():
        if verified(header) != manifest:
            raise ValueError("batch mismatch")
    else:
        save(header, manifest)
    todo = []
    for path in paths:
        seed = path["seed"]
        if (folder/f"{seed}.json").exists():
            load_row(folder, manifest, seed)
        else:
            todo.append(path)
    started = time.monotonic()
    for i in range(0, len(todo), 8):
        chunk = todo[i:i+8]
        try:
            response = diagnostic(dict(manifest, paths=chunk), timeout=1800, worker="scripts.research.guard_batch")
            if manifest["sources"] != identity() or any(
                    manifest["sources"][k] != v for k,v in response["sources"].items()):
                raise ValueError("source mismatch")
            for path in chunk:
                seed = path["seed"]
                row = response["results"][str(seed)]
                if row["path"] != path or set(row["rows"]) != set(keys):
                    raise ValueError("output mismatch")
                save(folder/f"{seed}.json", dict(row, batch=digest(manifest)))
        except Exception as exc:
            with (folder/"failures.jsonl").open("a", encoding="utf8") as log:
                import json
                log.write(json.dumps(dict(paths=chunk, error=str(exc)))+"\n")
            raise
    return dict(completed=len(todo), reused=len(seeds)-len(todo), cases=len(keys),
                elapsed=time.monotonic()-started)

if __name__ == "__main__":
    import sys
    import json
    from .local_quant_research.strategy_loader import load_strategy
    from .guard_paths import batch

    strategy = load_strategy(Path.cwd(), dict(root="strategy", module="guard_engine", symbol="MODULE"))
    print(json.dumps(batch(json.load(sys.stdin), strategy.module), allow_nan=False))
