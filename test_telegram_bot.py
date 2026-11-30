"""Telegram command bot: authorisation, replies, formatting and polling. No network is used."""
from datetime import datetime, timedelta
from html.parser import HTMLParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import market_monitor as monitor
import telegram_bot as bot
from market_store import save_catalog
from radar import VN, database

START = datetime(2026, 11, 16, 9, 15, tzinfo=VN)   # Monday, market open
NOW = START + timedelta(minutes=8, seconds=10)
CHAT = "7266845642"
ALLOWED_TAGS = {"b", "i", "code"}


class TagChecker(HTMLParser):
    """Telegram's HTML mode rejects unbalanced or unsupported tags; fail loudly instead of in production."""

    def __init__(self):
        super().__init__()
        self.stack, self.problems = [], []

    def handle_starttag(self, tag, attrs):
        if tag not in ALLOWED_TAGS:
            self.problems.append("tag " + tag)
        self.stack.append(tag)

    def handle_endtag(self, tag):
        if not self.stack or self.stack.pop() != tag:
            self.problems.append("unbalanced " + tag)


def assert_valid_html(case, text):
    checker = TagChecker()
    checker.feed(text)
    checker.close()
    case.assertEqual(checker.problems + checker.stack, [], text)
    case.assertLess(len(text), 4096)


def add_samples(db, symbol, buy_step, sell_step, price_step=10, board="HOSE", minutes=9):
    for i in range(minutes):
        at = (START + timedelta(minutes=i)).isoformat()
        db.execute("INSERT INTO market_samples VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (at, board, symbol, at, "s", 25000.0 + i * price_step, (i + 1) * 1_000_000_000,
                    (i + 1) * buy_step, (i + 1) * sell_step, (i + 1) * 100_000_000))


class BotTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.path = Path(self.tmp.name) / "bot.sqlite3"
        bot._market_cache.update(at=0.0, rows=[])
        symbols = ["HPG", "VCB", "FPT", "TINY", "ZZZ"] + ["S%03d" % i for i in range(60)]
        with database(self.path) as db:
            save_catalog(db, START.date().isoformat(), {"HOSE": [{"symbol": s, "stockType": "Stock"} for s in symbols]})
            add_samples(db, "HPG", 600_000_000, 200_000_000)         # +2 tỷ net over a 5-minute window
            add_samples(db, "VCB", 100_000_000, 650_000_000, price_step=-10)   # -2.75 tỷ
            add_samples(db, "FPT", 310_000_000, 300_000_000)         # balanced
            add_samples(db, "TINY", 40_000_000, 10_000_000)            # too little classified turnover

    def tearDown(self):
        self.tmp.cleanup()

    def store(self):
        return database(self.path)

    def prefs(self, symbols, enabled=True, min_net=1e6, min_ratio=.2):
        with database(self.path) as db:
            revision = monitor.preferences(db)["revision"]
        with database(self.path) as db:
            monitor.save_preferences(db, dict(symbols=symbols, min_net=min_net, min_ratio=min_ratio,
                                              min_coverage=.6, enabled=enabled, revision=revision))

    def reply(self, text):
        return bot.reply_for(text, NOW, self.store)


