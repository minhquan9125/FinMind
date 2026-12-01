// [A] Trang Upload: chọn file PDF/JSON hoặc import mã cổ phiếu.
// Nạp xong thì chuyển sang trang Tìm kiếm (dùng PATHS).
import { useNavigate, useAuth } from "../../app/router.jsx";
import UploadPanel from "../../components/UploadPanel.jsx";
import { PATHS } from "../../shared/paths.js";
import LegacyDocumentPage from "../../shared/ui/LegacyDocumentPage.jsx";

export default function UploadPage() {
  const navigate = useNavigate();
  const { user } = useAuth();
  // Display only; the API checks the same roles.
  const canUpload = (user?.roles || []).some(role => ["DATA_ENGINEER", "ADMINISTRATOR"].includes(String(role).toUpperCase()));
  return <LegacyDocumentPage title="Tải tài liệu" description="Đưa tài liệu vào kho tìm kiếm chung.">
    {canUpload ? <UploadPanel onProcessed={doc => navigate(PATHS.search(doc.id))} />
      : <p role="status" className="rounded-lg bg-amber-50 p-4 text-sm text-amber-900">Chỉ kỹ sư dữ liệu hoặc quản trị viên được tải tài liệu lên.</p>}
  </LegacyDocumentPage>;
}
