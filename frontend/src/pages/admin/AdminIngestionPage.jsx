import { useSearchParams } from "../../app/router.jsx";
import AppIcon from "../../shared/ui/AppIcon.jsx";
import { useCallback, useEffect, useRef, useState } from "react";
import AdminLayout from "./AdminLayout.jsx";
import NewsGraphPanel from "./NewsGraphPanel.jsx";
import OcrPrecheckPanel, { HighlightedContent } from "./OcrPrecheckPanel.jsx";
import JobError from './JobError.jsx';
import { Button, EmptyState, StatusBadge, Modal } from "../../shared/ui";
import { authorizedHeaders } from "../../shared/api/authorization.js";
import { staleFirst } from "../../shared/api/responseCache.js";
import { retainApprovedSelection, toggleArticleSelection } from "./ingestionSelection.js";
import { qualityLabel, reviewNote, replacementArticleId } from "./sourceQuality.js";
import { withPipelineFlag, pipelineSummary, canActivate, canResume, KIND_LABELS, pipelineResult, deleteResultMessage } from "./ingestionPipeline.js";
import { providerLabel, runFailoverNote } from "./sourceView.js";
import { actorLabel, localTime } from "./operationsApi.js";

async function api(path, method = "GET", body) {
  const response = await fetch(`/api/v1/admin/ingestion${path}`, {
    method, headers: authorizedHeaders({ "Content-Type": "application/json" }),
    body: body === undefined ? undefined : JSON.stringify(body), cache: "no-store",
  });
  const data = await response.json();
  if (!response.ok) {
    const messages = { ANOTHER_JOB_IS_RUNNING: "Đang có job khác xử lý. Đợi hoàn tất hoặc kiểm tra job bị treo.",
      ARTICLE_NOT_APPROVED: "Chỉ chọn các bài đã duyệt và chưa được lập chỉ mục.",
      ARTICLE_ALREADY_DECIDED: "Bài này đã có quyết định. Hãy làm mới để xem trạng thái hiện tại.",
      ADMIN_INGEST_DATABASE_URL_REQUIRED: "Chưa cấu hình kết nối ghi chỉ mục cho admin.",
      INDEX_ACTIVATION_UNAVAILABLE: "Chưa kích hoạt được phiên mới. Kiểm tra kết nối DB và thử lại.",
      NEW_CORPUS_SEARCH_UNAVAILABLE: "Chưa tìm thử được phiên mới. Kiểm tra nguồn và cache truy xuất.",
      INCOMPLETE_SOURCE: "Nguồn còn thiếu tiêu đề, nội dung hoặc URL nên chưa thể duyệt.",
      SOURCE_TEXT_EXTRACTION_REQUIRED: "Phải đọc PDF / OCR ảnh để có nội dung chính trước khi duyệt hoặc tạo chunk.",
      NO_AUTOMATICALLY_HELD_ARTICLES: "Không còn bài bị giữ tự động để kiểm tra lại. Các bài do người duyệt giữ cần mở và xử lý riêng.",
      INDEX_CHANGED_SINCE_BUILD: "Chỉ mục đã thay đổi sau khi tạo. Cần kiểm tra lại trước khi kích hoạt.",
      INDEX_NOT_READY: "Lần lưu này chưa sẵn sàng để chuyển corpus.",
      SHARED_BASE_CHANGED_REBUILD_REQUIRED: "Corpus nền đã thay đổi sau khi lưu. Cần tạo lại lần lưu mới.",
      INDEX_STATE_CHANGED: "Trạng thái chỉ mục đã đổi. Làm mới rồi thử lại.",
      ARTICLE_NOT_FOUND: "Bài này không còn tồn tại.",
      ARTICLE_IN_INDEX_JOB: "Bài đang nằm trong lần lưu database chưa chuyển corpus nên chưa xóa được.",
      OCR_EXTRACTION_REQUIRED: "Chỉ chạy soi lỗi OCR cho bài đã trích xuất PDF / OCR.",
      AI_PRECHECK_PROVIDER_UNAVAILABLE: "Chưa có khóa Gemini/OpenAI sẵn sàng để soi lỗi bằng AI." };
    throw new Error(messages[data.detail] || (response.status === 401 ? "Phiên đăng nhập hết hạn." : response.status === 403 ? "Tài khoản không có quyền quản trị." : typeof data.detail === "string" ? data.detail : `Yêu cầu thất bại (${response.status})`));
  }
  return data;
}
const STATUS = { PENDING: "Chờ duyệt", APPROVED: "Đã duyệt", REJECTED: "Đã từ chối", SUPERSEDED: "Đã thay bằng bản PDF/OCR",
  QUARANTINED: "Cần kiểm tra", INDEXED: "Đã xử lý", QUEUED: "Đang đợi", RUNNING: "Đang xử lý",
  COMPLETED: "Hoàn tất", PARTIAL: "Có lỗi thu thập", FAILED: "Thất bại", ACTIVE: "Đã nạp xong", INTERRUPTED: "Đã ngắt" };
const PHASE = { OCR: "Đọc PDF / OCR ảnh", COLLECTING: "Đang lấy nguồn", WAITING_REVIEW: "Chờ duyệt", CHUNKING: "Chia chunk",
  EMBEDDING: "Tạo vector", WRITING_INDEX: "Lưu vào dữ liệu chung", PUBLISHING: "Hoàn tất nạp dữ liệu",
  PREPARING_SEARCH: "Chuẩn bị tìm kiếm dữ liệu vừa nạp",
  READY_TO_ACTIVATE: "Lần nạp cũ chưa hoàn tất", PUBLISHED_NEW_VERSION: "Đã lưu và có thể hỏi trong Chat", INDEXING: "Lập chỉ mục" };
