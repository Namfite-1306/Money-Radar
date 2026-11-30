"""Every detection threshold in one place.

Changing any value that alters which windows become events, or the evidence stored with
them, must bump ``VERSION``: event IDs include it, so old and new definitions never mix.
"""
VERSION = "foreign-flow-2"

# --- Statistical rule (per symbol, same slot, preceding sessions only) -------------------
RULE_LOW_Q = .05
RULE_HIGH_Q = .95
HISTORY_SESSIONS = 60
MIN_HISTORY = 20
MIN_SPREAD = .01          # smallest P5-P95 width used to scale severity

# --- Economic floor: a statistical outlier on a tiny window is noise ---------------------
# P5-P95 flags ~10% of windows by construction. Without a floor, ALL (~1,500 symbols x
# ~20 slots) produces thousands of events a day, mostly illiquid symbols.
MIN_WINDOW_VALUE = 1_000_000_000   # matched value in the 15 minute window (VND)
MIN_EVENT_NET = 100_000_000        # |foreign net| (VND)
MAX_SIGNAL_EVENTS = 150            # cap for rule/AI events per session; strong events are never capped

# --- Strong signal -----------------------------------------------------------------------
STRONG_RATIO = .20
STRONG_NET = 1_000_000_000

# --- Isolation Forest (screening score, not a probability) --------------------------------
AI_CUTOFF = .65
AI_TREES = 64
AI_SAMPLE = 128
AI_MIN_SESSIONS = 10
AI_MIN_ROWS = 150
AI_SEED = 185
AI_SYMBOL_ZSCORE = True   # standardise features per symbol before the forest sees them
AI_MIN_SYMBOL_ROWS = 20   # symbols with less history fall back to pooled standardisation

# --- Price reaction / divergence ---------------------------------------------------------
FLAT_MOVE = .002          # |price move| below this is "sideways"
DIVERGENCE_RATIO = .15
DIVERGENCE_MOVE = .002
DIVERGENCE_WHALE_RATIO = .35

# --- Order flow (market-wide tick rule, not foreign investors' own orders) ----------------
WHALE_TICK_VALUE = 500_000_000
WHALE_MIN_VALUE = 150_000_000
WHALE_MAX_VALUE = 1_000_000_000
WHALE_TURNOVER_PCT = 0.005  # 0.5% of reference turnover

def dynamic_whale_threshold(turnover=None):
    """Compute dynamic whale order threshold based on symbol liquidity.
    Bounded between 150M and 1B VND, defaulting to 500M VND if turnover is unknown.
    """
    if not turnover or turnover <= 0:
        return WHALE_TICK_VALUE
    computed = int(turnover * WHALE_TURNOVER_PCT)
    return max(WHALE_MIN_VALUE, min(WHALE_MAX_VALUE, computed))

# --- Room ---------------------------------------------------------------------------------
ROOM_CRITICAL = 500_000
ROOM_LOW = 2_000_000

# --- Noise labels -------------------------------------------------------------------------
LARGE_DEAL = 10_000_000_000
LARGE_SHARE = .20

# --- Telegram watchlist alerts --------------------------------------------------------------
MONITOR_COOLDOWN = 900    # same-side quiet period; a later opposite-side window can alert immediately

# --- Retention (days). Windows only need minutes of samples; raw ticks are for replay/audit. ---
# Raw one-minute samples are archived into market_windows before deletion (see retention.prune), so the raw
# copy only has to outlive outages and rebuilds. An archived window is ~400 bytes of JSON; the whole market
# at half activity is roughly 160k windows a day (~65 MB/day payload before indexes, ~6.5 GB over 100 days).
# The baseline reads HISTORY_SESSIONS (60) sessions, about 85 calendar days, so windows are kept 100 days.
# Measure `data/` growth after the first full sessions; lower these further if the disk is a constraint.
KEEP_MARKET_SAMPLES_DAYS = 14   # calendar days
KEEP_MARKET_WINDOWS_DAYS = 100
KEEP_STREAM_DAYS = 14     # trade/room/quote frames
KEEP_PUT_DAYS = 120       # negotiated-deal frames feed the large-deal label

# --- Telegram command bot ------------------------------------------------------------------------------
MARKET_VIEW_MIN_PRESSURE = 300_000_000   # /thitruong lists windows with at least this much net pressure (VND)
MARKET_VIEW_TOP = 5                      # per side
WATCHLIST_LINES = 25                     # keeps /theodoi under Telegram's 4096-character limit
TELEGRAM_MAX_AGE = 600                   # seconds; older messages are still answered, with a note that the bot was offline
