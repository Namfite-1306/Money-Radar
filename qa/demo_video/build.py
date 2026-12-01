"""Build the demo video: the web application operated live, one caption per step (MP4, no slides, no narration).

    py -3.14 qa/demo_video/build.py                    # capture everything, then record data/deliverables/*.mp4
    py -3.14 qa/demo_video/build.py --capture-only     # (re)capture frames only
    py -3.14 qa/demo_video/build.py --record-only      # (re)record from the captured frames
    py -3.14 qa/demo_video/build.py --fast             # run the whole script quickly without recording (selector check)
    py -3.14 qa/demo_video/build.py --no-telegram      # leave out the closing Telegram scene

How it works: a headless Chrome (DevTools protocol) operates the real dashboard on a COPY of the local database and
streams real-time screencast frames; Chrome's MediaRecorder encodes H.264 MP4 and remux.py rewrites the container.
No key is shown (every step scans the page for the .env values) and no order function exists. The short Telegram
scene re-displays the messages that telegram_demo.py really sent (run it separately, once).
"""
import argparse
import base64
from functools import partial
import http.server
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))
from cdp import Browser  # noqa: E402
import slides  # noqa: E402

OUT = ROOT / "data" / "deliverables" / "demo-build"
FRAMES, SLIDES = OUT / "frames", OUT / "slides"
STATIC, DASH = 8792, 8790
VIDEO = ROOT / "data" / "deliverables" / "ForeignFlowRadar-Demo.mp4"
DASH_URL = "http://127.0.0.1:%d" % DASH
# Target: the web part lasts about 3 minutes. Pauses are shortened while recording (WAIT_SCALE) and the live frames are
# played slightly faster on the timeline (SPEED).
WAIT_SCALE, SPEED = .7, 1.1
TELEGRAM = ROOT / "data" / "deliverables" / "telegram-demo.json"

OVERLAY = """
(function(chip, kind, caption){
  const style = (id, css) => { let e = document.getElementById(id); if (!e) { e = document.createElement('div'); e.id = id; document.body.appendChild(e); } e.style.cssText = css; return e; };
  if (chip) { const palette = kind === 'real' ? 'background:#12301f;color:#9ee0b4;border:1px solid #2f8f58' : 'background:#3a2a0c;color:#f1ca8c;border:1px solid #b98a2a';
    style('demo-chip', 'position:fixed;top:10px;left:50%%;transform:translateX(-50%%);z-index:99999;padding:5px 14px;border-radius:999px;font:700 14px Segoe UI,sans-serif;letter-spacing:.3px;' + palette).textContent = chip; }
  else { const e = document.getElementById('demo-chip'); if (e) e.remove(); }
  if (caption) style('demo-caption', 'position:fixed;left:50%%;bottom:26px;transform:translateX(-50%%);z-index:99998;max-width:78%%;padding:12px 24px;border-radius:14px;background:rgba(18,18,20,.93);color:#fff;font:600 20px Segoe UI,sans-serif;line-height:1.35;text-align:center;box-shadow:0 6px 24px rgba(0,0,0,.45)').textContent = caption;
  else { const e = document.getElementById('demo-caption'); if (e) e.remove(); }
})(%s, %s, %s)
"""
CURSOR = """
(function(x, y){
  let c = document.getElementById('demo-cursor');
  if (!c) { c = document.createElement('div'); c.id = 'demo-cursor';
    c.style.cssText = 'position:fixed;z-index:100000;pointer-events:none;width:26px;height:26px;margin:-13px 0 0 -13px;border-radius:50%%;border:3px solid #3b82f6;background:rgba(59,130,246,.28);box-shadow:0 0 0 2px rgba(255,255,255,.55)'; document.body.appendChild(c); }
  c.style.left = x + 'px'; c.style.top = y + 'px';
})(%s, %s)
"""


