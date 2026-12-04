import { useEffect, useState } from "react";
import { Link, useParams, useAuth } from "../../app/router.jsx";
import { Button, Card, EmptyState, ErrorState, Skeleton, StatusBadge } from "../../shared/ui";
import AdminLayout, { ADMIN_LINKS } from "./AdminLayout.jsx";
import { localTime } from "./operationsApi.js";
import { staleFirst } from "../../shared/api/responseCache.js";
import { usersRequest } from "./usersApi.js";

const ROLE_LABELS = {
  ADMINISTRATOR: "Quản trị viên",
  DATA_ENGINEER: "Kỹ sư dữ liệu",
  EVALUATOR: "Người đánh giá",
  RESEARCHER: "Người dùng",
};
const ROLE_DESCRIPTIONS = {
  ADMINISTRATOR: "Toàn quyền hệ thống — đã bao gồm đầy đủ tất cả quyền quản trị, dữ liệu, đánh giá và Chat.",
  DATA_ENGINEER: "Chỉ vào mục Thu thập & duyệt tin, Job dữ liệu, Phiên bản kho dữ liệu và trang Chat.",
  EVALUATOR: "Chỉ vào mục Đánh giá chất lượng câu trả lời AI và trang Chat.",
  RESEARCHER: "Tài khoản thông thường — chỉ dùng Chat AI và xem thị trường, không vào trang Quản trị.",
};
const ROLE_ORDER = ["ADMINISTRATOR", "DATA_ENGINEER", "EVALUATOR", "RESEARCHER"];
const roleName = (role) => ROLE_LABELS[role] || role;
const normalizeRoleSelection = (roles = []) => {
  const sorted = sortRoles(Array.from(new Set(roles)));
  return sorted.includes("ADMINISTRATOR") ? ["ADMINISTRATOR"] : sorted;
};
const formatUserRoles = (roles = []) => {
  const normalized = normalizeRoleSelection(roles);
  return normalized.map(roleName).join(", ") || "Chưa có vai trò";
};
const rolePriority = (role) => {
  const index = ROLE_ORDER.indexOf(role);
  return index === -1 ? ROLE_ORDER.length : index;
};
const sortRoles = (roles = []) =>
  [...roles].sort((a, b) => rolePriority(a) - rolePriority(b) || String(a).localeCompare(String(b)));
const userRolePriority = (roles = []) =>
  roles.length ? Math.min(...roles.map(rolePriority)) : ROLE_ORDER.length + 1;
const sortUsersAdminFirst = (items = []) =>
  [...items].sort((a, b) => {
    const priorityDiff = userRolePriority(a.roles) - userRolePriority(b.roles);
    if (priorityDiff !== 0) return priorityDiff;
    const timeA = a.created_at ? Date.parse(a.created_at) || 0 : 0;
    const timeB = b.created_at ? Date.parse(b.created_at) || 0 : 0;
    if (timeB !== timeA) return timeB - timeA;
    return String(a.email || "").localeCompare(String(b.email || ""));
  });

