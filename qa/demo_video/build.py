"""Build the demo video: every function operated live on the web dashboard (MP4, on-screen Vietnamese text, no narration).

    py -3.14 qa/demo_video/build.py                    # capture everything, then record data/deliverables/*.mp4
    py -3.14 qa/demo_video/build.py --capture-only     # (re)capture frames only
    py -3.14 qa/demo_video/build.py --record-only      # (re)record from the captured frames
    py -3.14 qa/demo_video/build.py --fast             # run the whole script quickly without recording (selector check)
    py -3.14 qa/demo_video/build.py --reuse-facts      # skip re-running tests/scans

How it works: a headless Chrome (DevTools protocol) operates the real dashboard on a COPY of the local database and
streams real-time screencast frames; explanation slides are rendered as images; Chrome's MediaRecorder encodes H.264
MP4 and remux.py rewrites the container. No key is shown (every live frame is scanned for the .env values), no order
function exists, and Telegram evidence comes from telegram_demo.py (run separately, once: it sends real messages).
Environment: RUFF=<path to ruff.exe> adds the lint line to the testing slide.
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
import evidence  # noqa: E402
import facts  # noqa: E402
import slides  # noqa: E402

OUT = ROOT / "data" / "deliverables" / "demo-build"
FRAMES, SLIDES = OUT / "frames", OUT / "slides"
STATIC, DASH = 8792, 8790
VIDEO = ROOT / "data" / "deliverables" / "ForeignFlowRadar-Demo.mp4"
DASH_URL = "http://127.0.0.1:%d" % DASH
# The web part should last about two minutes: shorter pauses while recording, and a mild speed-up when the
# live frames are put on the timeline (frame timestamps are divided by SPEED).
WAIT_SCALE, SPEED = .45, 1.9
TELEGRAM = ROOT / "data" / "deliverables" / "telegram-demo.json"

OVERLAY = """
(function(chip, kind, caption){
  const style = (id, css) => { let e = document.getElementById(id); if (!e) { e = document.createElement('div'); e.id = id; document.body.appendChild(e); } e.style.cssText = css; return e; };
  if (chip) { const palette = kind === 'real' ? 'background:#12301f;color:#9ee0b4;border:1px solid #2f8f58' : 'background:#3a2a0c;color:#f1ca8c;border:1px solid #b98a2a';
    style('demo-chip', 'position:fixed;top:12px;left:50%%;transform:translateX(-50%%);z-index:99999;padding:7px 18px;border-radius:999px;font:700 16px Segoe UI,sans-serif;letter-spacing:.3px;' + palette).textContent = chip; }
  else { const e = document.getElementById('demo-chip'); if (e) e.remove(); }
  if (caption) style('demo-caption', 'position:fixed;left:0;right:0;bottom:0;z-index:99998;padding:13px 32px;background:rgba(8,14,26,.95);border-top:1px solid #435774;color:#edf4fc;font:600 21px Segoe UI,sans-serif;line-height:1.35').textContent = caption;
  else { const e = document.getElementById('demo-caption'); if (e) e.remove(); }
})(%s, %s, %s)
"""
CURSOR = """
(function(x, y){
  let c = document.getElementById('demo-cursor');
  if (!c) { c = document.createElement('div'); c.id = 'demo-cursor';
    c.innerHTML = '<svg width="30" height="30" viewBox="0 0 24 24"><path d="M3 2l7 19 3-8 8-3z" fill="#fff" stroke="#000" stroke-width="1.5" stroke-linejoin="round"/></svg>';
    c.style.cssText = 'position:fixed;z-index:100000;pointer-events:none;width:30px;height:30px;filter:drop-shadow(0 2px 3px rgba(0,0,0,.6))'; document.body.appendChild(c); }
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

    def type(self, selector, text, clear=True, settle=1.0, per_char=.035):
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
        steps = 1 if self.fast else max(6, int(seconds * WAIT_SCALE / .04))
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


def show_dashboard(s):
    """One continuous live recording: every function of the web application, operated for real."""
    s.live_start()
    # 1 · open: automatic sample session + banner + readiness
    s.ui("MÔ PHỎNG", "sim", "Chức năng 1 · Mở dashboard: chưa có dữ liệu SSI nội phiên thật nên tự hiện phiên MÔ PHỎNG, có biểu ngữ và nhãn")
    s.wait(6)
    s.ui(caption="Thời điểm dữ liệu, nguồn, số mã có cửa sổ hợp lệ, số mã vượt ngưỡng mua/bán")
    s.scroll(560, 1.4)
    s.wait(4)
    s.scroll(0, 1)
    s.ui(caption="Chức năng 2 · Kiểm tra trước phiên: cấu hình, lưu trữ, kết nối (không hiện khóa)")
    s.click("details.readiness-body summary", settle=5)
    # 2 · filters
    s.ui(caption="Chức năng 3 · Chọn sàn hoặc rổ chỉ số: VN30 → HOSE → HNX (rỗng) → cả 3 sàn")
    s.choose("#scope", "index:VN30", 3.2)
    s.choose("#scope", "HOSE", 2.4)
    s.choose("#scope", "HNX", 3.2)
    s.choose("#scope", "ALL", 2.4)
    s.ui(caption="Chức năng 4 · Chọn phiên giao dịch (36 phiên mô phỏng): 17/10 rồi quay lại 20/10")
    s.choose("#day", "2025-10-17", 3.2)
    s.choose("#day", "2025-10-20", 2.4)
    # 3 · stock monitor
    s.ui(caption="Chức năng 5 · Bảng áp lực mua/bán theo mã: tìm mã “FPT”")
    s.type("#monitor-search", "FPT", settle=2.5)
    s.type("#monitor-search", "", settle=1.2)
    s.ui(caption="Bấm một mã trong bảng để xem báo cáo giao dịch của mã đó")
    s.click("#monitor-table tbody tr:nth-child(1) button", settle=3.5)
    s.ui(caption="Chức năng 6 · Báo cáo cổ phiếu: nhập mã “FPT”, bấm Lập báo cáo")
    s.type("#report-symbol", "FPT", settle=.8)
    s.click("#report-load", settle=4)
    s.scroll(int(s.b.js("window.scrollY")) + 220, 1.2)
    s.wait(3)
    # 5 · overview
    s.nav("overview", "Chức năng 7 · Tổng quan: chỉ số, dòng tiền và độ phủ dữ liệu")
    s.wait(4)
    s.scroll(480, 1.2)
    s.wait(4)
    s.ui(caption="Mở danh sách 10 mã có giá trị mua hoặc bán ròng lớn nhất")
    s.click("#daily-details summary", settle=3)
    s.wait(2)
    # 6 · events
    s.nav("events", "Chức năng 8 · Sự kiện dòng tiền: lọc theo mã, trạng thái và phương pháp phát hiện")
    s.type("#event-search", "HPG", settle=2.2)
    s.type("#event-search", "", settle=1)
    s.choose("#event-trigger", "strong", 2.4)
    s.choose("#event-trigger", "all", 1.6)
    s.ui(caption="Chọn một sự kiện: điều gì đã xảy ra, vì sao được phát hiện")
    s.click("#event-list button:nth-child(2)", settle=2)
    s.scroll(560, 1.4)
    s.wait(6)
    s.ui(caption="Phản ứng giá và yếu tố nhiễu; kết quả sau sự kiện (ô “—” là thiếu giá hoặc mẫu, không phải 0%)")
    s.scroll(1000, 1.4)
    s.wait(5)
    s.ui(caption="Chức năng 9 · Rà soát: chuyển sang “Đang rà soát”, ghi lý do, lưu")
    s.choose("#review-state", "reviewing", 1.2)
    s.type("#review-note", "Đối chiếu tick, giá và nhãn thỏa thuận; chưa thấy nhiễu.", settle=1.2)
    s.click("#review-save", settle=2.5)
    s.ui(caption="Kết luận “Đã kiểm chứng” cần lý do và phải qua bước Đang rà soát; mỗi lần lưu có khóa phiên bản")
    s.choose("#review-state", "verified", 1)
    s.type("#review-note", "Giá và dòng tiền cùng chiều; đối chiếu đủ.", settle=1.2)
    s.click("#review-save", settle=2.5)
    s.ui(caption="Lịch sử rà soát: mọi thay đổi trạng thái được ghi lại")
    s.click("#event-audit summary", settle=3)
    s.wait(2)
    if s.exists(DOSSIER_CHART):
        s.ui(caption="Mở đồ thị và chi tiết của mã trong sự kiện")
        s.click(DOSSIER_CHART, settle=4)
        s.wait(5)
        s.click("#btn-close-symbol", settle=1.5)
    # 7 · session
    s.nav("session", "Chức năng 10 · Theo dõi phiên: dòng tiền theo mã và thời gian, phản ứng giá")
    s.wait(4)
    s.ui(caption="Đổi khung thời gian: 15 → 30 → 60 phút → lũy kế phiên")
    for value in ("30", "60", "cum", "15"):
        s.choose("#timeframe", value, 2.4)
    s.ui(caption="Chọn mốc kết thúc của cửa sổ")
    s.choose("#slot", s.b.js("[...document.querySelectorAll('#slot option')].map(o=>o.value)[4]"), 2.4)
    s.ui(caption="Phát lại phiên: các mốc chạy tuần tự, bản đồ nhiệt và xếp hạng đổi theo")
    s.click("#play", settle=1)
    s.wait(9)
    s.click("#play", settle=1.5)
    s.ui(caption="Bản đồ nhiệt: chuyển sang chế độ khớp chủ động toàn thị trường (CVD)")
    s.scroll(560, 1.2)
    s.click("#heat-mode-cvd", settle=3)
    s.click("#heat-mode-foreign", settle=2)
    s.ui(caption="Bảng xếp hạng theo tỷ trọng: bấm một mã để xem chi tiết")
    s.click("#ranking tbody tr:nth-child(2) button", settle=2.5)
    s.wait(3)
    s.ui(caption="Mở đồ thị giá, dòng tiền lũy kế và CVD của mã")
    s.click("#detail button", settle=4)
    s.wait(6)
    s.click("#btn-close-symbol", settle=1.5)
    s.ui(caption="Danh mục mã: sửa danh sách rồi chỉ xem các mã trong danh mục")
    s.scroll(0, .8)
    s.click("#btn-edit-watchlist", settle=1.5)
    s.type("#watchlist-input", "HPG, FPT, SSI", settle=1.4)
    s.click("#btn-save-watchlist", settle=2)
    s.choose("#watchlist-filter", "custom", 3)
    s.choose("#watchlist-filter", "all", 1.6)
    s.ui(caption="Phương pháp phát hiện: quy tắc thống kê ↔ Isolation Forest")
    s.center("#method")
    s.choose("#method", "ai", 3.5)
    s.choose("#method", "rule", 1.6)
    s.ui(caption="Xuất dữ liệu: tải CSV và báo cáo phiên")
    s.scroll(0, .8)
    s.click("details.export-menu summary", settle=1.4)
    s.click("#btn-export-csv", settle=1.8)
    s.click("#btn-daily-report", settle=3.5)
    s.wait(5)
    s.click("#btn-copy-report", settle=1.5)
    s.click("#btn-close-report", settle=1.5)
    # 8 · symbol
    s.nav("symbol", "Chức năng 11 · Chi tiết mã: chọn mã và xem phân tích")
    s.choose("#symbol-picker", "HPG", 1.4)
    s.click("#symbol-open", settle=4)
    s.wait(6)
    s.click("#btn-close-symbol", settle=1.5)
    s.ui(caption="Danh mục quỹ công bố: tra mã HPG (nguồn công bố có liên kết, không phải lệnh của quỹ trong cửa sổ)")
    s.type("#holdings-symbol", "HPG", settle=.6)
    s.click(HOLDINGS_GO, settle=3.5)
    s.wait(4)
    # 9 · evaluation
    s.nav("evaluation", "Chức năng 12 · Đánh giá cảnh báo: kết quả 15 phút, cuối phiên, T+3 so với đối chứng không nhìn trước")
    s.wait(3)
    s.scroll(330, 1.4)
    s.wait(8)
    s.ui(caption="Đổi đơn vị mẫu: đợt sự kiện (khuyến nghị) ↔ từng cửa sổ có chồng lấn")
    s.choose("#market-study-unit", "window", 3.5)
    s.choose("#market-study-unit", "episode", 2)
    s.ui(caption="Chỉ xem phiên đang chọn, rồi tải lại kết quả")
    s.click("#market-study-current", settle=1.5)
    s.click("#market-study-refresh", settle=3)
    s.click("#market-study-current", settle=1)
    s.b.wait_for("!!document.querySelector('#market-study-episodes button')", 30)
    s.ui(caption="Mở một đợt sự kiện để xem hồ sơ kiểm chứng chi tiết")
    s.scroll(560, 1.2)
    s.click("#market-study-episodes button", settle=4)
    s.wait(5)
    s.ui(caption="Đối chiếu dòng tiền ngoại: loại ngày ETF và mã có thỏa thuận lớn")
    s.click("#exclude-noise", settle=2.5)
    s.click("#exclude-noise", settle=1.5)
    s.scroll(1200, 1.6)
    s.wait(6)
    # 10 · real SSI chosen explicitly: missing data
    s.scroll(0, .8)
    s.nav("monitor", "Chức năng 13 · Chọn rõ “SSI FastConnect”: không tự thay bằng mô phỏng; thiếu dữ liệu được nêu rõ")
    s.ui("MÔ PHỎNG", "sim")
    s.choose("#source", "demo", 2)
    s.choose("#source", "ssi", settle=3)
    s.ui("DỮ LIỆU SSI THẬT: chưa có nội phiên", "real",
         "Dữ liệu SSI thật hiện có là cuối ngày (phiên 27/11/2026); chưa có cửa sổ nội phiên, giao diện giải thích điều kiện còn thiếu")
    s.wait(6)
    s.scroll(650, 1.4)
    s.wait(5)
    s.ui(caption="Báo cáo tài chính từ SSI MCP cần đăng nhập SSI riêng: bấm “Lấy BCTC” báo rõ điều kiện, không dùng khóa FastConnect")
    s.type("#report-symbol", "HPG", settle=.6)
    if s.enabled("#report-enrich"):
        s.click("#report-enrich", settle=4)
        s.wait(3)
    s.scroll(0, .8)
    # 14 · watchlist + notification settings (the form is active only on the SSI source; saved on the demo copy of the DB)
    s.ui(caption="Chức năng 14 · Danh mục theo dõi và thông báo: mở phần thiết lập")
    s.click("details.monitor-settings summary", settle=1.5)
    s.ui(caption="Nhập mã theo dõi, ngưỡng áp lực (tỷ VND), tỷ trọng tối thiểu và bật thông báo khẩn cho danh mục")
    s.type("#monitor-symbols", "HPG, VCB", settle=.8)
    s.type("#monitor-net", "1", settle=.5)
    s.type("#monitor-ratio", "20", settle=.5)
    if not s.b.js("document.querySelector('#monitor-enabled').checked"):
        s.click("#monitor-enabled", settle=.8)
    s.ui(caption="Lưu danh mục: lưu ở máy chủ (bản sao dữ liệu để quay); bộ thu dùng nó để gửi cảnh báo Telegram, xem phần sau")
    s.click("#monitor-save", settle=3)
    s.wait(4)
    s.ui(caption="“Tải lại danh mục đã lưu” đưa biểu mẫu về cấu hình đã lưu")
    s.click("#monitor-reload", settle=2.5)
    s.wait(3)


def show_error(s, stop_server):
    s.ui("LỖI KẾT NỐI", "sim", "Chức năng 15 · Mất kết nối máy chủ dữ liệu (đang dừng máy chủ): giao diện báo lỗi rõ ràng, không treo")
    stop_server()
    s.scroll(0, .6)
    s.choose("#day", "2026-11-26", settle=3)  # asks the stopped server for another session: the page must say it failed
    s.wait(6)
    s.ui(caption="Không hiện số liệu cũ như thể còn mới; khi máy chủ chạy lại, tải lại trang là xem bình thường")
    s.wait(4)


def telegram_slides(s):
    if not TELEGRAM.is_file():
        raise SystemExit("Chưa có bằng chứng Telegram: chạy py -3.14 qa/demo_video/telegram_demo.py (gửi tin thật, một lần).")
    messages = json.loads(TELEGRAM.read_text(encoding="utf-8"))["messages"]

    def convert(item, size=18):
        html = item["text"] if item.get("html") else slides.escape(item["text"])
        return {"side": item["side"], "html": html, "time": item["time"], "message_id": item["message_id"], "size": size}
    alert, rest = messages[0], messages[1:]
    note = "Gửi bằng mã gửi thông báo của bộ thu; Telegram trả message_id. Số liệu mô phỏng (có nhãn DEMO)."
    s.slide("t1-alert", slides.chat("Chức năng 16 · Thông báo Telegram: cảnh báo danh mục (bộ thu gửi khi mã trong danh mục vượt ngưỡng)",
                                    [convert(alert, 22)], note=note), 16)
    titles = (("Chức năng 17 · Lệnh /start: giới thiệu, danh sách lệnh, trạng thái thông báo", 19),
              ("Chức năng 18 · Lệnh /theodoi: các mã trong danh mục theo dõi", 20),
              ("Chức năng 19 · Lệnh /thitruong: mã có dòng tiền biến động toàn thị trường", 17))
    for index, (title, size) in enumerate(titles):
        pair = rest[index * 2:index * 2 + 2]
        s.slide("t%d-command" % (index + 2), slides.chat(title, [convert(m, size) for m in pair], note=note), 16)


def closing(s, data):
    s.slide("c1-checklist", slides.checklist(), 18)
    s.slide("c2-testing", slides.testing(data["tests"], data["ruff"]), 14)
    s.slide("c3-security", slides.security(data["scan"]), 13)
    s.slide("c4-limits", slides.limits(), 16)
    s.slide("c5-end", slides.ending(), 5)


def capture(reuse_facts=False, fast=False, refresh_evidence=False):
    shutil.rmtree(OUT, ignore_errors=True)
    FRAMES.mkdir(parents=True)
    SLIDES.mkdir(parents=True)
    from radar import load_env
    load_env()
    os.environ["SSI_MCP_ACCESS_TOKEN"] = ""  # the report button must never reach SSI MCP during the demo
    cache = ROOT / "data" / "deliverables" / "demo-facts.json"
    if reuse_facts and cache.is_file():
        data = json.loads(cache.read_text(encoding="utf-8"))
        data["tests"] = tuple(data["tests"])
    else:
        data = facts.database_facts()
        data.update(facts.test_facts())
        data["scan"] = facts.secret_scan()
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    proof = evidence.collect(refresh=refresh_evidence)
    print("facts:", {k: v for k, v in data.items() if k in ("tests", "ruff", "scan")}, "| ssi:", proof["output"], flush=True)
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
        scene.slide("a1-title", slides.title(), 5)
        scene.slide("a2-problem", slides.problem(), 13)
        scene.slide("a3-architecture", slides.architecture(), 13)
        counts = "\n".join("%-42s %s" % (label, format(count, ",")) for label, count in proof["counts"])
        scene.slide("b1-ssi-api", slides.terminal(
            "SSI API → lưu dữ liệu: gọi SSI thật, đối chiếu và đếm dữ liệu đã lưu",
            [(proof["command"], proof["output"]), ("type data\\ssi-HPG.csv", "\n".join(proof["csv"])),
             ("sqlite3 data/radar-ssi.sqlite3  (đếm bản ghi)", counts)],
            "DỮ LIỆU SSI THẬT · gọi REST ngay khi quay", "real",
            "Khóa API nằm trong .env và không hiển thị. HPG 25–27/11/2026: ngoại mua, bán và ròng theo SSI securitiesSummary."), 20)
        scene.slide("b2-real-data", slides.real_data(data), 14)
        scene.slide("b3-connection", slides.connection_log(data), 12)
        scene.slide("b4-tick-rule", slides.tick_rule(facts.tick_rule_example()), 16)
        scene.b.goto(DASH_URL + "/", wait=1.5)
        scene.b.wait_for("document.querySelector('#sample-note') && !document.querySelector('#sample-note').hidden", 40)
        scene.wait(2.5)
        show_dashboard(scene)
        show_error(scene, stop_server)
        scene.live_stop()
        telegram_slides(scene)
        closing(scene, data)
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
    parser.add_argument("--reuse-facts", action="store_true", help="skip re-running tests/scans; reuse the last results")
    parser.add_argument("--refresh-evidence", action="store_true", help="call SSI again for the REST evidence")
    args = parser.parse_args()
    if not args.record_only:
        capture(args.reuse_facts, args.fast, args.refresh_evidence)
    if not args.capture_only and not args.fast:
        record()