class Static(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def element(selector):
    """A CSS selector, or ``js:<expression returning an element>``."""
    return selector[3:] if selector.startswith("js:") else "document.querySelector(%s)" % json.dumps(selector)


class Scene:
    """Operates the page and builds the timeline (slides as images, dashboard as real-time screencast frames)."""

    def __init__(self, browser, fast=False):
        self.b, self.fast, self.items = browser, fast, []
        self.chip, self.kind, self.caption = None, None, None
        self.pos = (700.0, 380.0)
        self.live = False
        self.secrets = [v for k, v in os.environ.items() if k in {"TELEGRAM_BOT_TOKEN", "SSI_API_KEY", "SSI_API_SECRET",
                                                                  "SUPABASE_SERVICE_ROLE_KEY"} and len(v) > 8]

    # ---- timeline -------------------------------------------------------------------
    def wait(self, seconds):
        self.b.pump(seconds * (.12 if self.fast else WAIT_SCALE))

    def add(self, data, ext, seconds, fade=False):
        name = "%05d.%s" % (len(self.items), ext)
        (FRAMES / name).write_bytes(data)
        self.items.append({"url": "/frames/" + name, "dur": seconds, "fade": fade})

    def slide(self, name, html, seconds):
        if self.live:
            raise RuntimeError("stop the live recording before showing a slide")
        (SLIDES / (name + ".html")).write_text(html, encoding="utf-8")
        self.b.goto("http://127.0.0.1:%d/slides/%s.html" % (STATIC, name), wait=.7)
        if not self.fast:
            self.add(self.b.shot(), "png", seconds, fade=True)

    def live_start(self):
        self.live = True
        if not self.fast:
            self.b.start_screencast(every=5)
            self.b.js("window.scrollBy(0,1);window.scrollBy(0,-1)")  # force a first frame

    def live_stop(self):
        self.live = False
        if self.fast:
            return
        end = time.time()
        frames = self.b.stop_screencast()
        previous = None
        kept = []
        for stamp, data in frames:
            if data != previous:
                kept.append((stamp, data))
            previous = data
        total = 0.0
        for index, (stamp, data) in enumerate(kept):
            until = kept[index + 1][0] if index + 1 < len(kept) else max(end, stamp + .5)
            length = max(.05, (until - stamp) / SPEED)
            self.add(base64.b64decode(data), "jpg", length)
            total += length
        print("  live segment: %d frames, %.0f s" % (len(kept), total), flush=True)

    # ---- overlays and safety ----------------------------------------------------------
    def ui(self, chip=..., kind=None, caption=...):
        if chip is not ...:
            self.chip, self.kind = chip, kind
        if caption is not ...:
            self.caption = caption
        self.b.js(OVERLAY % (json.dumps(self.chip), json.dumps(self.kind), json.dumps(self.caption)))
        self.guard()

    def guard(self):
        text = self.b.js("document.body.innerText")
        assert not any(secret in text for secret in self.secrets), "a secret value is visible on screen"

    # ---- actions ----------------------------------------------------------------------
    def center(self, selector, scroll=True):
        self.b.wait_for("!!%s" % element(selector), 20)
        if scroll:
            self.b.js("%s.scrollIntoView({block:'center'})" % element(selector))
            self.wait(.35)
        return self.b.js("(()=>{const r=%s.getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2]})()" % element(selector))

    def move(self, x, y):
        x0, y0 = self.pos
        steps = 1 if self.fast else 9
        for i in range(1, steps + 1):
            t = i / steps
            t = t * t * (3 - 2 * t)  # ease in/out
            self.b.js(CURSOR % (x0 + (x - x0) * t, y0 + (y - y0) * t))
            self.b.pump(.025 if not self.fast else 0)
        self.pos = (x, y)

    def click(self, selector, settle=1.2, scroll=True):
        x, y = self.center(selector, scroll)
        self.move(x, y)
        self.wait(.3)
        for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
            self.b.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)
        self.wait(settle)
        self.guard()

    def choose(self, selector, value, settle=1.6):
        x, y = self.center(selector)
        self.move(x, y)
        self.b.js("%s.focus()" % element(selector))
        self.wait(.6)
        self.b.js("(()=>{const s=%s;s.value=%s;s.dispatchEvent(new Event('change',{bubbles:true}))})()" % (
            element(selector), json.dumps(value)))
        self.wait(settle)
        self.guard()

    def type(self, selector, text, clear=True, settle=1.0, per_char=.04):
        self.click(selector, settle=.2)
        if clear:
            self.b.js("(()=>{const e=%s;e.value='';e.dispatchEvent(new Event('input',{bubbles:true}))})()" % element(selector))
        for char in text:
            self.b.call("Input.insertText", text=char)
            self.b.pump(0 if self.fast else per_char)
        self.wait(settle)
        self.guard()

    def scroll(self, y, seconds=1.0):
        start = self.b.js("window.scrollY")
        steps = 1 if self.fast else max(5, int(seconds * WAIT_SCALE / .04))
        for i in range(1, steps + 1):
            t = i / steps
            self.b.js("window.scrollTo(0,%d)" % (start + (y - start) * t * t * (3 - 2 * t)))
            self.b.pump(0 if self.fast else .04)

    def exists(self, selector):
        return bool(self.b.js("!!%s" % element(selector)))

    def enabled(self, selector):
        return bool(self.b.js("(()=>{const e=%s;return !!e && !e.disabled})()" % element(selector)))

    def nav(self, view, caption=...):
        if caption is not ...:
            self.ui(caption=caption)
        self.click("#dashboard-nav button[data-view=%s]" % view, settle=1.6)
        self.scroll(0, .4)