export default function AdminUsersPage() {
  const { userId } = useParams(), { user: currentUser } = useAuth();
  const [search, setSearch] = useState(""), [query, setQuery] = useState(""), [roleFilter, setRoleFilter] = useState(""), [offset, setOffset] = useState(0);
  const [page, setPage] = useState(null), [selected, setSelected] = useState(null), [form, setForm] = useState(null);
  const [conversations, setConversations] = useState(null), [conversationOffset, setConversationOffset] = useState(0);
  const [reason, setReason] = useState(""), [error, setError] = useState(""), [detailError, setDetailError] = useState("");
  const [busy, setBusy] = useState(false), [loading, setLoading] = useState(false), [message, setMessage] = useState(""), [revision, setRevision] = useState(0);

  const availableRoleCodes = sortRoles(
    Array.from(new Set([...ROLE_ORDER, ...(page?.available_roles || []).map((r) => r.role_code)]))
  );
  const visibleItems = page
    ? sortUsersAdminFirst(
        roleFilter ? (page.items || []).filter((u) => (u.roles || []).includes(roleFilter)) : page.items
      )
    : [];
  const selectedId = userId || visibleItems[0]?.user_id;

  useEffect(() => {
    const abort = new AbortController(); setError(""); setLoading(true);
    const params = new URLSearchParams({ search: query, offset: String(offset), limit: "20" });
    if (roleFilter) params.set("role", roleFilter);
    const path = `?${params.toString()}`;
    staleFirst(`admin/users${path}`, () => usersRequest(path, abort.signal), data => { if (!abort.signal.aborted) setPage(data); }).catch(e => { if (!abort.signal.aborted) setError(e.message); })
      .finally(() => { if (!abort.signal.aborted) setLoading(false); });
    return () => abort.abort();
  }, [query, roleFilter, offset, revision]);
  useEffect(() => {
    const abort = new AbortController(); setSelected(null); setForm(null); setDetailError(""); setReason("");
    if (selectedId) usersRequest(`/${selectedId}`, abort.signal).then(data => {
      if (!abort.signal.aborted) { setSelected(data); setForm({ is_active: data.is_active, roles: normalizeRoleSelection(data.roles) }); }
    }).catch(e => { if (!abort.signal.aborted) setDetailError(e.message); });
    return () => abort.abort();
  }, [selectedId, revision]);
  useEffect(() => { setConversationOffset(0); setMessage(""); }, [selectedId]);
  useEffect(() => {
    const abort = new AbortController(); setConversations(null);
    if (selectedId) usersRequest(`/${selectedId}/conversations?offset=${conversationOffset}&limit=10`, abort.signal)
      .then(data => { if (!abort.signal.aborted) setConversations(data); }).catch(e => { if (!abort.signal.aborted) setConversations({ error: e.message }); });
    return () => abort.abort();
  }, [selectedId, conversationOffset, revision]);
  async function save(event) {
    event.preventDefault(); setBusy(true); setDetailError(""); setMessage("");
    try {
      await usersRequest(`/${selectedId}/access`, undefined, { method: "PUT", body: { ...form, expected_updated_at: selected.updated_at, reason } });
      setMessage("Đã cập nhật quyền truy cập, thu hồi phiên làm mới cũ và ghi nhật ký."); setRevision(v => v + 1);
    } catch (e) { setDetailError(e.message); } finally { setBusy(false); }
  }
  const self = selectedId === currentUser?.id;
  const hasAdminRole = Boolean(form?.roles.includes("ADMINISTRATOR"));
  const primaryRole = form ? sortRoles(form.roles)[0] || "" : "";
  const unchanged = selected && form && selected.is_active === form.is_active && JSON.stringify([...normalizeRoleSelection(selected.roles)].sort()) === JSON.stringify([...form.roles].sort()) && JSON.stringify([...selected.roles].sort()) === JSON.stringify([...form.roles].sort());
  return <AdminLayout>
    <header className="flex flex-wrap items-center justify-between gap-3"><div><h1 className="text-xl font-semibold">Người dùng & phân quyền</h1><p className="mt-2 text-sm text-slate-500">Tài khoản ứng dụng và liên kết tới cuộc trò chuyện, truy vấn của từng người.</p></div><Button variant="secondary" disabled={busy} onClick={() => setRevision(v => v + 1)}>Tải lại</Button></header>
    <form className="flex flex-wrap items-end gap-3" onSubmit={e => { e.preventDefault(); setQuery(search.trim()); setOffset(0); }}>
      <label className="min-w-[220px] flex-1 text-sm font-medium text-slate-700">Tìm theo tên hoặc email
        <input className="mt-1 block w-full rounded border border-slate-300 bg-white p-2 text-slate-900" maxLength={100} value={search} onChange={e => setSearch(e.target.value)} />
      </label>
      <label className="min-w-[220px] text-sm font-bold text-slate-900">Phân loại theo chức năng
        <select
          className="mt-1 block w-full rounded border border-slate-300 bg-white p-2 text-sm font-semibold text-slate-900"
          value={roleFilter}
          onChange={e => { setRoleFilter(e.target.value); setOffset(0); }}
        >
          <option value="">Tất cả chức năng</option>
          {availableRoleCodes.map(code => <option key={code} value={code}>{roleName(code)}</option>)}
        </select>
      </label>
      <Button className="self-end" type="submit">Tìm người dùng</Button>
    </form>
    {error && <ErrorState message={error} onRetry={() => setRevision(v => v + 1)} />}{!page && !error && <Skeleton rows={5} />}
    {page && loading && <p role="status" className="text-xs text-slate-500">Đang tải người dùng…</p>}
    <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)]">
      {page && <Card title={`${page.total} người dùng`} description={roleFilter ? `Đang lọc theo chức năng: ${roleName(roleFilter)}` : "Tài khoản Quản trị viên luôn được ưu tiên hiển thị đầu danh sách"}>
        <ul className="space-y-2">{visibleItems.map(item => {
          const isAdmin = (item.roles || []).includes("ADMINISTRATOR");
          const formattedRoles = formatUserRoles(item.roles);
          return <li key={item.user_id}>
            <Link aria-current={selectedId === item.user_id ? "page" : undefined} className={`block rounded-lg border p-3 ${selectedId === item.user_id ? "border-blue-400 bg-blue-50" : isAdmin ? "border-amber-300 bg-amber-50/40 hover:bg-amber-50/70" : "hover:bg-slate-50"}`} to={`${ADMIN_LINKS.users}/${item.user_id}`}>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="font-bold text-slate-900">{item.full_name || item.email}</p>
                {isAdmin && <span className="inline-flex items-center rounded-full border border-amber-300 bg-amber-100 px-2.5 py-0.5 text-xs font-bold text-amber-900">Quản trị viên</span>}
              </div>
              <p className="mt-1 break-all text-xs text-slate-500">{item.email}</p>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <StatusBadge tone={item.is_active ? "success" : "error"}>{item.is_active ? "Hoạt động" : "Đã khóa"}</StatusBadge>
                <span className="text-xs text-slate-700">Chức năng: <strong className="font-bold text-slate-900">{formattedRoles}</strong> · {item.trace_count} truy vấn đã liên kết</span>
              </div>
            </Link>
          </li>;
        })}</ul>
        {!visibleItems.length && <EmptyState title="Không có người dùng phù hợp" />}
        <div className="mt-4 flex items-center justify-between gap-2"><Button variant="secondary" disabled={!offset} onClick={() => setOffset(v => Math.max(0, v - 20))}>Trước</Button><span className="text-xs">Trang {offset / 20 + 1}</span><Button variant="secondary" disabled={offset + 20 >= page.total} onClick={() => setOffset(v => v + 20)}>Sau</Button></div>
      </Card>}
      <section className="min-w-0 space-y-5">{message && <p role="status" className="rounded bg-green-50 p-3 text-sm text-green-800">{message}</p>}{detailError && <ErrorState message={detailError} />}
        {selected && form ? <>
          <Card title={<span className="text-base font-bold text-slate-900">{selected.full_name || selected.email}</span>}>
            <dl className="space-y-2 text-sm">
              <div>Tên người dùng: <strong className="font-bold text-slate-900">{selected.full_name || selected.email}</strong></div>
              <div className="flex flex-wrap items-center gap-2">
                <span>Chức năng hiện tại:</span>
                <strong className="font-bold text-slate-900">{formatUserRoles(selected.roles)}</strong>
                {(selected.roles || []).includes("ADMINISTRATOR") && <span className="inline-flex items-center rounded-full border border-amber-300 bg-amber-100 px-2.5 py-0.5 text-xs font-bold text-amber-900">Quản trị viên</span>}
              </div>
              <div className="break-all">Email: {selected.email}</div>
              <div>Ngày tạo: {localTime(selected.created_at)}</div>
              <div>Đăng nhập gần nhất: {localTime(selected.last_login_at)}</div>
            </dl>
            <Link className="mt-4 inline-block text-sm text-blue-600 underline" to={`${ADMIN_LINKS.traces}?user_id=${selectedId}`}>Xem {selected.trace_count} truy vấn của người dùng →</Link>
          </Card>
          <form onSubmit={save} className="space-y-4 rounded-xl border bg-white p-5">
            <h2 className="font-bold text-slate-900">Quyền truy cập</h2>
            <fieldset disabled={busy} className="space-y-4">
              <label className="flex items-center gap-2 text-sm">
                <input type="checkbox" disabled={self} checked={form.is_active} onChange={e => setForm(f => ({ ...f, is_active: e.target.checked }))} />
                Cho phép đăng nhập và sử dụng tài khoản
              </label>
              <label className="block text-sm font-bold text-slate-900">Chọn nhanh chức năng chính
                <select
                  disabled={self}
                  className="mt-1 block w-full rounded border border-slate-300 bg-white p-2 text-sm font-semibold text-slate-900 disabled:bg-slate-100"
                  value={primaryRole}
                  onChange={e => {
                    const nextRole = e.target.value;
                    if (!nextRole) return;
                    setForm(f => ({
                      ...f,
                      roles: self ? ["ADMINISTRATOR"] : [nextRole],
                    }));
                  }}
                >
                  {!primaryRole && <option value="" disabled>-- Chọn chức năng --</option>}
                  {availableRoleCodes.map(code => <option key={code} value={code}>{roleName(code)}</option>)}
                </select>
              </label>
              <div className="space-y-2.5">
                <p className="text-sm font-bold text-slate-900">Chức năng / Vai trò chi tiết</p>
                {availableRoleCodes.map(roleCode => {
                  const isOtherWhenAdmin = hasAdminRole && roleCode !== "ADMINISTRATOR";
                  return (
                    <label key={roleCode} className={`flex items-start gap-2.5 text-sm ${isOtherWhenAdmin ? "opacity-55" : ""}`}>
                      <input
                        type="checkbox"
                        className="mt-0.5"
                        disabled={(self && roleCode === "ADMINISTRATOR") || isOtherWhenAdmin}
                        checked={roleCode === "ADMINISTRATOR" ? hasAdminRole : !hasAdminRole && form.roles.includes(roleCode)}
                        onChange={e => setForm(f => {
                          if (roleCode === "ADMINISTRATOR") {
                            if (e.target.checked) return { ...f, roles: ["ADMINISTRATOR"] };
                            if (self) return { ...f, roles: ["ADMINISTRATOR"] };
                            return { ...f, roles: ["RESEARCHER"] };
                          }
                          return {
                            ...f,
                            roles: e.target.checked
                              ? sortRoles(Array.from(new Set([...f.roles.filter(r => r !== "ADMINISTRATOR"), roleCode])))
                              : f.roles.filter(r => r !== roleCode),
                          };
                        })}
                      />
                      <span>
                        <strong className="font-bold text-slate-900">{roleName(roleCode)}</strong>
                        {ROLE_DESCRIPTIONS[roleCode] && <span className="block text-xs text-slate-500">{ROLE_DESCRIPTIONS[roleCode]}</span>}
                      </span>
                    </label>
                  );
                })}
              </div>
              {self && <p className="text-xs text-slate-500">Bạn không thể tự khóa hoặc gỡ quyền quản trị của chính mình.</p>}
              <label className="block text-sm">Lý do thay đổi<textarea required minLength={3} maxLength={1000} className="mt-1 block w-full rounded border p-2" value={reason} onChange={e => setReason(e.target.value)} /></label>
              <Button type="submit" loading={busy} disabled={unchanged || !form.roles.length || reason.trim().length < 3}>Lưu quyền truy cập</Button>
            </fieldset>
          </form>
          <Card title="Cuộc trò chuyện"><p className="mb-3 text-xs text-slate-500">Truy vấn mới được liên kết tự động. Trace cũ chưa ghi người dùng được giữ nguyên.</p>{!conversations ? <Skeleton rows={3} /> : conversations.error ? <ErrorState message={conversations.error} /> : <><ul className="space-y-3">{conversations.items.map(item => <li className="rounded border p-3" key={item.conversation_id}><p className="line-clamp-2 text-sm">{item.preview || "Cuộc trò chuyện chưa có tin nhắn"}</p><p className="mt-1 text-xs text-slate-500">{localTime(item.saved_at)} · {item.turns} lượt</p><Link className="mt-2 inline-block text-xs text-blue-600 underline" to={`${ADMIN_LINKS.traces}?user_id=${selectedId}&conversation_id=${item.conversation_id}`}>Xem truy vấn trong cuộc trò chuyện →</Link></li>)}</ul>{!conversations.items.length && <EmptyState title="Chưa có cuộc trò chuyện" />}<div className="mt-3 flex justify-between"><Button variant="secondary" disabled={!conversationOffset} onClick={() => setConversationOffset(v => Math.max(0, v - 10))}>Trước</Button><Button variant="secondary" disabled={conversationOffset + 10 >= conversations.total} onClick={() => setConversationOffset(v => v + 10)}>Sau</Button></div></>}</Card>
        </> : selectedId && !detailError ? <Skeleton rows={5} /> : null}
      </section>
    </div>
  </AdminLayout>;
}
