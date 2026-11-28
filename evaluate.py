"""Compare the two rankings on the planted events in the synthetic last session."""
from app import demo
from radar import DEMO_INJECTIONS


def main():
    rows = demo()
    last_day = rows[-1]["day"]
    session = [row for row in rows if row["day"] == last_day]
    targets = {(row["symbol"], row["slot"]) for row in session
               if row["symbol"] in DEMO_INJECTIONS and row["slot"] >= "13:15"}
    print("Synthetic session {} | {} planted windows".format(last_day, len(targets)))
    for label, key, candidates in (
        ("Rule", "severity", [row for row in session if row["rule"]]),
        ("Isolation Forest", "ai", [row for row in session if row["ai"] is not None]),
    ):
        top = sorted(candidates, key=lambda row: (-row[key], row["slot"], row["symbol"]))[:5]
        hits = sum((row["symbol"], row["slot"]) in targets for row in top)
        print("{}: {}/{} planted windows in top 5".format(label, hits, len(top)))
    print("Synthetic coverage only. Validate on separately reviewed SSI sessions.")


if __name__ == "__main__":
    main()
