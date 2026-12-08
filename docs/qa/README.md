# FinMind v11 QA Suite (Playwright UI + Pytest Backend/Data/Integration)

Bộ QA đối chiếu Review v11.6 và cập nhật code `504be287`, ánh xạ **670 test case** trong Sprint 1–6.

- **Tự động (`automatic`)** có **650** ca trên Playwright Chromium và Pytest backend/SQLite.
- **Có phép kiểm hỗ trợ (`partial`)** có **1** ca `TC_S6_114`, cần thêm kiểm chứng PostgreSQL và restart tiến trình.
- **Thủ công (`manual`)**: **5** case (`TC_S6_052`, `TC_S6_053`, `TC_S6_054`, `TC_S6_074`, `TC_S6_076`)
- **Tạm chặn (`blocked`)** có **14** ca cần benchmark, hạ tầng hoặc bộ gold đã duyệt. B3 đã được tích hợp và mặc định tắt.

Các số trên mô tả phạm vi tự động hóa. Kết quả thực tế được ghi riêng cho mỗi lần chạy. Các trạng thái 621 Pass, 31 Fail, 13 Blocked và 5 Not Executed trong workbook thuộc lượt QA lịch sử.

### Các phép kiểm được cập nhật theo review ngày 04/12/2026

- `TC_S3_048` dùng retrieval fixture hợp lệ tại tầng `complete_retrieval`, kiểm ngân sách ngày và tháng với `input_tokens=10000`, `total_tokens=20000`, giá đã cấu hình và hai bộ đếm provider riêng. Cả hai kỳ giữ `DAILY_BUDGET_EXCEEDED`, phân biệt bằng `usage.period` cùng `starts_at/ends_at`. B1 trả `BUDGET_EXCEEDED`, B3 hiện trả `SYSTEM_UNAVAILABLE`. Đối chứng free/unconfigured xác nhận provider có được gọi. Mỗi PUT cấu hình có `reason` và `expected_version` mới nhất.
- `TC_S1_026/027/060` kiểm UC14/FR01, DATA_ENGINEER đọc cấu hình nguồn qua API được phép, sửa qua API bị 403 và UI chuyển về dashboard. Quyền UC15 tại `/admin/ingestion` được kiểm riêng.
- `TC_S3_011` kiểm hành vi trên code hiện tại, hỏi lại công ty còn thiếu và dùng `LATEST_AVAILABLE_PERIOD` khi thiếu kỳ. Nhóm phụ trách yêu cầu chốt việc ghi nhận By Design.
- `TC_S6_064` kiểm cửa sổ tuần Thứ Hai–Chủ Nhật theo giờ Việt Nam, loại usage của Chủ Nhật tuần trước. `TC_S6_065` kiểm thêm context C+1 và ngân sách hết trước generate.
- `TC_S6_081/082` kiểm nút tải PDF/Excel, đúng định dạng và bytes. Các test API/renderer đọc lại PDF/XLSX thật để đối chiếu kỳ, đơn vị, locator và thông báo thiếu dữ liệu.
- `TC_S6_114` kiểm logout với cả Bearer và refresh token, access JWT còn hạn, reset mật khẩu và đối chứng xóa cache thu hồi. Phép kiểm PostgreSQL sau restart vẫn cần bằng chứng riêng. Claim JWT `sid` tương ứng cột `public.sessions.session_id`, trạng thái thu hồi nằm ở `revoked_at`.
- `TC_S6_140` kiểm từ chối tự làm reviewer thứ hai, lưu reviewer độc lập cùng adjudication và đọc lại kết quả.
- `TC_S6_115` chờ gold BIDV, corpus và ngưỡng thời gian đã duyệt. `TC_S6_070–074` chờ benchmark B3 và human audit theo protocol. `TC_S6_043–044` chờ tải 10 truy vấn đồng thời, p95 <10 giây, p50, lỗi/timeout, cache và TTFT nếu đo được.

Các quyết định phạm vi `TC_S6_064`, `TC_S6_091`, `TC_S6_140` và nghiệm thu B3 cần được nhóm xác nhận cùng kết quả lượt mới.

## 1. Cách mở Playwright UI, chạy toàn bộ test & xem báo cáo

Mở PowerShell tại thư mục `FinMind/frontend`:

