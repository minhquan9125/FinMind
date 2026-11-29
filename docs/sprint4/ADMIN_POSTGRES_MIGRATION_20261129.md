# Chuyển admin sang PostgreSQL dùng chung

## Phạm vi và lựa chọn schema

Mặc định mới: `ADMIN_STATE_BACKEND=postgres`. Khi PostgreSQL không kết nối được,
ứng dụng báo lỗi; không tạo một SQLite rỗng rồi hiển thị như dữ liệu dùng chung.
`ADMIN_STATE_BACKEND=sqlite` chỉ dùng chủ động cho test/offline/rollback.

Hai schema chứa đúng contract của các repository hiện tại:

- `admin_ops`: config, jobs, articles, reviews, job_articles, audit.
- `research_metrics`: metadata, requests, budget_versions, limit_versions,
  eval_runs, eval_results, gemini_keys, gemini_env_keys.
- `admin_ops.schema_migrations` ghi checksum migration.
- Giữ `public.admin_serving_corpus` làm con trỏ corpus duy nhất, không tạo bản sao
  `admin_ops.serving_corpus`. Import không ghi đè con trỏ đang phục vụ.

Không thay `public.ingestion_jobs` hoặc `public.news_articles` bằng hàng đợi admin:
chúng đang có dữ liệu xuất bản và các FK/consumer khác; snapshot ứng viên/duyệt/job
admin khác contract. Các bảng public cũ về query/evaluation/config không đủ cột
để thay trực tiếp các repository hiện có. Chuyển namespace riêng giúp bảo toàn
contract và kiểm thử tương đương trước khi dọn các bảng legacy thực sự không dùng.

Giữ toàn bộ bảng tài khoản/vai trò, tài chính/market, tài liệu/chunk/vector/corpus,
graph/review graph và `research_chat.*`, gồm `research_chat.schema_migrations`.

## Chuẩn bị

1. Fetch code mới, cài `backend/requirements.txt`. Migration chạy từ checkout đầy đủ
   vì SQL ở `docker/postgres/migrations`, không chạy từ image backend chỉ chứa src.
2. Dừng backend/scheduler **trên các máy đang ghi vào bộ SQLite cần nhập**. Chốt
   một bộ dữ liệu nguồn. Nếu hợp nhất nhiều bộ, chạy dry-run riêng; config/key
   state/ID xung đột phải được đối chiếu, không tự ghi đè.
3. Mở tunnel PostgreSQL. Chỉ định operator qua `ADMIN_STATE_MIGRATION_URL` trong
   môi trường riêng, hoặc dùng `backend/.env.operator`. Không commit connection
   string/khóa vào Git hoặc truyền qua tham số CLI.
4. Cài `pg_dump` bản tương thích server. Mặc định script sao lưu toàn database.
   Có thể dùng `--backup-scope schema`: sao lưu toàn bộ DDL/ACL PostgreSQL và hai
   SQLite bằng backup API (gồm WAL). Phương án này phù hợp cho import chỉ thêm
   schema/row mới, không ghi đè row PG; dọn bảng chỉ cho phép các bảng rỗng. Nó
   không phải backup dữ liệu chunk/vector/tài chính. Nếu cần khả năng khôi phục
   toàn DB ngoài phạm vi thao tác này, dùng mặc định full.

## Dry-run và apply

Chạy từ thư mục gốc FinMind; dùng thư mục output mới cho mỗi lần chạy:

```powershell
.\.venv\Scripts\python.exe backend/scripts/migrate_admin_state.py `
  --source outputs/admin-ingestion --output C:/private/admin-preflight-UNIQUE

.\.venv\Scripts\python.exe backend/scripts/migrate_admin_state.py `
  --source outputs/admin-ingestion --output C:/private/admin-import-UNIQUE `
  --pg-dump C:/path/to/pg_dump.exe --apply