# ---- the script ------------------------------------------------------------------------
DOSSIER_CHART = "js:[...document.querySelectorAll('#event-detail button')].find(b=>b.textContent.includes('Xem đồ thị'))"
HOLDINGS_GO = "js:document.querySelector('#holdings-symbol').closest('form').querySelector('button')"


EOD_BUTTON = "js:[...document.querySelectorAll('button')].find(b=>b.textContent.includes('Xem dữ liệu cuối ngày') && b.offsetParent)"


def show_real(s):
    """Part 1: the dashboard on REAL SSI data (end-of-day; the SSI stream delivered no intraday ticks)."""
    s.live_start()
    s.ui("MÔ PHỎNG", "sim", "Mở dashboard: chưa có tick nội phiên thật nên mặc định hiện phiên MÔ PHỎNG, có biểu ngữ báo rõ")
    s.wait(3)
    s.ui(caption="Phần 1: chọn nguồn “SSI FastConnect” để xem dữ liệu SSI THẬT")
    s.choose("#source", "ssi", 2.5)
    s.ui("DỮ LIỆU SSI THẬT", "real",
         "Dữ liệu thật từ SSI: 1.517 mã, các phiên cuối ngày đã lưu (mới nhất 30/11/2026)")
    s.wait(3)
    s.ui(caption="Chọn sàn hoặc rổ chỉ số thật của SSI (VN30, HNX, cả 3 sàn) và phiên giao dịch")
    for value in ("index:VN30", "HNX", "ALL"):
        s.choose("#scope", value, 1.5)
    s.choose("#day", "2026-11-27", 1.5)
    s.choose("#day", "2026-11-30", 1)
    s.ui(caption="Chưa có chuỗi nội phiên thật: giao diện nêu rõ điều kiện còn thiếu, không bịa số liệu")
    s.scroll(560, 1)
    s.wait(3)
    s.scroll(0, .6)
    if s.exists(EOD_BUTTON):
        s.ui(caption="Dữ liệu cuối ngày thật thì có: bấm “Xem dữ liệu cuối ngày”")
        s.click(EOD_BUTTON, settle=2.5)
    else:
        s.nav("overview")
    s.ui(caption="Tổng quan thật: VN-Index, VN30, HNX-Index… và dòng tiền cuối ngày")
    s.wait(3)
    s.scroll(480, 1)
    s.wait(2)
    s.nav("monitor", "Báo cáo cổ phiếu từ dữ liệu SSI thật: nhập mã rồi bấm Lập báo cáo")
    s.type("#report-symbol", "FPT", settle=.5)
    s.click("#report-load", settle=3)
    s.wait(2)
    s.nav("events", "Sự kiện và đánh giá cần chuỗi nội phiên: với dữ liệu thật hôm nay còn trống, giao diện nói rõ")
    s.wait(3)
    s.nav("evaluation")
    s.wait(2)


