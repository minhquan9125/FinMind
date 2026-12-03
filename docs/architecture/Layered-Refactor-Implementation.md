# FinMind — Module View sau refactor

Phạm vi đối chiếu bắt đầu từ `b370e15`. Figma Target vẫn là bản thiết kế đích. Bảng này ghi các dependency của implementation trên nhánh `refactor/layered-architecture`.

| Use case | Dependency trong implementation | File đối chiếu trong `backend/src/` |
|---|---|---|
| Auth và Access Guard | Auth API / Access Guard → Auth Application → Account & Session Repository. `Principal` là kiểu dữ liệu chung trong auth. | `api/routers/auth.py`, `auth/authorization.py`, `auth/application.py`, `auth/principal.py`, `auth/repository.py` |
| Quản trị người dùng | Admin Users API → Auth Application → Account Administration Store. Use case quản lý tra cứu tài khoản, xem hội thoại và đổi quyền. Store giữ kiểm tra và cập nhật atomic trong `admin_ops.update_user_access`. | `api/routers/admin_users.py`, `auth/application.py`, `auth/admin_users.py` |
| Watchlist | List, follow và unfollow → Watchlist Application → Watchlist Repository. Use case giữ phạm vi tài khoản và chuẩn hóa mã trước khi bỏ theo dõi. | `api/routers/watchlist.py`, `watchlist/application.py`, `watchlist/repository.py` |
| Graph | Graph API → Graph Application → Graph Reader và Document Source Lookup. Graph API, Research Chat và News Graph Review dùng chung reader factory qua `api/dependencies.py`. Ticker registry đứng ngoài các router. | `api/routers/graph_viewer.py`, `graph/application.py`, `graph/registry.py`, `graph/source_repository.py`, `api/dependencies.py` |
| Document | Document/Search API → Document/Search Application → Document Repository và Embedding Adapter. Ingestion chạy embedding trước khi mở transaction ghi source và chunks. | `api/routers/documents.py`, `api/routers/search.py`, `documents/application.py`, `documents/search_application.py` |
| Admin & Review | Ingestion API → Admin Application → Queue/Workers cho cả lệnh xử lý và truy vấn overview, job, bài viết, cấu hình, nhật ký. Composition khởi tạo Queue. Queue giữ các kiểm tra cập nhật atomic và dùng chung source policy với OCR và pipeline. | `api/routers/admin_ingestion.py`, `api/dependencies.py`, `documents/admin_application.py`, `documents/admin_policy.py`, `documents/admin_ingestion.py`, `documents/admin_pipeline.py` |
| Market Analysis | Market API / Research → Analysis Use Cases → SQL Readers + Calculators. Reader mới nhận query inputs, giới hạn và benchmark mapping từ caller. | `market_data/analysis_queries.py`, `market_data/analysis_store.py`, `financial/health_db.py`, `financial/health_repository.py` |
| Biểu đồ giá | Market API → Price Application → stored reader, file repository hoặc live overlay. API giữ validation và HTTP cache headers. | `api/routers/market_data.py`, `market_data/price_application.py` |
| Tin tức | Market API → News Application → file, tin đã duyệt hoặc PostgreSQL. Use case giữ thứ tự fallback và cách ghép tin theo ngày. | `api/routers/market_data.py`, `market_data/news_application.py` |
| Admin corpus, ngân sách và khóa model | Admin API → Admin Application → Corpus/Budget Stores. Admin API → Model Key Application → Key Store / provider. | `api/routers/admin_ingestion.py`, `documents/admin_application.py`, `documents/admin_key_application.py` |
| Hybrid Router | Hybrid Router API → Routing Application → Corpus Store. Store đọc serving pointer, active index và coverage; use case chọn kỳ báo cáo theo quy tắc hiện có. | `api/routers/hybrid_router.py`, `retrieval_orchestration/hybrid_router/routing_application.py`, `documents/routing_corpus_store.py` |
| Retrieval Data Access | Nhóm các implementation Graph Access, Content Search và Document Repos. Các caller phụ thuộc thành phần cụ thể. | `graph/viewer.py`, `vector_retrieval/backend.py`, `documents/repository.py`, `graph_review/sources.py` |
| Model Gateway | Tên nhóm cho embedding và generation adapters có sẵn. Document ingestion sử dụng embedding trực tiếp, Content Search dùng embedding cho query, Grounded Answering nhận generation provider. | `documents/embeddings.py`, `vector_retrieval/backend.py`, `b1_answering/application/service.py`, `b1_answering/providers/gemini.py` |

Khi vẽ As-Is, đọc `analysis_queries.py` và `health_db.py` như các module use case. SQL đã chuyển sang `analysis_store.py` và `health_repository.py`. Các import tương thích ở module use case hướng xuống reader. Mô tả Admin cần có dependency tới dữ liệu tài liệu, nguồn và graph bên cạnh Admin Stores.

Các protected API áp dụng Access Guard theo endpoint và role. Public auth giữ cơ chế riêng. Composition code khởi tạo và inject các dependency. Sơ đồ chỉ hiển thị các quan hệ chính. Companies API vẫn dùng query company facts trực tiếp. Các route Admin về giới hạn và đánh giá còn dùng store trực tiếp và nằm ngoài các use case corpus, ngân sách, khóa model.

Các phase có thể rollback bằng revert commit theo thứ tự ngược. Với Admin, kiểm tra worker và job đang chạy trước khi đổi phiên bản backend. Các phase không có migration cần đảo ngược.
