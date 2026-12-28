"""M09 index and recovery at the public command boundary, isolated markets only."""
import pytest

from test_allocation import allocation
from test_gold import LOCAL, cli
from test_guard import ANALYSIS, snapshot
from test_multiyear import START, END, alter

pytestmark = [pytest.mark.real, pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)]


def test_index(allocation):
    root, _ = allocation
    out = root / "index.json"
    cli(root, LOCAL, "guard-run", "--pure-index", "--start", START, "--until", END,
        "--snapshot", snapshot(root), "--out", out)
    result = cli(root, LOCAL, "guard-read", "--source", out)
    assert result["summary"]["warm"] == 36
    assert result["warm"][-1]["value"] == pytest.approx(1000)
    days = result["daily"]
    # Flat prices over dividend ex-date, split and payment; no second credit.
    assert [row["value"] for row in days[:8]] == pytest.approx([1000.]*8)
    assert days[0]["before"] == pytest.approx(result["warm"][-1]["weights"])
    assert days[8]["value"] > 1000 and days[8]["opening"] != days[8]["weights"]
    assert days[9]["before"] == pytest.approx(days[8]["weights"])
    assert days[20]["ma20"] == pytest.approx(sum(r["value"] for r in days[1:21])/20)
    for row in days:
        if row["target"]:
            distance = sum(abs(a-b) for a,b in zip(row["before"],row["target"]))
            assert row["traded"] == (distance > .10)
    assert any(row["traded"] for row in days)
    assert next(r for r in days if r["day"]=="2026-01-05")["value"] == pytest.approx(
        next(r for r in days if r["day"]=="2025-12-31")["value"])
    assert result["daily"][82]["ma120"] is None
    assert result["daily"][83]["ma120"] > 0
    assert cli(root, LOCAL, "guard-verify", "--source", out)["verified"]
    alter(out, lambda d:d["daily"][0].update(value=9))
    assert "mismatch" in cli(root, LOCAL, "guard-verify", "--source", out, ok=False)


def test_week_boundary(allocation):
    from test_m09_protected import revise_prices
    from test_allocation import MATRIX
    root, _ = allocation
    def gaps(r):
        sign = 1 if r["security"] in sorted(MATRIX["M"])[:3] else -1
        if r["date"] in ("2025-03-03", "2025-03-10", "2025-03-11"):
            delta = .10 if r["date"] == "2025-03-03" else .12
            price = float(r["close"])
            r.update(open=price*(1+delta*sign), high=price*1.14, low=price*.86,
                     high_limit=price*1.15, low_limit=price*.85)
    revise_prices(root, gaps)
    src = snapshot(root)
    def read(day, end="2025-03-12"):
        out = root / (day+end+src[:8]+".json")
        cli(root, LOCAL, "guard-run", "--pure-index", "--start", day, "--until", end,
            "--snapshot", src, "--out", out)
        return cli(root, LOCAL, "guard-read", "--source", out)["daily"]
    rows = read("2025-03-03")
    # Equal thirds of pairs, one half gaps up and half down. All close flat.
    assert rows[0]["value"] == pytest.approx(1000.)
    assert not rows[0]["traded"]
    assert rows[0]["ma20"] == pytest.approx(1000.)
    assert rows[5]["traded"]
    assert rows[5]["value"] == pytest.approx(500/.88 + 500/1.12)
    tuesday = read("2025-03-11")[0]
    assert tuesday["target"] is None
    assert tuesday["value"] == pytest.approx(1000.)
    revise_prices(root, lambda r: r.update(open=r["close"]) if r["date"]=="2025-03-10" else None)
    (root/".local/market-data").rename(root/"original-market")
    src = snapshot(root)
    changed = read("2025-03-03")
    assert changed[:5] == rows[:5]
    assert changed[5]["value"] == pytest.approx(1000.)


def test_bad_index_source(allocation):
    from test_gold import SCRIPTS
    from test_allocation import MATRIX, STOCK
    from test_m09_protected import revise_prices
    root, _ = allocation
    cmd = (SCRIPTS + "research/market_data/cli.py", "receive-mixed", "--source", root,
           "--root", root / ".local/market-data",
           *(part for s in MATRIX["M"] for part in ("--security", s)))
    actions = root / "actions.csv"
    original = actions.read_text()
    actions.write_text(original.replace("issuer", "wrong_source"))
    assert "source" in cli(root, *cmd, ok=False)
    actions.write_text(original)
    revise_prices(root, lambda r: r.update(open="") if r["security"] == STOCK else None)
    assert "missing" in cli(root, *cmd, ok=False)