def show_dashboard(s):
    """Part 2: one continuous live recording on the SIMULATED market (clearly labelled), one caption per step."""
    s.nav("monitor", "Phần 2: chưa có tick thật nên phân tích nội phiên dùng dữ liệu MÔ PHỎNG (nhãn vàng)")
    s.ui("MÔ PHỎNG", "sim")
    s.choose("#source", "demo", 2.5)
    s.ui(caption="Tóm tắt áp lực và bảng áp lực mua/bán theo mã: gõ mã để tìm")
    s.scroll(560, 1)
    s.type("#monitor-search", "FPT", settle=1.5)
    s.type("#monitor-search", "", settle=.5)
    s.scroll(0, .6)
    s.nav("overview", "Tổng quan: chỉ số, dòng tiền, 10 mã mua hoặc bán ròng lớn nhất")
    s.wait(2)
    s.scroll(480, 1)
    s.click("#daily-details summary", settle=2.5)
    s.nav("events", "Sự kiện dòng tiền: lọc theo mã, chọn một sự kiện để xem vì sao được phát hiện")
    s.type("#event-search", "HPG", settle=1.5)
    s.type("#event-search", "", settle=.5)
    s.click("#event-list button:nth-child(2)", settle=2)
    s.scroll(560, 1)
    s.wait(3)
    s.scroll(1000, 1)
    s.ui(caption="Rà soát: “Đã kiểm chứng” phải qua bước “Đang rà soát”; mọi thay đổi được ghi lại")
    s.choose("#review-state", "reviewing", .8)
    s.type("#review-note", "Đối chiếu tick, giá và nhãn thỏa thuận; chưa thấy nhiễu.", settle=.8)
    s.click("#review-save", settle=1.5)
    s.choose("#review-state", "verified", .8)
    s.type("#review-note", "Giá và dòng tiền cùng chiều; đối chiếu đủ.", settle=.8)
    s.click("#review-save", settle=1.5)
    s.click("#event-audit summary", settle=2.5)
    s.nav("session", "Theo dõi phiên: đổi khung thời gian, mốc, phát lại phiên")
    s.wait(2)
    for value in ("30", "15"):
        s.choose("#timeframe", value, 1.2)
    s.choose("#slot", s.b.js("[...document.querySelectorAll('#slot option')].map(o=>o.value)[4]"), 1.2)
    s.click("#play", settle=.8)
    s.wait(4)
    s.click("#play", settle=1)
    s.ui(caption="Bản đồ nhiệt (kể cả khớp chủ động CVD) và bảng xếp hạng: bấm một mã để xem chi tiết")
    s.scroll(560, 1)
    s.click("#heat-mode-cvd", settle=2)
    s.click("#heat-mode-foreign", settle=1)
    s.click("#ranking tbody tr:nth-child(2) button", settle=1.5)
    s.click("#detail button", settle=2.5)
    s.wait(2)
    s.click("#btn-close-symbol", settle=1)
    s.ui(caption="Xuất dữ liệu: báo cáo phiên")
    s.scroll(0, .6)
    s.click("details.export-menu summary", settle=1)
    s.click("#btn-daily-report", settle=2.5)
    s.wait(2)
    s.click("#btn-close-report", settle=1)
    s.nav("symbol", "Chi tiết mã và danh mục quỹ công bố")
    s.choose("#symbol-picker", "HPG", .8)
    s.click("#symbol-open", settle=2.5)
    s.wait(2)
    s.click("#btn-close-symbol", settle=1)
    s.type("#holdings-symbol", "HPG", settle=.4)
    s.click(HOLDINGS_GO, settle=2.5)
    s.wait(2)
    s.nav("evaluation", "Đánh giá cảnh báo: kết quả 15 phút, cuối phiên, T+3 so với đối chứng không nhìn trước")
    s.scroll(330, 1)
    s.wait(5)
    s.b.wait_for("!!document.querySelector('#market-study-episodes button')", 30)
    s.ui(caption="Mở một đợt sự kiện để xem hồ sơ kiểm chứng chi tiết; loại ngày ETF và mã thỏa thuận lớn")
    s.scroll(560, 1)
    s.click("#market-study-episodes button", settle=2.5)
    s.wait(3)
    s.click("#exclude-noise", settle=1.5)
    s.click("#exclude-noise", settle=.8)
    s.scroll(1200, 1)
    s.wait(3)
    s.scroll(0, .6)
    s.nav("monitor", "Quay lại “SSI FastConnect”: không tự thay bằng mô phỏng; thiếu dữ liệu được nêu rõ")
    s.choose("#source", "ssi", settle=2)
    s.ui("DỮ LIỆU SSI THẬT", "real",
         "Báo cáo tài chính từ SSI MCP cần đăng nhập SSI riêng: bấm “Lấy BCTC” sẽ báo điều kiện còn thiếu")
    s.scroll(650, 1)
    s.type("#report-symbol", "HPG", settle=.4)
    if s.enabled("#report-enrich"):
        s.click("#report-enrich", settle=2.5)
        s.wait(1.5)
    s.scroll(0, .6)
    s.ui(caption="Danh mục theo dõi và thông báo: nhập mã, ngưỡng, bật thông báo khẩn rồi lưu (bộ thu dùng để gửi Telegram)")
    s.click("details.monitor-settings summary", settle=1)
    s.type("#monitor-symbols", "HPG, VCB", settle=.5)
    s.type("#monitor-net", "1", settle=.3)
    s.type("#monitor-ratio", "20", settle=.3)
    if not s.b.js("document.querySelector('#monitor-enabled').checked"):
        s.click("#monitor-enabled", settle=.5)
    s.click("#monitor-save", settle=2.5)
    s.wait(1.5)


