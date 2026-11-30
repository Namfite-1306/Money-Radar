"""Send the finished demo video to the owner's own Telegram chat (one message, once, on request).

    py -3.14 qa/demo_video/send_telegram.py data/deliverables/ForeignFlowRadar-Demo.mp4

Uses TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID from .env (never printed). Telegram bots may upload up to 50 MB.
"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.request import Request, build_opener
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import telegram_bot  # noqa: E402
from ssi import NoRedirect  # noqa: E402

LIMIT = 50 * 1024 * 1024
CAPTION = ("🎬 Video demo Foreign Flow Radar\n"
           "Không thuyết minh; nhãn xanh = dữ liệu SSI thật (cuối ngày), nhãn vàng = mô phỏng.\n"
           "Không hiện khóa API, không đặt lệnh, không gửi tin Telegram trong lúc quay.")


def multipart(fields, file_field, filename, payload):
    boundary = "----radar" + uuid4().hex
    parts = []
    for name, value in fields.items():
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (boundary, name, value)).encode("utf-8"))
    parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\nContent-Type: video/mp4\r\n\r\n" % (
        boundary, file_field, filename)).encode("utf-8"))
    parts.append(payload)
    parts.append(("\r\n--%s--\r\n" % boundary).encode("utf-8"))
    return b"".join(parts), "multipart/form-data; boundary=" + boundary


def send_with_curl(path, token, chat):
    """curl's TLS stack handled a 6 MB upload on a link where urllib's connections were reset.

    The token goes into a private temporary config file, never onto the command line or into the output."""
    folder = Path(tempfile.mkdtemp(prefix="radar-send-"))
    config, answer = folder / "curl.cfg", folder / "response.json"
    try:
        config.write_text("\n".join([
            'url = "https://api.telegram.org/bot%s/sendVideo"' % token,
            'form-string = "chat_id=%s"' % chat,
            'form-string = "caption=%s"' % CAPTION.replace('"', "'").replace("\n", " "),
            'form-string = "supports_streaming=true"',
            'form = "video=@%s;type=video/mp4"' % str(Path(path).resolve()).replace("\\", "/"),
            'output = "%s"' % str(answer).replace("\\", "/"),
            "silent", "show-error", "max-time = 900", "connect-timeout = 30"]), encoding="utf-8")
        subprocess.run([shutil.which("curl") or "curl", "-K", str(config)], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=1000, check=True)
        result = json.loads(answer.read_text(encoding="utf-8"))
    finally:
        for item in folder.glob("*"):
            item.unlink()
        folder.rmdir()
    if not result.get("ok"):
        raise SystemExit("Telegram từ chối video.")
    return result["result"]["video"]


def send(path):
    path = Path(path)
    size = path.stat().st_size
    if size > LIMIT:
        raise SystemExit("Video %.1f MB vượt giới hạn 50 MB của bot Telegram." % (size / 1e6))
    config = telegram_bot.settings()
    if not config:
        raise SystemExit("Thiếu TELEGRAM_BOT_TOKEN hoặc TELEGRAM_CHAT_ID (số) trong .env.")
    token, chat = config
    if shutil.which("curl"):
        return send_with_curl(path, token, chat)
    body, content_type = multipart({"chat_id": chat, "caption": CAPTION, "supports_streaming": "true",
                                    "width": "1366", "height": "768"}, "video", path.name, path.read_bytes())
    request = Request("https://api.telegram.org/bot%s/sendVideo" % token, data=body, headers={"Content-Type": content_type})
    with build_opener(NoRedirect()).open(request, timeout=300) as response:
        result = json.load(response)
    if not result.get("ok"):
        raise SystemExit("Telegram từ chối video.")
    return result["result"]["video"]


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    video = send(sys.argv[1])
    print("Đã gửi video: {:.1f} MB, {}s.".format(video.get("file_size", 0) / 1e6, video.get("duration")))
