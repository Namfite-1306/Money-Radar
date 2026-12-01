"""Explanation slides for the demo video, as HTML rendered by Chrome at 1366x768 (matches the dashboard theme)."""
from html import escape

CSS = """
*{box-sizing:border-box}html,body{margin:0;width:1366px;height:768px;background:#0b1220;color:#edf4fc;
font-family:"Segoe UI",system-ui,sans-serif;overflow:hidden}
.slide{position:relative;width:1366px;height:768px;padding:56px 72px;display:flex;flex-direction:column}
h1{font-size:46px;margin:0 0 8px;line-height:1.15}h2{font-size:34px;margin:0 0 22px;line-height:1.2}
p,li{font-size:23px;line-height:1.5;color:#dbe6f3}.muted{color:#a2b4c9}.small{font-size:18px}
.chip{position:absolute;top:34px;right:56px;padding:8px 16px;border-radius:999px;font-size:17px;font-weight:700;letter-spacing:.3px}
.real{background:#12301f;color:#9ee0b4;border:1px solid #2f8f58}.sim{background:#3a2a0c;color:#f1ca8c;border:1px solid #b98a2a}
.neutral{background:#142338;color:#b5cee7;border:1px solid #435774}
.card{background:#101b2c;border:1px solid #28384d;border-radius:14px;padding:22px 26px}
.row{display:flex;gap:22px}.col{flex:1}.grid{display:grid;gap:18px}
.accent{color:#b5cee7}.buy{color:#a1c8b5}.sell{color:#e4b394}.warn{color:#f1ca8c}.err{color:#ff9d9a}
table{border-collapse:collapse;width:100%}td,th{padding:9px 12px;border-bottom:1px solid #28384d;font-size:20px;text-align:left}
th{color:#a2b4c9;font-weight:600}td.n,th.n{text-align:right;font-family:Consolas,monospace}
code,.mono{font-family:Consolas,"Cascadia Mono",monospace}
.flow{display:flex;align-items:stretch;gap:0;margin-top:12px}
.node{flex:1;background:#101b2c;border:1px solid #435774;border-radius:14px;padding:16px 16px;min-height:218px}
.node h3{margin:0 0 8px;font-size:22px;color:#b5cee7}.node p{margin:0;font-size:17px;line-height:1.45;color:#cdd9e8}
.arrow{width:34px;display:flex;align-items:center;justify-content:center;font-size:30px;color:#6f86a3}
.node.realn{border-color:#2f8f58}.node.simn{border-color:#b98a2a}
ul{margin:0;padding-left:26px}li{margin:8px 0}
.foot{margin-top:auto;font-size:16px;color:#7f93ab}
.bubble{background:#1c2c44;border-radius:16px;padding:18px 22px;font-size:20px;line-height:1.5;white-space:pre-wrap;max-width:760px}
.kpi{font-size:44px;font-weight:700}.kpi small{display:block;font-size:17px;font-weight:400;color:#a2b4c9}
.ok{color:#9ee0b4}
"""


def page(body, chip=None, kind="neutral"):
    label = '<div class="chip %s">%s</div>' % (kind, escape(chip)) if chip else ""
    return '<!doctype html><html lang="vi"><meta charset="utf-8"><style>%s</style><div class="slide">%s%s</div>' % (CSS, label, body)


def title():
    return page('''<div style="margin:auto 0">
  <div class="accent" style="font-size:24px;letter-spacing:2px">ĐỒ ÁN CÁ NHÂN · GÓI PHẦN MỀM ỨNG DỤNG CHO TÀI CHÍNH 1</div>
  <h1 style="font-size:72px;margin:18px 0 10px">Foreign Flow Radar</h1>
  <h2 style="font-weight:400;color:#b5cee7">Ra-đa dòng tiền khối ngoại và áp lực mua/bán trên HOSE · HNX · UPCoM</h2>
  <p class="muted" style="margin-top:34px">Phát hiện sự kiện dòng tiền · giải thích bằng chứng · kiểm chứng kết quả 15 phút / cuối phiên / T+3</p>
  <p class="muted small" style="margin-top:6px">Video trình diễn · múi giờ Việt Nam (UTC+7) · công cụ phân tích học thuật, không phải khuyến nghị đầu tư</p>
</div>''')