```powershell
cd FinMind/frontend
npm.cmd run qa:ui
```

Trong cửa sổ **Playwright UI**:
1. Bên cột trái hiển thị đầy đủ 6 thư mục theo từng Sprint:
   - `sprint-01` có 60 ca
   - `sprint-02` có 110 ca
   - `sprint-03` có 90 ca
   - `sprint-04` có 80 ca
   - `sprint-05` có 115 ca
   - `sprint-06` có 215 ca
2. Nhấn nút **Run all** (biểu tượng ▶ trên cùng cột Test Explorer) để chạy toàn bộ suite.
3. Mỗi test case hiển thị trực tiếp **Passed / Failed / Skipped**, lý do và attachment ngay trong Playwright UI.

Hoặc chạy toàn bộ suite dạng dòng lệnh (headless + xuất báo cáo):

```powershell
cd FinMind/frontend
npm.cmd run qa:test
```

## 2. Xem và xuất báo cáo + minh chứng đầy đủ theo mã testcase

Sau khi chạy xong (`qa:ui` hoặc `qa:test`), hệ thống tự động sinh đầy đủ báo cáo tại `FinMind/outputs/qa/`:
- `FinMind/outputs/qa/<runId>/index.html`: Báo cáo trực quan theo từng **Mã Testcase**, có sẵn **3 biểu đồ SVG** (biểu đồ tròn Pass/Fail/Blocked/Manual, biểu đồ cột chồng theo 6 Sprint, biểu đồ mức độ tự động hóa), nút **In / Xuất PDF**, bộ lọc theo **Sprint / Trạng thái / Tìm kiếm**, hiển thị **Kết quả thực tế** và đường dẫn mở thẳng **Minh chứng Playwright** (ảnh chụp UI `.png`, log node `pytest-results.json`, `qa-outcome.json`).
- Mở nhanh báo cáo biểu đồ của lần chạy mới nhất bằng lệnh: `npm.cmd run qa:charts:open` (hoặc tạo lại HTML bằng `npm.cmd run qa:charts`).
- `FinMind/outputs/qa/<runId>/results.csv`: File CSV tổng hợp 670 mã testcase để import lại vào Excel hoặc báo cáo đồ án.
- `FinMind/outputs/qa/<runId>/manifest.json` ghi runId mới, SHA commit thực chạy, commit nguồn `504be287`, trạng thái working tree, SHA-256 các file QA và hai đầu vào review. Attachment `pytest-results` giữ stdout/stderr gốc, kết quả từng node và collection error để đối chiếu giữa các lượt.
- `FinMind/outputs/qa/<runId>/results.json` & `FinMind/outputs/qa/latest.json`: Dữ liệu JSON đầy đủ của lần chạy gần nhất.
- `FinMind/outputs/qa/playwright-report/index.html`: Báo cáo HTML chuẩn của Playwright (mở nhanh bằng `npm.cmd run qa:report`).
- `FinMind/outputs/qa/monocart-report/index.html`: Báo cáo Dashboard Playwright chuyên nghiệp có **Pie Chart / Bar Chart / Trend / Suites theo Sprint / Ảnh chụp & Trace** từ `monocart-reporter` (mở nhanh bằng `npm.cmd run qa:monocart`).

## 3. Bộ dữ liệu tham chiếu & Tài liệu test tay

- Bộ câu hỏi/đáp án chuẩn có nguồn đối chiếu: `FinMind/docs/qa/datasets/snapshot-v1/` (`calibration.jsonl`, `final.jsonl`, `extended_reference.jsonl`, `manifest.json`), sinh bởi `FinMind/scripts/qa/build_reference_set.py`.
- Hướng dẫn chi tiết từng case bắt buộc test tay & case tạm chặn: [`MANUAL_AND_BLOCKED_CASES.md`](./MANUAL_AND_BLOCKED_CASES.md).
- Bảng ánh xạ 670 ca nằm trong `case-mapping.csv`. Các ca manual, blocked và partial nằm trong `manual-cases.csv`, đồng bộ với catalog của Playwright.

Snapshot JSONL được giữ LF theo `.gitattributes` để bảo toàn SHA-256 sau thao tác Git trên Windows. Test integrity tiếp tục đối chiếu byte gốc và locator nguồn.
