"""Walk-forward isolation forest after Liu, Ting and Zhou (ICDM 2008)."""
from collections import defaultdict
from functools import lru_cache
from math import ceil, log2
from math import sqrt
from random import Random

from config import (AI_MIN_ROWS, AI_MIN_SESSIONS, AI_MIN_SYMBOL_ROWS, AI_SAMPLE, AI_SEED,
                    AI_SYMBOL_ZSCORE, AI_TREES, HISTORY_SESSIONS)

FEATURES = ("ratio", "relative_value", "price_return", "streak")
SAMPLE_SIZE = AI_SAMPLE
TREES = AI_TREES


@lru_cache(maxsize=SAMPLE_SIZE)
def average_path(size):
    if size <= 1:
        return 0.0
    harmonic = sum(1 / k for k in range(1, size))
    return 2 * harmonic - 2 * (size - 1) / size


def isolation_tree(points, depth, random):
    if len(points) <= 1 or depth == 0:
        return len(points)
    axes = []
    for index, column in enumerate(zip(*points)):
        low, high = min(column), max(column)
        if low < high:
            axes.append((index, low, high))
    if not axes:
        return len(points)
    axis, low, high = random.choice(axes)
    split = low + (high - low) * random.random()
    left, right = [], []
    for point in points:
        (left if point[axis] <= split else right).append(point)
    return (axis, split, isolation_tree(left, depth - 1, random),
            isolation_tree(right, depth - 1, random))


def path_length(tree, point):
    depth = 0
    while isinstance(tree, tuple):
        axis, split, left, right = tree
        tree = left if point[axis] <= split else right
        depth += 1
    return depth + average_path(tree)


def isolation_scores(training, observed):
    random = Random(AI_SEED)
    sample_size = min(SAMPLE_SIZE, len(training))
    depth = ceil(log2(sample_size))
    trees = [isolation_tree(random.sample(training, sample_size), depth, random)
             for _ in range(TREES)]
    normalizer = TREES * average_path(sample_size)
    return [2 ** (-sum(path_length(tree, point) for tree in trees) / normalizer)
            for point in observed]


def vector(row):
    return tuple(row[key] for key in FEATURES)


def symbol_key(row):
    return row.get("board"), row.get("symbol")


def moments(vectors):
    """Per-feature (mean, std) with a strictly positive std."""
    count = len(vectors)
    result = []
    for column in zip(*vectors):
        mean = sum(column) / count
        std = sqrt(sum((value - mean) ** 2 for value in column) / count)
        result.append((mean, std))
    return result


def standardiser(training_rows):
    """Return a function mapping a row to z-scored features.

    Each symbol is scaled by its own history so a large-cap's normal flow is not scored
    against a small-cap's. Symbols with fewer than AI_MIN_SYMBOL_ROWS prior rows fall back
    to the pooled moments. A zero spread (constant feature) also falls back to the pooled
    value and, failing that, to 1, so scores stay finite.
    """
    pooled = moments([vector(row) for row in training_rows])
    by_symbol = defaultdict(list)
    for row in training_rows:
        by_symbol[symbol_key(row)].append(vector(row))
    own = {key: moments(vectors) for key, vectors in by_symbol.items()
           if len(vectors) >= AI_MIN_SYMBOL_ROWS}

    def scale(row):
        stats = own.get(symbol_key(row), pooled)
        values = vector(row)
        out = []
        for index, value in enumerate(values):
            mean, std = stats[index]
            if std <= 1e-12:
                std = pooled[index][1] if pooled[index][1] > 1e-12 else 1.0
            out.append((value - mean) / std)
        return tuple(out)
    return scale


def score_sessions(rows, only_day=None):
    by_day = defaultdict(list)
    for row in rows:
        if row["relative_value"] is not None:
            by_day[row["day"]].append(row)
    history = []
    for day, current in sorted(by_day.items()):
        if (only_day is None or day == only_day) and len(history) >= AI_MIN_SESSIONS:
            training_rows = [row for session in history[-HISTORY_SESSIONS:] for row in session]
            if len(training_rows) >= AI_MIN_ROWS:
                if AI_SYMBOL_ZSCORE:
                    scale = standardiser(training_rows)
                else:
                    scale = vector
                training = [scale(row) for row in training_rows]
                for row, score in zip(current, isolation_scores(training, [scale(r) for r in current])):
                    row["ai"] = round(score, 5)
        history.append(current)
