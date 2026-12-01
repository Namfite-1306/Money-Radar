# Ra-đa dòng tiền khối ngoại

Phạm vi đồ án: theo xác nhận của sinh viên ngày 29/11/2026, giảng viên đã chấp thuận sử dụng SSI API thay NEO API. Đánh giá bản này theo ngoại lệ đó; dữ liệu thị trường vẫn chỉ lấy từ SSI.

Radar theo dõi áp lực mua/bán cổ phiếu trên HOSE, HNX và UPCoM, cảnh báo danh mục được chọn và đối chiếu dữ liệu doanh nghiệp từ SSI. Phần khối ngoại và các hồ sơ kiểm chứng cũ vẫn được giữ như lớp phân tích bổ sung.

## Chức năng cốt lõi mới: theo dõi cổ phiếu

Màn hình đầu tiên là **Theo dõi cổ phiếu**. Chọn danh mục, ngưỡng áp lực (tỷ VND), tỷ trọng và bật cảnh báo, rồi lưu vào máy chủ. Danh mục này độc lập với danh mục lọc biểu đồ khối ngoại cũ trong localStorage. Mặc định chưa có mã và chưa bật gửi để không gửi thông báo ngoài ý muốn. Một máy chủ cục bộ dùng chung một cấu hình chủ sở hữu; chưa phải tài khoản riêng cho nhiều người dùng.

`collect_ssi.py` vẫn đăng ký toàn bộ cổ phiếu SSI khi `RADAR_SYMBOLS=ALL`. Các tick giao dịch được lưu thêm vào `market_samples` ở mốc một phút, không cần nhận được room/mua bán ngoại. Cửa sổ áp lực mới dài 5 phút và tiến từng phút, không qua giờ nghỉ. Dùng tiền khớp tại đúng giá từng tick: giá tăng gán phía mua, giá giảm gán phía bán, giá ngang giữ hướng tick đã biết; tick chưa có hướng để chưa phân loại. Một bên không được hiểu là chủ thể nước ngoài hay trong nước.

Áp lực = tiền khớp được gán mua − tiền khớp được gán bán. Đây là proxy tick rule, **không phải dòng tiền ròng chảy vào doanh nghiệp**: mỗi giao dịch luôn có người mua và người bán. Cảnh báo mặc định cần |áp lực| ≥ 1 tỷ VND, |áp lực|/GTGD ≥ 20% và ít nhất 60% GTGD phân loại được. Luồng mất đoạn, bộ đếm giảm hoặc mẫu giá quá cũ bị loại. Mô phỏng cũ dùng mốc 15 phút, ghi rõ khác biệt và không gửi Telegram.

Telegram mặc định dùng luồng thị trường mới, chỉ gửi mã đã lưu và bật trong `monitor_preferences`; kiểm tra mỗi 45 giây, chỉ cửa sổ mới kết thúc trong 5 phút và lưu chống gửi lặp cùng cửa sổ ở `market_notifications`. Đây là thông báo sau cửa sổ, không phải từng tick tức thời. Mở dashboard không tự chạy bộ thu. Hàm `dispatch_foreign` được giữ cho luồng cũ và chỉ chạy khi `TELEGRAM_FOREIGN_ALERTS=1`. Ngưỡng Telegram cũ trong `.env` chỉ áp dụng hàm ngoại cũ.
Mỗi mã không lặp cảnh báo cùng chiều trong 15 phút (`MONITOR_COOLDOWN` trong [config.py](config.py)) vì cửa sổ 5 phút trượt từng phút. Một cửa sổ mới hơn đảo chiều và vẫn vượt ngưỡng được thông báo ngay; không phát lại cửa sổ cũ như một lần đảo chiều. Bản tin dòng tiền ngoại mạnh/phân kỳ cũ (`dispatch_foreign`) vẫn tắt mặc định; đặt `TELEGRAM_FOREIGN_ALERTS=1` để bật lại cùng ngưỡng `TELEGRAM_*` trong `.env`. Mọi tin kèm liên kết dashboard khi có `RADAR_PUBLIC_URL`.

Báo cáo cổ phiếu (`/api/stock-report`) chỉ đọc mẫu của đúng mã được hỏi qua `app.stock_monitor`, không dựng lại dashboard và không ghi gì vào cơ sở dữ liệu.

**Lệnh Telegram.** Bot chỉ trả lời khi có một tiến trình đang nhận tin của nó: hoặc `collect_ssi.py` (tự có sẵn), hoặc chạy riêng `python telegram_bot.py --run` (không cần khóa SSI hay bộ thu; `scripts/install-tasks.ps1` đăng ký tác vụ `ForeignFlowRadar-Bot` tự chạy khi đăng nhập). Chỉ một tiến trình được nhận tin cùng lúc (Telegram từ chối hai); nếu hai tiến trình cùng chạy thì tiến trình sau tự nhường. Kiểm tra bot có sống không: `python telegram_bot.py --status` (nhịp tim của tiến trình và số tin đang chờ trên Telegram; chờ > 0 mà không ai trả lời nghĩa là chưa có tiến trình nào chạy). Menu lệnh được đăng ký tự động, hoặc `python telegram_bot.py --register`. Ba lệnh:

| Lệnh | Trả lời |
|---|---|
| `/start` | Giới thiệu, danh sách lệnh, bảng màu, trạng thái thông báo tự động |
| `/theodoi` | Các mã trong danh mục theo dõi, sắp theo áp lực lớn nhất; `/theodoi HPG` xem chi tiết một mã |
| `/thitruong` | Các mã có dòng tiền biến động toàn thị trường: nhóm áp lực mua và áp lực bán nổi bật |

Telegram không đổi được màu chữ, nên màu nằm ở biểu tượng: 🟢 áp lực mua, 🔴 áp lực bán, 🟡 cân bằng, thanh 🟩🟥 theo tỷ trọng, ⭐ mã trong danh mục, 🔥 vượt ngưỡng cảnh báo, kèm chữ đậm và số in đơn cách. Mọi tin nhắn đều được trả lời: lệnh lạ hoặc văn bản thường nhận hướng dẫn, ảnh/nhãn dán nhận lời giải thích, lỗi nhận thông báo lỗi. Nếu xử lý quá 2,5 giây bot gửi "⏳ đang tính", quá 40 giây thì báo "⚠️ xử lý quá lâu". Tin gửi lúc bot đang tắt vẫn được trả lời sau, kèm ghi chú giờ gửi. Người lạ (khác `TELEGRAM_CHAT_ID`, phải là số) chỉ nhận một lời từ chối mỗi 10 phút kèm chat ID của họ, không có dữ liệu thị trường; trong nhóm bot chỉ trả lời lệnh, không trả lời trò chuyện. Bot chỉ đọc (không đổi danh mục, không gửi cảnh báo) và ghi rõ khi dữ liệu cũ hoặc ngoài giờ giao dịch. Xem trước nội dung không gửi gì: `python telegram_bot.py --preview thitruong`. Danh mục của `/theodoi` là danh mục đã lưu ở dashboard cục bộ; ngưỡng liệt kê của `/thitruong` nằm trong `config.py` (`MARKET_VIEW_*`).

