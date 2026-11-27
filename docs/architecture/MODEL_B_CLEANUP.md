# Model B: ranh giới mã nguồn FinMind

Nhánh `cleanup/model-b-20261127` lấy `CODE-MAIN` làm nền và hợp nhất chức năng từ `backup-demo`. Đây là quy ước tổ chức để các thay đổi tiếp theo dễ tìm và kiểm tra.

| Phần | Nơi đặt | Quy tắc |
| --- | --- | --- |
| API và nghiệp vụ | `backend/src/` | Router chỉ xử lý HTTP; logic nghiệp vụ ở module tương ứng. |
| Script vận hành | `backend/scripts/` | Script gọi lại logic trong `backend/src/` khi có thể; không là nơi chứa logic dùng chung. |
| Giao diện | `frontend/src/` | Trang ở `pages/`, thành phần dùng chung ở `shared/`. |
| Thu thập và OCR | `data_pipeline/`, `ocr-router/` | Giữ mã, manifest và fixture cần thiết; kết quả chạy nằm ngoài Git. |
| Cơ sở dữ liệu | `supabase/migrations/`, `docker/postgres/init/` | Thay đổi schema có migration; không sửa snapshot runtime thay cho migration. |
| Tài liệu | `docs/` | Thiết kế và hướng dẫn; bằng chứng đã công bố được giữ nếu tài liệu trỏ trực tiếp tới nó. |

## Quy tắc cho file sinh ra

- Không theo dõi `.env.local`, cache pip, file trong `data/runtime/`, PDF đã tải, ảnh OCR `work/` và kết quả chạy mới trong `outputs/`.
- `outputs/s5_intent_v2_20261113/artifact-v2/` hiện là model được `intent_v2_classifier.py` đọc trực tiếp. Giữ nguyên artifact đã theo dõi cho đến khi có thay đổi đường dẫn và test tương ứng.
- Một số kết quả cũ trong `outputs/` là bằng chứng được tài liệu liên kết. Giữ chúng trong lần dọn này; các lượt chạy mới được `.gitignore` chặn mặc định.
- Trước khi bỏ module hoặc fixture, tìm nơi import/tham chiếu và chạy test liên quan. Không xóa theo tên file hoặc kích thước đơn thuần.

## Bước tiếp theo khi sửa tính năng

Mỗi thay đổi nên nằm trong một module nghiệp vụ, có test hồi quy cạnh bộ test hiện có và cập nhật tài liệu liên quan. Nếu chuyển artifact model ra khỏi `outputs/`, cần sửa cả đường dẫn mặc định, script build, hướng dẫn chạy và kiểm tra tải model trên clone mới.
