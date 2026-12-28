"""Offline M09 entry points on synthetic data only."""
import pytest

from test_allocation import allocation
from test_gold import LOCAL, cli
from test_guard import snapshot
from test_multiyear import START, alter

pytestmark = pytest.mark.real


@pytest.fixture
def market(allocation):
    root, _ = allocation
    return root, snapshot(root)


def run(root, source, mode, *options, end="2024-06-28"):
    out = root / (mode + ".json")
    cli(root, LOCAL, "guard-run", "--snapshot", source, "--start", START,
        "--until", end, mode, *options, "--out", out)
    return cli(root, LOCAL, "guard-read", "--source", out)


@pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)
def test_decisions(market):
    root, source = market
    prior = run(root, source, "--pure-index")
    result = run(root, source, "--m09-signals")
    for row, old in zip(result["daily"], prior["daily"], strict=True):
        assert row["value"] == pytest.approx(old["value"])
        assert row["weights"] == pytest.approx(old["weights"])
        assert row["traded"] == old["traded"]
    assert result["daily"][0]["action"] == "hold"
    assert result["daily"][0]["peak"] >= 1500000
    assert result["daily"][62]["ma100"] is None
    assert result["daily"][63]["ma100"] is not None
    out = root / "--m09-signals.json"
    assert cli(root, LOCAL, "guard-verify", "--source", out)["verified"]
    alter(out, lambda x: x["daily"][0].update(value=42))
    assert "mismatch" in cli(root, LOCAL, "guard-verify", "--source", out, ok=False)


@pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)
def test_pause_in_history(allocation):
    import csv
    import json
    root, _ = allocation
    path = root / "prices.csv"
    with path.open() as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        if row["date"] == "2023-06-15":
            row["paused"] = "1"
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    source = snapshot(root)
    out = root / "pause.json"
    cli(root, LOCAL, "guard-run", "--snapshot", source, "--start", "2024-01-15",
        "--until", "2026-05-29", "--m09-signals", "--out", out)
    days = json.loads(out.read_bytes())["daily"]
    jan = next(i for i, d in enumerate(days) if d["day"].startswith("2026"))
    assert days[jan]["peak"] >= days[jan-1]["peak"]
    assert days[0]["portfolio_vol"] >= 0
    assert any(d["action"] == "exit" for d in days)
    assert any(d["action"] == "restore" for d in days)
    assert all(d["peak"] >= d["protection_value"] for d in days)


@pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)
def test_accounts(market):
    root, source = market
    rows = run(root, source, "--m09", "--ordinary", "100000", end="2026-05-29")["daily"]
    first = rows[0]["account"]
    assert sum(first["positions"][0]) > 0
    assert 0 < first["debt"] < 700000
    assert rows[-1]["account"]["paid"][0] > 24000
    assert rows[-1]["account"]["paid"][1] > 0
    assert any(row["account"]["action"] == "exit" for row in rows)
    for row in rows:
        book = row["account"]
        assert min(book["cash"]) >= -.005 and 0 <= book["debt"] <= 700000
        assert book["equity"] == pytest.approx(book["assets"]-300000-book["debt"]-sum(book["interest"])+sum(book["paid"]))
        assert all(x["symbol"] != "159985.XSHE" for x in row["orders"] if x["method"] == "finance")


@pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)
def test_limits(market):
    root, source = market
    rows = run(root, source, "--m09", "--limits",
               '{"broker":300000,"frozen":10000,"per_symbol":{"600900.XSHG":0}}')["daily"]
    assert 0 < rows[0]["account"]["debt"] <= 290000
    assert not any(o["method"] == "finance" and o["j"] == 5 for r in rows for o in r["orders"])
    assert any(r["account"]["dividends"] for r in rows)


@pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)
def test_same_market(market, repo_root, monkeypatch):
    """Same synthetic corporate actions and mock fills, actual command and callbacks."""
    import json
    import pandas as pd
    from test_m09_platform import Host
    root, source = market
    host = Host(repo_root, monkeypatch)
    data = pd.read_csv(root/"prices.csv", parse_dates=["date"]).rename(
        columns={"date":"time", "security":"code"})
    host.frame = data[data.code.isin(host.codes)]
    host.g.calendar = sorted(set(host.frame.time.dt.strftime("%Y-%m-%d")))
    for event in pd.read_csv(root/"actions.csv").itertuples():
        if event.security not in host.codes:
            continue
        j = host.codes.index(event.security)
        if event.event_type == "split":
            # Split is applied on the first resumed quote in this fixture.
            effective = host.frame[(host.frame.code == event.security) &
                                   (host.frame.time >= event.ex_date) & (host.frame.paused == 0)]
            applied = str(effective.time.min().date())
            host.app["SPLITS"].setdefault(applied, {})[j] = event.split_ratio
        else:
            host.app["DIVIDENDS"].append((j, event.record_date, event.ex_date, event.pay_date,
                                          event.cash_per_share))
    original = host.order

    def simulated(code, qty):
        result = original(code, qty)
        result.price *= 1.0005 if qty > 0 else .9995
        return result

    host.callbacks["open"].__globals__["order"] = simulated
    rows = run(root, source, "--m09", end="2026-05-29")["daily"]
    def compare(x, y, key):
        if isinstance(y, dict):
            assert set(x) == set(y), key
            for k in y:
                compare(x[k], y[k], key+"."+k)
        elif isinstance(y, list):
            for i, (v, w) in enumerate(zip(x, y, strict=True)):
                compare(v, w, key+"."+str(i))
        elif isinstance(y, float):
            assert x == pytest.approx(y, rel=0, abs=1e-9 if abs(y)<1 else 1e-6), key
        else:
            assert x == y, key

    for row in rows:
        day = row["day"]
        host.call(day,"open")
        host.call(day,"15:30")
        actual = json.loads(json.dumps(host.g.last_row))
        for field in ("day","traded","orders","target","weights","value","ma40","ma100","account","plan"):
            compare(actual[field], row[field], day+"."+field)
        if day != rows[-1]["day"]:
            compare((actual["preview"] or {}).get("notice"), (row["preview"] or {}).get("notice"), day+".notice")
    assert any(row["account"]["action"] == "restore" for row in rows)
    assert any(row["account"]["dividends"] for row in rows)
    assert host.g.closed == rows[-1]["day"]