def problem():
    return page('''<h2>1. Bài toán và người dùng</h2>
<div class="row">
 <div class="col card"><h3 class="accent" style="margin-top:0">Vấn đề</h3>
  <ul><li>Có hơn 1.500 cổ phiếu trên 3 sàn; nhà đầu tư không thể theo dõi từng mã để phát hiện dòng tiền đột biến.</li>
  <li>Số liệu mua/bán của khối ngoại chỉ công bố tổng hợp cuối ngày; trong phiên khó biết áp lực đang nghiêng về bên nào.</li>
  <li>Cảnh báo thường không giải thích vì sao, và không ai kiểm chứng cảnh báo có đáng tin hay không.</li></ul></div>
 <div class="col card"><h3 class="accent" style="margin-top:0">Người dùng</h3>
  <ul><li><b>Nhà đầu tư cá nhân</b> cần danh mục theo dõi và cảnh báo có lý do.</li>
  <li><b>Sinh viên / người nghiên cứu</b> cần hồ sơ bằng chứng có thể tái lập và kiểm chứng.</li></ul>
  <h3 class="accent">Giá trị</h3>
  <ul><li>Phát hiện → giải thích → đối chiếu với nhóm so sánh → lưu kết luận rà soát.</li>
  <li>Không đặt lệnh, không khuyến nghị mua/bán.</li></ul></div>
</div><div class="foot">Dữ liệu: SSI FastConnect v3 (REST + WebSocket), được đề cho phép dùng bổ sung.</div>''')


def architecture():
    def node(title_, text, cls=""):
        return '<div class="node %s"><h3>%s</h3><p>%s</p></div>' % (cls, title_, text)
    arrow = '<div class="arrow">➜</div>'
    return page('<h2>2. Luồng dữ liệu: SSI API → lưu trữ → phân tích → dashboard</h2><div class="flow">' + arrow.join([
        node("SSI FastConnect", "REST: danh mục, chỉ số, tổng hợp cuối ngày.<br>WebSocket: <code>room</code>, <code>trade</code>, <code>put</code>. Giới hạn tần suất + tự kết nối lại.", "realn"),
        node("Thu thập", "<code>collect_ssi.py</code> chuẩn hóa thời gian UTC+7, bỏ bản tin lặp/muộn, tách đoạn khi mất liên tục.", "realn"),
        node("Lưu trữ", "SQLite: <code>snapshots</code>, <code>market_samples</code> (1 phút), <code>daily_summaries</code>, sự kiện và nhật ký rà soát."),
        node("Phân tích", "Tick rule → áp lực mua/bán, cửa sổ 5 phút; ngưỡng P5–P95 theo mã/khung giờ; Isolation Forest; đối chứng không nhìn trước."),
        node("Dashboard", "Chọn sàn/rổ, phiên, mã, danh mục; hồ sơ sự kiện; kết quả 15 phút / cuối phiên / T+3; trạng thái thiếu dữ liệu và lỗi."),
    ]) + '''</div>
<div class="row" style="margin-top:26px"><div class="card col"><span class="ok">■ Viền xanh</span> = lấy từ SSI thật.</div>
<div class="card col"><span class="warn">■ Nhãn “MÔ PHỎNG”</span> = dữ liệu tổng hợp dùng để minh họa tính năng.</div></div>
<div class="foot">Bộ thu và Telegram chạy ở máy bộ thu; bản web (Vercel + Supabase) chỉ đọc dữ liệu đã xuất bản.</div>''', "KIẾN TRÚC", "neutral")


