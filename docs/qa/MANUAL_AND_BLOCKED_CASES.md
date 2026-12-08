# Danh sách Test Case Bắt Buộc Test Tay & Bị Chặn Hạ Tầng/Phiên Bản (`manual` & `blocked`)

Tổng số test case Review v11.6 là **670** ca trong Sprint 1–6, đối chiếu code nguồn `504be287`.

- Tự động hóa bằng Playwright + Pytest (`automatic`) có **650** ca
- Bắt buộc kiểm thử thủ công có con người tham gia (`manual`): **5** case
- Phép kiểm hỗ trợ (`partial`) có **1** ca `TC_S6_114`
- Tạm chặn (`blocked`) có **14** ca, gồm benchmark B0–B3 trên final 80 câu, hạ tầng và gold BIDV chưa được duyệt
- Chưa ánh xạ (`pending`) có **0** ca, ánh xạ hỗ trợ (`partial`) có **1** ca

> [!IMPORTANT]
> Không được tự ý sửa code sản phẩm hay giả lập kết quả để biến các case `blocked`/`manual` thành `Pass` giả. Khi mở Playwright UI (`npm.cmd run qa:ui`), các case này sẽ được ghi nhận trạng thái `Skipped (manual/blocked)` kèm lý do chi tiết và minh chứng cấu trúc.

## I. Nhóm Bắt Buộc Test Tay (5 cases - `manual`)

### TC_S6_052 — Adapter nguồn mới tuân thủ versioned interface (Sprint 6, )
- **Lý do test tay:** Đánh giá tiêu chí bảo trì/mở rộng mã nguồn bằng sức người: phải tự viết một Adapter mới tuân thủ versioned interface và đo thời gian triển khai thực tế của lập trình viên.
- **Điều kiện cần:** Có đặc tả interface và môi trường test dành cho adapter.
- **Cách thực hiện:**
1. Đọc interface chuẩn của adapter nguồn trong `backend/src/documents/`.
2. Cài đặt một adapter mẫu mới đọc dữ liệu tài chính theo đúng interface và bấm giờ thực tế.
3. Đăng ký adapter vào pipeline và kiểm tra không phải sửa mã core của retriever/UI.
4. Lưu PR diff, log chạy thử và bảng ghi thời gian thực hiện.
- **Kết quả mong đợi:** Adapter tương tác qua interface versioned không làm đổi contract AI Core; thời gian thực hiện được so với mục tiêu trong 3 ngày làm việc.

### TC_S6_053 — Nghiên cứu khả năng kiểm chứng citation (Sprint 6, )
- **Lý do test tay:** Nghiên cứu khả năng sử dụng với 12 người dùng thật thao tác kiểm chứng citation trên giao diện Chat và đo tỷ lệ thành công + thời gian hoàn thành.
- **Điều kiện cần:** Có kịch bản nghiên cứu 5 tác vụ được duyệt, 12 người tham gia và nguồn tham chiếu.
- **Cách thực hiện:**
1. Mời 12 người dùng thử nghiệm truy cập ứng dụng QA đã có dữ liệu BCTC/News/BCTN.
2. Giao mỗi người các câu hỏi mẫu kèm phiếu đo thời gian mở drawer citation, đối chiếu số trang/URL.
3. Ghi nhận số người hoàn thành chính xác trong ngưỡng (tối thiểu 8/12) và tổng hợp biên bản khảo sát.
- **Kết quả mong đợi:** Ít nhất 8/12 người xác minh được fact trong 2 phút; lưu cách đo và số người không hoàn thành.