def show_error(s, stop_server):
    s.ui("LỖI KẾT NỐI", "sim", "Mất kết nối máy chủ dữ liệu (đang dừng máy chủ): giao diện báo lỗi rõ ràng, không treo")
    stop_server()
    s.scroll(0, .6)
    s.choose("#day", "2026-11-26", settle=3)  # asks the stopped server for another session: the page must say it failed
    s.wait(4)
    s.ui(caption="Không hiện số liệu cũ như thể còn mới; khi máy chủ chạy lại, tải lại trang là xem bình thường")
    s.wait(4)


def telegram_scene(s):
    """Two short scenes for the Telegram notification function (messages that were really sent, with their ids)."""
    if not TELEGRAM.is_file():
        raise SystemExit("Chưa có bằng chứng Telegram: chạy py -3.14 qa/demo_video/telegram_demo.py (gửi tin thật, một lần).")
    messages = json.loads(TELEGRAM.read_text(encoding="utf-8"))["messages"]

    def convert(item, size):
        html = item["text"] if item.get("html") else slides.escape(item["text"])
        return {"side": item["side"], "html": html, "time": item["time"], "message_id": item["message_id"], "size": size}
    note = "Tin gửi thật qua Telegram (số liệu mô phỏng, có nhãn DEMO); Telegram trả message_id để chứng minh đã gửi."
    s.slide("t1-alert", slides.chat("Telegram: bộ thu tự gửi cảnh báo khi mã trong danh mục theo dõi vượt ngưỡng",
                                    [convert(messages[0], 22)], note=note), 6)
    s.slide("t2-market", slides.chat("Telegram: người dùng gõ /thitruong, bot trả về các mã có dòng tiền biến động",
                                     [convert(m, 15) for m in messages[-2:]], note=note), 6)


