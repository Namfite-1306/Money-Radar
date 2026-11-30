"""Offline dashboard and candle reconciliation for an existing trial_ssi.py report."""
import argparse
from collections import defaultdict
from decimal import Decimal
import json
from pathlib import Path

import app
from market_store import daily_view
from radar import console_utf8, database


def audit(out):
    path = out / "report.json"
    report = json.loads(path.read_text(encoding="utf-8"))
    days = sorted({row["day"] for row in report["coverage"]})
    checks, quality, reconciliation, duplicates = [], [], [], []
    for day in days:
        for scope in ["ALL", "HOSE", "HNX", "UPCOM", "index:VN30", "index:VN100", "index:HNX30"]:
            result = app.dashboard("ssi", day, scope)
            checks.append({"day": day, "scope": scope, "actual_day": result["day"],
                "actual_scope": result["scope"]["key"], "records": result["daily"]["records"] if result["daily"] else 0,
                "intraday_windows": len(result["rows"]), "events": len(result["events"]), "state": result["state"],
                "pass": result["day"] == day and result["scope"]["key"] == scope})
    with database() as db:
        for day in days:
            for board in ["HOSE", "HNX", "UPCOM"]:
                view = daily_view(db, day, board, None)
                quality.append({"day": day, "board": board,
                    **{key: view[key] for key in ["records", "checked", "complete", "flagged", "net"]}})
        for probe in report["ohlc_probes"]:
            symbol = probe["symbol"]
            if probe.get("error"):
                continue
            raw = json.loads((out / ("ohlc_"+symbol+".json")).read_text(encoding="utf-8"))
            bars = [bar for page in raw["responses"] for bar in (page.get("data") or [])]
            unique, conflicts = {}, []
            for bar in bars:
                key = bar["symbol"], bar["tradingDate"]
                if key in unique and unique[key] != bar:
                    conflicts.append(bar["tradingDate"])
                unique[key] = bar
            duplicates.append({"symbol": symbol, "raw_bars": len(bars), "unique_bars": len(unique),
                "duplicate_bars": len(bars)-len(unique), "conflicting_timestamps": conflicts})
            # Conflicting values are quarantined; no arbitrary winner is written as clean data.
            clean = [bar for (_, stamp), bar in unique.items() if stamp not in conflicts]
            (out / ("ohlc_"+symbol+"_unique.json")).write_text(json.dumps({"source": "SSI",
                "raw_file": "ohlc_"+symbol+".json", "timeFrame": "1m", "bars": clean}, ensure_ascii=False),
                encoding="utf-8")
            groups = defaultdict(list)
            for bar in clean:
                groups[bar["tradingDate"][:10].replace("/", "-")].append(bar)
            for day, values in sorted(groups.items()):
                daily = db.execute("SELECT payload FROM daily_summaries WHERE day=? AND symbol=?",
                                   (day, symbol)).fetchone()
                daily = json.loads(daily[0]) if daily else {}
                latest = max(values, key=lambda bar: bar["tradingDate"])
                item = {"symbol": symbol, "day": day, "unique_bars": len(values)}
                for label, bar_field, daily_field in [("close", "close", "close"),
                        ("volume", "volume", "totalMatch"), ("value", "value", "totalMatchValue")]:
                    observed = (Decimal(str(latest[bar_field])) if label == "close" else
                                sum((Decimal(str(bar[bar_field])) for bar in values), Decimal(0)))
                    expected = daily.get(daily_field)
                    delta = observed-Decimal(str(expected)) if expected not in (None, "") else None
                    item[label] = {"candle": str(observed), "daily": expected,
                        "matches": delta == 0 if delta is not None else None,
                        "difference_pct": float(delta/Decimal(str(expected))*100)
                            if delta is not None and Decimal(str(expected)) else None}
                reconciliation.append(item)
    report.update(available_days=days, missing_requested_days=sorted(set(report["requested_days"])-set(days)),
        dashboard_checks=checks, eod_quality=quality, candle_duplicates=duplicates, candle_reconciliation=reconciliation)
    report["audit_notes"] = [
        "Dashboard checks exercise data/API assembly, not visual browser interaction.",
        "Matching candle volume does not establish tick-level or foreign-flow correctness.",
        "Candle vs daily close/value differences require confirmation of SSI field definitions; neither is silently overwritten.",
        "T+3 cannot be inferred by treating absent API dates as holidays; no alert returns were estimated.",
    ]
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {"available_days": days, "daily_records": sum(row["records"] for row in report["coverage"]),
        "dashboard_passed": sum(row["pass"] for row in checks), "dashboard_total": len(checks),
        "quality_flags": sum(row["flagged"] for row in quality), "candle_duplicates": duplicates,
        "candle_checks": {key: {"matched": sum(row[key]["matches"] is True for row in reconciliation),
            "total": len(reconciliation)} for key in ["close", "volume", "value"]}}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    console_utf8()
    audit(args.directory)
