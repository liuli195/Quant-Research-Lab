"""Small reference strategy. Decisions use only complete trading days."""
def crossover(closes, fast, slow):
    if len(closes) < slow + 1:
        return 0
    def difference(values):
        return sum(values[-fast:]) * slow - sum(values[-slow:]) * fast
    old = difference(closes[:-1])
    now = difference(closes)
    return 1 if old <= 0 < now else -1 if old >= 0 > now else 0


def decide(context):
    security, = SCENARIO["universe"]
    settings = SCENARIO["parameters"]
    prices = attribute_history(security, settings["slow"] + 1, "1d", ["close"],
                               skip_paused=False, df=False, fq="pre")["close"]
    closes = [int(round(float(value) * 1000000)) for value in prices]
    signal = crossover(closes, settings["fast"], settings["slow"])
    position = context.portfolio.positions.get(security)
    held = int(position.total_amount) if position else 0
    qty = settings["quantity"] if signal > 0 and not held else (
        -int(position.closeable_amount) if signal < 0 and held else 0)
    return dict(security=security, asof=str(context.previous_date), signal=signal,
                closes=closes, requested=qty)
