"""Finish the Telegram bot setup.

    python telegram_setup.py            # check the token, list chats that messaged the bot
    python telegram_setup.py --save     # also write TELEGRAM_CHAT_ID into .env
    python telegram_setup.py --test     # send one test message to the configured chat

Send /start to the bot from the chat that should receive alerts first (for a group, add the bot,
then send a message that mentions it). The token is never printed.
"""
import argparse
import json
import os
import re
from pathlib import Path
from urllib.request import Request, build_opener

from radar import ROOT, console_utf8, load_env
from ssi import NoRedirect

ENV = ROOT / ".env"


def call(token, method, payload=None):
    url = "https://api.telegram.org/bot{}/{}".format(token, method)
    data = json.dumps(payload).encode() if payload is not None else None
    request = Request(url, data=data, headers={"Content-Type": "application/json"})
    with build_opener(NoRedirect()).open(request, timeout=15) as response:
        return json.load(response)


def chats_from(updates):
    found = {}
    for update in updates:
        for key in ("message", "edited_message", "channel_post", "my_chat_member"):
            chat = (update.get(key) or {}).get("chat") or {}
            if chat.get("id") is not None:
                found[chat["id"]] = (chat.get("type", "?"),
                                     chat.get("title") or chat.get("first_name") or chat.get("username") or "")
    return found


def set_env_value(path, key, value):
    """Set KEY=value, preserving every other line (and a UTF-8 BOM if present)."""
    raw = Path(path).read_bytes() if Path(path).exists() else b""
    bom = raw.startswith(b"\xef\xbb\xbf")
    lines = raw.decode("utf-8-sig").splitlines()
    for index, line in enumerate(lines):
        if line.partition("=")[0].strip().upper() == key:
            lines[index] = "{}={}".format(key, value)
            break
    else:
        lines.append("{}={}".format(key, value))
    Path(path).write_bytes((b"\xef\xbb\xbf" if bom else b"") + ("\n".join(lines) + "\n").encode("utf-8"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--save", action="store_true", help="ghi TELEGRAM_CHAT_ID vào .env")
    parser.add_argument("--test", action="store_true", help="gửi một tin kiểm tra tới chat đã cấu hình")
    args = parser.parse_args(argv)
    console_utf8()
    load_env()
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise SystemExit("TELEGRAM_BOT_TOKEN thiếu hoặc sai định dạng trong .env.")
    me = call(token, "getMe")
    print("Bot: @{}".format(me["result"].get("username")))
    chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if args.test:
        if not re.fullmatch(r"-?[0-9]+|@[A-Za-z0-9_]+", chat):
            raise SystemExit("Chưa có TELEGRAM_CHAT_ID hợp lệ. Chạy lại với --save sau khi nhắn /start cho bot.")
        result = call(token, "sendMessage", {"chat_id": chat, "text": "Radar dòng tiền khối ngoại: kết nối Telegram hoạt động."})
        print("Đã gửi tin kiểm tra." if result.get("ok") else "Telegram từ chối tin nhắn.")
        return 0
    chats = chats_from(call(token, "getUpdates").get("result") or [])
    if not chats:
        print("Chưa thấy cuộc trò chuyện nào. Hãy nhắn /start cho bot rồi chạy lại.")
        return 1
    for identity, (kind, name) in chats.items():
        print("  chat id {}  ({}, {})".format(identity, kind, name))
    if chat:
        print("TELEGRAM_CHAT_ID hiện tại: {}".format(chat))
    if args.save:
        if len(chats) != 1:
            raise SystemExit("Có nhiều cuộc trò chuyện; hãy tự điền TELEGRAM_CHAT_ID vào .env.")
        set_env_value(ENV, "TELEGRAM_CHAT_ID", next(iter(chats)))
        print("Đã ghi TELEGRAM_CHAT_ID vào .env.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
