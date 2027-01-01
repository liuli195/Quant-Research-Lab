"""Rebuild the four common views from a simple cash account's independent events."""

import json
import math
from datetime import date


def number(value):
    if type(value) not in (float, int) or not math.isfinite(value) or value < 0:
        raise ValueError("invalid cash amount")
    return value


def units(value):
    if type(value) is not int or value < 0:
        raise ValueError("invalid quantity")
    return value


def same(actual, expected):
    if abs(number(actual) - number(expected)) > .005:
        raise ValueError("cash ledger mismatch")


def restore(rows, active):
    start = rows[0]
    if start["event"] != "run_start":
        raise ValueError("missing initial cash")
    codes = json.loads(start["config_json"])["universe"]
    initial = cash = number(start["capital"])
    if not initial or not codes or len(set(codes)) != len(codes):
        raise ValueError("invalid initial portfolio")
    holdings = dict.fromkeys(codes, 0)
    results, balances, positions, orders, events = [], [], [], [], []
    days = []
    for row in rows[1:] if active else rows[1:-1]:
        day = date.fromisoformat(row["current_dt"][:10]).isoformat()
        decision = row["decision"]
        if (row["event"] != "day" or (days and day <= days[-1]) or decision["day"] != day
                or decision["security"] not in holdings
                or date.fromisoformat(decision["asof"]).isoformat() >= day):
            raise ValueError("invalid decision day")
        days.append(day)
        events.append(dict(event="decision", simulated=row["current_dt"], payload=decision))
        submitted = decision.get("submitted")
        if (type(decision.get("signal")) is not int or type(decision.get("requested")) is not int
                or not isinstance(decision.get("closes"), list)
                or any(type(x) is not int or x <= 0 for x in decision["closes"])
                or decision["outcome"] not in ({"submitted"} if submitted else
                    {"paused", "rejected_unknown"} if decision["requested"] else {"no_order"})
                or any(not x["status"] or not x["reason"] for x in row["orders"])):
            raise ValueError("missing decision or order evidence")
        if [x["order_id"] for x in row["orders"]] != ([submitted] if submitted else []):
            raise ValueError("order identity mismatch")
        trades = {x["trade_id"]: x for x in row["trades"]}
        if len(trades) != len(row["trades"]):
            raise ValueError("duplicate trade")
        for order in row["orders"]:
            code = order["security"]
            requested = units(order["requested"])
            direction = 1 if order["is_buy"] else -1
            if (type(order["is_buy"]) is not bool or not requested or code != decision["security"]
                    or direction * requested != decision["requested"]):
                raise ValueError("unexpected order")
            filled, amount = 0, 0.
            for trade in trades.values():
                if (trade["security"] != code or trade["order_id"] != submitted
                        or not units(trade["quantity"]) or not number(trade["price"])):
                    raise ValueError("trade mismatch")
                filled += trade["quantity"]
                amount += trade["quantity"] * trade["price"]
            trades.clear()
            if filled != units(order["filled"]) or filled > requested:
                raise ValueError("fill mismatch")
            holdings[code] += direction * filled
            if holdings[code] < 0:
                raise ValueError("negative position")
            cash -= direction * amount + number(order["fee"])
            orders.append(dict(order, time=day, qty=direction*filled, amount=amount,
                               price=amount/filled if filled else None))
        if trades:
            raise ValueError("unexpected trades")
        seen = set()
        value = cash
        for position in row["positions"]:
            code = position["security"]
            qty = units(position["quantity"])
            price = number(position["price"])
            if not qty or not price or code in seen or holdings.get(code) != qty:
                raise ValueError("position mismatch")
            seen.add(code)
            value += qty * price
            positions.append(dict(position, time=day, value=qty*price))
        if seen != {k for k,v in holdings.items() if v}:
            raise ValueError("missing position")
        same(row["cash"], cash)
        same(row["total_value"], value)
        balances.append(dict(time=day, total_value=value, cash=cash, equity=value, net_value=value/initial))
        results.append(dict(time=day, returns=value/initial-1))
    if not active:
        if not days or days != rows[-1]["days"]:
            raise ValueError("incomplete cash history")
        same(rows[-1]["cash"], cash)
        same(rows[-1]["total_value"], balances[-1]["total_value"])
    return dict(results=results, balances=balances, positions=positions, orders=orders, events=events)


def reconcile(daily, platform):
    """Compare independently calculated cash facts to the four untouched platform tables."""
    def pairs(table):
        def key(item):
            return item["time"][:10], item.get("security")
        left = sorted(daily[table], key=key)
        right = sorted(platform[table], key=key)
        for expected, actual in zip(left, right, strict=True):
            if key(expected) != key(actual):
                raise ValueError(table + " date or security mismatch")
            yield expected, actual

    for row, actual in pairs("results"):
        value = actual["returns"]
        if type(value) not in (int, float) or not math.isclose(row["returns"], value, abs_tol=1e-9):
            raise ValueError("return mismatch")
    for row, actual in pairs("balances"):
        for field in ("cash", "total_value"):
            same(actual[field], row[field])
    for row, actual in pairs("positions"):
        if (actual["side"] != "long" or row["quantity"] != actual["amount"]
                or not math.isclose(row["price"], number(actual["price"]), abs_tol=1e-8)):
            raise ValueError("platform position mismatch")
    for row, actual in pairs("orders"):
        if (actual["side"] != "long" or row["requested"] != actual["amount"]
                or row["filled"] != actual["filled"]
                or actual["action"] != ("open" if row["is_buy"] else "close")):
            raise ValueError("platform order mismatch")
        if row["filled"]:
            same(row["amount"], number(actual["price"]) * row["filled"])
        same(row["fee"], actual["commission"])
