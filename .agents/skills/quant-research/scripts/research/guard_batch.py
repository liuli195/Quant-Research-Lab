"""Paired diagnostic scenarios, separate from archived research packages."""
from argparse import Action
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


# Source manifest of the reviewed 3b5c2ac M09 baseline. No general cross-version bypass.
BASELINE = "a79dc5e8e7eb12fcfec1a4abc88bc35df9513a8d5e71a08111f039f6b757cd16"
BASES = dict(A="0-base", B="35-base", C="70-base")


def funding_cases():
    from .guard_cli import funding_amount
    old = matrix()[0]
    return {**{key: old[name] for key, name in BASES.items()},
            **{key: [funding_amount(key), 0, 0, 0, 0] for key in "DEFG"}}


def baseline(source, manifest):
    header = verified(source / "manifest.json")
    if (any(header[k] != manifest[k] for k in ("start", "snapshot", "cost", "stage"))
            or (header["sources"] != manifest["sources"] and digest(header["sources"]) != BASELINE)
            or any(header["cases"].get(name) != manifest["cases"][key] for key, name in BASES.items())):
        raise ValueError("baseline mismatch")
    return header


def import_bases(source, header, seed, row):
    old = load_row(source, header, seed)
    if not old["valid"] or any(old[k] != row[k] for k in ("path", "prices", "limits", "worst")):
        raise ValueError("market mismatch")
    for key, name in BASES.items():
        candidate = old["rows"][name]
        if candidate["success"] != (candidate["net"] >= 500000 and not candidate["blocked"]
                                    and not candidate["settlement"]["unpaid"]):
            raise ValueError("invalid baseline outcome")
        if key in row["rows"] and row["rows"][key] != candidate:
            raise ValueError("baseline result mismatch")
        row["rows"][key] = candidate
    return digest(old)


def controls(amounts):
    cases = funding_cases()
    fixed = {cases[key][0]: key for key in BASES}
    mapping = {}
    if set(amounts) != set("DEFG"):
        raise ValueError("missing calibration")
    for key, amount in amounts.items():
        if type(amount) is not int or not 0 <= amount <= 700000:
            raise ValueError("invalid calibration amount")
        name = fixed.get(amount, f"fixed-{amount}")
        mapping[key] = name
        cases[name] = [amount, 0, 0, 0, 0]
    return cases, mapping


def calibrated(folder, snapshot=None):
    from datetime import date, timedelta
    header = verified(folder/"manifest.json")
    if (not header.get("funding") or header["sources"] != identity()
            or header["stage"] != "history" or header["cost"] != "normal"
            or header["start"] != "2024-01-02" or header["cases"] != funding_cases()
            or (snapshot is not None and snapshot != header["snapshot"])):
        raise ValueError("calibration mismatch")
    record = load_row(folder, header, -1)
    if not record["valid"]:
        raise ValueError("invalid calibration")
    amounts, evidence = {}, {}
    for key in "DEFG":
        prefix = record["rows"][key]["calibration"]
        cursor = date(2024, 1, 2)
        total = 0.
        for day, length, debt in prefix:
            if day != cursor.isoformat() or length < 1 or not 0 <= debt <= 700000:
                raise ValueError("invalid calibration interval")
            cursor += timedelta(days=length)
            total += length * debt
        if cursor != date(2025, 1, 1):
            raise ValueError("incomplete calibration")
        amounts[key] = int(total/365 + .5)
        evidence[key] = digest(prefix)
    cases, mapping = controls(amounts)
    return cases, dict(amounts=amounts, controls=mapping, evidence=evidence,
                       end_exclusive="2025-01-01", source=digest(header), snapshot=header["snapshot"])


def validate_funding(header):
    proof = header.get("calibration")
    cases = funding_cases()
    if proof is not None:
        cases, mapping = controls(proof["amounts"])
        if (not header["start"].startswith("2025-") or proof["snapshot"] != header["snapshot"]
                or proof["end_exclusive"] != "2025-01-01" or mapping != proof["controls"]
                or not proof["source"] or set(proof["evidence"]) != set(mapping)):
            raise ValueError("calibration mismatch")
    if cases != header["cases"]:
        raise ValueError("funding case mismatch")


def policies():
    return {f"{cap}:{key}": "fixed:C" if key=="L" and cap=="fixed" else f"{cap}:{key}"
            for cap in ("fixed","capacity") for key in "ABCDEFGHIJKL"}


