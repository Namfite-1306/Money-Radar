# Kịch bản video trình diễn Foreign Flow Radar

Video không có thuyết minh; mỗi cảnh có nhãn và dòng chú thích ngắn trên màn hình. Nhãn xanh **DỮ LIỆU SSI THẬT** và nhãn vàng **MÔ PHỎNG** cho biết nguồn số liệu đang hiển thị. Không hiện khóa API, không đặt lệnh, không gửi Telegram.

Tạo lại video: `py -3.14 qa/demo_video/build.py` (xem đầu tệp `qa/demo_video/build.py`; quay thời gian thực khoảng 5 phút, Chrome ghi H.264 rồi `remux.py` ghi lại thành MP4 thường có thời lượng và thanh tua). Kết quả: `data/deliverables/ForeignFlowRadar-Demo.mp4` (1366×768, khoảng 4 phút 55 giây, 5,7 MB). Gửi riêng cho chính mình qua Telegram: `py -3.14 qa/demo_video/send_telegram.py <tệp>` (chỉ khi chạy lệnh này). Nếu không dùng được công cụ quay, thực hiện thủ công theo bảng dưới (mỗi cảnh một lần quay màn hình).

| # | Cảnh | Thao tác trên màn hình | Dữ liệu | Yêu cầu đề bài |
|---|---|---|---|---|
| 1 | Tiêu đề | Tên sản phẩm, môn học, dòng cảnh báo “không phải khuyến nghị đầu tư” | — | Tên sản phẩm, mục tiêu |
| 2 | Bài toán và người dùng | Vấn đề (quá nhiều mã, số liệu ngoại chỉ tổng hợp cuối ngày, cảnh báo thiếu giải thích), người dùng (nhà đầu tư cá nhân, sinh viên/nghiên cứu), giá trị | — | Vấn đề, người dùng |
| 3 | Luồng dữ liệu | SSI API → thu thập → lưu trữ → phân tích → dashboard; viền xanh = SSI thật, nhãn vàng = mô phỏng | — | Kiến trúc tối thiểu |
| 4 | Dữ liệu SSI thật | 1.520 cổ phiếu, 8 phiên cuối ngày (11/11–27/11/2026), VN-Index theo phiên, ví dụ HPG mua/bán/ròng; nêu rõ chưa có dữ liệu nội phiên thật | **Thật** | SSI API, dữ liệu thật |
| 5 | Kết nối và lỗi thật | Trích nhật ký bộ thu 13/11/2026: SSI nhận đăng ký 1.518 mã, `TimeoutError`/`URLError`, tự kết nối lại sau 2→4→… giây | **Thật** | Xử lý mất kết nối |
| 6 | Mở dashboard | Trang mở vào phiên mô phỏng có biểu ngữ vì chưa có nội phiên thật; tóm tắt áp lực; mở “kiểm tra trước phiên” | Mô phỏng | Thời điểm cập nhật, trạng thái dữ liệu |
| 7 | Bộ lọc | Chọn VN30 → HOSE → cả 3 sàn; chọn phiên 17/10 rồi 20/10 | Mô phỏng | Chọn sàn/rổ, phiên |
| 8 | Mã và danh mục | Bấm HPG xem báo cáo; mở thiết lập danh mục, nhập HPG, SSI, lưu; hàng được đánh dấu “Đang theo dõi” | Mô phỏng | Chọn mã, danh mục theo dõi |
| 9 | Tick rule | Quy tắc phân loại mua/bán chủ động, công thức áp lực/tỷ trọng/độ phủ, ví dụ tính bằng chính mã `Ticker` | Ví dụ tính | Giải thích tick rule |
| 10 | Hồ sơ cảnh báo | Mở sự kiện SSI: điều gì xảy ra, vì sao được phát hiện, phản ứng giá và nhiễu, kết quả sau sự kiện (“—” là thiếu dữ liệu), luồng rà soát có lý do | Mô phỏng | Hồ sơ cảnh báo |
| 11 | Kết quả 15 phút / cuối phiên / T+3 | Bảng theo mốc: số mẫu, thay đổi theo chiều tín hiệu, vượt đối chứng, đúng hướng, trạng thái; mở một đợt sự kiện | Mô phỏng | 15 phút/cuối phiên/T+3 |
| 12 | Thiếu dữ liệu | Chọn rõ “SSI FastConnect”: không tự thay bằng mô phỏng, nêu điều kiện còn thiếu | Thật (trống) | Trạng thái thiếu dữ liệu |
| 13 | Lỗi kết nối | Dừng máy chủ dữ liệu: giao diện báo “Lỗi tải dữ liệu”, không treo | — | Lỗi kết nối |
| 14 | Telegram (xem trước) | Nội dung trả lời `/thitruong` từ dữ liệu mô phỏng; không gửi tin nào | Mô phỏng | Không gửi Telegram thật |
| 15 | Kiểm thử | Số test, kết quả, ruff, bản sao sạch (`portable_check`) | — | Kiểm thử |
| 16 | Bảo mật | `.env` ngoài git, đã quét lịch sử git, máy chủ chỉ `127.0.0.1`, CSRF/CSP, không có chức năng đặt lệnh | — | Bảo mật |
| 17 | Hạn chế | Chưa có nội phiên thật, tick rule là ước lượng, giá chưa điều chỉnh, cỡ mẫu nhỏ, không phải khuyến nghị | — | Hạn chế trung thực |
| 18 | Kết thúc | Nhắc README, `.env.example`, `DEPLOY.md`, kiểm thử | — | — |

Lưu ý khi quay lại thủ công: dùng bản sao cơ sở dữ liệu (`qa/demo_video/serve_demo.py`) để việc lưu danh mục hoặc rà soát không làm đổi dữ liệu thật; che hoặc không mở `.env`, bảng điều khiển Telegram và trang cấu hình có khóa.