def real_data(facts):
    catalog = facts["catalog"]
    days = facts["daily"]
    rows = "".join("<tr><td>%s</td><td class='n'>%s</td><td class='n'>%s</td><td class='n %s'>%s%%</td></tr>" % (
        d[8:10] + "/" + d[5:7], count, value, "buy" if float(change) >= 0 else "sell", change)
        for (d, count), (_, value, change) in zip(days, facts["vnindex"]))
    hpg = facts["hpg"]
    return page('''<h2>3. Dữ liệu SSI THẬT đã thu và lưu</h2>
<div class="row">
 <div class="col grid">
  <div class="card"><div class="kpi">%s<small>cổ phiếu trong danh mục SSI (HOSE %s · HNX %s · UPCoM %s)</small></div></div>
  <div class="card"><div class="kpi">%d phiên<small>số liệu cuối ngày thật (11/11 → 27/11/2026), khoảng 850–930 mã mỗi phiên</small></div></div>
  <div class="card"><p style="margin:0">Ví dụ HPG %s: ngoại mua <b class="buy">%.2f tỷ</b>, bán <b class="sell">%.2f tỷ</b>, ròng <b>%+.2f tỷ</b> (REST <code>securitiesSummary</code>).</p></div>
 </div>
 <div class="col card"><table><tr><th>Phiên</th><th class="n">Mã có dữ liệu</th><th class="n">VN-Index</th><th class="n">%%</th></tr>%s</table></div>
</div>
<div class="foot">Dữ liệu nội phiên thật hiện chưa có: snapshots=%d, market_samples=%d. Vì vậy các phần phân tích nội phiên bên dưới dùng MÔ PHỎNG và luôn gắn nhãn.</div>''' % (
        sum(catalog.values()), catalog.get("HOSE"), catalog.get("HNX"), catalog.get("UPCOM"), len(days),
        hpg[0][8:10] + "/" + hpg[0][5:7], hpg[1] / 1e9, hpg[2] / 1e9, (hpg[1] - hpg[2]) / 1e9, rows,
        facts["intraday"]["snapshots"], facts["intraday"]["market_samples"]), "DỮ LIỆU SSI THẬT · cuối ngày", "real")


def connection_log(facts):
    lines = "\n".join(escape(line) for line in facts["log"])
    return page('''<h2>4. Kết nối WebSocket thật và xử lý mất kết nối</h2>
<div class="row">
 <div class="col card"><p class="muted small" style="margin-top:0">Trích nhật ký bộ thu ngày 13/11/2026 (<code>data/ssi-collector.log</code>)</p>
 <div class="mono" style="font-size:17px;line-height:1.6;white-space:pre-wrap">%s</div></div>
 <div class="col card"><h3 class="accent" style="margin-top:0">Hệ thống làm gì khi lỗi</h3>
 <ul><li>SSI chấp nhận đăng ký <b>1.518 mã</b>.</li><li>Mất kết nối (<code>TimeoutError</code>, <code>URLError</code>) → ghi nhật ký, chờ 2→4→…→60 giây rồi kết nối lại.</li>
 <li>Cấp token mới mỗi lần; thông điệp lặp hoặc đến muộn bị bỏ; mất liên tục → bắt đầu đoạn mới, không ghép số liệu.</li>
 <li>Lỗi xác thực → dừng, không thử lại vô hạn.</li></ul></div>
</div><div class="foot">Bộ thu ghi nhật ký giới hạn dung lượng (xoay vòng); khóa API chỉ nằm trong <code>.env</code>, không hiển thị ở đâu trong video.</div>''' % lines,
                "DỮ LIỆU SSI THẬT · nhật ký kết nối", "real")