def validate_mode(args):
    if args.ma_stage and (not args.multiyear or not args.protected or args.matrix97 or args.reentry or args.first_cut):
        raise ValueError("ma-stage requires protected multiyear alone")
    if args.first_cut and (not args.multiyear or not args.protected or args.matrix97 or args.reentry):
        raise ValueError("first-cut requires protected multiyear alone")


def plan(args):
    validate_mode(args)
    if args.ma_stage!="holdout" and any(v is not None for v in (args.case,args.criteria,args.reuse,args.matrix_report)):
        raise ValueError("unexpected freeze arguments")
    if args.reentry and (args.matrix97 or not args.protected):
        raise ValueError("reentry requires protected mode alone")
    if args.matrix97 and not args.protected:
        raise ValueError("matrix97 requires protected mode")
    if args.protected:
        if not args.multiyear or args.funding or args.calibration:
            raise ValueError("protected plan requires multiyear only")
        if args.ma_stage=="holdout":
            from .continuous_validation import freeze
            return freeze(args)
        from .continuous_batch import protection_plan
        return protection_plan(args.matrix97,args.reentry,args.first_cut,args.ma_stage)
    if args.multiyear:
        if args.funding or args.calibration:
            raise ValueError("incompatible annual mode")
        from .continuous_paths import design
        from .continuous_report import examples
        return dict(**design(), illustration=examples(), sources=identity(), cases=policies(), examples=diagnostic(dict(examples=True))["examples"])
    cases, original = matrix()
    if args.funding:
        cases, original = funding_cases(), list(BASES)
    result = dict(cases=cases, original=original, paths=[scenario(i) for i in range(1000)])
    if args.calibration:
        if not args.funding:
            raise ValueError("calibration requires funding")
        result["cases"], result["calibration"] = calibrated(args.calibration)
    return result