**Trang web luôn có phiên để xem.** Trang mở vào phiên mới nhất có dữ liệu nội phiên, không phải ngày chỉ có số liệu cuối ngày. Nếu chưa lưu hoặc chưa đọc được dữ liệu SSI (ví dụ bản Vercel chưa xuất bản, hoặc chưa cấu hình Supabase), trang tự hiện một phiên MÔ PHỎNG có biểu ngữ 🧪 và tiếp tục hỏi dữ liệu thật để tự chuyển khi có. Phiên mô phỏng của bản cloud nằm trong `cloud/demo_session.json.gz`, tạo bằng `python build_demo_payload.py` (chỉ dùng dữ liệu tổng hợp, không chứa dữ liệu cục bộ); chạy lại và commit khi cấu trúc dữ liệu của dashboard đổi.

Dọn dữ liệu: `retention.py` chạy mỗi giờ ngoài giờ giao dịch, giữ `market_samples` 14 ngày lịch, cửa sổ tổng hợp `market_windows` 100 ngày (đủ cho đường cơ sở 60 phiên, khoảng 85 ngày lịch), khung trade/room/quote 14 ngày và khung thỏa thuận (`put`) 120 ngày (xem `KEEP_*` trong `config.py`). Trước khi xóa mẫu hết hạn, chương trình lưu các cửa sổ hợp lệ. Bằng chứng cảnh báo và kết quả đã tính không bị tác vụ dọn dữ liệu xóa. Tệp SQLite không tự co lại sau khi xóa; chạy `VACUUM` khi bộ thu đã dừng nếu cần thu hồi dung lượng.

Monitor đọc tối đa 20 phút quan sát gần nhất của ngày đang chọn để xử lý theo chu kỳ. Mốc tham chiếu lấy độc lập từ tối đa 60 phiên trước của `market_windows`, cùng sàn/mã/mốc giờ; cần ít nhất 20 quan sát để tính thanh khoản tương đối. Không dùng phiên đang xem hoặc phiên tương lai làm nền. Kho cũ chưa tổng hợp có nhánh đọc mẫu lịch sử làm dự phòng, không ghi dữ liệu từ GET. Bảng hiển thị 100 mã có áp lực lớn nhất phù hợp tìm kiếm; có thể tìm bất kỳ mã nào có cửa sổ hợp lệ. Những mã không giao dịch hoặc thiếu chuỗi hợp lệ không bị biểu diễn thành áp lực bằng 0.

### Hồ sơ và kiểm chứng áp lực toàn thị trường

`market_events.py` lưu riêng luồng mới, phiên bản `market-pressure-2`. Bộ thu cập nhật lịch sử và hồ sơ mỗi 45 giây, độc lập với dashboard và bật/tắt Telegram. Trước khi gửi Telegram cũng lưu bằng chứng của các cửa sổ được gửi. Mỗi hồ sơ đóng băng mã/sàn/giờ, áp lực, giá, độ phủ, ngưỡng, phiên bản và thời điểm phát hiện; phát lại không tạo trùng. Cửa sổ phát hiện muộn hơn 5 phút được đánh dấu hồi cứu, không coi là cảnh báo đã gửi trực tiếp.

Đánh giá phản ứng giá sau 15 phút, cuối phiên và T+3 có trạng thái `pending`, `ready`, `missing_price`, `calendar_unknown`, `not_applicable` (ngoài khung giao dịch phù hợp). Đối chứng cùng mã/mốc ở các phiên trước, không vượt bộ ngưỡng đã đóng băng và đủ độ phủ; chỉ dùng kết quả đã đến hạn trước mốc tín hiệu. Báo cáo có số mẫu, lợi suất theo chiều tín hiệu và phần vượt đối chứng; khoảng tin cậy lấy mẫu lại theo phiên từ 5 ngày có kết quả. Các cửa sổ chồng lấn không phải giao dịch độc lập; giá chưa điều chỉnh và chưa trừ phí. Đây không phải lợi nhuận chiến lược. Kết quả `ready` được lưu lại, không mất khi dọn mẫu gốc.

Chạy offline: `python market_events.py --rebuild --json data/market-evaluation.json`. Lệnh chỉ dùng SSI đã lưu, không gọi mạng/Telegram. Xem API cục bộ `GET /api/market-evaluation` (lọc tùy chọn `day=YYYY-MM-DD`, `board=HOSE|HNX|UPCOM`, `symbol=HPG`). API chỉ đọc hồ sơ, không tự phát hiện hoặc gửi tin. Các chức năng xuất bản cloud cũ chưa xuất bản bảng hồ sơ thị trường mới.

`trading_calendar.py` phân biệt phiên mở, ngày nghỉ có nguồn và ngày chưa xác định. Dữ liệu SSI thực sự quan sát được xác nhận phiên mở; cuối tuần là ngày nghỉ mặc định. Ngày làm việc vắng dữ liệu không tự thành ngày nghỉ. Lịch bổ sung có nguồn nằm ở `trading_sessions`; mâu thuẫn với giao dịch SSI được coi là chưa xác định. Không có lịch đủ tin cậy thì T+3 để trống, kể cả luồng khối ngoại cũ. Không giả định ngày 24/11/2026 nghỉ giao dịch chỉ vì SSI thiếu dữ liệu.

**Báo cáo giao dịch và tài chính:** đối chiếu áp lực tick rule, giá và độ phủ với BCTC SSI đã lưu. Tạm gỡ tin tức, nghiên cứu khuyến nghị và giải thích nguyên nhân biến động. Thiếu số liệu hoặc chưa xác minh đơn vị, nhãn kỳ và ngày công bố thì để trống; chưa đưa ra khuyến nghị mua/bán.

FastConnect v3 cung cấp giá/giao dịch trong ứng dụng. Nút Lấy BCTC từ SSI MCP chỉ cho phép 3 tool tài chính: financial ratios, income summary và cash flow summary. Adapter nhận `SSI_MCP_ACCESS_TOKEN` OAuth riêng; chưa có đăng nhập/refresh tự động. FastConnect key/secret không thay thế token MCP. Chưa có quyền thì trả hướng dẫn, không lấy nguồn khác. Tin đã lưu từ phiên bản cũ không được trả trong báo cáo.

**Kiểm chứng theo đợt:** gom cửa sổ cùng chiều, ngắt khi đảo chiều hoặc cách quá 5 phút; ngưỡng/phiên bản khác tạo nhóm riêng. Mặc định lấy cửa sổ đầu, không chọn đỉnh hồi cứu. Có thể đổi sang từng cửa sổ để kiểm tra, nhưng chúng chồng lấn. Bảng phân biệt cửa sổ, đợt và thông báo gửi thành công; dùng cùng bộ lọc sàn/rổ chỉ số phía trên. Thành phần chỉ số phụ thuộc SSI đã lưu, không tự suy ra thành phần lịch sử thiếu dữ liệu. Mở hồ sơ để xem bằng chứng và ngưỡng gốc, kết quả 15 phút/cuối phiên/T+3.

