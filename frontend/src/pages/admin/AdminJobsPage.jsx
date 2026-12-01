import { useEffect, useState } from "react";
import { Link, useParams } from "../../app/router.jsx";
import { authorizedFetch } from "../../shared/api/authorization.js";
import { Button, EmptyState, StatusBadge } from "../../shared/ui";
import AdminLayout, { ADMIN_LINKS } from "./AdminLayout.jsx";
import { jobsApi } from "./jobsApi.js";
import { hasRunning, jobStatusView, launchErrorMessage, parseUpload } from "./jobLaunch.js";
import { canResume, KIND_LABELS } from "./ingestionPipeline.js";
import { staleFirst } from "../../shared/api/responseCache.js";
import { getOperations, localTime, STATE_LABELS } from "./operationsApi.js";

const LABELS = { PENDING_REVIEW: "Chờ duyệt", QUARANTINED: "Cần kiểm tra", NO_CANDIDATE: "Chưa tìm thấy ứng viên",
  ERROR: "Lỗi xử lý", MISSING_SOURCE: "Thiếu nguồn", UNPROCESSED: "Chưa xử lý" };
const CHECKS = { PASS: "Hai export khớp khóa", FAIL: "Hai export lệch khóa", NOT_READY: "Chưa có đủ export đối chiếu" };
const formatDate = value => new Date(value).toLocaleString("vi-VN", { timeZone: "Asia/Ho_Chi_Minh" });

function useReport(id, offset) {
  const [state, setState] = useState({ loading: true });
  const [revision, reload] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setState({ loading: true });
    const pending = id ? jobsApi.detail(id, offset, { signal: controller.signal }) : jobsApi.list(offset, { signal: controller.signal });
    staleFirst(`admin/reports/${id || ""}?${offset}`, () => pending, data => { if (!controller.signal.aborted) setState({ data }); })
      .catch(error => { if (!controller.signal.aborted) setState({ error: error.message || "Không kết nối được backend." }); });
    return () => controller.abort();
  }, [id, offset, revision]);
  return { ...state, reload: () => reload(n => n + 1) };
}

function Pager({ offset, limit, total, onChange }) {
  return <div className="flex flex-wrap items-center justify-between gap-3 text-sm text-slate-600">
    <span>{total ? `${offset + 1}–${Math.min(offset + limit, total)} / ${total}` : "0 kết quả"}</span>
    <div className="flex gap-2">
      <Button disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit))}>Trước</Button>
      <Button disabled={offset + limit >= total} onClick={() => onChange(offset + limit)}>Sau</Button>
    </div>
  </div>;
}

function Result({ loading, error, children }) {
  if (loading) return <p role="status" className="rounded-xl border bg-white p-8 text-slate-600">Đang tải báo cáo…</p>;
  if (error) return <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-5 text-red-800">{error}</p>;
  return children;
}

function IngestionJobs() {
  const [state, setState] = useState({ loading: true });
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    staleFirst("admin/jobs", () => getOperations("/jobs", controller.signal), data => { if (!controller.signal.aborted) setState({ jobs: data.items }); })
      .catch(error => { if (!controller.signal.aborted) setState({ error: error.message }); });
    return () => controller.abort();
  }, [revision]);
  const active = (state.jobs || []).some(job => ["QUEUED", "RUNNING"].includes(job.status));
  useEffect(() => {
    if (!active) return undefined;
    const timer = setInterval(() => setRevision(n => n + 1), 5000);
    return () => clearInterval(timer);
  }, [active]);
  async function resume(job) {
    if (!window.confirm("Chạy lại job này? Hệ thống xử lý tiếp phần còn thiếu và có thể ghi vào database chung.")) return;
    setBusy(true); setNotice("");
    try {
      const response = await authorizedFetch(`/api/v1/admin/ingestion/jobs/${job.id}/resume`, { method: "POST" });
      const data = await response.json().catch(() => null);
      setNotice(response.ok ? "Đã nhận yêu cầu chạy lại." : `Chưa chạy lại được: ${typeof data?.detail === "string" ? data.detail : response.status}`);
    } catch (error) { setNotice(error.message || "Không kết nối được máy chủ."); }
    finally { setBusy(false); setRevision(n => n + 1); }
  }
  return <section className="space-y-3" aria-label="Job thu thập và tạo chỉ mục">
    <div className="flex items-center justify-between gap-4"><h2 className="text-lg font-semibold text-slate-900">Job thu thập và tạo chỉ mục</h2>
      <Button onClick={() => setRevision(n => n + 1)} disabled={state.loading}>Làm mới</Button></div>
    {notice && <p role="status" className="text-sm text-slate-700">{notice}</p>}
    <Result loading={state.loading} error={state.error}>{state.jobs?.length
      ? <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white"><table className="w-full text-left text-sm">
        <thead className="bg-slate-50 text-slate-500"><tr>{["Job", "Loại", "Trạng thái", "Tạo lúc", "Cập nhật", ""].map((x, i) => <th className="p-4 font-medium" key={i}>{x}</th>)}</tr></thead>
        <tbody>{state.jobs.map(job => <tr key={job.id} className="border-t border-slate-100">
          <td className="p-4 font-mono text-xs"><Link className="text-blue-700 hover:underline" to={`${ADMIN_LINKS.ingestion}?workspace=runs`}>{job.id}</Link></td>
          <td className="p-4">{KIND_LABELS[job.kind] || job.kind}</td>
          <td className="p-4"><StatusBadge tone={job.status === "FAILED" ? "error" : ["QUEUED", "RUNNING", "PARTIAL"].includes(job.status) ? "warning" : "neutral"}>{STATE_LABELS[job.status] || job.status}</StatusBadge>
            {job.details?.error && <span className="ml-2 text-xs text-red-700">{job.details.error}</span>}</td>
          <td className="whitespace-nowrap p-4">{localTime(job.created_at)}</td><td className="whitespace-nowrap p-4">{localTime(job.updated_at)}</td>
          <td className="p-4">{canResume(job) && <Button variant="secondary" disabled={busy || active} onClick={() => resume(job)}>Chạy lại</Button>}</td>
        </tr>)}</tbody></table></div>
      : <EmptyState title="Chưa có job thu thập" />}</Result>
  </section>;
}