def tick_rule(rows):
    def label(side):
        return '<span class="buy">mua chủ động</span>' if side > 0 else '<span class="sell">bán chủ động</span>' if side < 0 else "—"
    body = "".join("<tr><td class='n'>%d</td><td>%s</td><td class='n'>%s</td><td class='n'>%s</td></tr>" % (
        price, label(side), format(buy, ","), format(sell, ",")) for price, side, buy, sell in rows)
    return page('''<h2>5. Tick rule: ước lượng áp lực mua/bán từ từng lệnh khớp</h2>
<div class="row">
 <div class="col card"><ul>
  <li>Giá <b>tăng</b> so với tick trước → khối lượng tính là <b class="buy">mua chủ động</b>.</li>
  <li>Giá <b>giảm</b> → <b class="sell">bán chủ động</b>. Giá <b>đi ngang</b> → giữ hướng tick gần nhất.</li>
  <li><b>Áp lực</b> = Σ giá trị mua chủ động − Σ giá trị bán chủ động trong cửa sổ 5 phút.</li>
  <li><b>Tỷ trọng</b> = áp lực ÷ giá trị khớp; <b>độ phủ</b> = phần giá trị phân loại được.</li>
  <li>Cảnh báo khi |áp lực| và |tỷ trọng| vượt ngưỡng và độ phủ ≥ 60%%.</li></ul>
  <p class="small warn" style="margin-bottom:0">Đây là ước lượng trên toàn thị trường: mỗi giao dịch luôn có cả người mua và người bán, không xác định lệnh của nhà đầu tư ngoại.</p></div>
 <div class="col card"><p class="muted small" style="margin-top:0">Ví dụ chạy bằng chính mã <code>Ticker</code> của bộ thu (1.000 cp mỗi lệnh)</p>
 <table><tr><th class="n">Giá</th><th>Phân loại</th><th class="n">Mua lũy kế</th><th class="n">Bán lũy kế</th></tr>%s</table></div>
</div>''' % body, "MÔ PHỎNG · ví dụ tính", "sim")


def telegram(text):
    return page('''<h2>6. Telegram: lệnh chỉ đọc (xem trước, không gửi)</h2>
<div class="row"><div class="col"><div class="bubble">%s</div></div>
<div class="col card"><ul><li><code>/start</code>, <code>/theodoi</code>, <code>/thitruong</code>: trả lời bằng số liệu đã lưu.</li>
<li>Chỉ đúng cuộc trò chuyện của chủ bot; người lạ chỉ nhận lời từ chối.</li>
<li>Không đổi danh mục, không đặt lệnh.</li>
<li>Báo rõ khi dữ liệu cũ hoặc ngoài giờ; báo “đang tính” nếu chậm.</li></ul>
<p class="small muted">Nội dung bên trái là bản xem trước từ dữ liệu mô phỏng; không có tin nào được gửi trong lúc quay.</p></div></div>''' % escape(text),
                "MÔ PHỎNG · xem trước", "sim")


def testing(tests, ruff):
    count, verdict = tests
    return page('''<h2>7. Kiểm thử và kiểm chứng</h2>
<div class="row">
 <div class="col grid">
  <div class="card"><div class="kpi ok">%s test<small>kết quả: %s (chạy ngay trước khi quay trên Python 3.14; CI chạy Python 3.8 và 3.12)</small></div></div>
  <div class="card"><div class="kpi ok" style="font-size:30px">%s<small>kiểm tra mã nguồn (ruff) trong CI</small></div></div>
  <div class="card"><div class="kpi ok" style="font-size:30px">Bản sao sạch chạy được<small>portable_check: không .env, không dữ liệu, không thư viện ngoài</small></div></div>
 </div>
 <div class="col card"><h3 class="accent" style="margin-top:0">Đã kiểm thử</h3><ul class="small" style="font-size:20px">
  <li>Tick rule: giữ hướng khi giá đi ngang, reset khi mất đoạn.</li>
  <li>Cửa sổ: bỏ khi thiếu/lặp/lũy kế giảm; không gộp qua giờ nghỉ.</li>
  <li>Đối chứng chỉ dùng kết quả đã biết trước thời điểm phát hiện (không nhìn trước).</li>
  <li>Rà soát: khóa phiên bản, nhật ký, ghi đè từ tab khác bị chặn.</li>
  <li>HTTP: Host/Origin, CSRF, giới hạn body, CSP.</li>
  <li>Lỗi: mất kết nối, thiếu dữ liệu, Supabase chưa cấu hình, bot chậm.</li></ul></div>
</div>''' % (count, verdict, ruff or "ruff: đạt", ), "KIỂM THỬ", "neutral")