### TC_S6_054 — Người dùng phân biệt facts, tính toán, tổng hợp và thiếu dữ liệu (Sprint 6, )
- **Lý do test tay:** Đánh giá nhận thức của người dùng thật: người dùng phải tự đọc câu trả lời Chat và phân biệt được đâu là fact trích dẫn, phép tính, tổng hợp và trạng thái thiếu dữ liệu.
- **Điều kiện cần:** Có câu trả lời mẫu chứa đủ bốn loại nội dung.
- **Cách thực hiện:**
1. Chuẩn bị 4 loại câu trả lời mẫu trên Chat QA (fact đơn, phép tính YoY/diff, tổng hợp phiên, thiếu dữ liệu).
2. Cho người dùng tham gia đánh giá đọc câu trả lời và tự phân loại vào 4 nhóm.
3. Chấm tỷ lệ phân biệt đúng trên phiếu khảo sát và lưu kết quả.
- **Kết quả mong đợi:** Các thành phần được phân biệt rõ theo giao diện/nội dung; kết quả quan sát được ghi lại, không đặt thêm tỷ lệ chưa có trong SRS.

### TC_S6_074 — Human audit ít nhất 20% final theo nhóm (Sprint 6, )
- **Lý do test tay:** Thẩm định chất lượng thủ công (Human Audit) trên ít nhất 20% tập câu hỏi `final` (tối thiểu 16/80 câu) bởi 2 người chấm độc lập và thực hiện trọng tài (adjudication).
- **Điều kiện cần:** Có 80 case final và danh sách category đã khóa.
- **Cách thực hiện:**
1. Lấy ngẫu nhiên >= 20% tập câu hỏi trong `docs/qa/datasets/snapshot-v1/final.jsonl`.
2. Hai người chấm độc lập đánh giá Faithfulness, Citation Correctness, Unit/Scope dựa trên nguồn gốc đã gắn.
3. Tính hệ số đồng thuận (agreement) giữa 2 người chấm, họp chốt các ca lệch và lưu file audit đã ký.
- **Kết quả mong đợi:** Mẫu đạt tối thiểu 20% và có phân tầng; lưu review độc lập, adjudication và agreement theo protocol.

### TC_S6_076 — Đăng nhập Google hợp lệ (Sprint 6, )
- **Lý do test tay:** Đăng nhập OAuth Google thật qua màn hình chọn tài khoản/xác thực của Google (sandbox headless không được tự động vượt xác thực Google hoặc bypass OAuth).
- **Điều kiện cần:** Có tài khoản Google test đã được cho phép, app và GOOGLE_CLIENT_ID được cấu hình.
- **Cách thực hiện:**
1. Mở trình duyệt tới trang `/login` trên môi trường đã cấu hình `GOOGLE_CLIENT_ID` hợp lệ.
2. Nhấn nút **Đăng nhập bằng Google**, chọn tài khoản QA được cấp phép và hoàn tất cấp quyền OAuth.
3. Xác nhận hệ thống tạo/đối chiếu tài khoản thành công, cấp phiên làm việc hợp lệ và không làm lộ token Google trong log.
- **Kết quả mong đợi:** Khi token hợp lệ đúng client, tài khoản được đăng nhập và phiên thuộc đúng user; secret/token không xuất hiện trong báo cáo.

## II. Nhóm Tạm Chặn Do Thiếu Hạ Tầng / Gate B3 / Môi Trường Ngoài (14 ca `blocked`)

B3 đã được tích hợp vào `cleanup/model-b-20261127` ở `504be287` và mặc định tắt. Các ca benchmark vẫn chờ gold, cấu hình và bằng chứng chạy thực tế được duyệt. Cần xác nhận `b3_evidence_gate=true` và `b3_answer_verification=true` trong manifest cùng trace khi chạy Q01–Q40 và bộ benchmark nghiệm thu.