function LaunchForm({ onLaunched }) {
  const [files, setFiles] = useState({});
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  async function launch(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const body = {};
    setBusy(true); setMessage("");
    try {
      for (const kind of ["manifest", "articles"]) {
        const parsed = parseUpload(kind, await files[kind].text(), files[kind].size);
        if (!parsed.ok) { setMessage(parsed.error); return; }
        body[kind] = parsed.value;
      }
      const { job_id } = await jobsApi.launch(body);
      setMessage(`Đã bắt đầu ${job_id}.`);
      form.reset(); setFiles({});
      onLaunched();
    } catch (error) { setMessage(launchErrorMessage(error.code, error.status)); }
    finally { setBusy(false); }
  }
  return <form onSubmit={launch} className="flex flex-wrap items-end gap-4 rounded-xl border border-slate-200 bg-white p-4 text-sm">
    {[["manifest", "Tệp manifest (JSON)"], ["articles", "Tệp bài viết (JSON)"]].map(([kind, label]) => <label key={kind} className="space-y-1">
      <span className="block font-medium">{label}</span>
      <input type="file" accept="application/json,.json" onChange={e => setFiles(old => ({ ...old, [kind]: e.target.files[0] }))} /></label>)}
    <Button type="submit" disabled={busy || !files.manifest || !files.articles}>{busy ? "Đang gửi…" : "Chạy thử (fixture)"}</Button>
    {message && <p role="status" className="w-full text-slate-700">{message}</p>}
  </form>;
}

function JobsList() {
  const [offset, setOffset] = useState(0);
  const { data, loading, error, reload } = useReport(null, offset);
  const running = hasRunning(data?.items);
  useEffect(() => {
    if (!running) return undefined;
    const timer = setInterval(reload, 5000);
    return () => clearInterval(timer);
  }, [running]);
  return <>
    <div className="flex items-center justify-between gap-4"><div>
      <h1 className="text-2xl font-semibold text-slate-900">Công việc xử lý tin tức</h1>
    </div></div>
    <IngestionJobs />
    <div className="flex items-center justify-between gap-4"><div>
      <h2 className="text-lg font-semibold text-slate-900">Báo cáo WBS16</h2>
      <p className="mt-1 text-sm text-slate-500">Báo cáo đã được lưu · {data?.total ?? "—"} job</p>
    </div><Button onClick={reload} disabled={loading}>Làm mới</Button></div>
    <p className="rounded-xl border border-blue-100 bg-blue-50 p-4 text-sm text-blue-900">
      Trạng thái phản ánh lần xuất báo cáo gần nhất. Ứng viên còn chờ duyệt; xử lý xong đầu vào chưa có nghĩa đã nạp graph hoặc nghiệm thu.
    </p>
    <LaunchForm onLaunched={reload} />
    <Result loading={loading} error={error}>
      {data?.items.length ? <>
        <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white"><table className="w-full text-left text-sm">
          <thead className="bg-slate-50 text-slate-500"><tr>{["Job", "Loại", "Đầu vào", "Cần theo dõi", "Trạng thái", "Báo cáo lúc"].map(x => <th className="p-4 font-medium" key={x}>{x}</th>)}</tr></thead>
          <tbody>{data.items.map(item => <tr key={item.job_id} className="border-t border-slate-100">
            <td className="p-4">{jobStatusView(item).linkable ? <Link className="font-medium text-blue-700 hover:underline" to={`${ADMIN_LINKS.jobs}/${encodeURIComponent(item.job_id)}`}>{item.job_id}</Link> : <span className="font-medium text-slate-700">{item.job_id}</span>}</td>
            <td className="p-4">{item.mode ? <StatusBadge tone={item.mode === "fixture" ? "warning" : "neutral"}>{item.mode === "fixture" ? "Fixture" : "Toàn manifest"}</StatusBadge> : "—"}</td>
            <td className="p-4">{item.total_articles ?? "—"}</td>
            <td className="p-4">{item.counts ? Object.entries(item.counts).filter(([key]) => key !== "NO_CANDIDATE").reduce((sum, [, n]) => sum + n, 0) : "—"}</td>
            <td className="p-4"><StatusBadge tone={jobStatusView(item).tone}>{jobStatusView(item).label}</StatusBadge></td>
            <td className="whitespace-nowrap p-4">{item.reported_at ? formatDate(item.reported_at) : "—"}</td>
          </tr>)}</tbody>
        </table></div>
        <Pager offset={offset} limit={20} total={data.total} onChange={setOffset} />
      </> : <EmptyState title="Chưa có báo cáo job" description="Báo cáo WBS16 sẽ xuất hiện sau khi runner ghi kết quả vào kho báo cáo của hệ thống." />}
    </Result>
  </>;
}