function sourceLink(value) {
  try {
    const u = new URL(value);
    return u.protocol === "https:" && (u.hostname === "fireant.vn" || u.hostname === "cafef.vn" || u.hostname.endsWith(".cafef.vn")) ? u.href : null;
  }
  catch { return null; }
}

export default function AdminIngestionPage() {
  const [workspaceParams, setWorkspaceParams] = useSearchParams();
  const [workspaceTab, setWorkspaceTab] = useState(() => ['queue','settings','runs','relations'].includes(workspaceParams.get('workspace')) ? workspaceParams.get('workspace') : 'queue');
  function switchWorkspace(tab) {
    setWorkspaceTab(tab);
    setWorkspaceParams(previous => { const next = new URLSearchParams(previous); next.set('workspace', tab); return next; }, { replace: true });
  }
  const [source, setSource] = useState(null), [articles, setArticles] = useState([]), [jobs, setJobs] = useState([]);
  const [detail, setDetail] = useState(null), [note, setNote] = useState("");
  const [sourceOpen, setSourceOpen] = useState(false), [sourceLoading, setSourceLoading] = useState(false), [sourceError, setSourceError] = useState("");
  const [chunks, setChunks] = useState(null), [chunkOffset, setChunkOffset] = useState(0), [chunksLoading, setChunksLoading] = useState(false), [chunksError, setChunksError] = useState("");
  const [aiPrecheck, setAiPrecheck] = useState(null), [aiPrecheckBusy, setAiPrecheckBusy] = useState(false), [aiPrecheckError, setAiPrecheckError] = useState("");
  const [selectionLoaded, setSelectionLoaded] = useState(false);
  const [selectionInfo, setSelectionInfo] = useState({ counts:{}, approved_ids:[], selection_limit:500 });
  const sourceRequest = useRef(0);
  const closeSource = useCallback(() => { sourceRequest.current += 1; setSourceOpen(false); }, []);
  async function openSource(id) {
    const request = ++sourceRequest.current;
    setSourceOpen(true); setDetail(null); setNote(""); setChunks(null); setChunkOffset(0); setChunksError(""); setAiPrecheck(null); setAiPrecheckError(""); setAiPrecheckBusy(false); setSourceLoading(true); setSourceError(""); setError(""); setMessage("");
    try { const data = await api(`/articles/${id}`); if (request === sourceRequest.current) setDetail(data); }
    catch (e) { if (request === sourceRequest.current) setSourceError(e.message || "Không tải được nguồn."); }
    finally { if (request === sourceRequest.current) setSourceLoading(false); }
  }
  async function runAiOcrPrecheck() {
    if (!detail?.id) return;
    const request = sourceRequest.current;
    setAiPrecheckBusy(true); setAiPrecheckError("");
    try {
      const res = await api(`/articles/${detail.id}/ocr-precheck`, "POST");
      if (request === sourceRequest.current) {
        setAiPrecheck(res.ai_precheck);
        if (res.rule_precheck) setDetail(prev => prev ? { ...prev, ocr_precheck: res.rule_precheck } : prev);
      }
    } catch (e) {
      if (request === sourceRequest.current) setAiPrecheckError(e.message || "Không kết nối được AI.");
    } finally {
      if (request === sourceRequest.current) setAiPrecheckBusy(false);
    }
  }
  async function loadChunks(offset = 0) {
    const request = sourceRequest.current;
    setChunksLoading(true); setChunksError("");
    try {
      const data = await api(`/articles/${detail.id}/chunks?offset=${offset}&limit=30`);
      if (request === sourceRequest.current) { setChunks(data); setChunkOffset(offset); }
    } catch (e) { if (request === sourceRequest.current) setChunksError(e.message); }
    finally { if (request === sourceRequest.current) setChunksLoading(false); }
  }
  const [articleOffset, setArticleOffset] = useState(0), [articleTotal, setArticleTotal] = useState(0), [articleStatus, setArticleStatus] = useState(() => ["PENDING","APPROVED","INDEXED","QUARANTINED","REJECTED"].includes(workspaceParams.get("status")) ? workspaceParams.get("status") : "PENDING");
  const requestedWorkspace = ['queue','settings','runs','relations'].includes(workspaceParams.get('workspace')) ? workspaceParams.get('workspace') : 'queue';
  const requestedStatus = ['PENDING','APPROVED','INDEXED','QUARANTINED','REJECTED'].includes(workspaceParams.get('status')) ? workspaceParams.get('status') : 'PENDING';
  useEffect(() => { setWorkspaceTab(requestedWorkspace); setArticleStatus(requestedStatus); setArticleOffset(0); }, [requestedWorkspace, requestedStatus]);
  function selectQueueStatus(status) {
    setWorkspaceTab('queue'); setArticleStatus(status); setArticleOffset(0);
    setWorkspaceParams(previous => { const next = new URLSearchParams(previous); next.set('workspace', 'queue'); next.set('status', status); return next; }, { replace: true });
  }
  const articlePath = `/articles?offset=${articleOffset}&limit=50${articleStatus ? `&status=${articleStatus}` : ""}`;
  const [selected, setSelected] = useState([]), [error, setError] = useState(""), [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false), [loading, setLoading] = useState(true);
  const [question, setQuestion] = useState(""), [searchResult, setSearchResult] = useState(null);
  async function reload(isActive = () => true) {
    await staleFirst(`admin/ingestion${articlePath}`, () => Promise.all([api("/source"), api(articlePath), api("/jobs"), api("/articles/selection")]),
      ([s, a, j, selections], stale) => {
        if (!isActive()) return;
        setArticles(a.items); setArticleTotal(a.total); setJobs(j.items);
        setSelectionInfo(selections); setSelectionLoaded(true); setSelected(ids => retainApprovedSelection(ids, selections.approved_ids));
        if (!stale) setSource(s); // the form is only filled with the current configuration
        else setLoading(false);
      });
  }
  useEffect(() => {
    let active = true;
    reload(() => active).catch(e => { if (active) setError(e.message); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [articlePath]);
  // Poll job progress without replacing the source form while it is being edited.
  useEffect(() => {
    let active = true;
    const timer = setInterval(async () => {
      try {
        const [a, j, selections] = await Promise.all([api(articlePath), api("/jobs"), api("/articles/selection")]);
        if (active) {
          setArticles(a.items); setArticleTotal(a.total); setJobs(j.items);
          setSelectionInfo(selections); setSelectionLoaded(true); setSelected(ids => retainApprovedSelection(ids, selections.approved_ids));
        }
      } catch { /* Manual refresh reports errors; polling preserves the current view. */ }
    }, 10000);
    return () => { active = false; clearInterval(timer); };
  }, [articlePath]);
  async function action(fn, success) {
    setBusy(true); setError(""); setMessage("");
    try { await fn(); await reload(); if (success) setMessage(success); }
    catch (e) { setError(e.message || "Không kết nối được backend."); }
    finally { setBusy(false); }
  }
  async function deleteArticles(ids) {
    if (!ids.length) return;
    const text = ids.length === 1 ? "Xóa bài đã duyệt này? Nội dung bị xóa khỏi hàng đợi và bài sẽ không được thu thập lại."
      : `Xóa ${ids.length} bài đã duyệt? Nội dung bị xóa khỏi hàng đợi và các bài này sẽ không được thu thập lại.`;
    if (!window.confirm(text)) return;
    await action(async () => {
      const result = await api("/articles/delete", "POST", { article_ids: ids });
      setSelected(current => current.filter(id => !result.deleted.includes(id)));
      setMessage(deleteResultMessage(result));
    }, null);
  }
  const running = jobs.some(j => ["RUNNING", "QUEUED"].includes(j.status));
  const latestIndexJob = jobs.find(j => j.kind === "INDEX");
  return <AdminLayout>
    <div className="fm-admin-page-heading flex flex-wrap justify-between gap-3"><div><h1 className="text-2xl font-semibold">Thu thập và duyệt tin tức</h1><p className="mt-1 text-sm text-slate-500">Cào nguồn → tự đọc PDF/OCR → duyệt bài → chunk, vector & lưu dữ liệu</p></div>
      <Button variant="secondary" disabled={busy} onClick={() => action(reload, "Đã làm mới.")}>Làm mới</Button></div>
    {error && <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-4 text-red-800">{error}</p>}
    {message && <p role="status" className="rounded-xl border bg-blue-50 p-4 text-blue-900">{message}</p>}
    {loading && <p role="status">Đang tải…</p>}
    <nav className="desk-task-tabs" aria-label="Công việc thu thập dữ liệu">{[['queue','Hàng đợi nội dung','document'],['settings','Nguồn & lịch chạy','settings'],['runs','Tiến trình xử lý','history'],['relations','Quan hệ tin tức','graph']].map(([id,label,icon]) => <button type="button" key={id} aria-current={workspaceTab === id ? 'page' : undefined} onClick={() => switchWorkspace(id)}><AppIcon name={icon} />{label}</button>)}</nav>
    <div className="desk-ingestion-counters">{[['PENDING','Chờ duyệt'],['APPROVED','Đã duyệt, chờ lưu'],['QUARANTINED','Cần kiểm tra'],['INDEXED','Đã xử lý']].map(([status,label]) => <button type="button" key={status} onClick={() => selectQueueStatus(status)}><span>{label}</span><strong>{selectionLoaded ? (selectionInfo.counts[status] || 0) : '—'}</strong><AppIcon name="arrow" /></button>)}</div>
    <div hidden={workspaceTab !== 'settings'} className="desk-source-settings-pane">
    {source && <section className="fm-ingestion-source space-y-4 rounded-xl border bg-white p-5"><h2 className="text-lg font-semibold">Nguồn thu thập tin tức ({providerLabel(source.provider || "fireant")}{(source.fallback_provider || "cafef") !== "none" ? ` · dự phòng ${providerLabel(source.fallback_provider || "cafef")}` : ""})</h2>
      <div className="fm-ingestion-settings">
        <label className="text-sm">Nguồn cào chính<select className="mt-1 block w-full rounded border bg-white p-2" value={source.provider || "fireant"} onChange={e => {
          const nextProvider = e.target.value;
          const currentFallback = source.fallback_provider ?? "cafef";
          const nextFallback = currentFallback === "none" ? "none" : (nextProvider === "fireant" ? "cafef" : "fireant");
          setSource({ ...source, provider: nextProvider, fallback_provider: nextFallback });
        }}>
          <option value="fireant">FireAnt (fireant.vn)</option>
          <option value="cafef">CafeF (cafef.vn)</option>
        </select></label>
        <label className="text-sm">Nguồn dự phòng khi lỗi<select className="mt-1 block w-full rounded border bg-white p-2" value={source.fallback_provider ?? (source.provider === "cafef" ? "fireant" : "cafef")} onChange={e => setSource({ ...source, fallback_provider: e.target.value })}>
          {(source.provider || "fireant") === "fireant"
            ? <option value="cafef">CafeF (tự động chuyển khi FireAnt lỗi)</option>
            : <option value="fireant">FireAnt (tự động chuyển khi CafeF lỗi)</option>}
          <option value="none">Tắt nguồn dự phòng</option>
        </select></label>
        <label className="text-sm">Giờ chạy mỗi ngày (Việt Nam)<input className="mt-1 block rounded border p-2" type="number" min="0" max="23" value={source.hour} onChange={e => setSource({ ...source, hour: Number(e.target.value) })} /></label>
        <label className="text-sm">Số bài tối đa/lượt<input className="mt-1 block rounded border p-2" type="number" min="1" max="500" value={source.limit} onChange={e => setSource({ ...source, limit: Number(e.target.value) })} /></label>
        <label className="text-sm">Số trang tối đa/mã<input className="mt-1 block rounded border p-2" type="number" min="1" max="20" value={source.max_pages} onChange={e => setSource({ ...source, max_pages: Number(e.target.value) })} /></label>
        <label className="flex gap-2 text-sm"><input type="checkbox" checked={source.enabled} onChange={e => setSource({ ...source, enabled: e.target.checked })} />Bật lịch hằng ngày</label>
      </div>
      <div className="fm-ingestion-actions">
        <Button disabled={busy} onClick={() => action(() => api("/source", "PUT", source), "Đã lưu cấu hình nguồn và lịch chạy. Scheduler phải đang chạy để thực thi tự động.")}>Lưu cấu hình</Button>
        <Button disabled={busy || running} onClick={() => action(() => api("/crawl", "POST"), "Đã bắt đầu cào và tự đọc PDF/OCR. Bài đọc xong mới vào hàng đợi duyệt; bài đọc lỗi vào Cần kiểm tra.")}>Cào ngay</Button>
        <Button disabled={busy || running} variant="secondary" onClick={() => action(() => api("/pipeline", "POST"), "Đã bắt đầu chạy: " + pipelineSummary(source) + ". Theo dõi ở Các lần chạy gần nhất.")}>Chạy toàn bộ ngay</Button>
      </div>
      <div className="fm-ingestion-options">
        <label className="flex gap-2"><input type="checkbox" checked={source.include_market} onChange={e => setSource({ ...source, include_market: e.target.checked })} />Gồm tin thị trường chung</label>
        <label className="flex gap-2"><input type="checkbox" checked={source.auto_approve} onChange={e => setSource({ ...source, auto_approve: e.target.checked })} />Tự động duyệt bài mới đạt kiểm tra nguồn</label>
        <label className="flex gap-2"><input type="checkbox" checked={!!source.auto_index} onChange={e => setSource(withPipelineFlag(source, "auto_index", e.target.checked))} />Tự động tạo chunk, vector và lưu vào database sau khi duyệt</label>
        <label className="flex gap-2"><input type="checkbox" checked={!!source.auto_activate} onChange={e => setSource(withPipelineFlag(source, "auto_activate", e.target.checked))} />Tự động chuyển corpus cho Chat sau khi lưu</label>
      </div>
      <label className="block text-sm">Mã cổ phiếu (cách nhau bằng dấu phẩy)<input className="mt-1 block w-full rounded border p-2" value={(source.symbols || []).join(",")} onChange={e => setSource({ ...source, symbols: e.target.value.toUpperCase().split(",") })} onBlur={() => setSource({ ...source, symbols: [...new Set(source.symbols.map(s => s.trim()).filter(Boolean))] })} /></label>
      <p className="rounded-lg bg-slate-50 p-3 text-sm text-slate-700">Chuỗi tự động mỗi lần chạy: <strong>{pipelineSummary(source)}</strong>.{!source.auto_activate && source.auto_index ? " Lần lưu xong sẽ chờ bạn bấm Chuyển corpus." : ""} Hai ô tự động lưu database và chuyển corpus đang tắt thì không có gì tự đổi dữ liệu của Chat.</p>
      <p className="text-sm text-slate-500">Nguồn chính: {providerLabel(source.provider || "fireant")}{(source.fallback_provider || "cafef") !== "none" ? ` (nếu nguồn chính sập/lỗi kết nối sẽ tự động chuyển sang ${providerLabel(source.fallback_provider || "cafef")})` : ""} → tin theo các mã trên{source.include_market ? " và thị trường chung" : ""}. Đọc luân phiên từng mã, chống trùng URL. Giới hạn số bài là toàn lượt, không phải mỗi mã.</p>
      <p className="text-sm text-slate-500">Khi cào, hệ thống tự đọc PDF hoặc OCR ảnh nếu nội dung chính nằm trong tệp/hình. Chỉ bài có văn bản mới tới bước duyệt; đọc lỗi sẽ vào Cần kiểm tra. Bản OCR cần kiểm tra chữ và số liệu trước khi duyệt. Duyệt không tự tạo vector; bài Đã duyệt chỉ còn bước Tạo chunk & lưu dữ liệu.</p>
    </section>}
    </div>
    <section hidden={workspaceTab !== 'queue'} className="desk-queue-workbench">
      <nav aria-label="Các bước xử lý bài" className="flex flex-wrap gap-2">{["PENDING","APPROVED","INDEXED","QUARANTINED","REJECTED"].map(status => <Button key={status} variant={articleStatus === status ? "primary" : "secondary"} onClick={() => selectQueueStatus(status)}>{STATUS[status]} ({selectionInfo.counts[status] || 0})</Button>)}</nav><div className="desk-queue-content">
      <div className="flex flex-wrap justify-between gap-3"><h2 className="text-lg font-semibold">{STATUS[articleStatus] || "Tất cả bài"} ({articleTotal})</h2>
      {articleStatus === "PENDING" && <Button disabled={busy || running} variant="secondary" onClick={() => action(async () => {
        const result = await api("/auto-review", "POST");
        setMessage(`Tự động duyệt: ${result.approved} đạt, ${result.quarantined} cần kiểm tra.`);
      }, null)}>Duyệt tự động bài đang chờ</Button>}
      {articleStatus === "QUARANTINED" && <Button disabled={busy || running} variant="secondary" onClick={() => action(async () => {
        await api("/auto-review/recheck", "POST");
        setMessage("Đã bắt đầu kiểm tra lại và đọc PDF / OCR các bài thiếu phần chữ. Xem tiến độ ở Các lần chạy gần nhất; bản đọc được sẽ vào Chờ duyệt.");
      }, null)}>Kiểm tra lại & đọc PDF / OCR</Button>}
      {articleStatus === "APPROVED" && <div className="flex flex-wrap gap-2">
        <Button variant="secondary" disabled={busy || running || !selectionInfo.approved_ids.length} onClick={() => setSelected([...selectionInfo.approved_ids])}>{(selectionInfo.counts.APPROVED || 0) > selectionInfo.selection_limit ? `Chọn ${selectionInfo.selection_limit} bài đầu đã duyệt` : "Chọn tất cả bài đã duyệt"}</Button>
        <Button variant="ghost" disabled={!selected.length || busy} onClick={() => setSelected([])}>Bỏ chọn tất cả</Button>
        <Button disabled={busy || running || !selected.length} onClick={() => action(() => api("/index", "POST", { article_ids: selected }), "Đã nhận yêu cầu nạp dữ liệu. Theo dõi trạng thái lần nạp ngay bên dưới.")}>Tạo chunk & lưu dữ liệu ({selected.length})</Button>
        <Button variant="secondary" disabled={busy || running || !selected.length} onClick={() => deleteArticles(selected)}>Xóa bài đã chọn ({selected.length})</Button>
      </div>}</div>
      {articleStatus === "APPROVED" && <p className="text-sm text-slate-500">Mở lại từng bài để kiểm tra. Có thể chọn tất cả trên các trang rồi bỏ tick bài chưa muốn xử lý. Đang chọn {selected.length} bài, tối đa {selectionInfo.selection_limit} bài/lượt.</p>}
      {articleStatus === "APPROVED" && <p className="text-sm text-slate-500">Một lần bấm sẽ chia chunk, tạo vector, lưu vào dữ liệu chung và cho Chat sử dụng sau khi nạp xong.</p>}
      {articleStatus === "APPROVED" && error && <p role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">{error}</p>}
      {articleStatus === "APPROVED" && message && <p role="status" className="rounded-lg border border-blue-200 bg-blue-50 p-3 text-sm text-blue-800">{message}</p>}
      {articleStatus === "APPROVED" && latestIndexJob && <div role="status" className="rounded-lg border bg-white p-3 text-sm">
        <p className="font-medium">Lần nạp gần nhất: {STATUS[latestIndexJob.status] || latestIndexJob.status}</p>
        <p className="mt-1 text-slate-600">{PHASE[latestIndexJob.details.phase] || latestIndexJob.details.phase || "Chờ xử lý"}{latestIndexJob.details.chunks ? ` · ${latestIndexJob.details.chunks} chunk` : ""}</p>
        {latestIndexJob.status === "ACTIVE" && <p className="mt-1 text-emerald-700">Dữ liệu đã được lưu vào kho chung và có thể tra cứu trong Chat.</p>}
        {latestIndexJob.status === "FAILED" && <p className="mt-1 text-red-700">Lần nạp bị lỗi: {latestIndexJob.details.error || "Chưa xác định"}. Xem lần chạy bên dưới để thử lại.</p>}
      </div>}
      {articleStatus === "QUARANTINED" && <p className="text-sm text-slate-500">Kiểm tra lại các bài bị giữ tự động, gồm đọc PDF và OCR ảnh khi thiếu chữ. Bản trích xuất cần kiểm tra trong Chờ duyệt; bài lỗi giữ nguyên tại đây. Mỗi lượt tối đa 500 bài.</p>}
      {articles.length ? <div className="overflow-x-auto rounded-xl border bg-white"><table className="w-full text-left text-sm"><thead className="bg-slate-50"><tr><th className="p-3">Chọn</th><th className="p-3">Bài viết</th><th className="p-3">Trạng thái</th><th className="p-3">Chi tiết</th></tr></thead>
        <tbody>{articles.map(a => <tr key={a.id} className="border-t"><td className="p-3">{a.status === "APPROVED" ? <input aria-label={`Chọn ${a.title}`} type="checkbox" disabled={busy || running || !selectionInfo.approved_ids.includes(a.id) || (selected.length >= selectionInfo.selection_limit && !selected.includes(a.id))} checked={selected.includes(a.id)} onChange={e => setSelected(ids => toggleArticleSelection(ids, a.id, e.target.checked))} /> : "—"}</td>
          <td className="max-w-lg p-3"><p className="font-medium">{a.title || "Thiếu tiêu đề"}</p><p className="text-xs text-slate-500">{a.source} · {(a.symbols || []).join(", ") || "Tin thị trường chung"} · {a.published_at || "Chưa rõ ngày đăng"}</p></td><td className="p-3">{STATUS[a.status]}{(a.status === "QUARANTINED" || (a.status === "APPROVED" && a.quality_reasons?.some(code => ["OCR_REQUIRED", "ATTACHMENT_TEXT_REQUIRED"].includes(code)))) && <p className="mt-1 max-w-xs text-xs text-amber-800">{(a.quality_reasons || []).length ? a.quality_reasons.map(qualityLabel).join("; ") : "Đạt điều kiện mới — có thể kiểm tra lại"}</p>}</td>
          <td className="p-3"><div className="flex flex-wrap gap-2"><Button disabled={busy} variant="secondary" onClick={() => openSource(a.id)}>{a.status === "INDEXED" ? "Xem bài & chunk" : "Xem nguồn"}</Button>{a.status === "APPROVED" && <Button disabled={busy || running} variant="ghost" onClick={() => deleteArticles([a.id])}>Xóa</Button>}</div></td></tr>)}</tbody></table></div>
        : <EmptyState title={`Chưa có bài trong mục ${STATUS[articleStatus] || "này"}`} description="Chọn mục khác để xem bài ở bước tương ứng." />}
      <div className="flex flex-wrap items-center justify-between gap-3 text-sm"><span>{articleTotal ? `${articleOffset+1}–${Math.min(articleOffset+50,articleTotal)} / ${articleTotal}` : "0 bài"}</span><div className="flex gap-2"><Button disabled={!articleOffset} onClick={() => setArticleOffset(n => Math.max(0,n-50))}>Trước</Button><Button disabled={articleOffset+50>=articleTotal} onClick={() => setArticleOffset(n => n+50)}>Sau</Button></div></div>
    </div></section>
    <Modal open={sourceOpen} title={detail?.payload.title || "Xem nguồn bài viết"} onClose={closeSource} wide>
      {sourceLoading && <p role="status">Đang tải bản nguồn…</p>}
      {(sourceError || error) && <p role="alert" className="rounded bg-red-50 p-3 text-red-800">{sourceError || error}</p>}
      {detail && <section className="space-y-4">
      <p className="text-sm">Nguồn: {detail.payload.source} · Mã: {(detail.payload.symbols || []).join(", ") || "Tin thị trường chung"} · {detail.payload.published_at || "Chưa rõ ngày đăng"}</p>
      {replacementArticleId(detail) && <section className="space-y-2 rounded border border-blue-200 bg-blue-50 p-3 text-sm"><p>Đây là bản nguồn trước khi đọc PDF/OCR. Nội dung đã đọc được lưu ở bản mới để kiểm tra và duyệt.</p><Button onClick={() => openSource(replacementArticleId(detail))}>Mở bản đã đọc PDF/OCR</Button></section>}
      {!replacementArticleId(detail) && detail.quality_reasons?.length > 0 && <div className="rounded border border-amber-200 bg-amber-50 p-3 text-amber-900">{detail.quality_reasons.map(code => <p key={code}>{qualityLabel(code)}</p>)}</div>}
      {detail.attachments?.length > 0 && <section className="space-y-2 rounded border p-3"><h3 className="font-semibold">Tệp đính kèm</h3>{detail.attachments.map((file,i) => <a key={i} className="block break-all text-blue-700 underline" href={file.url} target="_blank" rel="noreferrer">{file.name}</a>)}<p className="text-xs text-slate-500">Bấm đọc PDF / OCR để đưa nội dung tệp vào bản mới trước khi duyệt.</p></section>}
      {!detail.payload.extraction && (["PENDING", "QUARANTINED"].includes(detail.status) || (detail.status === "APPROVED" && detail.quality_reasons?.some(code => ["OCR_REQUIRED", "ATTACHMENT_TEXT_REQUIRED"].includes(code)))) && <Button disabled={busy || running} variant="secondary" onClick={() => action(async () => {
        await api(`/articles/${detail.id}/ocr`, "POST"); closeSource();
      }, "Đã bắt đầu đọc PDF / OCR. Khi hoàn tất, mở bản mới trong Chờ duyệt để kiểm tra.")}>Đọc PDF / OCR ảnh</Button>}
      {detail.payload.extraction && (
        <OcrPrecheckPanel
          extraction={detail.payload.extraction}
          rulePrecheck={detail.ocr_precheck}
          aiPrecheck={aiPrecheck}
          aiBusy={aiPrecheckBusy}
          aiError={aiPrecheckError}
          onRunAiPrecheck={runAiOcrPrecheck}
        />
      )}
      {sourceLink(detail.payload.url) && <a className="text-sm text-blue-700 underline" href={sourceLink(detail.payload.url)} target="_blank" rel="noreferrer">Mở bài gốc</a>}
      <HighlightedContent text={detail.payload.content} rulePrecheck={detail.ocr_precheck} aiPrecheck={aiPrecheck} />
      <details><summary className="cursor-pointer text-sm">Payload gốc và metadata đã lưu</summary><pre className="max-h-64 overflow-auto whitespace-pre-wrap text-xs">{JSON.stringify(detail.payload, null, 2)}</pre></details>
      {["PENDING", "QUARANTINED"].includes(detail.status) && <><label className="block text-sm">Lý do quyết định<textarea className="mt-1 block w-full rounded border p-3" maxLength="2000" value={note} onChange={e => setNote(e.target.value)} /></label>
        {detail.quality_reasons?.some(code => ["OCR_REQUIRED", "ATTACHMENT_TEXT_REQUIRED"].includes(code)) && <p className="text-sm text-amber-800">Chưa thể duyệt: cần bấm Đọc PDF / OCR ảnh và kiểm tra nội dung trích xuất trước.</p>}
        <div className="flex flex-wrap gap-3">{[["APPROVED", "Duyệt bài"], ["REJECTED", "Từ chối"], ["QUARANTINED", "Cần kiểm tra"]].map(([decision, label]) => <Button key={decision} disabled={busy || note.trim().length < 3 || (decision === "APPROVED" && detail.quality_reasons?.some(code => ["OCR_REQUIRED", "ATTACHMENT_TEXT_REQUIRED"].includes(code)))} variant={decision === "REJECTED" ? "danger" : "secondary"}
          onClick={() => action(async () => { setDetail(await api(`/articles/${detail.id}/review`, "POST", { decision, note })); setNote(""); }, "Đã lưu quyết định và lịch sử.")}>{label}</Button>)}</div></>}
      <h3 className="font-medium">Lịch sử duyệt</h3>{detail.reviews.length ? detail.reviews.map(r => <p className="break-words text-sm" key={r.id}>{localTime(r.created_at)} · {r.decision === "REJECTED" && r.note.startsWith("Đã thay bằng bản trích xuất cần duyệt: ") ? STATUS.SUPERSEDED : STATUS[r.decision]} · {reviewNote(r.note)} · {actorLabel(r.actor, r.actor_name)}</p>) : <p className="text-sm text-slate-500">Chưa có quyết định.</p>}
      {detail.status === "INDEXED" && <section className="space-y-3 border-t pt-4"><h3 className="font-semibold">Chunk đã lưu và phiên index</h3>
        <Button disabled={chunksLoading} onClick={() => loadChunks(0)}>{chunksLoading ? "Đang tải chunk…" : "Xem chunk đã lưu trong DB"}</Button>
        {chunksError && <p role="alert" className="text-red-700">{chunksError}</p>}
        {chunks && <><p className="text-sm">Tổng {chunks.total} chunk</p>{chunks.versions.map(v => <p key={v.index_version_id} className="text-xs text-slate-600">Trạng thái chỉ mục: {v.status === "ACTIVE" ? "Đã kích hoạt phục vụ Chat" : "Chờ kích hoạt"}</p>)}
          {chunks.items.map(c => <article key={c.chunk_id} className="space-y-2 rounded border p-3"><h4 className="font-medium">Chunk {c.position+1} · {c.token_count} từ</h4><pre className="whitespace-pre-wrap font-sans text-sm">{c.text}</pre></article>)}
          <div className="flex gap-2"><Button disabled={chunksLoading || !chunkOffset} onClick={() => loadChunks(Math.max(0,chunkOffset-30))}>Chunk trước</Button><Button disabled={chunksLoading || chunkOffset+30>=chunks.total} onClick={() => loadChunks(chunkOffset+30)}>Chunk sau</Button></div>
        </>}
      </section>}
    </section>}
    </Modal>
    <section hidden={workspaceTab !== "runs"} className="desk-runs-pane space-y-3"><h2 className="text-lg font-semibold">Tiến trình và các lần chạy</h2>
      {jobs.map(j => <details key={j.id} className="desk-run-record"><summary><span className="desk-run-kind">{KIND_LABELS[j.kind] || 'Tạo chỉ mục'}</span><span>{j.created_at ? new Date(j.created_at).toLocaleString('vi-VN') : 'Chưa rõ thời gian'}</span><StatusBadge tone={j.status === 'FAILED' ? 'error' : j.status === 'ACTIVE' ? 'success' : 'neutral'}>{STATUS[j.status] || j.status}</StatusBadge></summary><div className="space-y-3"><div className="flex flex-wrap items-center justify-between gap-3"><div><StatusBadge tone={j.status === "FAILED" ? "error" : "neutral"}>{STATUS[j.status] || j.status}</StatusBadge><span className="ml-3 text-sm">{j.kind === "CRAWL" ? "Thu thập nguồn" : j.kind === "RECHECK" ? "Kiểm tra lại & OCR" : j.kind === "OCR" ? "Đọc PDF / OCR ảnh" : "Chunk và vector"} · {PHASE[j.details.phase] || "Đang đợi"}</span></div>
        {canResume(j) && <Button disabled={busy || running} onClick={() => action(() => api(`/jobs/${j.id}/resume`, "POST"), "Đã nhận yêu cầu tiếp tục. Nếu đã lưu manifest, hệ thống tiếp tục bước hoàn tất; lần ghi dở dùng mã mới để tránh xung đột.")}>Tiếp tục / chạy lại</Button>}
        {canActivate(j) && <Button disabled={busy || running} onClick={() => action(() => api(`/jobs/${j.id}/activate`, "POST"), "Đã chuyển corpus. Chat dùng dữ liệu mới.")}>Chuyển corpus</Button>}</div>
        {j.details.recovery_job_id && <p className="text-xs text-slate-500">Đã chuyển sang lần chạy tiếp theo.</p>}
        {runFailoverNote(j) && <p className="rounded bg-amber-50 p-2 text-xs text-amber-800">{runFailoverNote(j)}</p>}
        <p className="text-sm">Bài mới: {j.details.new_articles ?? "—"} · Trùng: {j.details.duplicates ?? "—"} · Chunk: {j.details.chunks ?? "—"}</p>
        {j.details.shared_chunk_count > 0 && <p className="text-sm text-blue-700">Dữ liệu tìm kiếm chung: {j.details.shared_chunk_count.toLocaleString("vi-VN")} chunk</p>}
        {j.kind === "OCR" && j.details.total > 0 && <p className="text-sm">Đã đọc {j.details.completed || 0}/{j.details.total} tệp</p>}
        {j.kind === "OCR" && j.details.article_id && <Button variant="secondary" onClick={() => openSource(j.details.article_id)}>Xem bản đã đọc để duyệt</Button>}
        {j.kind === "RECHECK" && <section className="space-y-2"><p className="text-sm">Đã kiểm tra {j.details.completed || 0}/{j.details.total || j.details.article_ids.length} bài · Đã đọc PDF/OCR: {j.details.extracted || 0} · Đạt điều kiện: {j.details.approved || 0} · Lỗi: {j.details.errors?.length || 0}</p>
          {(j.details.results || []).filter(r => r.article_id).map(r => <Button key={r.article_id} variant="secondary" onClick={() => openSource(r.article_id)}>Xem bản đã đọc: {r.title}</Button>)}
          {(j.details.errors || []).map(e => <div key={e.article_id} className="text-sm"><JobError details={e}/><Button variant="secondary" onClick={() => openSource(e.article_id)}>Mở bài bị lỗi</Button></div>)}
        </section>}
        {j.details.total_documents > 0 && <div><p className="text-sm">Đã tạo vector: {j.details.completed_documents || 0}/{j.details.total_documents} bài · {PHASE[j.details.phase] || j.details.phase}</p><progress className="h-2 w-full" value={j.details.completed_documents || 0} max={j.details.total_documents} /></div>}
        <JobError details={j.details}/>
        {["QUEUED", "RUNNING"].includes(j.status) && <Button disabled={busy} variant="secondary" onClick={() => {
          if (window.confirm("Ngắt job này? Bước đang thực hiện có thể cần hoàn tất trước khi dừng. Bạn có thể tạo lại job sau đó."))
            action(() => api(`/jobs/${j.id}/interrupt`, "POST"), "Đã yêu cầu ngắt job; phiên dữ liệu đang phục vụ được giữ nguyên.");
        }}>Ngắt / giải phóng job bị treo</Button>}
        {j.kind !== "RECHECK" && j.details.errors?.length > 0 && <details><summary className="cursor-pointer text-sm text-red-700">{j.details.errors.length} lỗi thu thập / xử lý — xem chi tiết</summary>
          <ul className="space-y-2">{j.details.errors.map((error, index) => <li key={`${error.provider_id || error.article_id || 'listing'}-${index}`}>
            {error.provider_id && !/^[0-9a-f]{8}-/i.test(String(error.provider_id)) && <p className="break-all text-xs">Bài nguồn: {error.provider_id}</p>}
            <JobError details={error}/></li>)}</ul></details>}
        {pipelineResult(j) && <p className="text-sm text-slate-700">{pipelineResult(j).text}</p>}
        {j.details.corpus_version_id && <p className="text-xs text-emerald-700">Đã tạo phiên Corpus mới sẵn sàng phục vụ.</p>}
        {j.status === "ACTIVE" && <div className="flex flex-wrap gap-3"><input aria-label="Câu hỏi tìm thử phiên mới" className="min-w-64 flex-1 rounded border p-2 text-sm" placeholder="Nhập câu hỏi để tìm thử trên phiên mới…" value={question} onChange={e => setQuestion(e.target.value)} />
          <Button disabled={busy || question.trim().length < 3} onClick={() => action(async () => setSearchResult(await api(`/jobs/${j.id}/search`, "POST", { question })), "Đã tìm trên corpus mới.")}>Tìm thử phiên mới</Button></div>}
      </div></details>)}
      {!jobs.length && <EmptyState title="Chưa có lần chạy" />}
    </section>
    {searchResult && <section hidden={workspaceTab !== "runs"} className="space-y-3 rounded-xl border bg-white p-5"><h2 className="font-semibold">Bằng chứng từ phiên mới</h2>
      {searchResult.items.length ? searchResult.items.map(hit => <article key={hit.chunk_id} className="space-y-2 border-t pt-3"><h3 className="font-medium">{hit.title}</h3><pre className="whitespace-pre-wrap font-sans text-sm">{hit.text}</pre>
        {sourceLink(hit.source_url) && <a href={sourceLink(hit.source_url)} target="_blank" rel="noreferrer" className="text-sm text-blue-700 underline">Bài gốc</a>}</article>) : <p>Không có kết quả phù hợp.</p>}
    </section>}
    <div hidden={workspaceTab !== "relations"} className="desk-relations-pane"><NewsGraphPanel /></div>
  </AdminLayout>;
}
