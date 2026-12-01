# WBS15 — Graph Viewer và bằng chứng

Trang /graph gọi trực tiếp API riêng của WBS09 theo docs/sprint4/WBS15-graph-viewer-api-contract.md (graph-viewer-v1); không gửi câu hỏi qua Chat.

## Luồng cho người dùng

1. Chọn một trong 10 mã dự án (VCB, BID, CTG, MBB, TCB, FPT, CMG, ELC, ITD, ICT) từ dữ liệu READY đã công bố; công ty con/đối tác không được đưa vào danh sách doanh nghiệp gốc. Danh sách tải Company của từng phiên, tối đa 3 request đồng thời; chỉ nhóm các bản ghi khi backend có ticker rõ ràng. Không gộp định danh bằng tên. Tìm tên có thể không gõ dấu.
2. Nếu xác định được một nguồn phù hợp thì mở ngay. Khi nhiều bản không có ngày công bố đủ để xếp thứ tự hoặc nhiều định danh trong cùng phiên, hiển thị lựa chọn nguồn dễ đọc. Giữ nguyên phiên và đối tượng của deep link; không đoán UUID hoặc tự gộp các nguồn.
3. Mặc định mở sơ đồ node với công ty ở tâm và các liên hệ trực tiếp. Bấm node để xem thông tin và mở các liên hệ đã tải đến tối đa hai cấp. Muốn tìm thêm quanh node đó, dùng nút lấy node làm tâm: tải lại qua API trong cùng phiên, thay góc nhìn, có nút quay về doanh nghiệp. Chọn doanh nghiệp được thu gọn sau khi mở sơ đồ. Bộ lọc nhóm nằm trong phần tùy chọn, không bắt buộc trước khi xem sơ đồ. Có nhóm Nhân sự và chức vụ, Công ty liên quan, Cổ đông và sở hữu, Sự kiện và Tất cả; số lượng tính trên kết quả đã tải, không tuyên bố toàn bộ dữ liệu của doanh nghiệp. Nhóm rỗng có hướng dẫn đổi nguồn/bỏ lọc.
4. Bấm đường nối hoặc **Xem bằng chứng** trong thông tin node để đọc quote gốc, tài liệu và vị trí. Có thể chuyển sang **Danh sách dễ đọc**; đường nét đứt là liên hệ trung gian để giữ đối tượng nối được đến gốc, không tính thêm vào số quan hệ của nhóm.
5. Phiên graph, ID, tìm riêng Person/Event, loại quan hệ chi tiết, ngày và giới hạn nằm trong **Bộ lọc nâng cao**. Không có dữ liệu không được thay bằng fixture. Discovery thất bại một phần phải báo danh sách chưa đầy đủ; lỗi 401/403 chuyển về đăng nhập.

Catalog chỉ tải lại khi danh sách phiên đổi hoặc người dùng yêu cầu, không nhân toàn bộ các request danh sách theo mỗi lần polling. Các phần graph/chi tiết vẫn giữ chính sách cập nhật hiện có.

- GET /api/graph/versions: chỉ chọn READY. Phiên có `published_at` được sắp mới trước. Tự chọn nếu chỉ có một phiên hoặc tất cả phiên đều có mốc công bố hợp lệ. Nếu có nhiều phiên mà phiên cũ thiếu mốc này, yêu cầu người dùng chọn; không suy thứ tự từ UUID, không tự điền ngày cho dữ liệu cũ. Deep link vẫn giữ đúng phiên.
- GET /api/graph/entities: tự tải tối đa 50 thực thể của phiên đang chọn vào dropdown; chọn thực thể để xem graph. Tìm theo mã, ID hoặc tên và lọc loại khi nhiều kết quả; q bỏ trống là liệt kê trong phiên, không liệt kê chéo phiên.
- GET /api/graph/neighborhood: một phiên + một root, lọc loại/ngày, 1–2 hop, limit 1–100.
- GET /api/graph/relations/{id}?graph_version_id=...: bấm cạnh để lấy đầy đủ extraction, thời gian, review và evidence.

api.js dùng VITE_API_BASE_URL (mặc định cùng origin, Vite proxy /api tới localhost:8000), gửi Bearer token bằng authorization.js. Không đổi cấu hình BE/Chat.

## Mở từ Chat

/graph?graph_version_id=GRAPH-ID&entity_id=ENTITY-ID&relation_id=RELATION-ID

