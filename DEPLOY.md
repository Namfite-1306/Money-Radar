# Triển khai: bộ thu + Telegram ở máy chủ riêng, dashboard ở Vercel, dữ liệu ở Supabase

```text
SSI WebSocket → collect_ssi.py ──► SQLite (nơi tính toán)
                    │  ├─► Telegram (cảnh báo)
                    │  └─► publish: Supabase Postgres ──► hàm Python trên Vercel ──► trình duyệt (có mật khẩu)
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
| `RADAR_PASSWORD` | mật khẩu dài, tối thiểu 12 ký tự (nên 20+ ký tự ngẫu nhiên) |
| `RADAR_SESSION_SECRET` | chuỗi ngẫu nhiên tối thiểu 32 ký tự |

Tạo giá trị ngẫu nhiên:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

3. Deploy. Mở địa chỉ `https://<project>.vercel.app`, đăng nhập bằng `RADAR_PASSWORD`.
4. Điền `RADAR_PUBLIC_URL=https://<project>.vercel.app` vào `.env` máy bộ thu để Telegram gửi kèm liên kết.

Đăng nhập: cookie ký HMAC (`HttpOnly`, `Secure`, `SameSite=Strict`, hiệu lực 12 giờ), ghi rà soát cần thêm token CSRF gắn với phiên. Không có giới hạn số lần thử ở phía máy chủ (serverless không có trạng thái), nên dùng mật khẩu dài; có thể bật Vercel Firewall rate limit nếu gói của bạn hỗ trợ. Đăng xuất: gọi `/api/logout`.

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
- **Kiểm tra sau khi deploy:** `/` phải chuyển sang `/login`; `/api/radar` khi chưa đăng nhập phải trả `{"error": "Cần đăng nhập."}` (401). Nếu thấy hai kết quả đó thì hàm cloud đang chạy.
- Chỉ bản deployment **Ready** mới thay địa chỉ chính. Nếu bản mới lỗi build, tên miền vẫn trỏ về bản cũ và bạn sẽ thấy lỗi cũ; mở **Deployments** và đọc log của bản mới nhất.
