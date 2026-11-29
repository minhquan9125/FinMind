# Chuyển trạng thái admin sang PostgreSQL

Hai file `outputs/admin-ingestion/control.sqlite` và `research-metrics.sqlite` chứa 14 bảng nghiệp vụ. Migration `PostgreSQL/migrations/20261129000000_admin_state_postgres.sql` tạo 6 bảng trong `admin_ops` và 8 bảng trong `research_metrics`. Con trỏ corpus tiếp tục dùng `public.admin_serving_corpus`; không tạo bảng con trỏ thứ hai. Không tạo lại các bảng ERD đã xóa khỏi `public`.

**Trạng thái xác minh (29/11/2026):** migration đã chạy trên PostgreSQL 16 cô lập. Importer đã nhập 14 bảng có dữ liệu mẫu, đối chiếu số dòng, cập nhật identity sequence; khóa Gemini nhập từ SQLite vẫn giải mã được bằng cùng secret. Bài tích hợp đã kiểm tra job, khóa worker, recovery, bài viết, trace, cấu hình phiên bản, đánh giá, khóa Gemini và các endpoint admin đọc dữ liệu. Migration sau đó đã chạy trên VPS database `finmind` bằng role `finmind_team`: kết quả `COMMIT`, đủ 6 bảng `admin_ops` và 8 bảng `research_metrics`. Hai SQLite của **nhánh cleanup hiện tại** đã được sao lưu rồi nhập lên VPS: `admin_ops.config=1`, `research_metrics.metadata=1`, 12 bảng khác bằng 0; importer báo đối chiếu đủ 14 bảng. `backend/.env` của nhánh này đã bật `ADMIN_STATE_BACKEND=postgres`, đặt `ADMIN_STATE_DATABASE_URL` và `ADMIN_INGEST_DATABASE_URL` từ cấu hình operator; 6 endpoint admin chỉ đọc trả `200`. Những SQLite ở các worktree backup và repo chính là nguồn khác, chưa được nhập. Role `finmind_runtime_v1` hiện chưa có quyền `USAGE` trên hai schema mới; admin state dùng URL của role writer.

## Trình tự triển khai

1. Dừng **mọi** backend, scheduler và worker có thể ghi hai SQLite. Sao lưu hai file SQLite và PostgreSQL. Giữ bản sao SQLite để rollback.
2. Chạy **chỉ migration mới** `20261129000000_admin_state_postgres.sql` trên PostgreSQL dự định dùng; không chạy lại 12 migration lịch sử hoặc `database-main.sql` lên database đã hoạt động. Tài khoản backend cần quyền `USAGE` trên hai schema và `SELECT, INSERT, UPDATE, DELETE` trên các bảng, cùng quyền `USAGE, SELECT` trên các identity sequence. Tài khoản thực hiện migration phải có quyền tạo schema/bảng.
3. Trên máy chứa dữ liệu SQLite cần chuyển, chạy xem trước: `python backend/scripts/import_admin_state.py --root outputs/admin-ingestion`. Công cụ chỉ in số dòng, không in khóa hay nội dung bài.
4. Đặt `ADMIN_STATE_DATABASE_URL` trong môi trường của **lệnh nhập**, rồi chạy `python backend/scripts/import_admin_state.py --root outputs/admin-ingestion --apply`. Công cụ từ chối bảng đích không rỗng, nhập trong một transaction, so sánh số dòng và cập nhật identity sequence. Không tự sửa `public.admin_serving_corpus`: so sánh con trỏ hiện tại với `serving_corpus` trong SQLite và chọn corpus đúng theo thực tế triển khai.
5. Kiểm tra từng bảng đích bằng `SELECT count(*)` và thử đọc admin API. Bật `ADMIN_STATE_BACKEND=postgres` và `ADMIN_STATE_DATABASE_URL` giống nhau trên **mọi backend**. `GEMINI_KEYS_SECRET` cũng phải giống bí mật dùng để mã hóa các khóa cũ, nếu không khóa sẽ không giải mã được.
6. Thử tạo job, duyệt bài, đổi giới hạn/ngân sách, ghi trace chat, chạy đánh giá, bật/tắt khóa Gemini và khởi động hai backend để xác nhận job không chạy trùng. Chỉ khi đối chiếu xong mới ngừng giữ SQLite như nguồn rollback.

## Lưu ý vận hành

- `--apply` không xóa hoặc sửa hai SQLite. Nếu đích đã có dữ liệu, lệnh dừng để tránh nhập chồng.
- `admin_ops.jobs` chỉ cho phép một job `QUEUED` hoặc `RUNNING`; worker dùng PostgreSQL advisory lock theo ID job. Khi worker chết, kết nối mất và khóa tự nhả. Recovery kiểm tra cùng khóa trước khi đổi trạng thái.
- Các cột JSON sang JSONB; timestamp sang TIMESTAMPTZ; cờ khóa Gemini sang BOOLEAN. ID chuỗi giữ nguyên. `audit`, `reviews`, `eval_results` dùng identity; `budget_versions` và `limit_versions` dùng `version_seq` thay cho `rowid` SQLite.
- Không chạy lại backend ở chế độ SQLite sau khi đã có ghi mới ở PostgreSQL, trừ khi đã có kế hoạch khôi phục dữ liệu tương ứng; hai kho sẽ lệch nhau.