Giữ đúng phiên, root và bộ lọc khi tải; không tự đổi phiên của deep link. Nếu relation không có trong kết quả, báo rõ, không mở cạnh khác thay thế. ID được encode bằng URLSearchParams/encodeURIComponent.
Cạnh được chọn từ danh sách hoặc deep link tự mở các đường đến hai đầu cạnh trong dữ liệu đã tải, tô chọn và căn vào cạnh đó. Không tải thêm hoặc đổi phiên. Số lượng hiển thị phân biệt đối tượng/quan hệ đang vẽ với tổng đã tải.
Có thể truyền hops, limit, relation_type (lặp được), from, to. Đổi phiên/root/bộ lọc sẽ hủy request cũ và bỏ lựa chọn cạnh cũ; phản hồi cũ không được render.

## Hiển thị

GraphCanvas dùng Neovis.js. Hai chế độ dùng chung nền navy với lưới ô vuông, viền node xanh và tím, mũi tên màu cam. Hình dạng phân biệt doanh nghiệp, nhân sự và sự kiện. Neovis nhận dữ liệu từ API qua public datasets; dataFunction không mở driver Bolt, FE không chứa thông tin đăng nhập Neo4j. Xem tên đầy đủ bằng cách rê chuột hoặc chọn node. Các bản ghi có cùng hai đầu, chiều, loại quan hệ và chức danh dùng chung một mũi tên. Chọn node để xem ngày và bằng chứng của từng bản ghi.

Tái sử dụng GraphCanvas và giới hạn hai hop. Mỗi bản ghi giữ ID và thời điểm riêng trong dữ liệu, danh sách và liên kết bằng chứng. Drawer tải chi tiết riêng và đối chiếu chiều, thời gian, thuộc tính, review với cạnh trên graph. Giữ nguyên quote và locator. PDF chỉ thêm #page từ open.page backend cung cấp; News mở URL web, không dùng locator.page làm trang PDF.
open.status=UNAVAILABLE hoặc URL không an toàn: không tạo link, vẫn giữ quote/locator. URL ngoài có thể đòi quyền hoặc ngừng hoạt động sau khi backend trả về; UI không coi AVAILABLE là kiểm chứng HTTP nguồn ngoài.
API trả `502 GRAPH_EVIDENCE_MISSING` nếu quan hệ thiếu danh sách bằng chứng hoặc thiếu document/chunk/quote/locator hợp lệ. Frontend từ chối danh sách bằng chứng rỗng hoặc số lượng chi tiết khác cạnh đã tải. Việc link nguồn không mở được vẫn khác với việc không có bằng chứng.
Đổi kích thước canvas sẽ căn lại sau khi ổn định; polling cùng kích thước không đặt lại zoom/góc nhìn. Nhãn quan hệ được Việt hóa đủ 11 loại và bổ sung chức danh nếu nguồn có `attributes.position`.

Rỗng, nhiều kết quả/truncated, 409, 503/504, không tìm thấy thực thể/quan hệ và lỗi nguồn có trạng thái riêng. 401/403 chuyển về đăng nhập. Không lấy fixture thay lỗi API.

## Cập nhật dữ liệu và phiên nhân sự

Viewer đọc dữ liệu trực tiếp qua API, không ghim ID phiên hoặc danh sách quan hệ. Khi trang đang hiển thị, tự tải lại mỗi 30 giây và khi quay lại tab; có nút **Cập nhật ngay**. Giữ nguyên phiên, root, bộ lọc và node đang mở. Phiên READY mới xuất hiện trong danh sách để người dùng chọn; không tự đổi phiên của deep link. Fixture không chạy polling.

Ngoài GraphVersion/GraphEntity/GRAPH_RELATION, hỗ trợ contract `person-source-claims-v1` của SourcePersonGraphVersion/SourcePersonOccurrence/SourcePersonCompany/SOURCE_PERSON_CLAIM. Phiên này có nhãn **Nhân sự theo nguồn**, scope `SOURCE_DOCUMENT_ASSERTIONS`, review `SOURCE_REVIEWED`; giữ từng lần xuất hiện của tên người, chiều quan hệ và cả sáu loại chức vụ/sự kiện. Không gộp danh tính hoặc khẳng định đương nhiệm. Năm báo cáo không thay ngày hiệu lực; truy vấn có bộ lọc ngày không nhận các claim chưa xác nhận ngày.

