import { useEffect, useState } from "react";
import { Button, Card, ErrorState, Skeleton, StatusBadge } from "../../shared/ui";
import AdminLayout from "./AdminLayout.jsx";
import AdminLimitsPanel from "./AdminLimitsPanel.jsx";
import BudgetUsage, { money } from "./BudgetUsage.jsx";
import { getOperations, localTime } from "./operationsApi.js";

function RetrievalConfigCard() {
  const [state, setState] = useState(null), [draft, setDraft] = useState(null);
  const [busy, setBusy] = useState(false), [notice, setNotice] = useState(null);
  useEffect(() => {
    const abort = new AbortController();
    getOperations("/retrieval-config", abort.signal).then(res => {
      if (!abort.signal.aborted) { setState(res); setDraft({ ...res.values }); }
    }).catch(() => {});
    return () => abort.abort();
  }, []);
  async function save(values, reason) {
    setBusy(true); setNotice(null);
    try {
      const updated = await getOperations("/retrieval-config", undefined, {
        method: "PUT",
        body: { vector_top_k: Number(values.vector_top_k), graph_relation_limit: Number(values.graph_relation_limit), reason },
      });
      setState(updated); setDraft({ ...updated.values });
      setNotice({ ok: true, text: "Đã lưu và áp dụng từ câu hỏi kế tiếp (không cần khởi động lại)." });
    } catch (e) {
      setNotice({ ok: false, text: e.message || "Không thể lưu cấu hình truy xuất." });
    } finally { setBusy(false); }
  }
  const topK = Number(draft?.vector_top_k), graphLimit = Number(draft?.graph_relation_limit);
  const valid = Boolean(state && draft)
    && Number.isInteger(topK) && topK >= state.bounds.vector_top_k.min && topK <= state.bounds.vector_top_k.max
    && Number.isInteger(graphLimit) && graphLimit >= state.bounds.graph_relation_limit.min && graphLimit <= state.bounds.graph_relation_limit.max;
  const unchanged = Boolean(state && draft) && topK === state.values.vector_top_k && graphLimit === state.values.graph_relation_limit;
  const isDefault = Boolean(state) && state.values.vector_top_k === state.defaults.vector_top_k && state.values.graph_relation_limit === state.defaults.graph_relation_limit;
  return (
    <Card title="Truy xuất & hợp nhất"
      action={state ? <StatusBadge tone={isDefault ? "neutral" : "success"}>{isDefault ? "Mặc định hệ thống" : "Đã tùy chỉnh"}</StatusBadge> : <StatusBadge>Đang tải</StatusBadge>}>
      {!state || !draft ? <p className="text-sm text-slate-500">Đang tải thông số truy xuất...</p> : (
        <form onSubmit={e => { e.preventDefault(); save(draft, "Cập nhật thông số truy xuất & hợp nhất"); }} className="space-y-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <label className="text-sm">Số đoạn văn bản Vector (Top-K)
              <input type="number" min={state.bounds.vector_top_k.min} max={state.bounds.vector_top_k.max} step="1" required disabled={busy}
                className="mt-1 block w-full rounded border p-2" value={draft.vector_top_k}
                onChange={e => setDraft(d => ({ ...d, vector_top_k: e.target.value }))} />
              <span className="mt-1 block text-xs text-slate-500">Khoảng {state.bounds.vector_top_k.min}–{state.bounds.vector_top_k.max} đoạn. Mặc định {state.defaults.vector_top_k}.</span>
            </label>
            <label className="text-sm">Số quan hệ Graph tối đa
              <input type="number" min={state.bounds.graph_relation_limit.min} max={state.bounds.graph_relation_limit.max} step="1" required disabled={busy}
                className="mt-1 block w-full rounded border p-2" value={draft.graph_relation_limit}
                onChange={e => setDraft(d => ({ ...d, graph_relation_limit: e.target.value }))} />
              <span className="mt-1 block text-xs text-slate-500">Khoảng {state.bounds.graph_relation_limit.min}–{state.bounds.graph_relation_limit.max} quan hệ. Mặc định {state.defaults.graph_relation_limit}.</span>
            </label>
          </div>
          {notice && <p role={notice.ok ? "status" : "alert"} className={`rounded-lg border px-3 py-2 text-xs ${notice.ok ? "border-emerald-200 bg-emerald-50 text-emerald-800" : "border-rose-200 bg-rose-50 text-rose-800"}`}>{notice.text}</p>}
          <div className="flex flex-wrap items-center gap-3">
            <Button type="submit" disabled={busy || !valid || unchanged}>{busy ? "Đang lưu..." : "Lưu & áp dụng"}</Button>
            <Button variant="ghost" disabled={busy || isDefault} onClick={() => save(state.defaults, "Khôi phục cấu hình truy xuất về mặc định")}>Về mặc định</Button>
          </div>
          <p className="text-xs text-slate-500">Độ sâu Graph: {state.fixed.graph_hops} tầng tự động · Hợp nhất RRF: k = {state.fixed.rrf_k}.{state.updated_at ? ` Cập nhật: ${localTime(state.updated_at)}.` : ""}</p>
        </form>
      )}
    </Card>
  );
}