class CommandTests(BotTestCase):
    def test_parsing_handles_case_bot_suffix_and_arguments(self):
        self.assertEqual(bot.parse("/theodoi@RadarBot hpg"), ("theodoi", "HPG"))
        self.assertEqual(bot.parse("/START"), ("start", ""))
        self.assertIsNone(bot.parse("xin chào"))
        self.assertIsNone(bot.parse(None))

    def test_plain_chat_stays_silent_and_unknown_commands_get_help(self):
        self.assertIsNone(self.reply("hello"))
        self.assertIn("/help", self.reply("/banhang"))

    def test_start_explains_the_commands_with_colour_legend(self):
        text = self.reply("/start")
        for expected in ("/theodoi", "/thitruong", "🟢", "🔴", "🟡", "🛰️"):
            self.assertIn(expected, text)
        self.assertIn("không phải khuyến nghị", text)
        assert_valid_html(self, text)

    def test_start_reports_whether_alerts_are_on(self):
        self.assertIn("TẮT", self.reply("/start"))
        self.prefs(["HPG", "VCB"])
        text = self.reply("/start")
        self.assertIn("BẬT", text)
        self.assertIn("2 mã", text)

    def test_dashboard_link_only_when_plain_https(self):
        with patch.dict(bot.os.environ, {"RADAR_PUBLIC_URL": "https://radar.example.app"}):
            self.assertIn("https://radar.example.app", self.reply("/start"))
        for bad in ("javascript:alert(1)", "http://x.app", "https://x.app/<b>"):
            with patch.dict(bot.os.environ, {"RADAR_PUBLIC_URL": bad}):
                self.assertNotIn("🔗", self.reply("/start"))

    def test_watchlist_tells_you_how_to_add_symbols_when_empty(self):
        text = self.reply("/theodoi")
        self.assertIn("Chưa có mã nào", text)
        assert_valid_html(self, text)

    def test_watchlist_shows_colour_bars_and_flags_alerts_strongest_first(self):
        self.prefs(["FPT", "HPG", "VCB"], min_net=1e8)
        text = self.reply("/theodoi")
        self.assertLess(text.index("VCB"), text.index("FPT"))      # larger |pressure| first
        self.assertIn("🟢", text.split("HPG")[0].split("\n")[-1])
        self.assertIn("🟥", text)
        self.assertIn("🟩", text)
        self.assertIn("🔥", text)
        self.assertIn("BẬT", text)
        assert_valid_html(self, text)

    def test_watchlist_lists_symbols_without_data_and_never_exceeds_the_message_limit(self):
        self.prefs(["HPG", "ZZZ"])
        self.assertIn("<code>ZZZ</code>", self.reply("/theodoi"))
        with database(self.path) as db:
            for i in range(60):
                add_samples(db, "S%03d" % i, 600_000_000, 200_000_000)
        self.prefs(["S%03d" % i for i in range(60)] + ["HPG"], min_net=1e12)
        text = self.reply("/theodoi")
        self.assertIn("và 36 mã khác", text)
        assert_valid_html(self, text)

    def test_symbol_detail(self):
        self.prefs(["HPG"])
        text = self.reply("/theodoi hpg")
        for expected in ("HPG", "⭐", "ÁP LỰC MUA", "Mua chủ động", "📈", "GTGD cửa sổ", "🐋"):
            self.assertIn(expected, text)
        self.assertIn("ÁP LỰC BÁN", self.reply("/theodoi VCB"))
        self.assertIn("📉", self.reply("/theodoi VCB"))
        self.assertIn("Chưa có cửa sổ", self.reply("/theodoi NOPE"))
        assert_valid_html(self, text)

    def test_symbol_argument_is_validated_and_cannot_inject_markup(self):
        for bad in ("<b>x</b>", "HPG;DROP", "A" * 20, "../../x"):
            text = self.reply("/theodoi " + bad)
            self.assertIn("không hợp lệ", text)
            self.assertNotIn(bad, text)
            assert_valid_html(self, text)

    def test_market_view_ranks_both_sides_and_hides_small_or_balanced_windows(self):
        self.prefs(["HPG"], min_net=1e8)
        text = self.reply("/thitruong")
        self.assertIn("ÁP LỰC MUA NỔI BẬT", text)
        self.assertIn("ÁP LỰC BÁN NỔI BẬT", text)
        self.assertLess(text.index("HPG"), text.index("ÁP LỰC BÁN"))
        self.assertGreater(text.index("VCB"), text.index("ÁP LỰC BÁN"))
        self.assertNotIn("TINY", text)
        self.assertNotIn("FPT", text)
        self.assertIn("⭐ <b>HPG</b>", text)
        self.assertIn("🔥", text)
        assert_valid_html(self, text)

    def test_market_view_with_nothing_to_show(self):
        with database(self.path) as db:
            db.execute("DELETE FROM market_samples")
        text = self.reply("/thitruong")
        self.assertIn("Chưa có cửa sổ", text)
        bot._market_cache.update(at=0.0, rows=[])
        with database(self.path) as db:
            add_samples(db, "FPT", 310_000_000, 300_000_000)
        self.assertIn("Chưa có mã nào", self.reply("/thitruong"))

    def test_stale_and_after_hours_data_is_labelled(self):
        late = NOW + timedelta(minutes=30)
        self.assertIn("Dữ liệu cũ", bot.reply_for("/theodoi HPG", late, self.store))
        evening = datetime(2026, 11, 16, 19, 0, tzinfo=VN)
        text = bot.reply_for("/theodoi HPG", evening, self.store)
        self.assertIn("Ngoài giờ giao dịch", text)
        self.assertIn("🌙", text)
        self.assertIn("⏱️ Cập nhật", self.reply("/theodoi HPG"))

    def test_replies_are_read_only(self):
        with database(self.path) as db:
            before = [db.execute("SELECT COUNT(*) FROM " + t).fetchone()[0]
                      for t in ("monitor_preferences", "market_notifications", "market_events")]
        for command in ("/start", "/theodoi", "/theodoi HPG", "/thitruong", "/help"):
            self.reply(command)
        with database(self.path) as db:
            after = [db.execute("SELECT COUNT(*) FROM " + t).fetchone()[0]
                     for t in ("monitor_preferences", "market_notifications", "market_events")]
        self.assertEqual(before, after)