| Mã Testcase | Sprint | Nhóm | Tên testcase | Lý do chưa tự động | Cách thực hiện khi đủ điều kiện |
|---|---|---|---|---|---|
| **TC_S4_012** | Sprint 4 |  | So sánh B1 và B2 trên cùng dữ liệu | Cần các run B1/B2 đã khóa cùng corpus, prompt, model, cấu hình và dữ liệu chấm. | Chạy benchmark có kiểm soát hai chế độ B1 (Vector) và B2 (Hybrid) trên cùng tập câu hỏi, cùng corpus, model và prompt để so sánh chỉ số relationship. |
| **TC_S6_043** | Sprint 6 |  | Đo p95 câu trả lời với 10 truy vấn AI đồng thời | Cần profile Locust đã chốt, 10 truy vấn đồng thời trên môi trường tải riêng, trạng thái cache và nguồn đo TTFT. | Khởi chạy hệ thống QA hoàn chỉnh cùng profile Locust mô phỏng 10 truy vấn AI đồng thời, thu thập file thống kê p95, error rate và từng mẫu timeout. |
| **TC_S6_044** | Sprint 6 |  | Ghi rõ lỗi và mẫu khi có truy vấn không hoàn thành | Cần kết quả profile Locust được ghi theo từng mẫu, phân biệt hoàn thành/lỗi/timeout và nguồn TTFT. | Khởi chạy hệ thống QA hoàn chỉnh cùng profile Locust mô phỏng 10 truy vấn AI đồng thời, thu thập file thống kê p95, error rate và từng mẫu timeout. |
| **TC_S6_047** | Sprint 6 |  | Giới hạn kích thước request theo cấu hình | Cần giới hạn kích thước request đo được và xác nhận giới hạn áp dụng cho endpoint test. | Bật middleware giới hạn HTTP body size (NFR02) và rate limit toàn cục trên FastAPI / reverse proxy, sau đó gửi payload vượt ngưỡng và loạt request vượt giới hạn để đo mã 413/429. |
| **TC_S6_048** | Sprint 6 |  | Kiểm rate limit tổng quát và giới hạn đăng nhập | Cần giới hạn request tổng quát và ngưỡng được xác nhận theo NFR02. | Bật middleware giới hạn HTTP body size (NFR02) và rate limit toàn cục trên FastAPI / reverse proxy, sau đó gửi payload vượt ngưỡng và loạt request vượt giới hạn để đo mã 413/429. |
| **TC_S6_057** | Sprint 6 |  | Triển khai Docker Compose trên host ghi nhận | Cần Docker Compose QA với host/volumes/limits đã định danh. | Trên host cài Docker/Docker Compose, chạy `docker compose up -d`, ghi dữ liệu Chat/Watchlist vào volume, thực hiện `docker compose restart` và kiểm tra dữ liệu vẫn còn. |
| **TC_S6_058** | Sprint 6 |  | Dữ liệu persistent sau restart container | Cần Docker Compose QA và volume test riêng để khởi động lại và kiểm độ bền dữ liệu. | Trên host cài Docker/Docker Compose, chạy `docker compose up -d`, ghi dữ liệu Chat/Watchlist vào volume, thực hiện `docker compose restart` và kiểm tra dữ liệu vẫn còn. |
| **TC_S6_066** | Sprint 6 |  | Đo line coverage của core modules | Cần danh sách core modules do nhóm chốt làm mẫu số coverage. | Chốt danh sách các core modules làm mẫu số phủ dòng code, sau đó chạy `pytest --cov=src.<module> --cov-report=term-missing`. |
| **TC_S6_070** | Sprint 6 |  | Ngưỡng correctness và faithfulness B3 | Cần tập final 80 câu đã khóa, gold numerical/B1 đối chứng và build B3. | Triển khai bản build B3 bật đủ `b3_evidence_gate=true` và `b3_answer_verification=true`, khóa tập `final.jsonl` (80 câu) và chạy bộ evaluator để đối chiếu ngưỡng. |
| **TC_S6_071** | Sprint 6 |  | Ngưỡng citation correctness và coverage | Cần tập final đã khóa với gold citation, locator và kết quả B3 để chấm. | Triển khai bản build B3 bật đủ `b3_evidence_gate=true` và `b3_answer_verification=true`, khóa tập `final.jsonl` (80 câu) và chạy bộ evaluator để đối chiếu ngưỡng. |
| **TC_S6_072** | Sprint 6 |  | Ngưỡng retrieval recall và insufficient-data safety | Cần tập final đã khóa có gold evidence, ca thiếu dữ liệu và build B3. | Triển khai bản build B3 bật đủ `b3_evidence_gate=true` và `b3_answer_verification=true`, khóa tập `final.jsonl` (80 câu) và chạy bộ evaluator để đối chiếu ngưỡng. |
| **TC_S6_073** | Sprint 6 |  | Phân biệt B0, B1, B2, B3 và tránh leakage | Cần manifest và trace B0–B3 trong đợt đánh giá chung đã khóa. | Triển khai bản build B3 bật đủ `b3_evidence_gate=true` và `b3_answer_verification=true`, khóa tập `final.jsonl` (80 câu) và chạy bộ evaluator để đối chiếu ngưỡng. |
| **TC_S6_086** | Sprint 6 |  | Kiểm riêng yêu cầu cô lập tài liệu theo chủ sở hữu | Cần chốt yêu cầu tài liệu private và fixture owner riêng với chính sách đã duyệt. | Khi kích hoạt tính năng tài liệu riêng tư theo người dùng, bổ sung cột/bảng `owner_id` cho document private và kiểm tra user B nhận 403/404. |
| **TC_S6_115** | Sprint 6 | Chat hồi quy | Cổ tức BIDV | Chờ kỳ, tỷ lệ gold, nguồn/locator, corpus khóa và ngưỡng thời gian được duyệt. | Gửi câu hỏi nguyên văn checkpoint 26/11 lên build đã chốt, lưu duration/status/trace, đối chiếu tỷ lệ, kỳ và citation với gold. |

