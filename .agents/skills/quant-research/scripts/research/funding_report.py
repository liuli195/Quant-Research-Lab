"""Paired annual funding diagnostics. Estimates never change real debt or success."""
from collections import defaultdict
from datetime import date

from .guard_batch import BASES, calibrated, identity, load_row, validate_funding
from .guard_cli import check_settlement, digest, save, verified
from .guard_report import PRINCIPAL, average, describe

STUDY_SNAPSHOT = "1306b008c3115929cf57483b43a5364d8100dc818feaafc279ebc7cabd84da77"
WINDOWS = {
    "2024-01-02", "2024-02-01", "2024-03-01", "2024-04-01", "2024-05-06", "2024-06-03",
    "2024-07-01", "2024-08-01", "2024-09-02", "2024-10-08", "2024-11-01", "2024-12-02",
    "2025-01-02", "2025-02-05", "2025-03-03", "2025-04-01", "2025-05-06", "2025-06-03",
    "2025-07-01", "2025-08-01", "2025-09-01", "2025-10-09", "2025-11-03", "2025-12-01",
}

DYNAMIC = "DEFG"


def exposure(row, length):
    # The old records retain only interest to cents. Mark reconstructed balances.
    return row.get("debt_days", row["broker_interest"] * 365 / .04) / length


def broker_settled(row):
    ledger = row["settlement"]
    return ledger["broker_paid"] >= ledger["broker_due"] - .005


def compare(left, right, length):
    result = {k: left[k] - right[k] for k in ("net", "broker_interest", "bank_interest", "exit_cost")}
    result["trading_cost"] = (left["trading_cost"]-right["trading_cost"]
                              if "trading_cost" in left and "trading_cost" in right else None)
    result.update(average_debt=exposure(left, length) - exposure(right, length),
                  near=broker_settled(left) and broker_settled(right) and abs(round(result["broker_interest"], 2)) <= 100,
                  saved=left["success"] and not right["success"],
                  harmed=right["success"] and not left["success"],
                  equal_interest=result["net"] + result["broker_interest"] + result["bank_interest"])
    return result


def estimate(row, cases):
    if not broker_settled(row) or not all(broker_settled(cases[k]) for k in BASES):
        return dict(status="unpaid", delta=None)
    points = [(cases[k]["broker_interest"], cases[k]["net"]) for k in BASES]
    x = row["broker_interest"]
    if not points[0][0] < points[1][0] < points[2][0]:
        return dict(status="unordered", delta=None)
    for interest, net in points:
        if x == interest:
            return dict(status="endpoint", delta=row["net"] - net)
    for (a, low), (b, high) in zip(points, points[1:]):
        if a < x < b:
            value = low + (high - low) * (x - a) / (b - a)
            return dict(status="interpolated", delta=row["net"] - value)
    return dict(status="outside", delta=None)


def summarize(pairs):
    close = [p for p in pairs if p["near"]]
    return dict(paths=len(pairs), near=len(close), coverage=len(close)/len(pairs),
                saved=sum(p["saved"] for p in pairs), harmed=sum(p["harmed"] for p in pairs),
                near_net=average(p["net"] for p in close),
                **{k:average(p[k] for p in pairs)
                   for k in ("net", "broker_interest", "bank_interest", "equal_interest",
                             "average_debt", "exit_cost", "trading_cost")})


def group_summary(seeds, rows, paired, header, length):
    cases = {}
    for key, policy in header["cases"].items():
        values = [rows[i][key] for i in seeds]
        summary = describe(values, policy[0] or key in DYNAMIC, 0)
        for field in ("trading_cost", "blocked_exit_estimate", "peak_broker", "average_held", "borrowed", "repaid", "draws", "repayments"):
            summary[field] = average(v.get(field) for v in values)
        summary.update(average_debt=average(exposure(v, length) for v in values),
                       debt_from_interest="debt_days" not in values[0],
                       own_return=summary["average_profit"]/PRINCIPAL,
                       below_principal=sum(v["net"] < PRINCIPAL for v in values),
                       pre_interest=average(v["net"]+v["bank_interest"]+v["broker_interest"]-PRINCIPAL
                                            for v in values))
        cases[key] = summary
    comparisons = {ref:{key:summarize([paired[i][key][ref] for i in seeds])
                        for key in DYNAMIC} for ref in BASES}
    if "calibration" in header:
        comparisons["matched"] = {key:summarize([paired[i][key]["matched"] for i in seeds])
                                  for key in DYNAMIC}
    return dict(cases=cases, **comparisons)


