// [C] Trang Phân tích: chi tiết chunk và bảng từ vựng.
// Lấy documentId từ địa chỉ; có nút quay lại trang Tìm kiếm (dùng PATHS).
import { useParams } from "../../app/router.jsx";
import ChunkDetailPanel from "../../components/ChunkDetailPanel.jsx";
import VocabPanel from "../../components/VocabPanel.jsx";
import { PATHS } from "../../shared/paths.js";
import LegacyDocumentPage from "../../shared/ui/LegacyDocumentPage.jsx";

export default function AnalysisPage() {
  const { documentId } = useParams();
  return <LegacyDocumentPage title="Phân tích tài liệu" description="Xem các đoạn nội dung và từ vựng của tài liệu."
    links={[["Tìm trong tài liệu", PATHS.search(documentId)]]}>
    <ChunkDetailPanel key={documentId} documentId={documentId} />
    <VocabPanel key={`vocab-${documentId}`} documentId={documentId} />
  </LegacyDocumentPage>;
}
