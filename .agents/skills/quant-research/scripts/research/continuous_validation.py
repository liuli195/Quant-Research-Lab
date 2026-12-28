"""Freeze the screening decision before using any holdout returns."""
from pathlib import Path

from .continuous_paths import GRID, validation_path
from .guard_cli import digest, save, verified


def decision(folder,report_path,keys,criteria,*,check_records):
    from .continuous_batch import grid_header, load
    from .continuous_ma_report import neighbors
    h = verified(folder/"manifest.json")
    grid_header(h)
    screen = verified(report_path)
    stamps = screen["fingerprints"]
    cases = screen["groups"]["all"]["cases"]
    if (h["ma_stage"]!="grid" or screen["manifests"]!={"grid":h} or screen["sample"]!=h["sample"]
            or screen["periods"]!={k:list(v) for k,v in GRID.items()}
            or set(cases)!=set(h["cases"]) or not stamps or set(stamps)!=set(screen["details"])
            or not h["sample"] and set(stamps)!={str(s) for s in range(1000)}):
        raise ValueError("freeze requires complete matching grid report")
    markets = {}
    for seed,proof in stamps.items():
        markets[seed] = screen["details"][seed]["prices"]
        if check_records:
            row = load(folder,h,int(seed))
            if proof!={"grid":digest(row)} or markets[seed]!=row["market"]["prices"]:
                raise ValueError("freeze screening evidence mismatch")
    anchors = {k:dict(net=cases[k]["net"],rate=cases[k]["reexit"]["20"]["rate"])
               for k in ("G20-60","G60-120")}
    return dict(grid=str(folder.resolve()),report=str(report_path.resolve()),screen=digest(screen),
                origin=digest(h),markets=markets,criteria=criteria,anchors=anchors,
                candidates=[k for k in GRID if k in keys],pairs=[list(p) for p in neighbors(keys)],
                weights=[30,40,50,60,70],paths=[validation_path(s) for s in range(1000)])


def freeze(args):
    keys=args.case or []
    if not 5<=len(keys)<=9 or len(set(keys))!=len(keys) or not set(keys)<=GRID.keys():
        raise ValueError("expected 5..9 distinct grid candidates")
    if not args.reuse or not args.matrix_report or not (args.criteria or "").strip():
        raise ValueError("missing freeze evidence")
    path = args.reuse/"ma-freeze.json"
    if path.exists():
        raise ValueError("freeze already exists")
    record = decision(args.reuse,args.matrix_report,keys,args.criteria,check_records=True)
    save(path,record)
    return dict(record,freeze_id=digest(record))


def verify(header):
    folder = Path(header["prior"])
    lock = verified(folder/"ma-freeze.json")
    if digest(lock)!=header["freeze_id"]:
        raise ValueError("freeze identity mismatch")
    grid = verified(folder/"manifest.json")
    keys = lock["candidates"]
    if (lock!=decision(folder,Path(header["report"]),keys,lock["criteria"],check_records=False)
            or not 5<=len(keys)<=9 or not lock["criteria"].strip()
            or header["cases"]!=dict(base=grid["cases"]["base"],**{k:k for k in keys})
            or any(header[k]!=grid[k] for k in ("sample","years","snapshot","start","cost","multiyear",
                                                "protected","sources","calibrate"))
            or header["screen_prices"]!=sorted(set(lock["markets"].values()))):
        raise ValueError("freeze batch mismatch")
    return lock


def attach(header,args):
    from .continuous_batch import BASE, check_destination
    folder = args.reuse.resolve()
    check_destination(args,[folder])
    lock = verified(folder/"ma-freeze.json")
    header.update(ma_stage="holdout",protected=True,prior=str(folder),report=str(args.matrix_report.resolve()),
                  freeze_id=args.freeze_id,screen_prices=sorted(set(lock["markets"].values())),
                  cases=dict(base=BASE,**{k:k for k in lock["candidates"]}))
    verify(header)


def check_path(row,header):
    from .continuous_batch import BASE, first_exit
    initial = {(a["first_cut"],first_exit(a)) for k,a in row["audit"].items() if k!=BASE}
    if row["equivalent"] or row["market"]["prices"] in header["screen_prices"] or len(initial)!=1:
        raise ValueError("duplicate screening market or holdout protection mismatch")