```

Với dump vector quá lớn qua tunnel không ổn định, thêm `--backup-scope schema`.
Không coi một file dump của lần thất bại là backup hợp lệ. Chỉ dùng archive của
lần script đã báo thành công; hash được ghi trong result.json.

`--schema-only` chỉ cài cấu trúc; không được coi là đã chuyển dữ liệu. Apply bình
thường kiểm tra không có QUEUED/RUNNING trong snapshot trước khi nhập. Lưu
config/history/traces/keys trong một transaction. ID cũ giữ nguyên; các sequence
được đặt lại. Phiên budget/limit có ordinal thay cho SQLite rowid. Nhập lại cùng
nội dung không nhân đôi; cùng ID nhưng khác nội dung làm rollback toàn lần nhập.
Hai bộ key có fingerprint trùng hoặc dữ liệu FK không hợp lệ cũng bị từ chối.

Script cấp quyền trên schema/bảng/sequence state và con trỏ corpus cho các role
kết nối đã cấu hình trong `backend/.env`. Không cấp SUPERUSER. Với role ứng dụng
khác, DBA cấp tương đương trên đúng các object state. Không dùng operator cho
runtime nếu đã có role ứng dụng phù hợp.

## Cấu hình các backend dùng chung

Trong môi trường của **mỗi** backend/scheduler:

```dotenv
ADMIN_STATE_BACKEND=postgres
# Đặt connection string riêng qua secret manager/env, không đưa credential vào Git.
# ADMIN_STATE_DATABASE_URL=...
```

Thứ tự chọn kết nối: ADMIN_STATE_DATABASE_URL → DATABASE_URL. Không tự lấy
operator/ADMIN_INGEST_DATABASE_URL cho state runtime. Tất cả phải trỏ cùng
database thực (mỗi máy có thể dùng tunnel riêng).
Các backend có quyền đọc khóa được quản trị phải dùng cùng GEMINI_KEYS_SECRET
với bộ SQLite nguồn. Giữ ciphertext, không xuất khóa rõ, không gửi secret trong
chat/log. Khóa khai báo trong `.env` vẫn là cấu hình từng process; trạng thái tắt
theo fingerprint được chia sẻ qua DB.

Job có session advisory lock PostgreSQL chung trên ID, dùng cả ở worker và
recovery; daily_key và transaction lock chặn scheduler/job tạo trùng. Pool có
giới hạn kết nối. JSON/date/bool dùng kiểu PostgreSQL, API vẫn trả contract cũ.
Config budgets/limits dùng expected-version trong transaction; tạo evaluation
được serialize giữa các backend.

Thư mục ADMIN_INGESTION_DIRECTORY vẫn giữ file tạm OCR/embedding, manifest và
artifact. Trình xem các báo cáo WBS16 theo ADMIN_JOBS_DIRECTORY vẫn là file-based;
nếu cần chia sẻ chính các file báo cáo đó, cấu hình volume/object storage chung
riêng. Việc chuyển hai SQLite không tự upload các file này.

## Kiểm chứng trước dọn bảng

- So sánh source_rows/inserted/already_present trong result.json và count PG.
- Hai backend khác thư mục local thấy cùng config, articles, review, traces,
  ngân sách, trạng thái khóa và evaluation.
- Scheduler trùng ngày không tạo job thứ hai; hai worker không xử lý cùng ID.
- Backend thứ hai không recovery nhầm worker thứ nhất đang hoạt động.
- Khởi động lại vẫn đọc được dữ liệu; UI không phát sinh SQLite mới ở chế độ PG.
- Không đổi con trỏ corpus vì nhập dữ liệu; không đụng Neo4j.
- Cần chạy smoke API với auth thật trên môi trường chung sau khi áp dụng.

## Dọn 23 bảng legacy

Danh sách đóng trong `backend/scripts/retire_legacy_admin_tables.py`. Script chỉ
xem đúng public queries/query_companies/retrieval_results/gate_decisions/
gate_decision_evidence/answers/claims/citations/claim_verifications/reason_codes/
golden_sets/golden_questions/golden_question_companies/evaluation_runs/
evaluation_results/usage_events/audit_logs/system_configs/config_versions/
calc_inputs/metric_aliases/permissions/role_permissions.

```powershell
.\.venv\Scripts\python.exe backend/scripts/retire_legacy_admin_tables.py `
  --output C:/private/admin-retirement-check-UNIQUE

.\.venv\Scripts\python.exe backend/scripts/retire_legacy_admin_tables.py `
  --output C:/private/admin-retirement-UNIQUE `
  --pg-dump C:/path/to/pg_dump.exe --apply
```

Apply đòi marker migration mới, backup đã xác minh, khóa các bảng, đếm lại ngay trong
transaction; bất kỳ bảng nào có dữ liệu hoặc FK ngoài nhóm thì từ chối. DROP
RESTRICT theo nhóm, không CASCADE: dependency view/function được PostgreSQL
theo dõi sẽ chặn và rollback. Script không chứng minh consumer ngoài repository
không tồn tại; rà các dịch vụ/nhánh đang chạy trước khi áp dụng.

Có thể dùng lại backup vừa tạo ở bước import với `--existing-backup PATH`,
`--existing-backup-sha256 HASH` và `--backup-scope` đúng như result.json. Bản
schema backup đủ phục hồi cấu trúc của nhóm bảng được xác nhận rỗng; không được
dùng lý do này để xóa một bảng có dữ liệu. Guard vẫn kiểm lại count dưới khóa.

## Rollback

Dừng toàn bộ writer trước rollback. Giữ before.dump và snapshot hai SQLite.
Nếu PostgreSQL đã có dữ liệu mới sau cutover, export/đối chiếu phần mới trước khi
quay về SQLite; đổi backend đơn thuần sẽ bỏ mất phần mới đó trong UI. Khôi phục
dump vào DB riêng trước, kiểm tra rồi thực hiện restore có chọn lọc theo kế hoạch
DBA. Không restore đè toàn production trong khi các dịch vụ còn ghi.

Không xóa file SQLite/snapshot/dump trong đợt chuyển này. Không áp dụng migration
qua script khởi tạo của backend: một người triển khai schema trước, mọi backend
chỉ đọc/ghi theo quyền được cấp sau đó.
