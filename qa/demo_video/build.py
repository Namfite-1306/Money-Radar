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
WAIT_SCALE, SPEED = .7, 1.15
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
    s.wait(4)
    s.ui(caption="Phần 1: chọn nguồn “SSI FastConnect” để xem dữ liệu SSI THẬT")
    s.choose("#source", "ssi", 3)
    s.ui("DỮ LIỆU SSI THẬT", "real",
         "Dữ liệu thật từ SSI: 1.517 mã, các phiên cuối ngày đã lưu (mới nhất 30/11/2026), có giờ lấy dữ liệu")
    s.wait(5)
    s.ui(caption="Kiểm tra trước phiên: cấu hình, lưu trữ, kết nối SSI (không hiện khóa)")
    s.click("details.readiness-body summary", settle=4)
    s.ui(caption="Chọn sàn hoặc rổ chỉ số thật của SSI: VN30, HOSE, HNX, rồi cả 3 sàn")
    for value in ("index:VN30", "HOSE", "HNX", "ALL"):
        s.choose("#scope", value, 1.8)
    s.ui(caption="Chọn phiên giao dịch: 9 phiên thật đã lưu")
    s.choose("#day", "2026-11-27", 2.2)
    s.choose("#day", "2026-11-30", 1.5)
    s.ui(caption="Chưa có chuỗi nội phiên thật: giao diện nêu rõ điều kiện còn thiếu, không bịa số liệu")
    s.scroll(560, 1.2)
    s.wait(5)
    s.scroll(0, .8)
    if s.exists(EOD_BUTTON):
        s.ui(caption="Dữ liệu cuối ngày thật thì có: bấm “Xem dữ liệu cuối ngày”")
        s.click(EOD_BUTTON, settle=3)
    else:
        s.nav("overview")
    s.ui(caption="Tổng quan thật: VN-Index, VN30, HNX-Index… và số mã có mua/bán ròng cuối ngày")
    s.wait(4)
    s.scroll(480, 1)
    s.wait(3)
    if s.exists("#daily-details summary"):
        s.ui(caption="10 mã có giá trị mua hoặc bán ròng lớn nhất trong phiên thật")
        s.click("#daily-details summary", settle=3)
        s.scroll(900, 1)
        s.wait(3)
    s.nav("monitor", "Báo cáo cổ phiếu từ dữ liệu SSI thật: nhập mã rồi bấm Lập báo cáo")
    s.type("#report-symbol", "FPT", settle=.6)
    s.click("#report-load", settle=3)
    s.wait(3)
    s.nav("events", "Sự kiện và đánh giá cần chuỗi nội phiên: với dữ liệu thật hôm nay còn trống, giao diện nói rõ")
    s.wait(4)
    s.nav("evaluation")
    s.wait(4)