def check_outcome(row, cutoff, length, legacy):
    ledger = row["settlement"]
    interest = row["broker_interest"]
    bank = 300000 + row["bank_interest"]
    broker = ledger["broker_due"]
    if not legacy:
        if ("debt_days" not in row or interest != round(row["debt_days"]*.04/365, 2)
                or row["blocked"] != (row["blocked_sale"] or row["pending_claim"])):
            raise ValueError("funding detail mismatch")
        broker = round(row["borrowed"] - row["repaid"], 8) + interest
    unpaid = check_settlement(ledger, bank, broker, not legacy)
    net = row["equity"] - row["exit_cost"]
    ok = row["net"] >= PRINCIPAL and not row["blocked"] and not unpaid
    if (row["success"] != ok or row["cutoff"] != cutoff or not 0 <= interest <= broker
            or row["bank_interest"] != round(12000*length/365, 2)
            or row["net"] != round(net, 2)
            or ledger["liquid"] > row["equity"] + bank + broker + .005
            or not row["blocked"] and abs(ledger["liquid"] - max(0., bank + broker + net)) > .005):
        raise ValueError("funding outcome mismatch")


def funding_report(args, header):
    if header["sources"] != identity():
        raise ValueError("version mismatch")
    validate_funding(header)
    history = header["stage"] == "history"
    expected = [-1] if history else list(range(1000))
    selected = args.seed if args.sample else expected
    if (not selected or (args.seed and not args.sample) or len(set(selected)) != len(selected)
            or not set(selected).issubset(expected) or header["stage"] not in ("history", "screening")):
        raise ValueError("incomplete or invalid sample")
    proof = header.get("calibration")
    if proof or args.calibration:
        if not args.calibration or calibrated(args.calibration, header["snapshot"])[1] != proof:
            raise ValueError("calibration mismatch")
    if not args.sample:
        if header["snapshot"] != STUDY_SNAPSHOT or (history and header["start"] not in WINDOWS):
            raise ValueError("incomplete study identity: use --sample for fixtures")
        if (not history and (header["start"] != "2025-01-02" or header["cost"] != "normal")
                or not proof and (not history or header["start"] >= "2025-01-01")):
            raise ValueError("incomplete funding or calibration")
    start = date.fromisoformat(header["start"])
    length = (date(start.year+1, start.month, start.day) - start).days if (start.month,start.day) != (2,29) else 365
    groups, fingerprints, rows, paired = defaultdict(list), {}, {}, {}
    for seed in selected:
        key = str(seed)
        if not (args.workspace / f"{seed}.json").exists():
            raise ValueError("incomplete funding batch")
        record = load_row(args.workspace, header, seed)
        fingerprints[key] = digest(record)
        cases = record["rows"]
        if (date.fromisoformat(cases["A"]["cutoff"]) - start).days != length or not record["valid"]:
            raise ValueError("invalid funding window")
        for name, row in cases.items():
            check_outcome(row, cases["A"]["cutoff"], length, name in BASES and "baseline" in header)
        family = record["path"]["family"]
        groups["all"].append(key)
        groups["all_six" if family == "all" else family].append(key)
        if family not in ("normal", "history"):
            groups["extreme"].append(key)
            groups[f'period-{record["path"]["period"]}'].append(key)
        rows[key] = cases
        paired[key] = {}
        for k in DYNAMIC:
            item = {ref:compare(cases[k], cases[ref], length) for ref in BASES}
            item["estimate"] = estimate(cases[k], cases)
            if proof:
                item["matched"] = compare(cases[k], cases[proof["controls"][k]], length)
            paired[key][k] = item
    result = {name:group_summary(ids, rows, paired, header, length) for name, ids in groups.items()}
    save(args.out, dict(groups=result, paired=paired, sample=args.sample, manifest=header,
                        fingerprints=fingerprints, notice="模拟比例并非真实概率。重叠历史窗口非独立样本。"
                        "差额为动态减固定，等息与插值仅作归因，成交费用已计入净额。"))
    verified(args.out)
    return dict(paths=len(rows), cases=len(header["cases"]), sample=args.sample, stage=header["stage"])
