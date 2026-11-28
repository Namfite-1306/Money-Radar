"""Cumulative evaluation of stored SSI events over several sessions.

    python evaluate_events.py --last 20 --top 20 [--exclude-noise] [--json out.json]
"""
import argparse
import json

from evaluation import cumulative
from events import ssi_history
from radar import console_utf8

LABELS = {"15m": "+15 phút", "close": "Cuối phiên", "t3": "T+3"}
KINDS = (("raw", "Thô"), ("control", "Vượt đối chứng"), ("market", "Vượt thị trường"))


def cell(stat):
    if not stat:
        return "—"
    ci = stat["ci"]
    interval = "[{:+.2%}, {:+.2%}]".format(*ci) if ci else "chưa đủ phiên"
    return "n={n:<4} TB {mean:+.2%} TV {median:+.2%} đúng hướng {hit:.0%} KTC95 {interval}".format(
        n=stat["n"], mean=stat["mean"], median=stat["median"], hit=stat["hit_rate"], interval=interval)


def render(result):
    lines = ["{} phiên · {} sự kiện · top {} theo độ lệch".format(
        len(result["days"]), result["events"], result["top_k"]),
        "Lợi suất theo hướng cảnh báo (mua ròng kỳ vọng tăng, bán ròng kỳ vọng giảm). Giá chưa điều chỉnh, chưa trừ phí."]
    for horizon, label in LABELS.items():
        lines.append("\n== " + label)
        for population, title in (("all", "Tất cả"), ("top", "Top")):
            for kind, name in KINDS:
                lines.append("  {:<6} {:<16} {}".format(title, name, cell(result["horizons"][horizon][population][kind])))
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--last", type=int, default=20, help="số phiên gần nhất")
    parser.add_argument("--top", type=int, default=20, help="số sự kiện hàng đầu mỗi phiên")
    parser.add_argument("--exclude-noise", action="store_true")
    parser.add_argument("--json", help="ghi kết quả ra tệp JSON")
    args = parser.parse_args()
    console_utf8()
    history = ssi_history()
    if not history:
        raise SystemExit("Chưa có dữ liệu nội phiên SSI. Chạy collect_ssi.py nhiều phiên trước.")
    result = cumulative(history, "ssi", last=args.last, top_k=args.top, exclude_noise=args.exclude_noise)
    print(render(result))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump(result, handle, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
