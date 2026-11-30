# Foreign Flow Radar

<!-- impeccable:product-schema 1 -->

## Platform
web

## Stack
Python và SQLite cho dữ liệu, HTML/CSS/JavaScript cho dashboard cục bộ.

## Users
Sinh viên thực hiện đồ án và nhà đầu tư cá nhân theo dõi dòng tiền khối ngoại trên HOSE, HNX và UPCoM, có bộ lọc theo sàn hoặc rổ chỉ số SSI.

## Product Purpose
Theo dõi áp lực giao dịch của mọi cổ phiếu trên ba sàn Việt Nam, cảnh báo danh mục người dùng chọn và lập báo cáo giao dịch/doanh nghiệp từ SSI. Tách thay đổi theo giá với thay đổi BCTC; đối chiếu tin theo thời điểm nhưng không khẳng định nhân quả chỉ vì trùng thời gian. Phân tích khối ngoại và hồ sơ kiểm chứng cũ được giữ như lớp bổ sung.

## Capabilities and Constraints
Dữ liệu giá/giao dịch từ SSI FastConnect v3. Luồng áp lực toàn thị trường độc lập với bản tin khối ngoại, dùng tick rule tiền khớp, cửa sổ 5 phút theo bước 1 phút và tỷ lệ phân loại tối thiểu. BCTC chỉ lấy từ SSI MCP, cần quyền đăng nhập riêng; chưa tự OAuth/refresh. Tạm bỏ tin tức và giải thích nguyên nhân biến động. Thiếu dữ liệu thì để trống, không bịa nhận định đầu tư. Cấu hình cảnh báo/báo cáo thực hiện ở máy chủ cục bộ một chủ sở hữu; cloud đọc monitor đã xuất bản. Mô phỏng dùng chung database tạm cho theo dõi, báo cáo và kiểm chứng; không gửi Telegram. Đánh giá mặc định theo đợt sự kiện, giữ bằng chứng và ngưỡng gốc.
