"""Publish dashboard payloads, events and evaluations from the collector host to Supabase.

The collector keeps SQLite as its working store. This module computes the same responses the local
dashboard serves and uploads them, so a Vercel deployment only has to read and authenticate.

    python publish.py --check                 # test the Supabase connection and tables
    python publish.py --once                  # publish the latest session once
    python publish.py --once --history        # also the previous sessions
    python publish.py --once --evaluation     # also the cumulative evaluation

Environment: SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY (server side only), optional
PUBLISH_SCOPES (default ALL,HOSE,HNX,UPCOM,index:VN30), PUBLISH_KEEP_DAYS (7), PUBLISH_HISTORY_DAYS (4).
"""
import argparse
import logging
import os
from datetime import datetime, timedelta

import app
from cloud.codec import pack
from cloud.supabase import Supabase, SupabaseError
from health import market_open
from radar import VN, console_utf8, load_env

DEFAULT_SCOPES = "ALL,HOSE,HNX,UPCOM,index:VN30"
DEMO_SCOPES = ("ALL", "HOSE", "HNX", "UPCOM")
EVALUATION_EVERY = timedelta(minutes=30)
LIVE_INTERVAL = 120
IDLE_INTERVAL = 900


def configured(env=None):
    env = os.environ if env is None else env
    return bool(env.get("SUPABASE_URL", "").strip() and env.get("SUPABASE_SERVICE_ROLE_KEY", "").strip())


def settings(env=None):
    env = os.environ if env is None else env
    scopes = [s.strip() for s in (env.get("PUBLISH_SCOPES") or DEFAULT_SCOPES).split(",") if s.strip()]
    return {"scopes": scopes,
            "keep_days": int(env.get("PUBLISH_KEEP_DAYS", "7")),
            "history_days": int(env.get("PUBLISH_HISTORY_DAYS", "4")),
            "noise": env.get("PUBLISH_NOISE", "1").strip().lower() not in {"0", "false", "no"}}


class Publisher:
    def __init__(self, db, scopes, keep_days=7, history_days=4, noise=True,
                 dashboard=None, evaluate=None):
        self.db, self.scopes = db, list(scopes)
        self.keep_days, self.history_days, self.noise = keep_days, history_days, noise
        self.dashboard = dashboard or app.dashboard
        self.evaluate = evaluate or app.evaluation_view
        self.digests = {}
        self.fingerprints = {}
        self.history_for = None
        self.evaluated_at = None
        self.errors = 0

    # ---- one payload -----------------------------------------------------------------
    def publish_payload(self, source, scope, noise, day=None, force=False):
        payload = self.dashboard(source, day, scope, noise)
        if not payload.get("day"):
            return None
        # Offer only the scopes that exist in the cloud, or the picker would lead to empty pages.
        published = {"ALL", "HOSE", "HNX", "UPCOM"} | set(self.scopes)
        payload["scopes"] = [s for s in payload["scopes"] if s["key"] in published]
        payload["csrf_token"] = ""  # the Vercel function issues its own session-bound token
        text, size, digest = pack(payload)
        key = (source, payload["day"], scope, noise)
        self.mirror_events(payload)
        if not force and self.digests.get(key) == digest:
            return payload
        self.db.upsert("radar_payloads", [{
            "source": source, "day": payload["day"], "scope": scope, "noise": noise,
            "payload_gz": text, "byte_size": size, "digest": digest,
            "updated_at": datetime.now(VN).isoformat()}], "source,day,scope,noise")
        self.digests[key] = digest
        return payload

    def mirror_events(self, payload):
        """Reviews reference events, so every published event must exist in Supabase."""
        now = datetime.now(VN).isoformat()
        fresh = [e for e in payload.get("events", []) if self.fingerprints.get(e["id"]) != e["fingerprint"]]
        if not fresh:
            return
        self.db.upsert("radar_events", [{
            "id": e["id"], "source": e["source"], "day": e["day"], "board": e["board"], "symbol": e["symbol"],
            "slot": e["slot"], "fingerprint": e["fingerprint"], "evidence": e["evidence"], "updated_at": now}
            for e in fresh], "id")
        self.db.upsert("event_evidence_versions", [{
            "event_id": e["id"], "fingerprint": e["fingerprint"], "evidence": e["evidence"], "recorded_at": now}
            for e in fresh], "event_id,fingerprint", ignore_duplicates=True)
        for event in fresh:
            self.fingerprints[event["id"]] = event["fingerprint"]

    # ---- passes ----------------------------------------------------------------------
    def variants(self, scopes):
        for scope in scopes:
            for noise in ((False, True) if self.noise else (False,)):
                yield scope, noise

    def guarded(self, label, action, *args, **kwargs):
        """Run ``action`` and count, not raise, cloud failures. Arguments are passed explicitly so loop
        variables are bound at call time rather than captured by a closure."""
        try:
            return action(*args, **kwargs)
        except (SupabaseError, ValueError, OSError) as error:
            self.errors += 1
            logging.warning("Xuất bản %s lỗi (%s).", label, type(error).__name__)
            return None

    def publish_latest(self, force=False):
        count, days = 0, []
        for scope, noise in self.variants(self.scopes):
            payload = self.guarded("%s/%s" % (scope, noise), self.publish_payload, "ssi", scope, noise, force=force)
            if payload:
                count += 1
                days = payload.get("days") or days
        for scope in DEMO_SCOPES:
            if self.guarded("demo/" + scope, self.publish_payload, "demo", scope, False):
                count += 1
        return count, days

    def publish_history(self, days):
        count = 0
        for day in days[1:1 + self.history_days]:
            for scope, noise in self.variants(self.scopes):
                if self.guarded("%s/%s/%s" % (day, scope, noise),
                                self.publish_payload, "ssi", scope, noise, day=day):
                    count += 1
        return count

    def publish_one_evaluation(self, scope, noise):
        result = self.evaluate(scope, 20, 20, noise)
        self.db.upsert("radar_evaluations", [{
            "scope": scope, "noise": noise, "payload": result,
            "updated_at": datetime.now(VN).isoformat()}], "scope,noise")
        return True

    def publish_evaluation(self):
        count = 0
        for scope, noise in self.variants(self.scopes):
            count += bool(self.guarded("đánh giá %s/%s" % (scope, noise), self.publish_one_evaluation, scope, noise))
        return count

    def prune(self, now):
        cutoff = (now - timedelta(days=self.keep_days)).date().isoformat()
        self.guarded("dọn dữ liệu cũ", lambda: self.db.delete("radar_payloads", day="lt." + cutoff))

    # ---- scheduler -------------------------------------------------------------------
    def cycle(self, now=None):
        """One publishing round; history/evaluation run when due. Returns a summary dict."""
        now = now or datetime.now(VN)
        live = market_open(now)
        count, days = self.publish_latest(force=live)
        summary = {"payloads": count, "history": 0, "evaluation": 0}
        if days and (self.history_for is None or (self.history_for != days[0] and not live)):
            summary["history"] = self.publish_history(days)
            self.history_for = days[0]
        if self.evaluated_at is None or now - self.evaluated_at >= EVALUATION_EVERY:
            summary["evaluation"] = self.publish_evaluation()
            self.evaluated_at = now
            self.prune(now)
        return summary


