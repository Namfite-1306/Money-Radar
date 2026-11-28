"""Multi-day evaluation of detected events.

Three views of the same outcome, all *direction aligned* (a net sell that is followed by a
fall counts as a hit, because the alert's implied direction was right):

* raw      – price move from the detection price,
* control  – raw minus the mean of same symbol / same slot, no-alert, earlier sessions,
* market   – raw minus the cross-sectional median of every window with the same
             day / slot / horizon, so a market-wide move is not credited to the alert.

Events inside one session are correlated (same news, same market move), so the confidence
interval resamples whole sessions instead of individual events. Prices are unadjusted and
fees are not deducted; this measures price reaction, not strategy profit.
"""
from collections import defaultdict
from random import Random
from statistics import mean, median

from analysis_tools import HORIZONS
from events import build_events

MIN_DAYS_FOR_CI = 5
BOOTSTRAP_ROUNDS = 1000
CI = (.025, .975)


def sign(value):
    return (value > 0) - (value < 0)


def market_medians(rows):
    """Median return of all windows sharing day, slot and horizon."""
    groups = defaultdict(list)
    for row in rows:
        for horizon, value in (row.get("returns") or {}).items():
            if value is not None:
                groups[row["day"], row["slot"], horizon].append(value)
    return {key: median(values) for key, values in groups.items() if len(values) >= 5}


def cluster_bootstrap(by_day, rounds=BOOTSTRAP_ROUNDS, seed=185):
    """95% interval of the pooled mean, resampling sessions with replacement."""
    days = sorted(by_day)
    if len(days) < MIN_DAYS_FOR_CI:
        return None
    random = Random(seed)
    means = []
    for _ in range(rounds):
        pooled = [value for day in random.choices(days, k=len(days)) for value in by_day[day]]
        means.append(sum(pooled) / len(pooled))
    means.sort()
    return [means[int(CI[0] * (rounds - 1))], means[int(CI[1] * (rounds - 1))]]


def summarize(samples):
    """samples: list of (day, value). Returns None when empty."""
    if not samples:
        return None
    values = [value for _, value in samples]
    by_day = defaultdict(list)
    for day, value in samples:
        by_day[day].append(value)
    return {"n": len(values), "days": len(by_day), "mean": mean(values), "median": median(values),
            "hit_rate": sum(value > 0 for value in values) / len(values),
            "ci": cluster_bootstrap(by_day)}


def cumulative(history, source, days=None, exclude_noise=False, top_k=20, last=20):
    """Pool events over several sessions. ``history`` is annotated, scored and enriched."""
    available = sorted({row["day"] for row in history})
    chosen = list(days) if days else available[-last:]
    market = market_medians(history)
    pools = {horizon: {"all": defaultdict(list), "top": defaultdict(list)} for horizon in HORIZONS}
    total = 0
    for day in chosen:
        events = [e for e in build_events(history, day, source, exclude_noise) if e["evidence"]["net"]]
        total += len(events)
        ranked = sorted(events, key=lambda e: (-(e["evidence"].get("severity") or 0),
                                               -abs(e["evidence"]["net"]), e["symbol"]))
        top_ids = {e["id"] for e in ranked[:top_k]}
        for event in events:
            direction = sign(event["evidence"]["net"])
            for horizon in HORIZONS:
                outcome = event["outcomes"][horizon]
                if outcome["value"] is None:
                    continue
                reference = market.get((day, event["slot"], horizon))
                kinds = {"raw": outcome["value"],
                         "control": outcome["excess"],
                         "market": None if reference is None else outcome["value"] - reference}
                for population in ("all", "top") if event["id"] in top_ids else ("all",):
                    for kind, value in kinds.items():
                        if value is not None:
                            pools[horizon][population][kind].append((day, direction * value))
    result = {"days": chosen, "events": total, "top_k": top_k, "horizons": {}}
    for horizon in HORIZONS:
        result["horizons"][horizon] = {
            population: {kind: summarize(pools[horizon][population][kind])
                         for kind in ("raw", "control", "market")}
            for population in ("all", "top")}
    return result