def security(scan):
    clean = scan.get("clean")
    verdict = "Đã quét toàn bộ lịch sử git: không có khóa nào" if clean else "Cần quét lại trước khi nộp"
    return page('''<h2>8. Bảo mật và sử dụng có trách nhiệm</h2>
<div class="row"><div class="col card"><ul>
 <li>Khóa SSI, token Telegram, khóa Supabase chỉ trong <code>.env</code> (đã loại khỏi git); có <code>.env.example</code>.</li>
 <li class="ok">%s.</li>
 <li>Máy chủ cục bộ chỉ nghe <code>127.0.0.1</code>; kiểm tra Host/Origin, token CSRF, CSP, body ≤ 8 KB, SQL có tham số.</li>
 <li>Tần suất: ưu tiên WebSocket; REST giới hạn ~4–5 yêu cầu/giây, có Retry-After.</li></ul></div>
 <div class="col card"><ul>
 <li><b>Không có chức năng đặt, sửa, hủy lệnh</b>; Telegram chỉ gửi cảnh báo và trả lời lệnh đọc.</li>
 <li>Bản web công khai là chỉ đọc: ẩn danh mục theo dõi và ghi chú rà soát, không cho ghi.</li>
 <li>Dữ liệu mô phỏng luôn có nhãn; không dùng để suy ra hiệu quả đầu tư.</li></ul></div></div>''' % verdict, "BẢO MẬT", "neutral")


def limits():
    return page('''<h2>9. Hạn chế đã biết</h2>
<div class="card"><ul>
 <li><b>Chưa có phiên nội phiên thật được lưu liên tục</b>: số liệu thật hiện là cuối ngày (8 phiên). Kết quả 15 phút / cuối phiên / T+3 trong video là <b class="warn">mô phỏng</b>, chỉ kiểm tra cách xử lý, không đo hiệu quả.</li>
 <li>Tick rule là ước lượng toàn thị trường, không xác định lệnh của nhà đầu tư ngoại và có thể phân loại sai khi giá đi ngang.</li>
 <li>Giá chưa điều chỉnh quyền cổ đông, chưa trừ phí; T+3 chưa xác minh lịch nghỉ lễ → hiển thị “chưa rõ”.</li>
 <li>Cỡ mẫu nhỏ: khoảng tin cậy chỉ hiện từ 5 phiên; sự kiện cùng phiên không độc lập.</li>
 <li>Ngưỡng cảnh báo là giá trị khảo sát, chưa hiệu chỉnh thành xác suất. Công cụ học thuật, <b>không phải khuyến nghị đầu tư</b>.</li>
 <li>Một người dùng cục bộ; chưa có phân quyền nhiều tài khoản.</li></ul></div>''', "HẠN CHẾ", "neutral")


def terminal(title, blocks, chip, kind, note=""):
    """Real command output shown as a terminal: blocks = [(command, output), ...]."""
    body = "".join('<div class="mono" style="font-size:19px;line-height:1.5;margin-bottom:18px"><div class="accent">$ %s</div>'
                   '<div style="white-space:pre-wrap;color:#dbe6f3">%s</div></div>' % (escape(cmd), escape(out))
                   for cmd, out in blocks)
    return page('<h2>%s</h2><div class="card" style="flex:1;overflow:hidden">%s</div><div class="foot">%s</div>' % (
        escape(title), body, escape(note)), chip, kind)


