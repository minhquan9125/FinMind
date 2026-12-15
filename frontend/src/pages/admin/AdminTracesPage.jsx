import { useEffect, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "../../app/router.jsx";
import { Button, Card, EmptyState, ErrorState, Skeleton, StatusBadge } from "../../shared/ui";
import AdminLayout, { ADMIN_LINKS } from "./AdminLayout.jsx";
import { staleFirst } from "../../shared/api/responseCache.js";
import { getOperations, localTime, userDisplayName, userHandle } from "./operationsApi.js";
import { answerMode, b3View, corpusLabel, groundingView, routingView, stepTimes } from "./traceMetrics.js";

const LABELS = { SUCCESS: "Có câu trả lời", ERROR: "Lỗi vận hành", INSUFFICIENT_EVIDENCE: "Không đủ bằng chứng", CLARIFICATION: "Cần làm rõ", OTHER: "Phản hồi khác" };
const tone = outcome => outcome === "SUCCESS" ? "success" : outcome === "ERROR" ? "error" : "warning";
const number = value => value == null ? "Chưa ghi nhận" : Number(value).toLocaleString("vi-VN");
function Row({ label, children }) { return <div className="flex flex-wrap justify-between gap-3 border-b py-2 text-sm"><dt className="text-slate-500">{label}</dt><dd className="max-w-xl break-all text-right">{children ?? "Chưa ghi nhận"}</dd></div>; }

function TraceDetail({ row }) {
  const d = row.details || {};
  const routing = routingView(d), grounding = groundingView(d), b3 = b3View(d);
  const steps = stepTimes(row);
  const names = [...new Set(row.calls.map(call => call.model))];
  return <div className="space-y-5">
    <div className="rounded-xl border bg-white p-4"><p className="text-sm font-medium text-slate-900">{d.question || "Lượt cũ chưa lưu nội dung câu hỏi."}</p><div className="mt-3"><StatusBadge tone={tone(row.outcome)}>{LABELS[row.outcome] || row.outcome}</StatusBadge></div></div>
    <Card title="(1) Tổng quan truy vấn"><dl>
      <Row label="Bắt đầu">{localTime(row.created_at)}</Row><Row label="Thời gian thực tế">{(row.duration_ms / 1000).toFixed(3)} giây</Row>
      <Row label="Người dùng">{row.user_id ? <Link className="text-blue-600 underline" to={`${ADMIN_LINKS.users}/${row.user_id}`}>{userDisplayName(row.user_name, row.user_email, row.user_id)}</Link> : "Lượt cũ hoặc chạy hệ thống chưa ghi người dùng"}</Row>
      {(row.user_id || row.user_name || row.user_email) && <Row label="Tên định danh">{userHandle(row.user_name, row.user_email, row.user_id)}</Row>}
      <Row label="Cuộc trò chuyện">{row.conversation_id ? "Đã liên kết phiên hội thoại" : "Chưa ghi nhận"}</Row>
      <Row label="Doanh nghiệp">{row.companies.join(", ") || "Không xác định"}</Row><Row label="Model">{names.join(", ") || "Không gọi model"}</Row>
      <Row label="Phiên bản cấu hình xử lý">{d.policy_version}</Row><Row label="Kho dữ liệu">{d.corpus_version_id ? "Đang dùng kho tài liệu đã đóng băng" : corpusLabel(d)}</Row><Row label="Cách trả lời">{answerMode(row)}</Row>
    </dl></Card>
    <Card title="(2) Trạng thái">{d.reason_code ? <StatusBadge tone={row.outcome === "SUCCESS" ? "success" : "error"}>{d.reason_code}</StatusBadge> : <p className="text-sm">Lượt cũ chưa lưu mã trạng thái.</p>}<p className="mt-3 text-xs text-slate-500">Có câu trả lời gồm cả trích nguyên văn từ nguồn dự phòng; chưa đồng nghĩa với toàn bộ nội dung đã qua Verifier.</p></Card>
    <Card title="(3) Phân loại nguyên nhân"><StatusBadge tone={tone(row.outcome)}>{LABELS[row.outcome] || row.outcome}</StatusBadge><p className="mt-3 text-sm text-slate-500">{row.response_mode === "SOURCE_EXTRACT" ? "Kết quả trích từ nguồn; không coi là model diễn đạt thành công." : "Phân loại dựa trên kết quả cuối của lượt xử lý, không suy đoán từ lượng token."}</p></Card>
    <Card title="(4) Các bước xử lý"><dl><Row label="Tìm bằng chứng">{steps.retrieval}</Row><Row label="Tạo/kiểm tra câu trả lời">{steps.answer}</Row><Row label="Toàn lượt">{(row.duration_ms / 1000).toLocaleString("vi-VN", { maximumFractionDigits: 3 })} giây</Row></dl><p className="mt-3 text-xs text-slate-500">Phần chênh lệch với toàn lượt là các bước chưa đo riêng, như nhận diện câu hỏi.</p></Card>
    <Card title="(5) Truy xuất dữ liệu & nguồn đã dùng"><dl><Row label="Backend truy xuất">{d.retrieval_backend}</Row><Row label="Đoạn bằng chứng ứng viên">{d.evidence_count == null ? null : number(d.evidence_count)}</Row>{routing && <><Row label="Tuyến xử lý">{routing.route}</Row><Row label="Bộ nạp đã chạy">{routing.adapters.join(", ") || null}</Row><Row label="Số lần gọi Graph / Vector">{routing.graphCalls == null && routing.vectorCalls == null ? null : `${routing.graphCalls ?? "—"} / ${routing.vectorCalls ?? "—"}`}</Row><Row label="Loại bằng chứng">{routing.evidenceTypes.map(t => `${t.type}: ${t.count}`).join(", ") || null}</Row></>}</dl>
      <div className="mt-4 space-y-3">{(d.sources || []).map((source, i) => <div key={`${source.chunk_id}-${i}`} className="rounded-lg border p-3 text-sm"><p className="font-medium">{source.title || source.source_type || `Nguồn trích dẫn #${i + 1}`}</p>{source.url && <a className="mt-2 inline-block text-blue-600 underline" href={source.url} target="_blank" rel="noreferrer">Mở nguồn gốc</a>}</div>)}{!d.sources?.length && <p className="text-sm text-slate-500">Không có nguồn trích dẫn được ghi cho lượt này.</p>}</div>
    </Card>
    <Card title="(6) Evidence Gate & kiểm tra nguồn">{b3.length ? b3.filter(item => item.key === "b3_evidence_gate").map(item => <p key={item.key} className="text-sm"><StatusBadge tone={item.enabled ? "success" : "neutral"}>{item.label}: {item.enabled ? "Bật" : "Tắt"}</StatusBadge></p>) : <StatusBadge>Lượt cũ chưa ghi trạng thái Gate</StatusBadge>}{grounding ? <div className="mt-3 space-y-2 text-sm"><p>Kết quả kiểm tra nguồn của B1: <strong>{grounding.status || "Không rõ"}</strong>{grounding.reason ? ` · ${grounding.reason}` : ""} · {grounding.citations} trích dẫn{grounding.mode ? ` · ${grounding.mode}` : ""}</p>{grounding.checks.length > 0 && <ul className="space-y-1">{grounding.checks.map(check => <li key={check.key}><StatusBadge tone={check.enabled ? "success" : "neutral"}>{check.enabled ? "Bật" : "Tắt"}</StatusBadge> <span className="ml-2">{check.label}</span></li>)}</ul>}{grounding.rejectedReason && <p className="rounded bg-amber-50 p-2 text-amber-900">Bản nháp của Gemini bị bác ở bước kiểm tra nguồn: {grounding.rejectedReason}. Hệ thống dùng câu dựng từ dòng nguồn.</p>}</div> : <p className="mt-3 text-sm text-slate-500">Lượt này chưa lưu số đo kiểm tra nguồn. Không suy ra kết quả chỉ vì có câu trả lời.</p>}</Card>
    <Card title="(7) Xác minh câu trả lời (Verifier)">{b3.length ? b3.filter(item => item.key === "b3_answer_verification").map(item => <p key={item.key}><StatusBadge tone={item.enabled ? "success" : "neutral"}>{item.label}: {item.enabled ? "Bật" : "Tắt"}</StatusBadge></p>) : <StatusBadge>Lượt cũ chưa ghi trạng thái Verifier</StatusBadge>}<p className="mt-3 text-sm text-slate-500">{b3.some(item => item.key === "b3_answer_verification" && !item.enabled) ? "Verifier B3 đang tắt trong cấu hình nên không có tỷ lệ luận điểm được hỗ trợ. Việc kiểm tra thực tế của lượt này là các bước kiểm tra nguồn ở mục (6)." : "Chưa có tỷ lệ luận điểm được hỗ trợ từ bộ Verifier để hiển thị cho lượt này."}</p></Card>
    <Card title="(8) Mức sử dụng tài nguyên & Token"><dl><Row label="Input token đã biết">{number(row.known_input)}</Row><Row label="Output token đã biết">{number(row.known_output)}</Row><Row label="Tổng token đã biết">{number(row.known_total)}</Row><Row label="Lần gọi thiếu số liệu">{row.unknown_calls}</Row></dl>
      {row.calls.map((call, i) => <p key={i} className="mt-3 text-xs text-slate-500">{call.model} · {call.usage ? `${number(call.usage.total_tokens)} token` : "Không xác định token"}</p>)}
      <p className="mt-3 text-xs text-slate-500">Tổng có thể gồm token suy luận. Không gọi model là 0; thiếu usage được ghi riêng.</p>
    </Card>
  </div>;
}

export default function AdminTracesPage() {
  const { traceId } = useParams(), [params] = useSearchParams(), navigate = useNavigate();
  const [filters, setFilters] = useState({ outcome: "", company: "", day: "", user_id: params.get("user_id") || "", conversation_id: params.get("conversation_id") || "" }), [offset, setOffset] = useState(0), [refresh, setRefresh] = useState(0);
  const [page, setPage] = useState(null), [selected, setSelected] = useState(null), [error, setError] = useState(""), [detailError, setDetailError] = useState("");
  const selectedId = traceId || params.get("trace") || page?.items[0]?.id;
  const filterUser = params.get("user_id") || "", filterConversation = params.get("conversation_id") || "";
  useEffect(() => {
    setFilters(f => f.user_id === filterUser && f.conversation_id === filterConversation ? f : { ...f, user_id: filterUser, conversation_id: filterConversation });
    setOffset(0);
  }, [filterUser, filterConversation]);
  useEffect(() => {
    const abort = new AbortController();setError("");
    const query = new URLSearchParams({ offset: String(offset), limit: "20" });
    Object.entries(filters).forEach(([k, v]) => { if (v) query.set(k, v); });
    staleFirst(`admin/traces?${query}`, () => getOperations(`/traces?${query}`, abort.signal), data => { if (!abort.signal.aborted) setPage(data); }).catch(e => { if (!abort.signal.aborted) setError(e.message); });
    return () => abort.abort();
  }, [offset, filters, refresh]);
  useEffect(() => {
    const abort = new AbortController();setSelected(null);setDetailError("");
    if (selectedId) staleFirst(`admin/trace/${selectedId}`, () => getOperations(`/traces/${encodeURIComponent(selectedId)}`, abort.signal), data => { if (!abort.signal.aborted) setSelected(data); }).catch(e => { if (!abort.signal.aborted) setDetailError(e.message); });
    return () => abort.abort();
  }, [selectedId, refresh]);
  const change = (key, value) => { setFilters(f => ({ ...f, [key]: value })); setOffset(0); };
  return <AdminLayout>
    <header className="flex flex-wrap items-center justify-between gap-3"><div><Link className="text-xs text-blue-600" to={ADMIN_LINKS.overview}>Tổng quan vận hành</Link><h1 className="mt-2 text-xl font-semibold">Theo dõi truy vấn</h1><p className="mt-2 text-sm text-slate-500">Dữ liệu Chat thật trong hệ thống, lưu qua lần khởi động lại. Lượt trước khi bật thống kê không được dựng lại.</p></div><Button variant="secondary" onClick={() => setRefresh(v => v + 1)}>Làm mới</Button></header>
    <section className="flex flex-wrap items-end gap-4 rounded-xl border bg-white p-4">
      <label className="text-sm">Trạng thái<select className="mt-1 block rounded border p-2" value={filters.outcome} onChange={e => change("outcome", e.target.value)}><option value="">Tất cả</option>{Object.entries(LABELS).map(([key, text]) => <option key={key} value={key}>{text}</option>)}</select></label>
      <label className="text-sm">Mã công ty<input className="mt-1 block w-36 rounded border p-2" maxLength="15" placeholder="VD: ICT" value={filters.company} onChange={e => change("company", e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, ""))} /></label>
      <label className="text-sm">Ngày (Việt Nam)<input type="date" className="mt-1 block rounded border p-2" value={filters.day} onChange={e => change("day", e.target.value)} /></label>
      {(filters.user_id || filters.conversation_id) && <p className="self-center break-all text-xs text-slate-500">Đang lọc theo {filters.conversation_id ? "cuộc trò chuyện" : "người dùng"}. <Link className="text-blue-600 underline" to={`${ADMIN_LINKS.users}/${filters.user_id}`}>Mở người dùng</Link></p>}
      <Button variant="ghost" onClick={() => { setFilters({ outcome: "", company: "", day: "", user_id: "", conversation_id: "" });setOffset(0); navigate(ADMIN_LINKS.traces); }}>Xóa lọc</Button>
    </section>
    {error && <ErrorState message={error} onRetry={() => setRefresh(v => v + 1)} />}
    {!page && !error && <Skeleton rows={6} />}
    {page && <div className="grid items-start gap-6 desk-master-detail lg:grid-cols-[minmax(0,420px)_minmax(0,1fr)]">
      <section className="rounded-xl border bg-white p-4"><h2 className="mb-4 font-semibold">Danh sách truy vấn ({page.total})</h2><ul className="space-y-3">{page.items.map(row => <li key={row.id}><button type="button" aria-current={selectedId === row.id ? "true" : undefined} onClick={() => navigate(`${ADMIN_LINKS.traces}/${row.id}${params.toString() ? `?${params}` : ""}`)} className={`w-full rounded-lg border p-3 text-left ${selectedId === row.id ? "border-blue-400 bg-blue-50" : "hover:bg-slate-50"}`}><p className="text-xs text-slate-500">{localTime(row.created_at)} · {row.companies.join(", ") || "Chưa rõ mã"}</p><p className="mt-1 text-xs text-slate-500">{(row.user_id || row.user_name || row.user_email) ? userDisplayName(row.user_name, row.user_email, row.user_id) : "Chưa ghi người dùng"}</p><p className="my-2 line-clamp-2 text-sm font-medium text-slate-800">{row.details?.question || "Lượt cũ chưa lưu câu hỏi"}</p><StatusBadge tone={tone(row.outcome)}>{LABELS[row.outcome] || row.outcome}</StatusBadge><p className="mt-2 text-xs">{(row.duration_ms / 1000).toFixed(2)}s · {number(row.known_total)} token đã biết{row.unknown_calls ? " · Có số liệu chưa xác định" : ""}</p></button></li>)}</ul>
        {!page.items.length && <EmptyState title="Không có truy vấn phù hợp" />}
        <div className="mt-4 flex justify-between gap-2"><Button variant="secondary" disabled={offset === 0} onClick={() => setOffset(v => Math.max(0, v - 20))}>Trước</Button><span className="self-center text-xs">Trang {offset / 20 + 1}</span><Button variant="secondary" disabled={offset + 20 >= page.total} onClick={() => setOffset(v => v + 20)}>Sau</Button></div>
      </section>
      <div>{detailError ? <ErrorState message={detailError} onRetry={() => setRefresh(v => v + 1)} /> : selected ? <TraceDetail row={selected} /> : selectedId ? <Skeleton rows={4} /> : <EmptyState title="Chưa chọn truy vấn" />}</div>
    </div>}
  </AdminLayout>;
}