class SingleStage(Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error("duplicate ma-stage")
        setattr(namespace, self.dest, values)


def register(commands):
    from .guard_report import report
    cmd = commands.add_parser("guard-report")
    cmd.add_argument("--workspace", type=Path, required=True)
    cmd.add_argument("--out", type=Path, required=True)
    cmd.add_argument("--seed", type=int, action="append")
    cmd.add_argument("--sample", action="store_true")
    cmd.add_argument("--calibration", type=Path)
    cmd.add_argument("--ma-join",type=Path,action="append")
    cmd.set_defaults(handler=report)
    cmd = commands.add_parser("guard-plan")
    cmd.add_argument("--funding", action="store_true")
    cmd.add_argument("--calibration", type=Path)
    cmd.add_argument("--multiyear", action="store_true")
    cmd.add_argument("--protected",action="store_true")
    cmd.add_argument("--matrix97",action="store_true")
    cmd.add_argument("--reentry",action="store_true")
    cmd.add_argument("--first-cut",action="store_true")
    cmd.add_argument("--ma-stage",choices=("A","B","C","grid","holdout"),action=SingleStage)
    cmd.add_argument("--case",action="append")
    cmd.add_argument("--criteria",action=SingleStage)
    cmd.add_argument("--reuse",type=Path)
    cmd.add_argument("--matrix-report",type=Path)
    cmd.set_defaults(handler=plan)

    cmd = commands.add_parser("guard-batch")
    cmd.add_argument("--start", required=True)
    cmd.add_argument("--snapshot", required=True)
    cmd.add_argument("--cost", choices=("normal", "slippage", "commission", "delay"), default="normal")
    cmd.add_argument("--workspace", type=Path, required=True)
    cmd.add_argument("--seed", action="append", type=int, required=True)
    cmd.add_argument("--case", action="append")
    cmd.add_argument("--funding", action="store_true")
    cmd.add_argument("--calibration", type=Path)
    cmd.add_argument("--reuse", type=Path)
    cmd.add_argument("--multiyear",action="store_true")
    cmd.add_argument("--sample",action="store_true")
    cmd.add_argument("--calibrate",action="store_true")
    cmd.add_argument("--years",type=int,choices=(0,5,10))
    cmd.add_argument("--protected",action="store_true")
    cmd.add_argument("--matrix97",action="store_true")
    cmd.add_argument("--reentry",action="store_true")
    cmd.add_argument("--first-cut",action="store_true")
    cmd.add_argument("--ma-stage",choices=("A","B","C","grid","holdout"),action=SingleStage)
    cmd.add_argument("--matrix-report",type=Path)
    cmd.add_argument("--freeze-id",action=SingleStage)
    cmd.add_argument("--five-report",type=Path)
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
    files += sorted(folder.glob("continuous_*.py"))
    files += [folder/"guard_paths.py", folder/"funding_report.py", folder/"guard_report.py", Path(__file__), folder/"guard_cli.py", *sorted((folder/"local_quant_research").glob("*.py"))]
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
    from .continuous_batch import prior_cut
    folder = args.workspace
    manifest = verified(folder/"manifest.json")
    if manifest["sources"] != identity() and not prior_cut(manifest):
        raise ValueError("source mismatch")
    if manifest.get("multiyear"):
        from .continuous_batch import reproduce as replay
        return replay(args,manifest)
    if manifest.get("funding"):
        validate_funding(manifest)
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
    validate_mode(args)
    if (args.ma_stage=="holdout")!=(args.freeze_id is not None):
        raise ValueError("freeze-id required for holdout only")
    if bool(args.ma_stage or args.first_cut or args.reentry)!=bool(args.matrix_report) or args.reentry and (not args.protected or args.matrix97):
        raise ValueError("reentry or first-cut requires protected mode and matrix-report")
    if args.matrix97 != bool(args.five_report) or (args.matrix97 and not args.protected):
        raise ValueError("matrix97 requires protected mode and five-report")
    if args.multiyear:
        from .continuous_batch import run as continuous_run
        return continuous_run(args)
    if args.protected or args.calibrate or args.sample or args.years is not None:
        raise ValueError("missing multiyear mode")
    import time
    folder, seeds = args.workspace, args.seed
    if (args.reuse and not args.funding) or (args.funding and (args.case or max(seeds) >= 1000)):
        raise ValueError("invalid funding selection")
    all_cases = funding_cases() if args.funding else matrix()[0]
    if args.calibration:
        if not args.funding or not args.start.startswith("2025-"):
            raise ValueError("calibration requires 2025 evaluation")
        all_cases, proof = calibrated(args.calibration, args.snapshot)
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
    if args.funding:
        manifest["funding"] = True
        if args.calibration:
            manifest["calibration"] = proof
    prior = None
    if args.reuse:
        prior = baseline(args.reuse, manifest)
        manifest["baseline"] = digest(prior)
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
            existing = load_row(folder, manifest, seed)
            if prior:
                import_bases(args.reuse, prior, seed, existing)
        else:
            todo.append(path)
    started = time.monotonic()
    # Verify the three old policies once per workspace before importing the first row.
    receipt = folder / "preflight.json"
    preflight = {}
    if prior:
        if receipt.exists():
            proof = verified(receipt)
            if proof["batch"] != digest(manifest):
                raise ValueError("baseline preflight mismatch")
            sample = load_row(args.reuse, prior, proof["seed"])
            if proof["sample"] != digest(sample):
                raise ValueError("baseline result mismatch")
        else:
            if len(todo) != len(paths):
                raise ValueError("missing baseline preflight")
            preflight = {k: manifest["cases"][k] for k in BASES}
    for i in range(0, len(todo), 8):
        chunk = todo[i:i+8]
        try:
            work = {k:v for k,v in manifest["cases"].items() if not prior or k not in BASES}
            response = diagnostic(dict(manifest, cases=work, paths=chunk, preflight=preflight), timeout=1800, worker="scripts.research.guard_batch")
            if manifest["sources"] != identity() or any(
                    manifest["sources"][k] != v for k,v in response["sources"].items()):
                raise ValueError("source mismatch")
            for path in chunk:
                seed = path["seed"]
                row = response["results"][str(seed)]
                if prior:
                    if preflight and not set(BASES).issubset(row["rows"]):
                        raise ValueError("missing baseline results")
                    sample_digest = import_bases(args.reuse, prior, seed, row)
                    if preflight:
                        save(receipt, dict(batch=digest(manifest), seed=seed,
                                           sample=sample_digest))
                        preflight = {}
                if row["path"] != path or set(row["rows"]) != set(keys):
                    raise ValueError("output mismatch")
                save(folder/f"{seed}.json", dict(row, batch=digest(manifest)))
        except Exception as exc:
            with (folder/"failures.jsonl").open("a", encoding="utf8") as log:
                import json
                log.write(json.dumps(dict(paths=chunk, error=str(exc)))+"\n")
            raise
    return dict(completed=len(todo), imported=len(todo)*len(BASES) if prior else 0, reused=len(seeds)-len(todo), cases=len(keys),
                elapsed=time.monotonic()-started)

if __name__ == "__main__":
    import sys
    import json
    from .local_quant_research.strategy_loader import load_strategy
    from .guard_paths import batch

    strategy = load_strategy(Path.cwd(), dict(root="strategy", module="guard_engine", symbol="MODULE"))
    print(json.dumps(batch(json.load(sys.stdin), strategy.module), allow_nan=False))