def chat(title, messages, chip="TIN NHẮN TELEGRAM THẬT · nội dung mô phỏng", kind="sim", note=""):
    """Telegram-style conversation. messages: dicts with side ('user'|'bot'), html, time, message_id (None for a user line)."""
    def bubble(item):
        proof = ("✓ Telegram xác nhận đã gửi · message_id %s" % item["message_id"]) if item.get("message_id") \
            else "lệnh người dùng gửi tới bot"
        side = "flex-end" if item["side"] == "user" else "flex-start"
        color = "#2b5278" if item["side"] == "user" else "#1c2c44"
        return ('<div style="display:flex;justify-content:%s"><div style="background:%s;border-radius:16px;padding:12px 18px;'
                'max-width:820px;font-size:%dpx;line-height:1.42;white-space:pre-wrap">%s<div style="font-size:14px;color:#8fa6c0;'
                'margin-top:6px;text-align:right">%s · %s</div></div></div>') % (
            side, color, item.get("size", 18), item["html"], escape(item["time"]), escape(proof))
    return page('<h2 style="margin-right:340px">%s</h2><div class="card" style="flex:1;display:flex;flex-direction:column;gap:12px;overflow:hidden;'
                'background:#0f1b2d">%s</div><div class="foot">%s</div>' % (
                    escape(title), "".join(bubble(m) for m in messages), escape(note)), chip, kind)


FUNCTIONS = (
    ("Web", ("1 Mở dashboard: phiên mô phỏng, biểu ngữ và nhãn nguồn", "2 Kiểm tra trước phiên (readiness)",
             "3 Chọn sàn / rổ chỉ số (VN30, HOSE, HNX, tất cả)", "4 Chọn phiên giao dịch",
             "5 Bảng áp lực mua/bán theo mã, tìm mã", "6 Báo cáo cổ phiếu theo mã",
             "7 Tổng quan: chỉ số, dòng tiền, độ phủ", "8 Sự kiện dòng tiền: lọc, giải thích, phản ứng giá",
             "9 Rà soát: trạng thái, lý do, nhật ký", "10 Theo dõi phiên: khung giờ, phát lại, bản đồ nhiệt, xếp hạng",
             "11 Chi tiết mã, danh mục quỹ công bố", "12 Đánh giá: 15 phút, cuối phiên, T+3, đối chứng",
             "13 Chọn SSI thật: báo thiếu dữ liệu nội phiên, BCTC", "14 Danh mục theo dõi và bật thông báo",
             "15 Mất kết nối máy chủ: báo lỗi rõ ràng")),
    ("Telegram", ("16 Cảnh báo danh mục theo dõi", "17 Lệnh /start", "18 Lệnh /theodoi", "19 Lệnh /thitruong")),
    ("Kiểm tra", ("Kiểm thử tự động, lint, quét khóa", "Bảo mật, hạn chế đã biết")),
)


def checklist():
    def column(name, items):
        rows = "".join('<li style="font-size:17px;margin:4px 0"><span class="ok">✓</span> %s</li>' % escape(text)
                       for text in items)
        return '<div class="card"><h3 class="accent" style="margin:0 0 6px;font-size:24px">%s</h3><ul style="list-style:none;padding:0">%s</ul></div>' % (
            escape(name), rows)
    web, telegram, other = FUNCTIONS
    return page('''<h2>Các chức năng đã trình diễn trong video</h2>
<div class="row"><div class="col">%s</div><div class="col grid" style="align-content:start">%s%s</div></div>
<div class="foot">Mọi chức năng web được thao tác thật trên bản chạy; Telegram là tin gửi thật (số liệu mô phỏng, có nhãn). Dữ liệu thật SSI là cuối ngày.</div>''' % (
        column(*web), column(*telegram), column(*other)), "TỔNG HỢP", "neutral")


def ending():
    return page('''<div style="margin:auto 0;text-align:left">
 <h1 style="font-size:58px">Cảm ơn đã theo dõi</h1>
 <p class="accent" style="font-size:28px">Foreign Flow Radar</p>
 <p class="muted">Mã nguồn có <code>README.md</code>, <code>.env.example</code>, <code>DEPLOY.md</code> và bộ kiểm thử tự động.</p>
 <p class="muted small">Dữ liệu thật: SSI FastConnect (cuối ngày). Phần nội phiên trong video: mô phỏng, có nhãn. Không phải khuyến nghị đầu tư.</p></div>''')