function B3ToggleCard() {
  const [state, setState] = useState(null), [busy, setBusy] = useState(false), [notice, setNotice] = useState(null);
  useEffect(() => {
    const abort = new AbortController();
    getOperations("/b3", abort.signal).then(res => { if (!abort.signal.aborted) setState(res); }).catch(() => {});
    return () => abort.abort();
  }, []);
  async function toggle() {
    if (!state) return;
    const next = !state.enabled;
    const msg = next
      ? "Bật kiểm duyệt nâng cao B3 (Evidence Gate & Verifier)? Chat sẽ chặt chẽ hơn nhưng tốn thêm lượt gọi Gemini và chậm hơn. Áp dụng từ câu hỏi kế tiếp."
      : "Tắt kiểm duyệt nâng cao B3 (Evidence Gate & Verifier)? Chat sẽ quay về chế độ kiểm tra nguồn B1 mặc định.";
    if (!window.confirm(msg)) return;
    setBusy(true); setNotice(null);
    try {
      const updated = await getOperations("/b3", undefined, { method: "PUT", body: { enabled: next, reason: "Cập nhật từ Cấu hình hệ thống" } });
      setState(updated);
      setNotice({ ok: true, text: next ? "Đã bật Evidence Gate & Verifier (B3) từ câu hỏi kế tiếp." : "Đã tắt Evidence Gate & Verifier (B3)." });
    } catch (e) {
      setNotice({ ok: false, text: e.message || "Không thể cập nhật trạng thái B3." });
    } finally { setBusy(false); }
  }
  return (
    <Card title="Kiểm duyệt nâng cao B3 (Evidence Gate & Verifier)"
      action={state ? <StatusBadge tone={state.enabled ? "success" : "neutral"}>{state.enabled ? "Đang bật" : "Đang tắt"}</StatusBadge> : <StatusBadge>Đang tải</StatusBadge>}>
      <p className="text-sm text-slate-600">
        {state?.enabled
          ? "Evidence Gate và Answer Verification B3 đang bật — mỗi lượt hỏi sẽ lọc bằng chứng và xác minh từng luận điểm so với nguồn (tốn thêm lượt gọi Gemini)."
          : "Evidence Gate và Answer Verification B3 đang tắt. Việc kiểm tra nguồn của B1 (đoạn trích, số liệu, trích dẫn) vẫn luôn chạy."}
      </p>
      {notice && <p role={notice.ok ? "status" : "alert"} className={`mt-3 rounded-lg border px-3 py-2 text-xs ${notice.ok ? "border-emerald-200 bg-emerald-50 text-emerald-800" : "border-rose-200 bg-rose-50 text-rose-800"}`}>{notice.text}</p>}
      {state && <div className="mt-4 flex flex-wrap items-center gap-3">
        <Button variant={state.enabled ? "secondary" : "primary"} disabled={busy} onClick={toggle}>
          {busy ? "Đang lưu..." : state.enabled ? "Tắt Evidence Gate & Verifier (B3)" : "Bật Evidence Gate & Verifier (B3)"}
        </Button>
        {state.updated_at && <span className="text-xs text-slate-500">Cập nhật: {localTime(state.updated_at)}</span>}
      </div>}
    </Card>
  );
}