**Mô phỏng thống nhất:** bốn mã SSI/HPG/PVS/ACV trong database tạm dùng chung cho theo dõi, báo cáo và kiểm chứng. Nhóm VN30/HNX30 mô phỏng chỉ minh họa bộ lọc, không phải thành phần thật. Kịch bản cố định 20/10/2025 với 20 phiên nền; chọn ngày khác không chuyển bất thường sang ngày mới. Không gửi Telegram hay đưa sự kiện giả vào bảng cảnh báo SSI.

**Đánh giá lại có lưu vết:** `python market_events.py --reevaluate --json data/market-evaluation.json` tính lại từ kho đã lưu. Giá trị cũ vào `market_outcome_audit`; bằng chứng và ngưỡng giữ nguyên. Giá chưa điều chỉnh quyền cổ đông và chưa trừ phí, không phải lợi nhuận chiến lược hay total return.

**Chất lượng SSI:** `python market_quality.py data/trials/2026-11-20_2026-11-27/report.json --apply` nhập cờ từ báo cáo thử đã có, không gọi mạng. Không ghi đè giá/value giữa hai endpoint. Lệch close chặn đánh giá cuối phiên/T+3 qua ngày bị ảnh hưởng; khác value/volume cần đối chiếu định nghĩa. Chỉ gỡ cờ sau khi xác minh nguồn, không tự xóa khi một lần tải thiếu dữ liệu.

API mới cục bộ: `POST /api/monitor-preferences` (CSRF, phiên bản), `GET /api/stock-report`, `POST /api/ssi-context` (CSRF). Payload `/api/radar` có thêm `monitor`, được publisher gửi lên cloud cùng dữ liệu cũ. Bản cloud hiện đọc monitor; chỉnh danh mục và truy vấn báo cáo/MCP mới thực hiện ở máy bộ thu, chưa có RPC cloud tương ứng. Các hồ sơ ngoại/review cloud cũ vẫn hoạt động.

Kiểm thử bổ sung: `python -m unittest test_monitor -v` (mock Telegram/MCP, không gửi thật).

## Chạy thử (sau khi clone)

Cần Python 3.8 trở lên (nên dùng 3.11+, vì 3.8 đã hết hỗ trợ bảo mật; bộ kiểm thử đã chạy được trên 3.14). Chạy được trên Windows, Linux và macOS; lệnh `python` có thể là `python3` trên Linux/macOS.

```bash
git clone <địa chỉ kho của bạn>
cd <thư mục vừa clone>
python app.py
```