function JobDetail({ id }) {
  const [offset, setOffset] = useState(0);
  const { data, loading, error, reload } = useReport(id, offset);
  return <>
    <Link to={ADMIN_LINKS.jobs} className="text-sm text-blue-700 hover:underline">← Danh sách job</Link>
    <div className="flex items-center justify-between gap-4"><h1 className="break-all text-2xl font-semibold text-slate-900">{id}</h1><Button onClick={reload} disabled={loading}>Làm mới</Button></div>
    <Result loading={loading} error={error}>{data && <>
      <div className="rounded-xl border border-slate-200 bg-white p-5 text-sm">
        <div className="flex flex-wrap gap-3"><StatusBadge tone={data.mode === "fixture" ? "warning" : "neutral"}>{data.mode === "fixture" ? "Dữ liệu fixture" : "Toàn manifest"}</StatusBadge>
          <span>Chưa nghiệm thu</span><span>· {CHECKS[data.database_reconciliation]}</span></div>
        <dl className="mt-4 grid gap-3 text-slate-600"><div><dt className="font-medium">Corpus</dt><dd className="break-all font-mono">{data.corpus_version_id}</dd></div>
          <div><dt className="font-medium">Manifest SHA256</dt><dd className="break-all font-mono">{data.manifest_sha256}</dd></div>
          <div><dt className="font-medium">Báo cáo cập nhật</dt><dd>{formatDate(data.reported_at)} (giờ Việt Nam)</dd></div></dl>
      </div>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-3">{Object.entries(LABELS).map(([status, label]) => <div key={status} className="rounded-xl border bg-white p-4"><p className="text-sm text-slate-500">{label}</p><p className="mt-2 text-2xl font-semibold text-slate-900">{data.counts[status]}</p></div>)}</div>
      <section className="space-y-4"><h2 className="text-lg font-semibold text-slate-900">Các bài cần theo dõi</h2>
        <p className="text-sm text-slate-500">“Cần kiểm tra” là hàng đợi cục bộ của runner. Trang này chưa ghi quyết định duyệt hoặc quarantine vào DB.</p>
        {data.items.length ? <><div className="overflow-x-auto rounded-xl border bg-white"><table className="w-full text-left text-sm"><thead className="bg-slate-50"><tr><th className="p-4">Article ID</th><th className="p-4">Trạng thái</th><th className="p-4">Mã lý do</th></tr></thead>
          <tbody>{data.items.map(item => <tr key={item.article_id} className="border-t"><td className="break-all p-4 font-mono">{item.article_id}</td><td className="p-4">{LABELS[item.status]}</td><td className="p-4">{item.reason || "—"}</td></tr>)}</tbody></table></div>
          <Pager offset={offset} limit={50} total={data.total_issues} onChange={setOffset} /></> : <EmptyState title="Không có bài trong danh sách cần theo dõi" description="Các bài chưa tìm thấy ứng viên được đếm riêng; kết quả này chưa xác nhận chất lượng trích xuất." />}
      </section>
    </>}</Result>
  </>;
}

export default function AdminJobsPage() {
  const { jobId } = useParams();
  return <AdminLayout>{jobId ? <JobDetail key={jobId} id={jobId} /> : <JobsList />}</AdminLayout>;
}