export default function AdminConfigurationPage() {
  const [data, setData] = useState(null), [form, setForm] = useState(null), [reason, setReason] = useState("");
  const [error, setError] = useState(""), [message, setMessage] = useState(""), [busy, setBusy] = useState(false), [revision, setRevision] = useState(0);
  useEffect(() => {
    const abort = new AbortController(); setError(""); setMessage(""); setReason("");
    getOperations("/budget", abort.signal).then(result => {
      if (!abort.signal.aborted) { setData(result); setForm(structuredClone(result.config)); }
    }).catch(e => { if (!abort.signal.aborted) setError(e.message); });
    return () => abort.abort();
  }, [revision]);
  const set = (key, value) => setForm(f => ({ ...f, [key]: value }));
  async function save(event) {
    event.preventDefault(); setBusy(true); setError(""); setMessage("");
    try {
      const result = await getOperations("/budget", undefined, { method: "PUT", body: { ...form, reason, expected_version: data.version } });
      setData(result); setForm(structuredClone(result.config)); setReason(""); setMessage("Đã lưu phiên bản cấu hình. Tổng quan sẽ cập nhật theo cấu hình này.");
    } catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }
  return <AdminLayout>
    <header className="flex flex-wrap items-center justify-between gap-3"><div><h1 className="text-xl font-semibold">Ngưỡng & ngân sách API</h1><p className="mt-2 text-sm text-slate-500">Cấu hình ngân sách thật, đơn giá do admin cung cấp và lịch sử phiên bản trong hệ thống.</p></div>
      <Button variant="secondary" disabled={busy} onClick={() => { if (!form || confirm("Tải lại sẽ bỏ các chỉnh sửa chưa lưu. Tiếp tục?")) setRevision(v => v + 1); }}>Tải lại</Button></header>
    {error && <ErrorState message={error} />}{message && <p role="status" className="rounded-lg bg-green-50 p-4 text-green-800">{message}</p>}
    {!data && !error && <Skeleton rows={6} />}
    {data && form && <>
      <Card title="Cấu hình đang hoạt động"><p className="text-sm font-medium text-emerald-700">{data.version ? "Đang áp dụng cấu hình đã lưu" : "Chưa lưu cấu hình"}</p><p className="mt-2 text-xs text-slate-500">Lưu tạo phiên bản mới và áp dụng ngay cho phần thống kê ước tính. Không thay đổi gói thanh toán hay khóa API của nhà cung cấp.</p></Card>
      <section id="budget"><BudgetUsage data={data} /></section>
      <form onSubmit={save} className="space-y-5 rounded-xl border bg-white p-5">
        <h2 className="font-semibold">Ngưỡng cảnh báo ngân sách</h2>
        <fieldset disabled={busy} className="space-y-5">
          <div className="grid gap-4 md:grid-cols-2">
            <label className="text-sm">Chế độ<select className="mt-1 block w-full rounded border p-2" value={form.mode} onChange={e => setForm(f => ({ ...f, mode: e.target.value, rates: e.target.value === "paid" ? f.rates : [] }))}><option value="unconfigured">Chưa cấu hình</option><option value="free">Miễn phí — ước tính 0 USD</option><option value="paid">Trả phí — nhập đơn giá</option></select></label>
            <label className="text-sm">Kỳ ngân sách<select className="mt-1 block w-full rounded border p-2" value={form.period} onChange={e => set("period", e.target.value)}><option value="day">Ngày (giờ Việt Nam)</option><option value="month">Tháng (giờ Việt Nam)</option></select></label>
            <label className="text-sm">Ngân sách (USD)<input required type="number" min="0.000001" max="1000000" step="0.000001" className="mt-1 block w-full rounded border p-2" value={form.limit_usd} onChange={e => set("limit_usd", e.target.value)} /></label>
            <label className="text-sm">Cảnh báo khi dùng (%)<input required type="number" min="1" max="100" step="1" className="mt-1 block w-full rounded border p-2" value={form.warn_at} onChange={e => set("warn_at", Number(e.target.value))} /></label>
          </div>
          {form.mode === "paid" && <section className="space-y-3"><h3 className="text-sm font-semibold">Đơn giá USD / 1 triệu token</h3><p className="text-xs text-slate-500">Nhập đúng model và giá theo tài khoản của bạn. Giá đầu ra áp dụng cả token suy luận; chưa tính giá cache hoặc các chiết khấu riêng.</p>
            {form.rates.map((rate, index) => <div key={index} className="grid gap-3 rounded-lg border p-3 md:grid-cols-4">
              {[["model", "Tên model"], ["input_per_million", "Giá đầu vào"], ["output_per_million", "Giá đầu ra + suy luận"]].map(([key, label]) => <label key={key} className="text-xs">{label}<input required type={key === "model" ? "text" : "number"} min="0" max="1000000" step="0.000001" maxLength={key === "model" ? 100 : undefined} className="mt-1 block w-full rounded border p-2" value={rate[key]} onChange={e => set("rates", form.rates.map((r, i) => i === index ? { ...r, [key]: e.target.value } : r))} /></label>)}
              <Button variant="ghost" onClick={() => set("rates", form.rates.filter((_, i) => i !== index))}>Bỏ model</Button></div>)}
            <Button variant="secondary" disabled={form.rates.length >= 30} onClick={() => set("rates", [...form.rates, { model: "", input_per_million: "", output_per_million: "" }])}>Thêm model</Button>
          </section>}
          <label className="block text-sm">Lý do thay đổi<textarea required minLength="3" maxLength="1000" className="mt-1 block w-full rounded border p-3" value={reason} onChange={e => setReason(e.target.value)} /></label>
          <p className="text-xs text-slate-500">Chế độ hiện tại chỉ cảnh báo. Tùy chọn tự chặn AI khi vượt ngân sách chưa triển khai.</p>
          <Button type="submit" disabled={reason.trim().length < 3 || (form.mode === "paid" && !form.rates.length)}>Lưu phiên bản & áp dụng</Button>
        </fieldset>
      </form>
      <AdminLimitsPanel />
      <section className="grid items-start gap-5 lg:grid-cols-2"><B3ToggleCard /><RetrievalConfigCard /></section>
      <Card title="Lịch sử phiên bản cấu hình"><div className="space-y-3">{data.history.map((version, index) => <details key={version.id} className="rounded-lg border p-3"><summary className="cursor-pointer text-sm">{localTime(version.created_at)} · {index === 0 ? "Đang áp dụng" : "Đã thay thế"} · {({ free: "Miễn phí", paid: "Trả phí", unconfigured: "Chưa cấu hình" })[version.config.mode] || version.config.mode} · {money(version.config.limit_usd)}</summary><p className="mt-2 break-all text-xs text-slate-500">Người lưu: {version.actor}</p><p className="mt-2 text-sm">{version.reason}</p><pre className="mt-3 overflow-auto whitespace-pre-wrap text-xs">{JSON.stringify(version.config, null, 2)}</pre></details>)}{!data.history.length && <p className="text-sm text-slate-500">Chưa có phiên bản đã lưu.</p>}</div></Card>
    </>}
  </AdminLayout>;
}