## III. TC_S6_114 cần kiểm chứng trên PostgreSQL sau restart

Playwright chạy các phép kiểm ASGI hỗ trợ và ghi `Not Executed` cho nghiệm thu toàn ca do còn thiếu biến thể PostgreSQL thực tế. Phép kiểm xóa cache trong fixture hỗ trợ xác minh đường kiểm phiên phía server.

1. Chốt SHA build, dùng PostgreSQL QA chung và tài khoản QA được cấp quyền. Đăng nhập lấy access JWT còn hạn có claim `sid`, cùng refresh token. Gọi endpoint bảo vệ để ghi baseline HTTP 200.
2. Biến thể A gọi `POST /api/v1/auth/logout` với cả `Authorization: Bearer <access_jwt>` và body refresh token. Ghi logout HTTP 204, refresh HTTP 401 và request bằng access JWT cũ HTTP 401.
3. Đối chiếu claim `sid` với cột `public.sessions.session_id`. Đọc `revoked_at` của đúng phiên. Trên môi trường QA, restart tiến trình backend và kết nối lại cùng PostgreSQL. Biến thể B gọi lại bằng JWT cũ còn hạn, yêu cầu HTTP 401. Lưu log restart và ID DB cùng minh chứng thu hồi.
4. Biến thể C đăng nhập phiên mới, xác nhận API bảo vệ HTTP 200, gọi `/api/v1/auth/password/forgot` rồi `/api/v1/auth/password/reset`, ghi reset HTTP 204 và access JWT cũ HTTP 401.
5. Ghi kết quả riêng A/B/C, SHA, thời gian hết hạn JWT và trace ID. Toàn ca đạt Pass khi có đầy đủ bằng chứng cho ba biến thể. Tránh ghi token hoặc mã đặt lại mật khẩu vào báo cáo.

## IV. Điều kiện nghiệm thu tải và benchmark

`TC_S6_043–044` cần tải 10 truy vấn đồng thời, p95 <10 giây, p50, tỷ lệ lỗi, từng mẫu timeout, trạng thái cache và TTFT nếu đo được. `TC_S6_070–073` cần gold đã duyệt, manifest, trace và cấu hình B0–B3 trên cùng corpus, model, prompt. `TC_S6_074` cần biên bản human audit. Snapshot `snapshot-v1` hiện ghi `formal_b3_acceptance_approved=false`.

Các trạng thái workbook và Pass BIDV lịch sử được giữ trong tài liệu nguồn. Báo cáo QA sinh runId mới và ghi trạng thái theo bằng chứng của từng lượt.