def capture(fast=False, telegram=True):
    shutil.rmtree(OUT, ignore_errors=True)
    FRAMES.mkdir(parents=True)
    SLIDES.mkdir(parents=True)
    from radar import load_env
    load_env()
    os.environ["SSI_MCP_ACCESS_TOKEN"] = ""  # the report button must never reach SSI MCP during the demo
    server = http.server.ThreadingHTTPServer(("127.0.0.1", STATIC), partial(Static, directory=str(OUT)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    env = dict(os.environ, RADAR_ROOT=str(ROOT), DEMO_PORT=str(DASH), PYTHONIOENCODING="utf-8")
    dash = subprocess.Popen([sys.executable, str(HERE / "serve_demo.py")], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(6)
    browser = Browser(str(OUT / "profile"), port=9344)
    scene = Scene(browser, fast)

    def stop_server():
        dash.terminate()
        dash.wait(timeout=10)
    try:
        scene.b.goto(DASH_URL + "/", wait=1.5)
        scene.b.wait_for("document.querySelector('#sample-note') && !document.querySelector('#sample-note').hidden", 40)
        scene.wait(2)
        show_real(scene)
        show_dashboard(scene)
        show_error(scene, stop_server)
        scene.live_stop()
        if telegram:
            telegram_scene(scene)
    finally:
        browser.close()
        if dash.poll() is None:
            dash.terminate()
        server.shutdown()
    if not fast:
        (OUT / "timeline.json").write_text(json.dumps(scene.items), encoding="utf-8")
        shutil.copy(HERE / "record.html", OUT / "record.html")
        print("captured %d frames, %.0f seconds" % (len(scene.items), sum(i["dur"] for i in scene.items)), flush=True)


def record():
    shutil.copy(HERE / "record.html", OUT / "record.html")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", STATIC), partial(Static, directory=str(OUT)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    timeline = json.loads((OUT / "timeline.json").read_text(encoding="utf-8"))
    total = sum(i["dur"] for i in timeline)
    browser = Browser(str(OUT / "profile-rec"), port=9345)
    try:
        browser.goto("http://127.0.0.1:%d/record.html" % STATIC, wait=1)
        browser.js("window.record(%s).then(r => { window.__done = r; }, e => { window.__error = String(e); })" % json.dumps(timeline))
        started = time.time()
        while time.time() - started < total + 180:
            if browser.js("!!(window.__done || window.__error)"):
                break
            time.sleep(10)
            print("recording %s" % browser.js("window.__progress || '…'"), flush=True)
        error = browser.js("window.__error || ''")
        if error:
            raise RuntimeError(error)
        encoded = browser.js("window.__done.base64")
        VIDEO.parent.mkdir(parents=True, exist_ok=True)
        raw = VIDEO.with_suffix(".fragmented.mp4")
        raw.write_bytes(base64.b64decode(encoded))
        import remux
        print("remuxed", remux.remux(str(raw), str(VIDEO)), flush=True)
        raw.unlink()
        print("saved", VIDEO, "%.1f MB" % (VIDEO.stat().st_size / 1e6), flush=True)
    finally:
        browser.close()
        server.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--capture-only", action="store_true")
    parser.add_argument("--record-only", action="store_true")
    parser.add_argument("--fast", action="store_true", help="run the script quickly without recording (selector check)")
    parser.add_argument("--no-telegram", action="store_true", help="leave out the closing Telegram scene")
    args = parser.parse_args()
    if not args.record_only:
        capture(args.fast, not args.no_telegram)
    if not args.capture_only and not args.fast:
        record()
