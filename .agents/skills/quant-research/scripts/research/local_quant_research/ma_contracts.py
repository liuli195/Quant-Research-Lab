"""Named recovery rules shared by the local signal and command entry points."""
ABOVE = {"A1":(0,20), "A2":(0,60), "A3":(0,100), "A4":(0,120),
         "B1":(20,60), "B2":(20,120), "B3":(60,120)}
MA = {**ABOVE, **{f"C{i}":pair for i,pair in enumerate(ABOVE.values(),1)}}
GRID = {f"G{x}-{y}":(x,y) for x in (10,15,20,30,40,50,60)
        for y in (60,80,100,120,150,180,200,240) if x<y}
INDEX_WINDOWS = (20,60,100,120)


def recovery_rule(key):
    short,long = (GRID if key in GRID else MA)[key]
    return short,long,key not in ABOVE
