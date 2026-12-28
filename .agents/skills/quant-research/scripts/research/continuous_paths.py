"""Deterministic joint M09 paths. Only the market is resampled."""
import hashlib
from dataclasses import replace

import numpy as np
import pandas as pd

from .guard_paths import shock, onset
from .local_quant_research.ma_contracts import ABOVE, MA, GRID

SOURCE = "1306b008c3115929cf57483b43a5364d8100dc818feaafc279ebc7cabd84da77"
END = "2026-12-25"
FAMILIES = ("normal","rise_crisis","fall_recovery","middle","weak_pair","cycles","flat","final")
SHAPES = dict(fast="20d -30% x1", slow="120d -30% x1", two="60d -30% x2", three="60d -30% x3",
              all="60d -20% x6",stocks_bond="60d -30% cols235 -15% col1", drift="60d -12% x6",
              locked="3d lower limit x6",rebound="10d -16%,15d +20% in 60d",
              false="10d -16%,15d +12%,35d -25%", repeat="3x(10d -12%,20d +14%)",
              late="50d flat,10d -20%")


def scenario(years, seed, calibration=False):
    if years == 0 and seed == -1 and not calibration:
        return dict(seed=-1,family="history",years=0,events=[])
    if years not in (5,10) or not 0 <= seed < (50 if calibration else 1000):
        raise ValueError("invalid continuous seed or horizon")
    family = FAMILIES[0 if seed < 250 else 1 if seed < 400 else 2+(seed-400)//100]
    middle = (years+1)//2
    events = []
    def add(year, shape):
        events.append(dict(year=year, family=shape, period=(seed//12)%3, rotation=(seed//36+seed)%6))
    rotating = list(SHAPES)[seed%12]
    if family == "rise_crisis":
        add(middle,"rise")
        add(middle+1,rotating)
    elif family == "fall_recovery":
        add(1,rotating)
        add(2,"rise")
    elif family in ("middle","final"):
        add(years if family=="final" else middle,rotating)
    elif family == "weak_pair":
        add(middle,"weak")
        add(middle+1,"weak")
    elif family in ("cycles","flat"):
        for y in range(1,years+1):
            add(y,"flat" if family=="flat" else "rise" if y%2 else rotating)
    return dict(seed=seed, rng=seed+(100000+years*100 if calibration else 0),
                family=family, years=years, events=events)


def validation_path(seed):
    path = scenario(10,seed)
    path["rng"] = seed+200000
    durations = {"fast":24,"slow":144,"two":72,"three":72,"stocks_bond":72}
    losses = {"all":-.24,"drift":-.15,"late":-.24}
    for event in path["events"]:
        shape = event["family"]
        if shape in durations:
            event["duration"] = durations[shape]
        elif shape in losses:
            event["loss"] = losses[shape]
        elif shape in ("false","rebound","repeat"):
            event["rhythm"] = .70  # first half receives 70% of the same total log gain
    return path


def design():
    return dict(logical=48096,runs=46092, core=44088, reference=4008, source=SOURCE,
                paths={str(y):[scenario(y,s) for s in range(1000)] for y in (5,10)},
                calibration={str(y):[scenario(y,s,True) for s in range(50)] for y in (5,10)},
                history=["normal","commission","slippage","delay"],
                shapes=dict(SHAPES,rise="annual +15%",weak="annual -12%",flat="alternating +/-0.4% log"),
                calendar="2024-26 source then repeat 2025 trading weekdays by ordinal, synthetic",
                events="source once, cash scaled at ex, original record/pay offsets, splits once",
                blocks="2024-01-02..2026-12-25 joint adjusted 10 sessions, clipped at limits",
                periods="5 sessions after start / centered / 1 session before end",
                costs="guard_engine.costs/1",version="continuous/1")


def timeline(m, years):
    if len(m.dates)!=723 or str(m.dates[0].date())!="2024-01-02" or str(m.dates[-1].date())!=END:
        raise ValueError("source interval mismatch")
    dates = m.dates.append(pd.bdate_range("2026-12-28","2026-12-31"))
    template = pd.bdate_range("2025-01-01","2025-12-31")
    offsets = template.get_indexer(m.dates[m.dates.year==2025])
    if min(offsets)<0 or len(offsets)<230:
        raise ValueError("invalid calendar")
    for y in range(2027,2024+years):
        weekdays = pd.bdate_range(f"{y}-01-01",f"{y}-12-31")
        positions = np.rint(offsets*(len(weekdays)-1)/(len(template)-1)).astype(int)
        dates = dates.append(weekdays[np.unique(positions)])
    return dates


def stages(path, dates, growth, gaps):
    locked = np.zeros(len(dates),dtype=bool)
    for event in path["events"]:
        year = 2023+event["year"]
        start, stop = dates.searchsorted([pd.Timestamp(year,1,1),pd.Timestamp(year+1,1,1)])
        r = growth[start:stop]
        shape = event["family"]
        if shape in ("rise","weak"):
            r[:] = np.log1p(.15 if shape=="rise" else -.12)/len(r)
        elif shape == "flat":
            r[::2],r[1::2] = .004,-.004
        else:
            shock(r,gaps[start:stop],event)
            if shape=="locked":
                pos = start+onset(len(r),3,event["period"])
                locked[pos:pos+3] = True
    return locked


def generate(m, path, strategy):
    if not path["years"]:
        return m
    dates = timeline(m,path["years"])
    n = len(dates)
    rng = np.random.default_rng(path["rng"])
    ix = (rng.integers(0,len(m.dates)-9,((n+9)//10,1))+np.arange(10)).ravel()[:n]
    raw = m.bars[ix]
    growth = np.log(m.prices[100:]/m.prices[99:-1])[ix]
    gaps = growth+np.log(raw[:,:,0]/raw[:,:,1])
    locked = stages(path,dates,growth,gaps)
    bounds = raw[:,:,3:5]/m.previous[ix,:,None]
    units = m.units[np.minimum(np.arange(n),len(m.units)-1)]
    claims = m.claims.copy()
    events = {}
    for c in claims:
        j, rec, ex, pay = map(int,c[:4])
        if not 0<=rec<ex<=pay<len(m.dates):
            raise ValueError("unmapped dividend")
        events.setdefault(ex,[]).append((j,c))
    bars = np.empty_like(raw)
    previous = np.empty_like(growth)
    prices = np.vstack((m.prices[:100],np.empty_like(growth)))
    for i in range(n):
        base = m.previous[0].copy() if not i else bars[i-1,:,1]*units[i-1]/units[i]
        for j,c in events.get(i,[]):
            c[4] *= base[j]/m.bars[i-1,j,1]
            base[j] -= c[4]
        previous[i] = base
        high,low = base*bounds[i,:,0], base*bounds[i,:,1]
        if (base<=0).any() or (low<=0).any() or (high<=low).any():
            raise ValueError("invalid synthetic ex basis or limits")
        opening = np.clip(base*np.exp(gaps[i]),low,high)
        closing = np.clip(base*np.exp(growth[i]),low,high)
        opening = np.where(raw[i,:,0]==raw[i,:,4],low,np.where(raw[i,:,0]==raw[i,:,3],high,opening))
        if locked[i]:
            opening = closing = low
        pause = raw[i,:,2].astype(bool)
        bars[i] = np.stack((np.where(pause,base,opening),np.where(pause,base,closing),pause,high,low),axis=1)
        prices[100+i] = prices[99+i]*bars[i,:,1]/base
    if (not np.isfinite(prices).all() or not np.isfinite(bars).all()
            or (bars[:,:,:2]<bars[:,:,4:5]-1e-8).any() or (bars[:,:,:2]>bars[:,:,3:4]+1e-8).any()):
        raise ValueError("invalid synthetic quotes")
    days = m.calendar[:100]+dates.strftime("%Y-%m-%d").tolist()
    targets = strategy.weekly(days,prices,np.vstack((m.pauses,bars[:,:,2])).astype(bool))
    return replace(m,dates=dates,end=dates[-1],calendar=days,prices=prices,previous=previous,
                   bars=bars,units=units,claims=claims,targets=targets)


def fingerprint(m):
    def stamp(a):
        return hashlib.sha256(a.tobytes()).hexdigest()
    return dict(dates=stamp(m.dates.asi8),prices=stamp(m.bars),events=stamp(m.claims),
                units=stamp(m.units),weights=stamp(m.targets),sessions=len(m.dates))