def show_dashboard(s):
    """Part 2: one continuous live recording on the SIMULATED market (clearly labelled), one caption per step."""
    s.nav("monitor", "Phần 2: chưa có tick thật nên phân tích nội phiên dùng dữ liệu MÔ PHỎNG (nhãn vàng)")
    s.ui("MÔ PHỎNG", "sim")
    s.choose("#source", "demo", 3)
    s.wait(3)
    s.ui(caption="Tóm tắt áp lực: số mã có cửa sổ hợp lệ, số mã vượt ngưỡng mua và bán")
    s.scroll(560, 1.2)
    s.wait(3)
    s.scroll(0, .8)
    s.ui(caption="Kiểm tra trước phiên: cấu hình, lưu trữ, kết nối (không hiện khóa)")
    s.click("details.readiness-body summary", settle=4)
    s.ui(caption="Chọn sàn hoặc rổ chỉ số: VN30, HOSE, HNX (chưa có dữ liệu thì để trống), rồi cả 3 sàn")
    s.choose("#scope", "index:VN30", 2.2)
    s.choose("#scope", "HOSE", 1.8)
    s.choose("#scope", "HNX", 2.2)
    s.choose("#scope", "ALL", 1.5)
    s.ui(caption="Chọn phiên giao dịch (36 phiên mô phỏng)")
    s.choose("#day", "2025-10-17", 2.2)
    s.choose("#day", "2025-10-20", 1.5)
    s.ui(caption="Bảng áp lực mua/bán theo mã: gõ mã để tìm")
    s.type("#monitor-search", "FPT", settle=2)
    s.type("#monitor-search", "", settle=1)
    s.ui(caption="Báo cáo cổ phiếu: nhập mã rồi bấm Lập báo cáo")
    s.type("#report-symbol", "FPT", settle=.6)
    s.click("#report-load", settle=3)
    s.scroll(int(s.b.js("window.scrollY")) + 220, 1)
    s.wait(3)
    s.nav("overview", "Tổng quan: chỉ số, dòng tiền và độ phủ dữ liệu")
    s.wait(3)
    s.scroll(480, 1)
    s.wait(2)
    s.ui(caption="Danh sách 10 mã có giá trị mua hoặc bán ròng lớn nhất")
    s.click("#daily-details summary", settle=3)
    s.nav("events", "Sự kiện dòng tiền: lọc theo mã và theo phương pháp phát hiện")
    s.type("#event-search", "HPG", settle=2)
    s.type("#event-search", "", settle=.8)
    s.choose("#event-trigger", "strong", 2)
    s.choose("#event-trigger", "all", 1)
    s.ui(caption="Chọn một sự kiện: điều gì đã xảy ra, vì sao được phát hiện, giá phản ứng thế nào")
    s.click("#event-list button:nth-child(2)", settle=2)
    s.scroll(560, 1.2)
    s.wait(4)
    s.scroll(1000, 1.2)
    s.wait(3)
    s.ui(caption="Rà soát: ghi lý do; kết luận “Đã kiểm chứng” phải qua bước “Đang rà soát”")
    s.choose("#review-state", "reviewing", 1)
    s.type("#review-note", "Đối chiếu tick, giá và nhãn thỏa thuận; chưa thấy nhiễu.", settle=1)
    s.click("#review-save", settle=2)
    s.choose("#review-state", "verified", 1)
    s.type("#review-note", "Giá và dòng tiền cùng chiều; đối chiếu đủ.", settle=1)
    s.click("#review-save", settle=2)
    s.ui(caption="Lịch sử rà soát ghi lại mọi thay đổi trạng thái")
    s.click("#event-audit summary", settle=3)
    if s.exists(DOSSIER_CHART):
        s.ui(caption="Mở đồ thị và chi tiết của mã trong sự kiện")
        s.click(DOSSIER_CHART, settle=3)
        s.wait(3)
        s.click("#btn-close-symbol", settle=1.2)
    s.nav("session", "Theo dõi phiên: dòng tiền theo mã và theo thời gian")
    s.wait(3)
    s.ui(caption="Đổi khung thời gian (15, 30, 60 phút) và mốc kết thúc của cửa sổ")
    for value in ("30", "60", "15"):
        s.choose("#timeframe", value, 1.6)
    s.choose("#slot", s.b.js("[...document.querySelectorAll('#slot option')].map(o=>o.value)[4]"), 1.6)
    s.ui(caption="Phát lại phiên: các mốc chạy tuần tự, bản đồ nhiệt và xếp hạng đổi theo")
    s.click("#play", settle=1)
    s.wait(6)
    s.click("#play", settle=1.2)
    s.ui(caption="Bản đồ nhiệt: đổi sang khớp chủ động toàn thị trường (CVD)")
    s.scroll(560, 1)
    s.click("#heat-mode-cvd", settle=2.5)
    s.click("#heat-mode-foreign", settle=1.5)
    s.ui(caption="Bấm một mã trong bảng xếp hạng để xem chi tiết và đồ thị")
    s.click("#ranking tbody tr:nth-child(2) button", settle=2)
    s.click("#detail button", settle=3)
    s.wait(3)
    s.click("#btn-close-symbol", settle=1.2)
    s.ui(caption="Danh mục mã và phương pháp phát hiện (quy tắc thống kê ↔ Isolation Forest)")
    s.scroll(0, .6)
    s.click("#btn-edit-watchlist", settle=1.2)
    s.type("#watchlist-input", "HPG, FPT, SSI", settle=1)
    s.click("#btn-save-watchlist", settle=1.5)
    s.choose("#watchlist-filter", "custom", 2.5)
    s.choose("#watchlist-filter", "all", 1.2)
    s.center("#method")
    s.choose("#method", "ai", 2.5)
    s.choose("#method", "rule", 1.2)
    s.ui(caption="Xuất dữ liệu: tải CSV và báo cáo phiên")
    s.scroll(0, .6)
    s.click("details.export-menu summary", settle=1.2)
    s.click("#btn-export-csv", settle=1.5)
    s.click("#btn-daily-report", settle=3)
    s.wait(3)
    s.click("#btn-copy-report", settle=1.2)
    s.click("#btn-close-report", settle=1.2)
    s.nav("symbol", "Chi tiết mã: chọn mã và xem phân tích")
    s.choose("#symbol-picker", "HPG", 1)
    s.click("#symbol-open", settle=3)
    s.wait(3)
    s.click("#btn-close-symbol", settle=1.2)
    s.ui(caption="Danh mục quỹ công bố: tra theo mã (nguồn công bố có liên kết, không phải lệnh của quỹ)")
    s.type("#holdings-symbol", "HPG", settle=.5)
    s.click(HOLDINGS_GO, settle=3)
    s.wait(3)
    s.nav("evaluation", "Đánh giá cảnh báo: kết quả 15 phút, cuối phiên, T+3 so với đối chứng không nhìn trước")
    s.wait(2)
    s.scroll(330, 1.2)
    s.wait(6)
    s.ui(caption="Đổi đơn vị mẫu, chỉ xem phiên đang chọn, rồi tải lại kết quả")
    s.choose("#market-study-unit", "window", 2.5)
    s.choose("#market-study-unit", "episode", 1.5)
    s.click("#market-study-current", settle=1.2)
    s.click("#market-study-refresh", settle=2.5)
    s.click("#market-study-current", settle=1)
    s.b.wait_for("!!document.querySelector('#market-study-episodes button')", 30)
    s.ui(caption="Mở một đợt sự kiện để xem hồ sơ kiểm chứng chi tiết")
    s.scroll(560, 1)
    s.click("#market-study-episodes button", settle=3)
    s.wait(4)
    s.ui(caption="Đối chiếu dòng tiền ngoại: loại ngày ETF và mã có thỏa thuận lớn")
    s.click("#exclude-noise", settle=2)
    s.click("#exclude-noise", settle=1)
    s.scroll(1200, 1.2)
    s.wait(4)
    s.scroll(0, .8)
    s.nav("monitor", "Quay lại “SSI FastConnect”: không tự thay bằng mô phỏng; thiếu dữ liệu được nêu rõ")
    s.choose("#source", "ssi", settle=2.5)
    s.ui("DỮ LIỆU SSI THẬT", "real",
         "Dữ liệu SSI thật là cuối ngày (phiên 30/11/2026); chưa có nội phiên nên giao diện nêu điều kiện còn thiếu")
    s.wait(4)
    s.scroll(650, 1.2)
    s.wait(3)
    s.ui(caption="Báo cáo tài chính từ SSI MCP cần đăng nhập SSI riêng: bấm “Lấy BCTC” sẽ báo điều kiện còn thiếu")
    s.type("#report-symbol", "HPG", settle=.5)
    if s.enabled("#report-enrich"):
        s.click("#report-enrich", settle=3)
        s.wait(2)
    s.scroll(0, .6)
    s.ui(caption="Danh mục theo dõi và thông báo: nhập mã, ngưỡng áp lực, tỷ trọng, bật thông báo khẩn rồi lưu")
    s.click("details.monitor-settings summary", settle=1.2)
    s.type("#monitor-symbols", "HPG, VCB", settle=.6)
    s.type("#monitor-net", "1", settle=.4)
    s.type("#monitor-ratio", "20", settle=.4)
    if not s.b.js("document.querySelector('#monitor-enabled').checked"):
        s.click("#monitor-enabled", settle=.6)
    s.click("#monitor-save", settle=3)
    s.wait(2)
    s.ui(caption="Danh mục lưu ở máy chủ; bộ thu dùng nó để gửi cảnh báo Telegram (xem cảnh tiếp theo)")
    s.click("#monitor-reload", settle=2.5)
    s.wait(2)


def show_error(s, stop_server):
    s.ui("LỖI KẾT NỐI", "sim", "Mất kết nối máy chủ dữ liệu (đang dừng máy chủ): giao diện báo lỗi rõ ràng, không treo")
    stop_server()
    s.scroll(0, .6)
    s.choose("#day", "2026-11-26", settle=3)  # asks the stopped server for another session: the page must say it failed
    s.wait(6)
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
                                    [convert(messages[0], 22)], note=note), 9)
    s.slide("t2-market", slides.chat("Telegram: người dùng gõ /thitruong, bot trả về các mã có dòng tiền biến động",
                                     [convert(m, 15) for m in messages[-2:]], note=note), 9)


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