async def publish_loop(publisher):
    import asyncio
    loop = asyncio.get_running_loop()
    while True:
        now = datetime.now(VN)
        try:
            summary = await loop.run_in_executor(None, publisher.cycle, now)
            logging.info("Đã xuất bản lên Supabase: %s", summary)
        except Exception as error:  # the collector must never stop because the cloud is unreachable
            logging.warning("Chu kỳ xuất bản bị gián đoạn (%s).", type(error).__name__)
        await asyncio.sleep(LIVE_INTERVAL if market_open(now) else IDLE_INTERVAL)


def build(env=None):
    options = settings(env)
    return Publisher(Supabase.from_env(env), options["scopes"], options["keep_days"],
                     options["history_days"], options["noise"])


def check(db):
    for table in ("radar_payloads", "radar_evaluations", "radar_events", "event_reviews", "event_audit"):
        db.select(table, select="*", limit="1")
        print("  {}: ok".format(table))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--history", action="store_true")
    parser.add_argument("--evaluation", action="store_true")
    args = parser.parse_args(argv)
    console_utf8()
    load_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if not configured():
        raise SystemExit("Điền SUPABASE_URL và SUPABASE_SERVICE_ROLE_KEY trong .env.")
    publisher = build()
    if args.check:
        print("Kết nối Supabase:")
        try:
            check(publisher.db)
        except SupabaseError as error:
            raise SystemExit("Lỗi {}: {}. Đã chạy supabase/migrations chưa?".format(error.status, error.message)) from None
        return 0
    if not args.once:
        raise SystemExit("Dùng --once, hoặc để collect_ssi.py tự xuất bản khi chạy.")
    count, days = publisher.publish_latest(force=True)
    history = publisher.publish_history(days) if args.history else 0
    evaluation = publisher.publish_evaluation() if args.evaluation else 0
    print("Đã xuất bản {} bản chính, {} bản lịch sử, {} bản đánh giá ({} lỗi).".format(
        count, history, evaluation, publisher.errors))
    return 1 if publisher.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
