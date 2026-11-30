// Khung chung cho các trang Admin: sidebar bên trái + vùng nội dung cuộn.
// Dùng Sidebar từ shared/ui; mục đang chọn lấy từ URL hiện tại.

import { useLocation, useNavigate, useAuth } from "../../app/router.jsx";
import { Sidebar } from "../../shared/ui";
import "./adminWorkspace.css";

// Địa chỉ lấy theo src/app/routes.js (paths.js chưa có đủ các địa chỉ admin này).
export const ADMIN_LINKS = {
  overview: "/admin/overview",
  traces: "/admin/traces",
  sources: "/admin/sources",
  jobs: "/admin/jobs",
  ingestion: "/admin/ingestion",
  corpus: "/admin/corpus",
  configuration: "/admin/configuration",
  evaluation: "/admin/evaluation",
  audit: "/admin/audit",
  users: "/admin/users",
};

const groups = [
  { label: "Vận hành", items: [
    { id: "overview", label: "Tổng quan vận hành", icon: "▦" },
    { id: "traces", label: "Theo dõi truy vấn", icon: "∿" },
    { id: "evaluation", label: "Đánh giá chất lượng", icon: "✔" },
  ] },
  { label: "Quản trị dữ liệu", items: [
    { id: "ingestion", label: "Thu thập & duyệt", icon: "↓" },
    { id: "jobs", label: "Job dữ liệu", icon: "▤" },
    { id: "sources", label: "Cấu hình nguồn", icon: "◍" },
    { id: "corpus", label: "Phiên bản kho dữ liệu", icon: "☰" },
  ] },
  { label: "Cấu hình hệ thống", items: [
    { id: "users", label: "Người dùng & phân quyền", icon: "♙" },
    { id: "configuration", label: "Ngưỡng & ngân sách", icon: "⚙" },
  ] },
  { label: "Kiểm toán", items: [
    { id: "audit", label: "Nhật ký kiểm toán", icon: "✓" },
  ] },
];

function activeIdFor(pathname) {
  if (pathname === "/admin" || pathname.startsWith("/admin/overview")) return "overview";
  const hit = Object.entries(ADMIN_LINKS).find(([id, path]) => id !== "overview" && pathname.startsWith(path));
  return hit ? hit[0] : "overview";
}

export default function AdminLayout({ children }) {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const { user, logout } = useAuth();
  const name = user?.name || "Quản trị viên";

  return (
    <div className="fm-workspace fm-admin flex h-screen w-full overflow-hidden bg-[#F8FAFC]" data-page={activeIdFor(pathname)}>
      <Sidebar
        groups={groups}
        activeId={activeIdFor(pathname)}
        onSelect={(id) => navigate(ADMIN_LINKS[id])}
        badge="ADMIN"
        profile={{ initials: name.slice(0, 2).toUpperCase(), name, role: "Quản trị viên" }}
        onProfile={() => navigate("/profile")}
        onLogout={async () => { await logout(); navigate("/login"); }}
      />
      <main className="fm-admin-main min-w-0 flex h-screen flex-1 flex-col overflow-y-auto">
        <div className="fm-admin-content">
        {children}
        </div>
      </main>
    </div>
  );
}
