# Triển khai: bộ thu + Telegram ở máy chủ riêng, dashboard ở Vercel, dữ liệu ở Supabase

```text
SSI WebSocket → collect_ssi.py ──► SQLite (nơi tính toán)
                    │  ├─► Telegram (cảnh báo)
                    │  └─► publish: Supabase Postgres ──► hàm Python trên Vercel ──► trình duyệt (mặc định công khai, chỉ đọc)
                    └─ ghi rà soát ◄──────────── POST /api/event-review (RPC review_event)
```

**Vì sao không chạy hết trên Vercel:** bộ thu là tiến trình WebSocket chạy liên tục 08:40–15:10 và dùng SQLite ghi cục bộ. Vercel là serverless, mỗi hàm sống tối đa vài chục giây. Vì vậy bộ thu (và Telegram) phải chạy ở máy bạn hoặc một VPS/Fly/Railway luôn bật trong giờ giao dịch. Vercel chỉ phục vụ giao diện và API đọc dữ liệu đã xuất bản.

## 1. Telegram (làm ngay, không cần cloud)

1. Mở Telegram, tìm bot của bạn (tạo bằng @BotFather, token điền vào `TELEGRAM_BOT_TOKEN`) và nhắn `/start` (nếu muốn nhận trong nhóm: thêm bot vào nhóm rồi nhắn một tin).
2. Chạy:

```powershell
python telegram_setup.py --save    # ghi TELEGRAM_CHAT_ID vào .env
python telegram_setup.py --test    # gửi một tin kiểm tra
```

3. Khởi động lại `collect_ssi.py`. Bộ thu gửi cảnh báo mạnh/phân kỳ trong giờ giao dịch. Khi có `RADAR_PUBLIC_URL`, tin kèm liên kết mở dashboard.

> Token bot đã nằm trong `.env`. Nếu từng dán token ở nơi khác (chat, ảnh chụp), hãy thu hồi bằng `/revoke` trong @BotFather rồi cập nhật `.env`.

## 2. Supabase

1. Tạo project tại supabase.com (chọn vùng gần Việt Nam, ví dụ Singapore).
2. Mở **SQL Editor**, dán toàn bộ [supabase/migrations/20261128000000_init.sql](supabase/migrations/20261128000000_init.sql) và chạy. Tất cả bảng bật RLS và không có policy: khóa `anon` không đọc/ghi được gì.
3. **Project Settings → API**: lấy `Project URL` và khóa **service_role** (không phải `anon`).
4. Điền vào `.env` trên máy bộ thu:

```text
SUPABASE_URL=https://<project>.supabase.co
SUPABASE_SERVICE_ROLE_KEY=<service_role key>
```

5. Kiểm tra và đẩy dữ liệu đầu tiên:

```powershell
python publish.py --check
python publish.py --once --history --evaluation
```

Từ đó `collect_ssi.py` tự xuất bản mỗi 2 phút trong giờ giao dịch (15 phút ngoài giờ). Phạm vi mặc định: `ALL,HOSE,HNX,UPCOM,index:VN30` (đổi bằng `PUBLISH_SCOPES`). Mỗi phạm vi có hai bản (có/không lọc ETF và thỏa thuận). Dung lượng ước tính vài chục MB; gói miễn phí giới hạn 500 MB cơ sở dữ liệu, nên giữ `PUBLISH_KEEP_DAYS` nhỏ nếu thu toàn thị trường.

> Khóa `service_role` bỏ qua RLS. Chỉ đặt ở `.env` của máy bộ thu và biến môi trường Vercel, không bao giờ trong mã giao diện hay kho git.

## 3. Vercel

1. Đưa dự án lên một kho git riêng (private) rồi **Add New → Project** trong Vercel và chọn kho đó. Framework: *Other*. Không cần build command. `vercel.json`, `.python-version` (3.12) và thư mục `api/` đã sẵn sàng; `.vercelignore` loại `.env`, `data/`, bộ thu và test khỏi bản triển khai.
2. **Settings → Environment Variables** (Production), đặt:

| Biến | Giá trị |
|---|---|
| `SUPABASE_URL` | Project URL |
| `SUPABASE_SERVICE_ROLE_KEY` | khóa service_role |
| `RADAR_PASSWORD` | *Không bắt buộc.* Bỏ trống = không đăng nhập (công khai, chỉ đọc). Đặt để bật đăng nhập: tối thiểu 12 ký tự |
| `RADAR_SESSION_SECRET` | *Không bắt buộc.* Phải đặt cùng `RADAR_PASSWORD`: chuỗi ngẫu nhiên tối thiểu 32 ký tự |

Tạo giá trị ngẫu nhiên:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

3. Deploy. Mở địa chỉ `https://<project>.vercel.app`. Nếu không đặt hai biến mật khẩu thì vào thẳng dashboard, không có màn hình đăng nhập.
4. Điền `RADAR_PUBLIC_URL=https://<project>.vercel.app` vào `.env` máy bộ thu để Telegram gửi kèm liên kết.

**Chế độ không đăng nhập (mặc định khi không đặt `RADAR_PASSWORD` và `RADAR_SESSION_SECRET`).** Bất kỳ ai biết địa chỉ đều xem được dữ liệu thị trường đã xuất bản. Để việc đó an toàn hơn, bản công khai luôn **chỉ đọc**:

- Không ghi được rà soát (`/api/event-review` trả 403) và không đọc được nhật ký rà soát (`/api/event-audit` trả 403).
- Danh mục theo dõi, ngưỡng cảnh báo và ghi chú rà soát bị ẩn khỏi phản hồi, kể cả khi đã nằm trong dữ liệu xuất bản.
- Chỉ đặt **một** trong hai biến mật khẩu hoặc đặt giá trị quá yếu thì máy chủ từ chối mọi yêu cầu (503) thay vì mở công khai.

Cân nhắc trước khi để công khai: dữ liệu giao dịch từ SSI có thể bị điều khoản dữ liệu của SSI hạn chế phân phối lại. Nếu có nghi ngại, hãy bật đăng nhập.

**Bật đăng nhập (một người dùng).** Đặt cả `RADAR_PASSWORD` và `RADAR_SESSION_SECRET` rồi deploy lại. Cookie ký HMAC (`HttpOnly`, `Secure`, `SameSite=Strict`, hiệu lực 12 giờ); ghi rà soát cần thêm token CSRF gắn với phiên. Không có giới hạn số lần thử ở phía máy chủ (serverless không có trạng thái), nên dùng mật khẩu dài. Đăng xuất: gọi `/api/logout`.

## Trang luôn có phiên để xem

Nếu bộ thu chưa xuất bản (hoặc `SUPABASE_URL`/`SUPABASE_SERVICE_ROLE_KEY` chưa đặt), trang mở bằng một phiên **mô phỏng** có biểu ngữ 🧪 thay vì dashboard trống; khi có dữ liệu thật, trang tự chuyển. Nếu thiếu biến Supabase, `/api/radar?source=ssi` trả 503 nêu rõ hai biến cần đặt (không còn báo nhầm "tham số không hợp lệ"). Phiên mô phỏng đi kèm bản deploy là `cloud/demo_session.json.gz`.

## Lệnh Telegram

Bot trả lời `/start`, `/theodoi`, `/thitruong` (và mọi tin nhắn khác) từ máy bộ thu, không phải Vercel. Nó chỉ trả lời khi có tiến trình đang chạy: `collect_ssi.py` hoặc `python telegram_bot.py --run` (độc lập, không cần khóa SSI). Để bot luôn sống, chạy `scripts\install-tasks.ps1`. Kiểm tra: `python telegram_bot.py --status`; chạy `python telegram_bot.py --register` một lần để menu lệnh hiện trong Telegram.

## 4. Vận hành hằng ngày

- Máy bộ thu: chạy `scripts\install-tasks.ps1` (xem README) để bộ thu tự khởi động; `python health.py --notify` báo qua Telegram khi bộ thu ngừng.
- Nếu bộ thu ngừng, dashboard tự hiển thị "Bộ thu chưa cập nhật" khi bản xuất bản quá 3 phút trong giờ giao dịch.
- Rà soát sự kiện trên Vercel được lưu ở Supabase (`event_reviews`, `event_audit`). Chúng độc lập với rà soát ở dashboard cục bộ (SQLite). `export_labels.py` chỉ xuất nhãn cục bộ; nhãn trên cloud nằm trong bảng `event_reviews`.
- Dashboard ở Vercel chỉ có các ngày/phạm vi đã xuất bản (ngày mới nhất và `PUBLISH_HISTORY_DAYS` ngày trước). Ngày khác sẽ trả về ngày mới nhất.

## Giới hạn đã biết

- Tab **Theo dõi cổ phiếu** trên Vercel chỉ đọc. Danh mục cảnh báo Telegram (`monitor_preferences`), báo cáo cổ phiếu và SSI MCP lưu và chạy trong SQLite của máy bộ thu; chỉnh chúng ở dashboard cục bộ (`python app.py` trên máy bộ thu). Giao diện cloud tự khóa các nút này.
- Mỗi tệp giao diện mới (`web/*.js`) phải được thêm vào `vercel.json` (rewrites) và danh sách cho phép trong `cloud/handlers.py`; `test_cloud.DeploymentWiringTests` sẽ báo lỗi nếu quên.
- Hàm Vercel trả tối đa 4,5 MB mỗi phản hồi: bản toàn thị trường được nén gzip khi trình duyệt chấp nhận.
- Hàm RPC `review_event` và RLS chưa được chạy thử trên Postgres thật trong bộ kiểm thử (chỉ kiểm thử với bản giả). Sau khi chạy migration, hãy thử một lần rà soát từ giao diện.
- Ứng dụng phục vụ một người dùng; chưa có nhiều tài khoản hay phân quyền.

## Xử lý sự cố trên Vercel

- **Mọi URL trả `{"error": "Chỉ chấp nhận truy cập cục bộ cùng nguồn."}`:** Vercel đang chạy `app.py` (máy chủ cục bộ). `app.py` phải nằm trong `.vercelignore`; điểm vào của bản cloud là `index.py` (WSGI, bọc `cloud/handlers.py`). `test_vercel_bundle.py` kiểm tra điều này.
- **Kiểm tra sau khi deploy:** không đặt mật khẩu thì `/` mở thẳng dashboard (200) và `/api/event-review` trả 403 "Bản công khai chỉ đọc"; có đặt mật khẩu thì `/` chuyển sang `/login` và `/api/radar` trả `{"error": "Cần đăng nhập."}` (401). Thấy các kết quả đó là hàm cloud đang chạy.
- Chỉ bản deployment **Ready** mới thay địa chỉ chính. Nếu bản mới lỗi build, tên miền vẫn trỏ về bản cũ và bạn sẽ thấy lỗi cũ; mở **Deployments** và đọc log của bản mới nhất.
