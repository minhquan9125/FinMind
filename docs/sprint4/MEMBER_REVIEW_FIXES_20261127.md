# Sửa các phản ánh kiểm thử ngày 27/11/2026

## Thay đổi

- Tin thị trường dùng lookup chunk có index theo `document_id, chunk_index, chunk_id`, chỉ đọc chunk chưa supersede, thứ tự ngày và ID ổn định. Thời gian chờ DB tối đa 3 giây, tính cả pool acquisition. Khi hết hạn, endpoint giữ phản hồi danh sách rỗng thay vì treo hoặc trả lỗi toàn panel.
- Alias chung nhận Kafi/Chứng khoán Kafi/KAI. Chuyển chủ đề từ FPT sang Kafi xóa scope BCTN và dùng KAI cho stored news, kể cả KAI chưa có trong registry snapshot cũ.
- `JWT_SECRET_KEY` bắt buộc; khóa thiếu, quá ngắn hoặc placeholder bị từ chối. `.env.example` có lệnh tạo khóa. Không tự sinh khóa production khi khởi động. Test dùng khóa ngẫu nhiên riêng trong tiến trình pytest.
- Mascot nằm trong BrowserRouter và không mount trên `/admin` hoặc `/admin/*`.
- Phân tích giá hiển thị độ cũ, trạng thái đối soát, cửa sổ thiếu dữ liệu, đối chiếu VNINDEX và nguồn/phê duyệt.
- Test generic CONTENT tiếp tục kiểm tra grounding, nguồn lỗi, đa doanh nghiệp và ràng buộc corpus bằng câu hỏi generic. Thêm ca riêng cho câu mua lại trái phiếu đi NEWS. Thứ tự evidence bổ sung tuân theo `recover_content`.
- FinancialCleaner dùng baseline tracked tại `tests/fixtures/source-hashes.json`, lấy từ commit dữ liệu đã có `8892f109e0eb36ba8d17df29fce331ce0159d110`. Chỉ chuẩn hóa CRLF→LF; không ghi đè nguồn và không phụ thuộc file `.agent-state` của máy khác.

## Migration

Các file canonical:

1. `supabase/migrations/20261127000100_news_document_lookup.sql`.
2. `supabase/migrations/20261127000200_market_reader_access.sql`.

Migration quyền dùng role nhóm `finmind_app_runtime`, không cấp thêm quyền ghi. Chỉ cấp toàn bộ SELECT trên activity/index market; sources, ingestion jobs, raw payloads và chỉ báo giá chỉ nhận các cột cần cho provenance/RSI. Policy SELECT giữ RLS bật; policy restrictive đang có tiếp tục có hiệu lực. Không cấp quyền đọc body raw payload hoặc trường vận hành qua các GRANT mới.

Cần có schema nền, bao gồm migration `20261111000100_daily_market_activity.sql`. Với database đã phục vụ ứng dụng, dùng helper để tạo index `CONCURRENTLY` thay cho CREATE INDEX thường trong migration:

```powershell
python backend/scripts/apply_market_read_fixes.py
python backend/scripts/apply_market_read_fixes.py --apply --out outputs/market-read-deployment.json
```

Lệnh đầu chỉ inspect/verify; lệnh thứ hai áp dụng. Helper đọc DSN operator từ `backend/.env.operator`, runtime từ Settings bình thường, kiểm tra hai kết nối cùng DB, không in DSN và không thay `.env`. Có thể dùng `--operator-env` chỉ định file khác. Index có lock timeout 2 giây; GRANT/policy chạy trong transaction. Nếu index build thất bại và để lại index invalid, helper dừng để operator kiểm tra, không tự drop index.

Đã áp dụng hai thay đổi DB này trong phiên sửa ngày 27/11. Bằng tài khoản runtime, news trả 10 bài trong 0,235 giây; trước đó truy vấn không hoàn tất trong 20 giây. Phân tích giá FPT trả `partial`, `as_of=2026-11-26`, trong 0,922 giây thay vì `InsufficientPrivilegeError`. `partial` là trạng thái dữ liệu, không phải xác nhận đã có đủ mọi chỉ số.

