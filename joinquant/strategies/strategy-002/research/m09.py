"""Portable M09 rules. Only numpy and the standard library are required."""
import numpy as np

SYMBOLS = ("159985.XSHE", "511090.XSHG", "512890.XSHG", "513100.XSHG", "518880.XSHG", "600900.XSHG")


def allocation(prices):
    prices = np.asarray(prices, dtype=float)
    if prices.shape != (100, 6) or not np.isfinite(prices).all() or prices.min() <= 0:
        raise ValueError("need 100 valid common closes")
    vol = np.diff(np.log(prices), axis=0)[-60:].std(axis=0, ddof=1) * np.sqrt(252)
    inverse = 1 / (vol + 1e-10)
    weights = np.sqrt(inverse / inverse.sum())
    weights /= weights.sum()
    risk = np.std(np.diff(np.log(prices[-41:]), axis=0) @ weights, ddof=1) * np.sqrt(252)
    return weights.tolist(), vol.tolist(), float(risk)


def adjust(current, target):
    return sum(abs(a-b) for a, b in zip(current, target)) > .10 + 1e-12


class Index:
    def __init__(self):
        self.level = 1000.
        self.weights = None
        self.closes = []

    def move(self, relative):
        moved = np.asarray(self.weights) * relative
        self.level *= float(moved.sum())
        self.weights = (moved / moved.sum()).tolist()

    def step(self, day, previous, opening, close, target):
        values = np.asarray([previous, opening, close])
        if not np.isfinite(values).all() or values.min() <= 0:
            raise ValueError("missing index price")
        if self.weights is not None:
            self.move(values[1] / values[0])
        traded = self.weights is None or (target is not None and adjust(self.weights, target))
        if traded:
            self.weights = target
        self.move(values[2] / values[1])
        self.closes = self.closes[-99:] + [self.level]
        row = dict(day=day, value=self.level, weights=self.weights, target=target, traded=traded)
        for n in (40, 100):
            row["ma%d" % n] = float(np.mean(self.closes[-n:])) if len(self.closes) >= n else None
        return row

    def normalize(self):
        self.closes = [x * (1000. / self.level) for x in self.closes]
        self.level = 1000.


class Protection:
    """Only fills, never order submission, start a fresh cycle."""
    def __init__(self):
        self.peak = self.previous = 1500000.
        self.action = "hold"
        self.below = False

    def check(self, value, held, index):
        if self.action == "restore" and held:
            self.peak = self.previous
            self.action = "hold"
        self.previous = value
        self.peak = max(self.peak, value)
        if held:
            if value <= .92 * self.peak + 1e-7:
                self.action = "exit"
        elif self.action in ("exit", "flat"):
            ready = index["ma100"] is not None
            above = ready and index["ma40"] > index["ma100"]
            self.action = "restore" if self.below and above else "flat"
            self.below = ready and not above
        return self.action
