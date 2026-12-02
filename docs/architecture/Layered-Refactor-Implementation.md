# FinMind — Module View sau refactor

Phạm vi đối chiếu bắt đầu từ `b370e15`. Figma Target vẫn là bản thiết kế đích. Bảng này ghi các dependency của implementation trên nhánh `refactor/layered-architecture`.

| Use case | Dependency trong implementation | File đối chiếu trong `backend/src/` |
|---|---|---|
| Auth và Access Guard | Auth API / Access Guard → Auth Application → Account & Session Repository. `Principal` là kiểu dữ liệu chung trong auth. | `api/routers/auth.py`, `auth/authorization.py`, `auth/application.py`, `auth/principal.py`, `auth/repository.py` |
| Watchlist | List và follow → Watchlist Application → Watchlist Repository. Unfollow có một thao tác persistence theo authenticated user và gọi repository trực tiếp. | `api/routers/watchlist.py`, `watchlist/application.py`, `watchlist/repository.py` |
| Graph | Graph API → Graph Application → Graph Reader và Document Source Lookup. Graph API, Research Chat và News Graph Review dùng chung reader factory qua `api/dependencies.py`. Ticker registry đứng ngoài các router. | `api/routers/graph_viewer.py`, `graph/application.py`, `graph/registry.py`, `graph/source_repository.py`, `api/dependencies.py` |
| Document | Document/Search API → Document/Search Application → Document Repository và Embedding Adapter. Ingestion chạy embedding trước khi mở transaction ghi source và chunks. | `api/routers/documents.py`, `api/routers/search.py`, `documents/application.py`, `documents/search_application.py` |
| Admin & Review | Các lệnh review, crawl, OCR, index, retry, resume và activate → Admin Application → Queue/Workers. Queue, OCR và pipeline dùng cùng source policy. Read-only job/status queries và những thao tác atomic hiện có vẫn dùng trực tiếp store phù hợp. | `api/routers/admin_ingestion.py`, `documents/admin_application.py`, `documents/admin_policy.py`, `documents/admin_ingestion.py`, `documents/admin_pipeline.py` |
| Market Analysis | Market API / Research → Analysis Use Cases → SQL Readers + Calculators. Reader mới nhận query inputs, giới hạn và benchmark mapping từ caller. | `market_data/analysis_queries.py`, `market_data/analysis_store.py`, `financial/health_db.py`, `financial/health_repository.py` |
| Retrieval Data Access | Nhóm các implementation Graph Access, Content Search và Document Repos. Các caller phụ thuộc thành phần cụ thể. | `graph/viewer.py`, `vector_retrieval/backend.py`, `documents/repository.py`, `graph_review/sources.py` |
| Model Gateway | Tên nhóm cho embedding và generation adapters có sẵn. Document ingestion sử dụng embedding trực tiếp, Content Search dùng embedding cho query, Grounded Answering nhận generation provider. | `documents/embeddings.py`, `vector_retrieval/backend.py`, `b1_answering/application/service.py`, `b1_answering/providers/gemini.py` |

Khi vẽ As-Is, đọc `analysis_queries.py` và `health_db.py` như các module use case. SQL đã chuyển sang `analysis_store.py` và `health_repository.py`. Các import tương thích ở module use case hướng xuống reader. Mô tả Admin cần có dependency tới dữ liệu tài liệu, nguồn và graph bên cạnh Admin Stores.

Các protected API áp dụng Access Guard theo endpoint và role. Public auth giữ cơ chế riêng. Composition code khởi tạo reader và inject implementation. Một số direct reads vẫn hợp lý cho danh sách và trạng thái. Đây là mô hình phân tầng theo trách nhiệm với các ngoại lệ đã nêu.

Các phase có thể rollback bằng revert commit theo thứ tự ngược. Với Admin, kiểm tra worker và job đang chạy trước khi đổi phiên bản backend. Các phase không có migration cần đảo ngược.
