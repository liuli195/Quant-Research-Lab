"""First decline only. Synthetic market through the published commands."""
import pytest

from test_allocation import allocation
from test_gold import LOCAL, cli
from test_guard import ANALYSIS, snapshot
from test_multiyear import START, END

pytestmark = [pytest.mark.real, pytest.mark.parametrize("allocation", ["curve_stock"], indirect=True)]


@pytest.mark.parametrize("case", list("ABCDEF"))
def test_first_only(allocation, case):
    root, _ = allocation
    out = root / "first.json"
    args = ("guard-run", "--snapshot", snapshot(root), "--start", START, "--until", END,
            "--funding", "C", "--facility", "capacity", "--first-cut", case, "--out", out)
    cli(root, LOCAL, *args)
    days = cli(root, LOCAL, "guard-read", "--source", out)["daily"]
    caps = [d["guard"]["cap"] for d in days]
    assert caps == sorted(caps, reverse=True) and caps[-1] < 1
    first = next(i for i,v in enumerate(caps) if v < 1)
    assert days[first+1]["sold"] and days[first+1]["repaid"]
    assert all(not d["drawn"] for d in days[first+1:])
    if case in "AF":
        assert caps[first] == 0
    elif case == "B":
        # This path crosses both thresholds in one close.
        assert 1-days[first-1]["guard"]["value"]/days[first-1]["guard"]["peak"] < .07
        assert days[first]["guard"]["value"] <= .92*days[first]["guard"]["peak"]
        assert caps[first] == 0
    elif case == "C":
        assert caps[first] == .5
    elif case == "D":
        assert caps[first] in (.8,.6)
        assert set(caps) <= {1, .8, .6, .4, .2, 0}
    else:
        assert .5 < caps[first] < 1
    assert all(not d["held"] for d in days[caps.index(0)+1:])
    assert all(d["guard"]["action"] <= 0 for d in days)
    if case != "D":
        return
    assert cli(root, LOCAL, "guard-verify", "--source", out)["verified"]
    assert "first-cut" in cli(root, LOCAL, *args, "--wait", "20", ok=False)