## Kiểm chứng pipeline và migration

`backend/tests/test_market_read_migrations.py` chạy trên PostgreSQL test riêng ở `127.0.0.1:15434`, tài khoản `finmind_test`. Mỗi test tạo database riêng có tên UUID rồi dọn database đó. Không chạy fixture ghi dữ liệu trên DSN ứng dụng.

Suite áp dụng migration hai lần, kiểm tra SELECT qua role thật/RLS, không thêm INSERT, không đọc cột body raw payload/ghi chú vận hành, kiểm tra lookup bỏ chunk superseded và dùng index. Một ca tạo bài fixture mới, duyệt, build index thật trong PostgreSQL, đăng ký corpus FROZEN và gọi chat đọc nguồn đã xác minh từ đúng corpus. Embedding trong ca này là test double xác định; không gọi Gemini, model embedding thật hoặc OCR thật.

Đã chạy thêm chính ca pipeline với `RUN_REAL_EMBEDDING_PIPELINE=1`, `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`: dùng model BGE-M3 thật đã cache, embedding CPU, pgvector thật, truy hồi từ corpus mới và chat trả nguồn đã xác minh. Kết quả đạt trong 41,88 giây. Dataset là bài fixture mới, không phải tin thật; không ghi vào DB/corpus dùng chung. Chế độ mặc định của suite vẫn dùng test double để không yêu cầu model 2,2 GB trên CI.

Không coi một ca tích hợp là benchmark chất lượng/tốc độ model, bằng chứng OCR/Gemini toàn chuỗi hay luồng UI đăng nhập. Không publish corpus hoặc graph dùng chung để chạy fixture.

## Lưu ý vận hành

Backend cần khởi động lại để nhận thay đổi Python/JWT. Không xoay khóa hiện có trong phiên này. Đã cài Python 3.12.13 qua uv và sửa `home`/`executable` trong `.venv/pyvenv.cfg` để khôi phục interpreter bị mất; giữ các package có sẵn. Cấu hình cũ được sao lưu trong artifact. Backend kiểm tra lại bằng Python 3.12 theo README; Dockerfile cũng dùng 3.12 vì mã kiểm tra junction cần API từ phiên bản này.

Lượt chẩn đoán Python 3.11 được giữ riêng trong các artifact `python311-*`, không dùng làm kết luận cuối. Hai ca graph vốn XPASS được bỏ marker xfail cũ, giữ nguyên assertion. Suite handoff WBS02 chỉ chạy khi đủ registry SQLite, company registry và example ghim; nếu thiếu, báo skip rõ lý do. Không tự tạo bản duyệt nhân sự giả để thay cho handoff thật.

Bằng chứng phiên sửa lưu tại `C:/NhanhFrontend/outputs/finmind-member-fixes-20261127`: log test, JUnit, build và JSON deployment (không có mật khẩu/token). Báo cáo review trước sửa nằm ở thư mục `finmind-member-review-20261127` cạnh đó.

Kết quả cuối `pytest backend/tests` bằng Python 3.12: **5.115 passed, 32 skipped, 2 xfailed, 0 failed**. Frontend: **215/215**; FinancialCleaner: **16 test và 59 subtest**; Vite production build đạt (còn cảnh báo bundle lớn). Một ca pipeline BGE-M3 thật chạy riêng cũng đạt. Không đo lại coverage toàn repository.

Container PostgreSQL test `finmind-member-fix-tests-20261127` được dừng sau khi xác minh; dùng `docker start finmind-member-fix-tests-20261127` nếu muốn chạy lại các ca cần cổng 15434. Đây là cluster riêng cho fixture, không phải DB dữ liệu nhóm ở 15433.
