// [B] Trang Tìm kiếm: nhập câu hỏi, hiển thị kết quả có highlight.
// Lấy documentId từ địa chỉ; có nút sang trang Phân tích (dùng PATHS).
import { useParams } from "../../app/router.jsx";
import SearchPanel from "../../components/SearchPanel.jsx";
import { PATHS } from "../../shared/paths.js";
import LegacyDocumentPage from "../../shared/ui/LegacyDocumentPage.jsx";

export default function SearchPage() {
  const { documentId } = useParams();
  return <LegacyDocumentPage title="Tìm trong tài liệu" description="Tìm nội dung trong tài liệu đã tải."
    links={[["Phân tích tài liệu", PATHS.analysis(documentId)]]}>
    <SearchPanel key={documentId} documentId={documentId} />
  </LegacyDocumentPage>;
}
