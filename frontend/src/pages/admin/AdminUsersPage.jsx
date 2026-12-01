import { useEffect, useState } from "react";
import { Link, useParams, useAuth } from "../../app/router.jsx";
import { Button, Card, EmptyState, ErrorState, Skeleton, StatusBadge } from "../../shared/ui";
import AdminLayout, { ADMIN_LINKS } from "./AdminLayout.jsx";
import { localTime } from "./operationsApi.js";
import { staleFirst } from "../../shared/api/responseCache.js";
import { usersRequest } from "./usersApi.js";
const roleName = role => ({ ADMINISTRATOR: "Quản trị viên", RESEARCHER: "Người dùng" }[role] || role);

export default function AdminUsersPage() {
  const { userId } = useParams(), { user: currentUser } = useAuth();
  const [search, setSearch] = useState(""), [query, setQuery] = useState(""), [offset, setOffset] = useState(0);
  const [page, setPage] = useState(null), [selected, setSelected] = useState(null), [form, setForm] = useState(null);
  const [conversations, setConversations] = useState(null), [conversationOffset, setConversationOffset] = useState(0);
  const [reason, setReason] = useState(""), [error, setError] = useState(""), [detailError, setDetailError] = useState("");
  const [busy, setBusy] = useState(false), [loading, setLoading] = useState(false), [message, setMessage] = useState(""), [revision, setRevision] = useState(0);
  const selectedId = userId || page?.items[0]?.user_id;
  useEffect(() => {
    const abort = new AbortController(); setError(""); setLoading(true);
    const path = `?search=${encodeURIComponent(query)}&offset=${offset}&limit=20`;
    staleFirst(`admin/users${path}`, () => usersRequest(path, abort.signal), data => { if (!abort.signal.aborted) setPage(data); }).catch(e => { if (!abort.signal.aborted) setError(e.message); })
      .finally(() => { if (!abort.signal.aborted) setLoading(false); });
    return () => abort.abort();
  }, [query, offset, revision]);
  useEffect(() => {
    const abort = new AbortController(); setSelected(null); setForm(null); setDetailError(""); setReason("");
    if (selectedId) usersRequest(`/${selectedId}`, abort.signal).then(data => {
      if (!abort.signal.aborted) { setSelected(data); setForm({ is_active: data.is_active, roles: [...data.roles] }); }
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
  const unchanged = selected && form && selected.is_active === form.is_active && JSON.stringify([...selected.roles].sort()) === JSON.stringify([...form.roles].sort());
  return <AdminLayout>
    <header className="flex flex-wrap items-center justify-between gap-3"><div><h1 className="text-xl font-semibold">Người dùng & phân quyền</h1><p className="mt-2 text-sm text-slate-500">Tài khoản ứng dụng và liên kết tới cuộc trò chuyện, truy vấn của từng người.</p></div><Button variant="secondary" disabled={busy} onClick={() => setRevision(v => v + 1)}>Tải lại</Button></header>
    <form className="flex flex-wrap gap-3" onSubmit={e => { e.preventDefault(); setQuery(search.trim()); setOffset(0); }}><label className="flex-1 text-sm">Tìm theo tên hoặc email<input className="mt-1 block w-full rounded border p-2" maxLength={100} value={search} onChange={e => setSearch(e.target.value)} /></label><Button className="self-end" type="submit">Tìm người dùng</Button></form>
    {error && <ErrorState message={error} onRetry={() => setRevision(v => v + 1)} />}{!page && !error && <Skeleton rows={5} />}
    {page && loading && <p role="status" className="text-xs text-slate-500">Đang tải người dùng…</p>}
    <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)]">
      {page && <Card title={`${page.total} người dùng`}><ul className="space-y-2">{page.items.map(item => <li key={item.user_id}><Link aria-current={selectedId === item.user_id ? "page" : undefined} className={`block rounded-lg border p-3 ${selectedId === item.user_id ? "border-blue-400 bg-blue-50" : "hover:bg-slate-50"}`} to={`${ADMIN_LINKS.users}/${item.user_id}`}><p className="font-medium">{item.full_name || item.email}</p><p className="mt-1 break-all text-xs text-slate-500">{item.email}</p><div className="mt-2 flex flex-wrap gap-2"><StatusBadge tone={item.is_active ? "success" : "error"}>{item.is_active ? "Hoạt động" : "Đã khóa"}</StatusBadge><span className="text-xs">{item.roles.map(roleName).join(", ") || "Chưa có vai trò"} · {item.trace_count} truy vấn đã liên kết</span></div></Link></li>)}</ul>{!page.items.length && <EmptyState title="Không có người dùng phù hợp" />}<div className="mt-4 flex items-center justify-between gap-2"><Button variant="secondary" disabled={!offset} onClick={() => setOffset(v => Math.max(0, v - 20))}>Trước</Button><span className="text-xs">Trang {offset / 20 + 1}</span><Button variant="secondary" disabled={offset + 20 >= page.total} onClick={() => setOffset(v => v + 20)}>Sau</Button></div></Card>}
      <section className="min-w-0 space-y-5">{message && <p role="status" className="rounded bg-green-50 p-3 text-sm text-green-800">{message}</p>}{detailError && <ErrorState message={detailError} />}
        {selected && form ? <>
          <Card title={selected.full_name || selected.email}><dl className="space-y-2 text-sm"><div className="break-all">{selected.email}</div><div className="break-all text-xs text-slate-500">{selected.user_id}</div><div>Ngày tạo: {localTime(selected.created_at)}</div><div>Đăng nhập gần nhất: {localTime(selected.last_login_at)}</div></dl><Link className="mt-4 inline-block text-sm text-blue-600 underline" to={`${ADMIN_LINKS.traces}?user_id=${selectedId}`}>Xem {selected.trace_count} truy vấn của người dùng →</Link></Card>
          <form onSubmit={save} className="space-y-4 rounded-xl border bg-white p-5"><h2 className="font-semibold">Quyền truy cập</h2><fieldset disabled={busy} className="space-y-4"><label className="flex items-center gap-2 text-sm"><input type="checkbox" disabled={self} checked={form.is_active} onChange={e => setForm(f => ({ ...f, is_active: e.target.checked }))} />Cho phép đăng nhập và sử dụng tài khoản</label><div className="space-y-2"><p className="text-sm font-medium">Vai trò</p>{(page?.available_roles || []).map(role => <label key={role.role_code} className="flex items-center gap-2 text-sm"><input type="checkbox" disabled={self && role.role_code === "ADMINISTRATOR"} checked={form.roles.includes(role.role_code)} onChange={e => setForm(f => ({ ...f, roles: e.target.checked ? [...f.roles, role.role_code] : f.roles.filter(r => r !== role.role_code) }))} />{roleName(role.role_code)}</label>)}</div>{self && <p className="text-xs text-slate-500">Bạn không thể tự khóa hoặc gỡ quyền quản trị của chính mình.</p>}<label className="block text-sm">Lý do thay đổi<textarea required minLength={3} maxLength={1000} className="mt-1 block w-full rounded border p-2" value={reason} onChange={e => setReason(e.target.value)} /></label><Button type="submit" loading={busy} disabled={unchanged || !form.roles.length || reason.trim().length < 3}>Lưu quyền truy cập</Button></fieldset></form>
          <Card title="Cuộc trò chuyện"><p className="mb-3 text-xs text-slate-500">Truy vấn mới được liên kết tự động. Trace cũ chưa ghi người dùng được giữ nguyên.</p>{!conversations ? <Skeleton rows={3} /> : conversations.error ? <ErrorState message={conversations.error} /> : <><ul className="space-y-3">{conversations.items.map(item => <li className="rounded border p-3" key={item.conversation_id}><p className="line-clamp-2 text-sm">{item.preview || "Cuộc trò chuyện chưa có tin nhắn"}</p><p className="mt-1 text-xs text-slate-500">{localTime(item.saved_at)} · {item.turns} lượt</p><Link className="mt-2 inline-block text-xs text-blue-600 underline" to={`${ADMIN_LINKS.traces}?user_id=${selectedId}&conversation_id=${item.conversation_id}`}>Xem truy vấn trong cuộc trò chuyện →</Link></li>)}</ul>{!conversations.items.length && <EmptyState title="Chưa có cuộc trò chuyện" />}<div className="mt-3 flex justify-between"><Button variant="secondary" disabled={!conversationOffset} onClick={() => setConversationOffset(v => Math.max(0, v - 10))}>Trước</Button><Button variant="secondary" disabled={conversationOffset + 10 >= conversations.total} onClick={() => setConversationOffset(v => v + 10)}>Sau</Button></div></>}</Card>
        </> : selectedId && !detailError ? <Skeleton rows={5} /> : null}
      </section>
    </div>
  </AdminLayout>;
}
