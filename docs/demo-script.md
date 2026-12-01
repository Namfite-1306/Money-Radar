# Kịch bản video trình diễn Foreign Flow Radar

Video (khoảng 3 phút, không thuyết minh) quay **thao tác thật trên web**, không có slide giới thiệu; giảng viên không cần chạy mã nguồn. **Phần 1 (khoảng 55 giây) dùng dữ liệu SSI thật cuối ngày** (phiên 30/11/2026, 1.517 mã; các màn nội phiên trống và nêu rõ điều kiện thiếu vì SSI không phát tick nội phiên khi quay), **phần 2 dùng dữ liệu MÔ PHỎNG** có nhãn vàng để minh họa phân tích nội phiên. Mỗi bước có một câu phụ đề ngắn ở giữa phía dưới màn hình; con trỏ là vòng tròn xanh. Nhãn vàng **MÔ PHỎNG** và nhãn xanh **DỮ LIỆU SSI THẬT** ở trên cùng cho biết nguồn số liệu.

Tạo lại video: `py -3.14 qa/demo_video/build.py` (xem đầu tệp; cần Chrome, không cần công cụ video khác; thêm `--no-telegram` để bỏ cảnh Telegram cuối). Tin Telegram được gửi thật **một lần** bằng `py -3.14 qa/demo_video/telegram_demo.py` (nội dung mô phỏng, có nhãn DEMO); video chỉ hiển thị lại các tin đó, không gửi lại.

| Thứ tự | Thao tác trên web | Dữ liệu |
|---|---|---|
| 1 | Mở dashboard: tự hiện phiên mô phỏng có biểu ngữ; tóm tắt áp lực; kiểm tra trước phiên | Mô phỏng |
| 2 | Chọn sàn/rổ chỉ số (VN30, HOSE, HNX trống, cả 3 sàn); chọn phiên giao dịch | Mô phỏng |
| 3 | Bảng áp lực mua/bán theo mã, tìm mã; báo cáo cổ phiếu | Mô phỏng |
| 4 | Tổng quan: chỉ số, dòng tiền, độ phủ; 10 mã mua/bán ròng lớn nhất | Mô phỏng |
| 5 | Sự kiện dòng tiền: lọc, giải thích, phản ứng giá; rà soát (Đang rà soát → Đã kiểm chứng), lịch sử, đồ thị | Mô phỏng |
| 6 | Theo dõi phiên: khung giờ, mốc, phát lại, bản đồ nhiệt (kể cả CVD), xếp hạng, chi tiết mã, danh mục mã, phương pháp, xuất CSV/báo cáo | Mô phỏng |
| 7 | Chi tiết mã và danh mục quỹ công bố | Mô phỏng |
| 8 | Đánh giá cảnh báo: 15 phút, cuối phiên, T+3 so với đối chứng; đổi đơn vị mẫu; mở hồ sơ một đợt sự kiện; loại ngày ETF | Mô phỏng |
| 9 | Chọn rõ SSI FastConnect: dữ liệu thật cuối ngày, thiếu nội phiên được nêu rõ; “Lấy BCTC” báo điều kiện còn thiếu | Thật |
| 10 | Danh mục theo dõi và thông báo: nhập mã, ngưỡng, bật thông báo khẩn, lưu | Thật (bản sao CSDL) |
| 11 | Mất kết nối máy chủ: giao diện báo “Lỗi tải dữ liệu”, không treo | — |
| 12 | Telegram: cảnh báo danh mục và lệnh `/thitruong` (tin gửi thật kèm `message_id`) | Mô phỏng (nhãn DEMO) |

Lưu ý khi quay lại thủ công: dùng bản sao cơ sở dữ liệu (`qa/demo_video/serve_demo.py`) để việc lưu danh mục hoặc rà soát không làm đổi dữ liệu thật; che hoặc không mở tệp `.env`; không bấm bất kỳ chức năng nào gửi tin Telegram trong lúc quay.