class FakeTelegram:
    def __init__(self, updates=()):
        self.updates, self.calls = list(updates), []

    def __call__(self, method, payload=None, timeout=15):
        self.calls.append((method, payload))
        return self.updates if method == "getUpdates" else {}


def update(update_id, text, chat=CHAT, date=None):
    return {"update_id": update_id, "message": {"text": text, "chat": {"id": int(chat)},
                                                  "date": int((date or NOW).timestamp())}}


class TransportTests(BotTestCase):
    def make(self, updates=()):
        instance = bot.Bot("123:abc", CHAT, self.store)
        instance.call = FakeTelegram(updates)
        return instance

    def sent(self, instance):
        return [p for m, p in instance.call.calls if m == "sendMessage"]

    def test_only_the_configured_chat_gets_answers(self):
        instance = self.make()
        self.assertFalse(instance.handle(update(1, "/start", chat="111"), NOW))
        self.assertFalse(instance.handle(update(2, "/thitruong", chat="-1009"), NOW))
        self.assertEqual(self.sent(instance), [])
        self.assertTrue(instance.handle(update(3, "/start"), NOW))
        self.assertEqual(len(self.sent(instance)), 1)

    def test_replies_use_html_and_never_expose_the_token_or_chat_in_text(self):
        instance = self.make()
        instance.handle(update(1, "/start"), NOW)
        payload = self.sent(instance)[0]
        self.assertEqual((payload["parse_mode"], payload["chat_id"]), ("HTML", CHAT))
        self.assertTrue(payload["disable_web_page_preview"])
        self.assertNotIn("123:abc", payload["text"])

    def test_stale_commands_are_dropped_instead_of_answered_late(self):
        instance = self.make()
        old = NOW - timedelta(seconds=bot.TELEGRAM_MAX_AGE + 5)
        self.assertFalse(instance.handle(update(1, "/start", date=old), NOW))
        self.assertFalse(instance.handle({"update_id": 2, "message": {"text": "/start", "chat": {"id": int(CHAT)}}}, NOW))
        self.assertEqual(self.sent(instance), [])

    def test_polling_remembers_the_offset_and_continues_after_a_failed_reply(self):
        instance = self.make([update(10, "/start"), update(11, "/thitruong"), update(12, "/help")])
        original = instance.send
        calls = {"n": 0}

        def flaky(text):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("telegram down")
            original(text)
        instance.send = flaky
        self.assertEqual(instance.poll_once(now=NOW), 2)
        self.assertEqual(instance.offset(), 13)
        instance.call.calls.clear()
        instance.poll_once(now=NOW)
        method, params = instance.call.calls[0]
        self.assertEqual((method, params["offset"], params["allowed_updates"]), ("getUpdates", 13, ["message"]))

    def test_first_poll_has_no_offset(self):
        instance = self.make()
        instance.poll_once(now=NOW)
        self.assertNotIn("offset", instance.call.calls[0][1])

    def test_command_menu_is_valid_for_telegram(self):
        instance = self.make()
        instance.register()
        method, payload = instance.call.calls[0]
        self.assertEqual(method, "setMyCommands")
        names = [c["command"] for c in payload["commands"]]
        self.assertEqual(names, ["start", "theodoi", "thitruong", "help"])
        for command in payload["commands"]:
            self.assertRegex(command["command"], r"^[a-z0-9_]{1,32}$")
            self.assertTrue(3 <= len(command["description"]) <= 256)

    def test_call_surfaces_telegram_rejections(self):
        class Opener:
            def open(self, request, timeout=None):
                class Reply:
                    def __enter__(self_):
                        return self_

                    def __exit__(self_, *a):
                        return False

                    def read(self_, *a):
                        return json.dumps({"ok": False}).encode()
                return Reply()
        with self.assertRaises(ValueError):
            bot.Bot("123:abc", CHAT, self.store, opener=Opener()).call("getMe")

    def test_settings_need_a_numeric_chat_id(self):
        with patch.object(bot, "load_env"), patch.dict(bot.os.environ, {"TELEGRAM_BOT_TOKEN": "123:abc", "TELEGRAM_CHAT_ID": "@name"}):
            self.assertIsNone(bot.settings())
        with patch.object(bot, "load_env"), patch.dict(bot.os.environ, {"TELEGRAM_BOT_TOKEN": "123:abc", "TELEGRAM_CHAT_ID": "-100123"}):
            self.assertEqual(bot.settings(), ("123:abc", "-100123"))

    def test_collector_runs_the_command_bot(self):
        import inspect
        import collect_ssi
        self.assertIn("answer_commands", inspect.getsource(collect_ssi.run))
        self.assertTrue(inspect.iscoroutinefunction(collect_ssi.answer_commands))


if __name__ == "__main__":
    unittest.main()