Mở [dashboard cục bộ](http://127.0.0.1:8765). Không cần cài thư viện, tài khoản SSI hay tệp `.env` để xem thử: dashboard chỉ dùng thư viện chuẩn và tự tạo thư mục `data/` khi cần. Nếu cổng đang được dùng, chạy `python app.py --port 8766`.

Khi chưa có dữ liệu SSI, nguồn **Mô phỏng** dùng chuỗi tổng hợp cố định có sẵn trong mã (12 mã HOSE, 36 phiên, phiên cuối là 20/10/2025). Dữ liệu này chỉ để minh họa giao diện, không phải thị trường thật. Khi đã lưu dữ liệu cuối ngày SSI, mô phỏng dùng thanh khoản và dòng tiền của các mã SSI đủ điều kiện. Chọn ngày, thời điểm hoặc ô trên bản đồ nhiệt, phát lại phiên và chuyển giữa quy tắc thống kê với Isolation Forest.

Để dùng dữ liệu thật: `cp .env.example .env` (Windows: `Copy-Item .env.example .env`), điền khóa SSI, rồi `python -m pip install -r requirements.txt` và `python collect_ssi.py` (xem mục Thu dữ liệu SSI). Lập lịch tự khởi động: `scripts/install-tasks.ps1` chỉ dành cho Windows; trên Linux/macOS dùng systemd hoặc cron để chạy `python collect_ssi.py` lúc 08:40 các ngày trong tuần và `python health.py --notify` mỗi 5 phút trong giờ giao dịch.

Video trình diễn (MP4, khoảng 3 phút 45 giây, chỉ có chữ trên màn hình): quay thao tác thật trên các chức năng của web và một cảnh Telegram; kịch bản ở [docs/demo-script.md](docs/demo-script.md); tạo lại bằng `py -3.14 qa/demo_video/build.py` (cần Chrome). Video dùng bản sao cơ sở dữ liệu, phân biệt dữ liệu SSI thật (cuối ngày) với dữ liệu MÔ PHỎNG và không hiện khóa.

Đóng góp mã: `python -m pip install -r requirements-dev.txt`, rồi chạy `ruff check .` và `python -m unittest discover -p "test_*.py"` trước khi push. CI còn kiểm tra JavaScript, hợp đồng UX và bản sao sạch theo các lệnh dưới đây.

### Chuẩn bị và kiểm tra khi chưa có phiên thật

- `python preflight.py --mode demo`: kiểm tra chạy thử không cần API key. `python preflight.py --mode live --json data/preflight.json`: kiểm tra cấu hình SSI, thư viện, quyền ghi, SQLite, danh mục và cấu hình thông báo. Không xác thực qua mạng, không gửi thử Telegram; báo cáo không chứa giá trị khóa. Ngoài giờ và nghỉ trưa có trạng thái riêng, không được hiểu là đã kiểm chứng kết nối trực tiếp.
- `python offline_lab.py --symbols 1500 --json data/offline-lab-report.json`: dựng 21 phiên trong database tạm, chạy bản tin giao dịch qua `Feed`, lưu cửa sổ/hồ sơ, kiểm tra mua, bán, đảo chiều, mua nhưng giá gần như đi ngang và kết quả đến hạn. Phần tải lớn dùng 31.500 tick, 5% mã có giao dịch lớn và 10 lượt ghi đồng thời; báo thời gian, bộ nhớ Python, số hồ sơ và giới hạn 500 hồ sơ đánh giá mỗi lượt. Đây là phép đo trên máy đang chạy, không cam kết thông lượng thị trường thật.
- `python -m unittest test_offline_hardening -v`: tiêm lỗi bản tin trùng/sai thứ tự, ngắt luồng, kết nối lại, xác thực hết hiệu lực, gửi Telegram lỗi rồi thử lại và sửa lịch phiên. Dịch vụ ngoài đều dùng mock.
- `python portable_check.py --json data/portable-check.json`: thử bản sao mã nguồn sạch trong thư mục tạm, bỏ `.env`, dữ liệu và site-packages; mở server localhost, thử dashboard/bảng kiểm chứng mô phỏng, preflight và sao lưu-khôi phục SQLite. Không sửa database chính. CI chạy phép kiểm tra này trên Windows/Linux.

Trong **Đánh giá cảnh báo**, bảng **Kiểm chứng áp lực toàn thị trường** hiển thị cửa sổ 5 phút riêng với các bảng dòng tiền ngoại cơ sở 15 phút. Có bộ lọc sàn riêng và tùy chọn chỉ phiên đang chọn; bộ lọc rổ chỉ số chung không áp dụng bảng mới. SSI không có hồ sơ thì hiển thị thiếu dữ liệu, không hiển thị lợi suất bằng 0. Chọn **Dữ liệu mô phỏng** để xem các kịch bản tích hợp: chúng dùng database tạm và nguồn `synthetic`, không ghi thành cảnh báo SSI, không gửi Telegram. Khi đổi bộ lọc hoặc API lỗi, kết quả cũ bị ẩn; phản hồi chậm không ghi đè lựa chọn mới. Bản cloud thông báo rõ phần kiểm chứng mới chưa được xuất bản.

Ở nguồn mô phỏng, thao tác sửa/lưu/bật danh mục SSI bị khóa để không vô tình thay đổi thông báo thật. Bản sao sạch vẫn có danh mục mô phỏng tích hợp để chọn mã lập báo cáo, không cần đồng bộ danh mục SSI trước. Danh mục vận hành thật chỉ lấy bản SSI mới nhất, không cộng lại mã đã đổi sàn từ các bản cũ.

### Đối chiếu UX/UI với Mục 6 của đề bài

| Yêu cầu tối thiểu | Vị trí và cách đáp ứng |
| --- | --- |
| Tên sản phẩm, mục tiêu và đối tượng | Tên Ra-đa dòng tiền, mô tả dành cho nhà đầu tư cá nhân trên màn hình theo dõi. |
| Lần cập nhật và kết nối | Nhãn nguồn, trạng thái vận hành, giờ mẫu nội ngày và giờ lấy dữ liệu cuối ngày. Không dùng giờ tải trang thay giờ nguồn. |
| Ít nhất 3 kết quả tổng hợp | Màn hình theo dõi có số mã đủ cửa sổ, số mã vượt ngưỡng mua và bán; danh mục SSI đã lưu là thông tin bổ sung. Không có mẫu thì kết quả chưa tính là —. |
| Ít nhất 2 dạng trực quan hóa | Bảng xếp hạng, bản đồ nhiệt và chuỗi thời gian trong các màn hình phân tích; mô phỏng cho phép trình diễn khi chưa có dữ liệu nội ngày thật. |
| Chọn mã/chỉ số/thời gian | Bộ lọc mã, sàn/rổ chỉ số, phiên và khung thời gian. Bảng kiểm chứng thị trường ghi rõ bộ lọc sàn độc lập. |
| Phân tích/cảnh báo/giải thích | Bảng áp lực, hồ sơ cảnh báo, kết quả sau cảnh báo và báo cáo nguồn SSI; không khẳng định nguyên nhân khi chưa có bằng chứng. |
| Phương pháp và giới hạn | Chi tiết cách tính tick rule, tỷ trọng, độ phủ, ngưỡng, cỡ mẫu, khoảng tin cậy và nhãn nghiên cứu học thuật. Không cộng tiền của các mốc khác nhau thành tổng thị trường. |
| Trạng thái rỗng/mất kết nối/lỗi | Thông báo và hướng xử lý riêng; phản hồi chậm không ghi đè bộ lọc mới, bản nháp mới không bị phản hồi lưu cũ thay thế. |

Ngày giao dịch và thời điểm lấy dữ liệu là hai trường khác nhau. Các lần đồng bộ mới lưu `daily_fetched_at:<ngày>` trong `market_sync`, chuẩn hóa UTC+7; đây là giờ lấy gần nhất trong toàn kho của phiên, không khẳng định mọi mã đều cập nhật cùng lúc. Dữ liệu cũ chưa có metadata giữ `fetched_at=null` và giao diện ghi rõ chưa lưu giờ lấy. Mẫu nội ngày ưu tiên thời điểm quan sát thực tế.

Nếu còn phản hồi SSI gốc của đợt thử, dùng `python trial_ssi.py --restore-fetch-times data/trials/2026-11-20_2026-11-27` để khôi phục giờ lấy đã lưu trong cache. Lệnh không xác thực/gọi API, không sửa giá hay tạo lại giao dịch; chỉ gắn metadata cho bản ghi đã có trong database.

Kiểm tra không cần trình duyệt: `node --test qa/test_monitor_facts.cjs` (tổng hợp, dữ liệu thiếu, phản hồi lưu chậm, nháp đang sửa và khoảng tin cậy), `python -m unittest test_ux_contract -v` (nguồn gốc thời gian cập nhật), `python qa/check_ux_contract.py` (ID, tệp script và tương phản của token). Các kiểm tra này không thay thế kiểm tra hiển thị trên trình duyệt/thiết bị thực sau mỗi đợt sửa giao diện.

Trên Windows có thể chạy `powershell -ExecutionPolicy Bypass -File scripts/run-demo.ps1`, rồi mở địa chỉ in trên màn hình có `?source=demo`. Lệnh chỉ mở server dashboard. Khi nộp, đưa đầy đủ các tệp mã nguồn, `web/`, thư viện khai báo và hướng dẫn; không kèm `.env`, `.venv` hoặc database cá nhân.

`python package_demo.py` tạo ZIP mã nguồn bằng danh sách tệp cho phép, kèm manifest SHA-256; không đưa khóa, dữ liệu cục bộ, log hay browser profile vào gói, không ghi đè ZIP đã tồn tại. Có thể kiểm tra đúng gói vừa tạo bằng `python portable_check.py --archive duong-dan-goi.zip --json data/package-check.json`. Gói chỉ tạo ở máy cục bộ, không tự tải lên GitHub hoặc dịch vụ khác.

### Sao lưu và lịch phiên có nguồn

`python backup_db.py` dùng backup API của SQLite, đọc cả dữ liệu đã commit trong WAL, kiểm tra toàn vẹn và không ghi đè tệp đích có sẵn. Có thể chỉ định `--source` và `--output`. Bản sao lưu ở `data/backups/` không đưa vào Git; khôi phục cần dừng tiến trình dùng database và kiểm tra bản sao trước. Phép thử khôi phục tự động chỉ thao tác database tạm.

Lịch bổ sung là tệp JSON gồm các bản ghi có đúng `board`, `day` (`YYYY-MM-DD`), `status` (`open`/`closed`) và `source` (URL HTTPS SSI). Dùng `python trading_calendar.py lich.json` để xem trước; chỉ thêm `--apply` sau khi người vận hành đã đọc và xác nhận nội dung nguồn. Sửa lịch đã có cần `--replace`. Công cụ kiểm tra tên miền, không tự xác minh nội dung thông báo; từ chối đóng một phiên đã có giao dịch SSI. Mọi sửa đổi có nhật ký; kết quả T+3 bị ảnh hưởng được đánh dấu đánh giá lại, giá trị cũ giữ trong `market_outcome_audit`. Không tự nhập ngày nghỉ 24/11/2026 khi chưa có nguồn xác nhận.

## Hồ sơ sự kiện và workflow

Điều hướng gồm Tổng quan, Sự kiện dòng tiền, Theo dõi phiên, Chi tiết mã và Đánh giá cảnh báo. Các biểu đồ chỉ hiện thang màu khi có dữ liệu. Trạng thái trống giải thích điều kiện còn thiếu và cho phép xem dữ liệu cuối ngày, chuyển mô phỏng hoặc thử lại.

Một sự kiện được tạo khi (a) vượt khoảng lịch sử P5–P95 hoặc đạt điểm Isolation Forest từ 0,65 **và** cửa sổ đủ lớn (giá trị khớp từ 1 tỷ đồng, ròng ngoại từ 100 triệu đồng), hoặc (b) đạt cả ngưỡng ròng 1 tỷ đồng và tỷ trọng 20%. Vì P5–P95 gắn cờ khoảng 10% cửa sổ theo định nghĩa, sàn kinh tế loại các cửa sổ nhỏ và mỗi phiên chỉ giữ 150 sự kiện thống kê/AI có độ lệch cao nhất; sự kiện mạnh không bị giới hạn. Mọi ngưỡng nằm trong [config.py](config.py); đổi ngưỡng ảnh hưởng đến sự kiện phải tăng `VERSION` (hiện là `foreign-flow-2`). Ngưỡng AI là ngưỡng sàng lọc khảo sát, chưa hiệu chỉnh thành xác suất hoặc khuyến nghị đầu tư. Các biến, ngưỡng, nguồn, ngày, mã, giờ và phiên bản `foreign-flow-1` được lưu trong hồ sơ. Thay đổi bằng chứng làm hiện nhãn cần rà soát lại; kết quả giá trưởng thành về sau không làm mất kết luận rà soát bằng chứng ban đầu.

Luồng xử lý: bản tin SSI → SQLite → cửa sổ 15 phút hợp lệ → phát hiện → hồ sơ bằng chứng → Chưa rà soát → Đang rà soát → Đã kiểm chứng/Đã loại → cập nhật kết quả giá. Phải qua Đang rà soát và có lý do trước khi kết luận. Có thể mở lại hồ sơ bằng trạng thái Đang rà soát. Mỗi lần lưu dùng phiên bản để chặn ghi đè từ tab khác và có nhật ký. Bản nháp được giữ trong bộ nhớ của trang khi đổi hồ sơ, không tồn tại sau khi đóng/tải lại trang.

Bộ thu `collect_ssi.py` xử lý và lưu sự kiện mỗi 45 giây trong tác vụ nền; mở dashboard cũng tính lại hồ sơ của phiên đã chọn. Không cần mở trình duyệt để bộ thu ghi sự kiện. Tác vụ nền cần bộ thu thực sự chạy; mở máy chủ dashboard không tự khởi động bộ thu. Phần Tổng quan hiển thị thời điểm bộ thu và bộ phát hiện nền ghi trạng thái gần nhất.

SQLite có các bảng `radar_events`, `event_evidence_versions`, `event_reviews`, `event_audit`, `workflow_runs`. ID sự kiện phân biệt nguồn SSI/mô phỏng và ngày/sàn/mã/giờ/phiên bản thuật toán. Lưu mọi phiên bản bằng chứng đã quan sát và liên kết kết luận với fingerprint bằng chứng. Đây là nhật ký cục bộ, không phải nhật ký chống sửa bởi quản trị viên máy. Sao lưu SQLite bằng backup API của SQLite khi tiến trình đang chạy; file dữ liệu và khóa trong `.env` đều được loại trừ Git.

Kết quả sau sự kiện là biến động giá từ giá tại mốc phát hiện, không phải lợi nhuận chiến lược bán khống/mua thực tế. Đối chứng dùng cùng mã/giờ của các phiên trước đã có kết quả trước ngày phát hiện, không có cờ ngưỡng lịch sử/ngưỡng mạnh và không có điểm AI vượt ngưỡng nếu đã được chấm. Có cỡ mẫu cho từng mốc; thiếu giá hoặc mẫu hiển thị —. T+3 cần chuỗi phiên được xác nhận, không bỏ qua ngày làm việc thiếu dữ liệu; giá chưa điều chỉnh và chưa trừ phí. Bộ lọc ETF/thỏa thuận là đánh giá hồi cứu: nhãn thỏa thuận theo ngày có thể chưa biết tại lúc cảnh báo. Danh mục quỹ và lịch ETF do người vận hành nhập có nguồn; chưa được thu thập hay kiểm chứng tự động. Không quy giao dịch khối ngoại cho một tổ chức cụ thể.

## Triển khai lên Vercel và Supabase

Bộ thu SSI phải chạy liên tục nên không đặt được trên Vercel. Mô hình hỗ trợ là: bộ thu và Telegram chạy ở máy/VPS luôn bật, tự xuất bản dữ liệu lên Supabase; Vercel phục vụ giao diện có mật khẩu và API đọc. Xem [DEPLOY.md](DEPLOY.md). Chế độ cục bộ (`python app.py`, SQLite, chỉ 127.0.0.1) vẫn hoạt động như cũ.

## Ranh giới bảo mật cục bộ

Máy chủ chỉ lắng nghe `127.0.0.1`. Các request phải có Host cục bộ đúng cổng; Origin và Sec-Fetch-Site từ website khác bị chặn. Ghi rà soát yêu cầu JSON, token ngẫu nhiên theo lần chạy máy chủ và Origin cùng nguồn; không bật CORS. Có kiểm tra kiểu/độ dài đầu vào, giới hạn body 8 KB, timeout kết nối, truy vấn SQL có tham số và khóa ngoại. Chỉ ba tệp giao diện JavaScript/CSS và trang HTML được phục vụ qua danh sách cho phép; `.env`/SQLite không có route công khai.

CSP chặn script ngoài nguồn và nhúng iframe, kết hợp nosniff, same-origin resource policy và no-referrer. CSS inline được cho phép để vẽ biểu đồ động. Nội dung ghi chú được render bằng text node. API key/secret và token SSI không đưa ra trình duyệt; token ghi rà soát là token riêng của dashboard. Ứng dụng dành cho một người trên máy cục bộ, chưa có đăng nhập, RBAC hoặc TLS để triển khai công khai; không mở reverse proxy ra mạng trước khi xây các lớp đó.

Các bản ghi cuối ngày có mua/bán ngoại vượt tổng khớp và thỏa thuận đã lưu được tạm loại khỏi tổng hợp, có số lượng cảnh báo riêng; dữ liệu gốc không bị sửa. Đầu vào mô phỏng yêu cầu mỗi bên mua/bán không vượt giá trị khớp lệnh. Khung 30/60 phút không gộp qua giờ nghỉ, không gộp thiếu cửa sổ và không cộng lặp chỉ số vi mô. Tick rule giữ hướng tick gần nhất khi giá không đổi, reset khi mất đoạn; đây là ước lượng trên toàn thị trường, không xác định lệnh của nhà đầu tư ngoại. OBI để trống khi chưa có nguồn sổ lệnh; bộ thu hiện chưa đăng ký quote, nên với dữ liệu SSI cột OBI luôn là —. Chỉ chuỗi mô phỏng có giá trị OBI giả lập.

Kiểm thử: `python -m unittest discover -p "test_*.py" -v`; kiểm tra cú pháp bằng `node --check web/app.js` và `node --check web/events-ui.js`. Bộ kiểm thử bao gồm ranh giới HTTP, CSRF, xung đột phiên bản, lưu nhật ký/bằng chứng, phát hiện nền độc lập dashboard, dữ liệu cần đối chiếu và đối chứng tránh thông tin tương lai. Không gửi Telegram hay gọi SSI thật khi chạy các kiểm thử này.

## Thu dữ liệu SSI

Thử nghiệm lịch sử: `python trial_ssi.py --start 2026-11-20 --end 2026-11-27` lấy tổng hợp cuối ngày của toàn bộ cổ phiếu trong danh mục hiện tại, các chỉ số và thử nến 1 phút cho SSI/PVS/ACV. Công cụ sao lưu SQLite trước khi nhập, lưu phản hồi nguồn và báo cáo độ phủ trong `data/trials/`; có thể chạy lại để tiếp tục từ phản hồi đã lưu. Ngày không có bản ghi không được coi là thanh khoản bằng 0 hay tự xác định là ngày nghỉ. Nến lịch sử không được biến thành tick giao dịch, mẫu áp lực hoặc cảnh báo thật. Công cụ không khởi động bộ thu, Telegram hoặc publisher cloud.

Đối chiếu offline sau khi tải: `python trial_audit.py data/trials/2026-11-20_2026-11-27`. Lệnh kiểm tra dữ liệu dashboard theo phiên/sàn/rổ chỉ số, loại nến trùng, tách giá trị mâu thuẫn cùng thời điểm và so sánh giá/khối lượng/giá trị khớp với tổng hợp ngày. Không tự sửa dữ liệu nguồn để làm cho hai API khớp nhau.

Điền `SSI_API_KEY` và `SSI_API_SECRET` trong `.env` theo mẫu `.env.example`. `RADAR_SYMBOLS=ALL` thu các mã có loại `Stock` trong danh mục SSI của cả ba sàn. Có thể thay `ALL` bằng danh sách mã cách nhau bằng dấu phẩy, ví dụ `HPG,PVS,ACV`.

```powershell
python -m pip install -r requirements.txt
python collect_ssi.py
```

Giữ bộ thu chạy từ trước giờ mở cửa đến sau khi đóng cửa. Chạy `python app.py` trong cửa sổ khác và chọn **SSI FastConnect**. Bộ thu tự cấp token dữ liệu và đăng ký lại khi mất kết nối. SQLite lưu dữ liệu SSI ở `data/radar-ssi.sqlite3`. Tệp `data/radar.sqlite3` của bản trước được giữ lại nếu có. [Xác thực SSI](https://developers.ssi.com.vn/en/docs/api-reference/auth-token) · [WebSocket SSI](https://developers.ssi.com.vn/en/docs/api-reference/subscribeUnsubscribeMarketData)

Bộ lọc **Sàn hoặc rổ chỉ số** áp dụng cho cả bảng cuối ngày và phân tích 15 phút. Danh mục cổ phiếu và thành phần rổ lấy từ SSI. Dashboard ghi rõ ngày chụp thành phần để bạn nhận biết khi xem một phiên cũ hơn danh mục đã lưu.

Biểu đồ mô phỏng dùng cùng bộ lọc. Radar tạo các cửa sổ 15 phút giả lập từ giá đóng cửa, giá trị khớp lệnh và giá trị mua bán ngoại cuối ngày đã lưu gần nhất cho từng mã. Các mã thiếu trường cần thiết được bỏ khỏi mô phỏng. Dải chỉ số trong chế độ này hiển thị điểm đóng cửa SSI với ngày tham chiếu riêng.

SQLite lưu bản tin `room` và `trade` nhận được cho từng cổ phiếu, danh mục chứng khoán, thành phần rổ, các mốc 15 phút và dữ liệu tổng hợp cuối ngày. Bản tin nội phiên được lưu từ lúc bộ thu chạy. Sau 16:00 giờ Việt Nam, bộ thu tự đồng bộ dữ liệu cuối ngày nếu SSI đã công bố phiên đó. Để nạp một phiên cũ hoặc chạy lại sau gián đoạn, dùng:

```powershell
python sync_ssi.py --day 2026-11-11
```

Lệnh tiếp tục từ các mã chưa kiểm tra. Thêm `--refresh` để gọi lại các mã đã kiểm tra. Dữ liệu cuối ngày giữ riêng các trường trống của SSI và không dùng để dựng cửa sổ 15 phút. Radar quy đổi giá trị mua và bán ngoại cuối ngày của HNX và UPCoM từ nghìn đồng sang VND. Bản ghi SSI gốc được giữ cùng dữ liệu đã chuẩn hóa.

## Đối chiếu SSI cuối ngày

Chạy lệnh với mã và khoảng ngày đã kết thúc. Tệp CSV nằm trong `data/`.

```powershell
python check_ssi.py HPG 2026-11-02 2026-11-06
```

Cột chênh lệch cần đủ giá trị mua và bán trong REST và một bản tin `room` SSI từ giờ đóng cửa của sàn đến 15:05. Các giá trị trống trong REST được giữ trống trong CSV. [API tổng hợp theo mã SSI](https://developers.ssi.com.vn/en/docs/api-reference/data-securitiesSummary)

## Dữ liệu và phương pháp

```text
SSI room + trade → chuẩn hóa, lấy mẫu → SQLite
SQLite → chênh lệch lũy kế → tỷ trọng, chuỗi cùng chiều, cảnh báo → dashboard
SSI securitiesSummary → CSV đối chiếu cuối ngày
```

| Trường SSI | Cách dùng |
|---|---|
| `s` | Mã cổ phiếu |
| `room.bv`, `room.sv` | Giá trị mua và bán ngoại lũy kế |
| `trade.p`, `trade.q` | Giá khớp tính bằng VND và khối lượng khớp để cộng giá trị từng giao dịch |
| `trade.v` | Khối lượng khớp lũy kế để phát hiện khoảng trống trong chuỗi |
| `room.cr` | Room còn lại |
| `t` | Thời điểm bản tin theo giờ Việt Nam |

Bộ thu giữ quan sát mới nhất theo mã trong tối đa 5 phút trước mỗi mốc. Mốc 13:00 có thể dùng số cuối phiên sáng nếu kết nối và các bộ đếm vẫn liên tục. Radar chỉ tính cửa sổ đã kết thúc với hai mốc hợp lệ, thanh khoản tăng, và phần tăng mua/bán mỗi bên nằm trong giá trị khớp lệnh. Khi kết nối lại hoặc phát hiện bỏ sót khối lượng, Radar bắt đầu đoạn mới. Nếu chưa nhận được cả `room` và `trade` của mã, ô dữ liệu để trống.

Radar hiển thị các cửa sổ khớp lệnh liên tục. HOSE theo dõi 09:15–11:30 và 13:00–14:30. HNX theo dõi 09:00–11:30 và 13:00–14:30. UPCoM theo dõi 09:00–11:30 và 13:00–15:00. Bản ghi đóng cửa được dùng riêng cho đối chiếu.

Tỷ trọng một mã = (phần tăng giá trị mua − phần tăng giá trị bán) / giá trị khớp lệnh trong cửa sổ. Tỷ trọng nhóm lấy tổng tử số chia tổng mẫu số. Độ rộng là số mã mua ròng trên số mã có cửa sổ hợp lệ.

Quy tắc sử dụng phân vị nội suy 5% và 95% của chính mã, cùng khung giờ, trong tối đa 60 phiên trước và tối thiểu 20 phiên hợp lệ. Giá trị nằm ngoài khoảng được gắn cờ. Điểm sắp xếp là độ lệch tuyệt đối so với trung vị chia cho bề rộng khoảng tham chiếu, với mẫu số tối thiểu 1 điểm phần trăm.

Isolation Forest dùng 64 cây, lấy tối đa 128 mẫu mỗi cây và seed cố định. Bốn biến là tỷ trọng, giá trị giao dịch so với trung vị cùng giờ, biến động giá và chuỗi cùng chiều. Mỗi biến được chuẩn hóa theo chính mã đó (z-score từ lịch sử huấn luyện) để biến động bình thường của mã lớn không bị chấm theo mã nhỏ; mã có dưới 20 quan sát dùng thang chung. Mô hình dùng tối thiểu 10 phiên trước có đủ đặc trưng và 150 quan sát hợp lệ. Từng phiên được chấm bằng mô hình học từ các phiên trước đó. Điểm dùng để xếp thứ tự quan sát trong phiên. [Liu, Ting và Zhou, Isolation Forest](https://doi.org/10.1109/ICDM.2008.17)

## Kiểm chứng và trình diễn

```powershell
python -m unittest -v
python evaluate.py
```

Bộ thử gồm phép tính tay, cửa sổ thiếu dữ liệu, lũy kế giảm, lưu trùng, xác thực và đăng ký WebSocket giả lập, đối chiếu cấu trúc SSI và tách thời gian của mô hình. Phép thử mô phỏng cuối phiên cài 24 cửa sổ lệch theo bốn mã. Với cùng ngân sách năm quan sát, quy tắc tìm được 5/5 và Isolation Forest 4/5. Kết quả chỉ đo tình huống cài sẵn. Vì tình huống tác động trực tiếp vào tỷ trọng, nó thuận lợi cho quy tắc một biến.

Khi có dữ liệu SSI thật, chọn các phiên đánh giá sau giai đoạn xây ngưỡng, lập bộ tình huống kiểm tra từ bản tin lưu và so số cảnh báo đạt tiêu chí trong cùng ngân sách. Nên thu ít nhất 5 phiên để kiểm tra độ ổn định, ưu tiên 10 phiên trở lên. Cần tối thiểu 20 phiên cùng khung giờ để bật quy tắc và thêm dữ liệu đủ điều kiện để chạy mô hình.

Kịch bản demo có thể bắt đầu bằng một ô nổi bật trên bản đồ nhiệt, mở chi tiết mua/bán, phát lại phiên, đổi phương pháp và mở chế độ SSI để trình bày nguồn. Khi dùng dữ liệu thật, ghi số phiên thu được, tỷ lệ cửa sổ hợp lệ, số lần mất kết nối và các chênh lệch cuối ngày.

`.env` và dữ liệu cục bộ nằm trong danh sách loại trừ Git. Công cụ phục vụ phân tích học thuật và không gửi lệnh giao dịch.

## Đánh giá lũy kế và nhãn rà soát

```powershell
python evaluate_events.py --last 20 --top 20
python export_labels.py --out data/labels.csv
```

`evaluate_events.py` (và bảng **Hiệu quả lũy kế nhiều phiên** ở tab Đánh giá cảnh báo) gộp sự kiện của nhiều phiên đã lưu. Lợi suất được tính theo hướng cảnh báo (mua ròng kỳ vọng tăng, bán ròng kỳ vọng giảm) và có ba cách nhìn: thô, vượt đối chứng cùng mã/giờ, và vượt trung vị thị trường (trung vị mọi cửa sổ cùng ngày/giờ/mốc). Khoảng tin cậy 95% lấy mẫu lại theo phiên vì sự kiện cùng phiên không độc lập, và chỉ hiện từ 5 phiên trở lên. Giá chưa điều chỉnh, chưa trừ phí; đây là phản ứng giá chứ không phải lợi nhuận chiến lược. Cần nhiều phiên SSI thật mới có ý nghĩa.

`export_labels.py` xuất các hồ sơ đã kết luận: Đã kiểm chứng = 1, Đã loại = 0, cột `stale` đánh dấu hồ sơ có bằng chứng đổi sau khi rà soát (nên loại khi huấn luyện). Nhãn thể hiện đánh giá của người rà soát về bằng chứng, không phải kết quả sinh lời.

## Vận hành bộ thu

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install-tasks.ps1   # đăng ký tác vụ; thêm -Remove để gỡ
python health.py --notify
```

`install-tasks.ps1` tạo hai tác vụ cho người dùng hiện tại: bộ thu chạy lúc 08:40 các ngày trong tuần (tự khởi động lại khi lỗi, tối đa 11 giờ) và kiểm tra sức khỏe mỗi 5 phút từ 09:00 đến 15:10. `health.py` báo lỗi khi bộ thu không cập nhật trạng thái quá 2 phút, không có mẫu nội phiên mới quá 10 phút, bộ phát hiện không chạy quá 5 phút, hoặc ở trạng thái `auth_error`/`retrying`. Với `--notify` và cấu hình Telegram, cảnh báo được gửi tối đa 30 phút một lần. Nhật ký bộ thu nằm ở `data/logs/collector.log`, tối đa 2 MB × 6 tệp. Ngày lễ không có phiên sẽ hiện cảnh báo "không có mẫu mới"; hãy tạm gỡ tác vụ kiểm tra hoặc bỏ qua.

## Đánh giá cảnh báo và thông báo

- Radar đo biến động giá từ mẫu tại mốc cảnh báo đến mốc 15 phút kế tiếp cùng phiên, giá đóng cửa SSI và giá đóng cửa sau ba phiên có dữ liệu thị trường. Kết quả dùng giá chưa điều chỉnh, chưa trừ phí. Ô trống nghĩa là chưa đủ dữ liệu. Trong mô phỏng, cuối phiên lấy giá ở cửa sổ cuối của chuỗi giả lập.
- Bảng so sánh gồm cảnh báo vượt ngưỡng lịch sử hoặc cảnh báo mạnh trong ngày đã chọn và các cửa sổ trước đó cùng mã, cùng giờ đã được đánh giá là không có cảnh báo. Cột số cảnh báo đếm các trường hợp có đủ giá và nhóm đối chứng. Isolation Forest vẫn dùng để xếp hạng bất thường.
- Mặc định, cảnh báo mạnh có giá trị mua/bán ròng tuyệt đối từ 1 tỷ đồng và tỷ trọng tuyệt đối từ 20%. Biến động giá dưới 0,2% theo trị tuyệt đối được xếp vào nhóm đi ngang. Nhãn thỏa thuận lớn áp dụng cho tổng giá trị thỏa thuận của mã trong ngày từ 10 tỷ đồng, hoặc từ 20% tổng giá trị khớp và thỏa thuận theo bản ghi cuối ngày.
- Bộ thu đăng ký thêm luồng thỏa thuận `put`. Lịch cơ cấu và hồ sơ danh mục đã công bố nằm trong `market-context.json`. Có thể đặt bản mở rộng tại `data/market-context.json`, cùng cấu trúc. Giá trị `portfolio_pct` là phần trăm tài sản quỹ. `ownership_pct` là phần trăm sở hữu doanh nghiệp theo công bố, nếu có. Các tỷ trọng này không biểu thị tỷ trọng của quỹ trong giao dịch khối ngoại tại thời điểm cảnh báo.
- Để bật Telegram, điền `TELEGRAM_BOT_TOKEN` vào `.env`, nhắn `/start` cho bot, chạy `python telegram_setup.py --save` để điền `TELEGRAM_CHAT_ID`, kiểm tra bằng `--test` và khởi động lại `collect_ssi.py`. Bộ thu gửi cảnh báo mạnh từ SSI trong phiên, gộp tối đa 15 mã mỗi lần và ghi lại những cửa sổ đã gửi. Có thể cấu hình thêm các biến: `TELEGRAM_MIN_NET` (ngưỡng ròng tối thiểu, mặc định 1 tỷ), `TELEGRAM_MIN_RATIO` (ngưỡng tỷ trọng tối thiểu, mặc định 0.20), `TELEGRAM_SYMBOLS` (danh sách mã ưu tiên theo dõi), và `TELEGRAM_ALERT_DIVERGENCE` (bật/tắt cảnh báo phân kỳ). [Telegram Bot API](https://core.telegram.org/bots/api#sendmessage)

## Tính năng nâng cao mới bổ sung

1. **Phân kỳ Dòng tiền - Giá**: Tự động phát hiện hai mẫu hình thực chiến:
   - 🟢 **Hấp thụ gom hàng (Bullish Absorption)**: Khối ngoại mua ròng mạnh ($\text{Ratio} \ge +15\%$) nhưng giá cổ phiếu đi ngang hoặc giảm ($\Delta P \le -0.2\%$).
   - 🔴 **Phân phối kéo xả (Bearish Distribution)**: Khối ngoại bán ròng mạnh ($\text{Ratio} \le -15\%$) nhưng giá cổ phiếu vẫn tăng ($\Delta P \ge +0.2\%$).
2. **Đa khung thời gian**: Chuyển đổi linh hoạt giữa các khung **15 phút, 30 phút, 60 phút** hoặc chế độ **Lũy kế phiên (Cumulative Flow)** trực tiếp trên toolbar.
3. **Danh mục theo dõi (Custom Watchlist)**: Cho phép tạo danh mục cổ phiếu riêng (lưu trong trình duyệt), có sẵn các bộ gợi ý nhanh: *Trụ VN30, Cổ phiếu kín room, Nhóm Chứng khoán, Ngân hàng, Thép & Hóa chất*.
4. **Bổ sung Quỹ ETF & Theo dõi Room ngoại**:
   - Tích hợp thêm danh mục các quỹ lớn: **Fubon FTSE Vietnam ETF** và **DCVFMVN Diamond ETF (FUEVFVND)** cùng lịch tái cơ cấu theo quý.
   - Cảnh báo trạng thái Room ngoại: *Cạn room* ($< 500.000$ CP) hoặc *Room thấp* ($< 2.000.000$ CP).
5. **Đồ thị tương tác nội phiên (Interactive SVG Modal)**: Nhấp vào nút "Xem đồ thị" của bất kỳ mã nào để mở modal gồm: đồ thị biến động giá kết hợp cột Net Flow 15 phút, đồ thị tích lũy dòng tiền (Cumulative Flow), và danh mục các quỹ ngoại đang nắm giữ mã đó.
6. **Xuất báo cáo & Dữ liệu**:
   - **Xuất CSV**: Tải toàn bộ dữ liệu 15 phút của phiên ra file `.csv` có mã hóa UTF-8 BOM để mở trực tiếp trong Excel.
   - **Báo cáo phiên**: Tự động sinh báo cáo tổng hợp nhận định phiên (Top mua/bán ròng, độ rộng, các mốc phân kỳ) kèm nút sao chép Markdown tiện lợi.
7. **Bộ công cụ Phân tích Dòng tiền Vi mô (Order Flow & Microstructure Analytics)** (Khai thác tối đa SSI FastConnect v3 API):
   - **Trade Size Clustering (lệnh lớn toàn thị trường)**: Tách lớp quy mô lệnh khớp (không phân biệt người mua là nhà đầu tư ngoại hay trong nước) để phát hiện lệnh lớn ($\ge 500$ triệu VND), tính giá trị `whale_val` và tỷ trọng chi phối `whale_ratio` trong từng cửa sổ và lũy kế cả phiên.
   - **Tick Rule & Cumulative Volume Delta (CVD)**: Thuật toán xác định lệnh khớp chủ động từ chuỗi tick giá ($P_t > P_{t-1} \rightarrow \text{Mua chủ động}$, $P_t < P_{t-1} \rightarrow \text{Bán chủ động}$), tính Delta mua/bán và đường tích lũy CVD (Cumulative Volume Delta) toàn phiên.
   - **Order Book Imbalance (OBI Top 3)**: Đo lường áp lực cung cầu tiềm ẩn từ 3 bước giá mua/bán tốt nhất: $\text{OBI} = \frac{\text{BidDepth} - \text{AskDepth}}{\text{BidDepth} + \text{AskDepth}} \in [-1, +1]$.
   - **Tỷ lệ tham gia của khối ngoại (FPR)**: $\text{FPR} = \frac{\text{Buy} + \text{Sell}}{\text{Turnover}}$ đo mức độ chi phối thanh khoản của khối ngoại.
   - **Đồ thị CVD tương tác (SVG)**: Trực quan hóa đường Cumulative Volume Delta trong modal chi tiết từng mã cổ phiếu song song với biểu đồ giá và dòng tiền ngoại.
   - **Báo cáo & Xuất dữ liệu Order Flow**: Toàn bộ số liệu Cá voi, Delta, CVD, OBI và FPR được tích hợp vào bảng xếp hạng, chi tiết mã, file CSV xuất khẩu và Báo cáo phiên dạng Markdown.