Người nạp dữ liệu cần ghi vào cùng Neo4j mà backend kết nối, đúng một trong các contract trên và công bố phiên `READY`. Push code lên Git không tự nạp dữ liệu vào DB. Schema/contract mới cần bổ sung adapter; thêm bản ghi hoặc phiên theo contract đã hỗ trợ không cần nối lại giao diện.

## Fixture và kiểm tra

Chỉ bật fixture khi có query:
- /graph?fixture=success
- /graph?fixture=empty|error|loading|truncated|source-unavailable

mock.js là fixture UI minh họa theo contract, có Company/Person/Event, cạnh song song, PDF và News; không giả là dữ liệu Neo4j đã nghiệm thu hoặc gói 13 ca thật của Nhân. Không tạo thêm file fixture.
Mặc định /graph luôn gọi API thật.

Từ frontend:
node --test src/pages/graph/graphModel.test.js src/pages/graph/graphDiscovery.test.js
npm run build

Test kiểm tra token/query, contract, phiên/phạm vi, extraction, quote/locator, cạnh song song, rỗng/truncated, lỗi, hủy request và timeout. Nghiệm thu Neo4j/dữ liệu thật còn phụ thuộc phiên READY backend đã triển khai.

## Khám phá nhiều nhánh tại chỗ

Khi chọn doanh nghiệp chính, `BranchExplorer` giữ một instance vis-network, có bốn node điều khiển Nhân sự/Công ty liên quan/Cổ đông/Sự kiện. Bấm để mở, bấm lại để thu; không đổi URL hoặc phiên chính. Các node nhóm và đường nét đứt chỉ phục vụ giao diện, không phải dữ kiện trong database. Tải các candidate của cùng ticker bằng API đã kiểm tra contract, cache theo version+root trong vòng đời sơ đồ; thu nhánh không xóa cache, mở lại không gọi lại các nguồn đã tải thành công. Nguồn lỗi có nút thử lại và không được coi là rỗng. Đổi doanh nghiệp hoặc truy vấn tạo cache mới. Không gộp người trùng tên; node hiển thị được phân biệt theo nhóm/graph version/ID. Chỉ node doanh nghiệp gốc được quy về một tâm theo ticker backend đã xác nhận. Bấm cạnh nghiệp vụ truy chi tiết bằng ID/version/edge nguyên gốc, không truyền ID điều khiển UI vào validator.

Kiểm tra nhánh: `node --test src/pages/graph/branchModel.test.js`. Dữ liệu cache là ảnh chụp trong vòng đời sơ đồ, không tự khẳng định đã có mọi bản cập nhật mới.

Chọn một thực thể để giữ node đó cùng các node và cạnh nối trực tiếp. Trong BranchExplorer, viền xanh đánh dấu khung đang lọc. Các khung khác và góc nhìn vẫn giữ nguyên. Bấm lại trong khung hoặc chọn **Hiện lại cả khung** để khôi phục. Khung chi tiết ghi tên đầy đủ và dẫn đến bằng chứng. Khi có node được chọn, một vệt sáng lần lượt chạy theo chiều từng cạnh nối trực tiếp cho đến khi bỏ chọn. Hiệu ứng tạm ngừng khi rời tab hoặc bật giảm chuyển động. Màu và kiểu chữ tham khảo unslop của Damir Sokolovsky (@heydamir), CC BY 4.0.

Kéo ô tiêu đề nhóm để di chuyển khung và toàn bộ node trong nhóm. Vị trí được giữ khi thu rồi mở lại nhóm trong cùng sơ đồ.

## Bố cục cụm và giới hạn hiển thị

Các node trong nhánh xếp thành lưới ba cột, có vùng nền cụm riêng; thay cho bố cục tỏa tia. Mỗi nhánh mở 10 bản ghi thực thể đầu tiên; Xem thêm 10/Thu về 10 chỉ thay giới hạn hiển thị trên cache, không gọi lại API và không xóa dữ liệu. Tổng ghi trên nút là số bản ghi đã tải, không phải toàn bộ nhân sự hiện tại hoặc số danh tính duy nhất. Chỉ đưa cạnh vào projection khi cả hai đầu đã hiện. Các đường điều khiển từ nhóm tới từng thẻ ẩn mặc định; chọn một thực thể mới nhấn nhãn và cạnh trực tiếp, truy bằng chứng bằng ID/version gốc. Vùng cụm và nhóm là UI, không phải quan hệ nghiệp vụ mới. Mở nhánh/Xem thêm căn vùng đang khám phá; thao tác đóng bằng chứng không đổi viewport.
