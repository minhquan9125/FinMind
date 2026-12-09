import { Button, StatusBadge } from "../../shared/ui";

function escapeRegExp(value) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function collectHighlightTerms(rulePrecheck, aiPrecheck) {
  const out = [];
  const seen = new Set();
  const push = (raw) => {
    const t = String(raw || "").trim();
    if (t.length < 2 || seen.has(t)) return;
    seen.add(t);
    out.push(t);
  };
  for (const term of rulePrecheck?.highlight_terms || []) push(term);
  for (const item of aiPrecheck?.findings || []) {
    if (item?.excerpt) push(item.excerpt);
  }
  return out.sort((a, b) => b.length - a.length).slice(0, 40);
}

export function HighlightedContent({ text, rulePrecheck, aiPrecheck }) {
  const content = text || "Thiếu nội dung";
  const terms = collectHighlightTerms(rulePrecheck, aiPrecheck);
  if (!terms.length) {
    return <pre className="max-h-96 overflow-auto whitespace-pre-wrap rounded bg-slate-50 p-4 font-sans text-sm">{content}</pre>;
  }
  const matcher = new RegExp(`(${terms.map(escapeRegExp).join("|")})`, "g");
  const lines = content.split("\n");
  return (
    <div className="max-h-96 overflow-auto rounded border border-slate-200 bg-slate-50 p-4 font-sans text-sm leading-relaxed">
      {lines.map((line, idx) => {
        const parts = line.split(matcher);
        const hasHit = parts.length > 1;
        return (
          <div
            key={idx}
            className={hasHit ? "-mx-2 my-0.5 rounded border-l-4 border-rose-500 bg-rose-50/80 px-2 py-0.5 whitespace-pre-wrap" : "whitespace-pre-wrap"}
          >
            {hasHit
              ? parts.map((part, pIdx) =>
                  pIdx % 2 === 1 ? (
                    <mark key={pIdx} className="rounded bg-rose-200 px-1 font-semibold text-rose-950">
                      {part}
                    </mark>
                  ) : (
                    part
                  )
                )
              : (line || "\u00A0")}
          </div>
        );
      })}
    </div>
  );
}

export default function OcrPrecheckPanel({
  extraction,
  rulePrecheck,
  aiPrecheck,
  aiBusy,
  aiError,
  onRunAiPrecheck,
}) {
  if (!extraction) return null;
  const hasRuleIssues = (rulePrecheck?.total_issues || 0) > 0;
  return (
    <section className="space-y-3 rounded-xl border border-blue-200 bg-blue-50/60 p-4 text-sm">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <p className="font-semibold text-slate-900">Trích xuất PDF / OCR &amp; Soi lỗi tự động</p>
          <div className="flex flex-wrap gap-2 text-xs text-slate-700">
            {(extraction.files || []).map((file, i) => (
              <span key={i} className="rounded-full border border-blue-200 bg-white px-2.5 py-0.5">
                {file.name} · {(file.pages || []).length} trang ·{" "}
                {(file.pages || []).some((p) => p.method === "tesseract") ? "Có OCR ảnh" : "Đọc lớp chữ PDF"}
              </span>
            ))}
          </div>
        </div>
        <Button size="sm" variant="secondary" disabled={aiBusy} onClick={onRunAiPrecheck}>
          {aiBusy ? "AI đang soi lỗi…" : aiPrecheck ? "Soi lại bằng AI" : "Nhờ AI soi lỗi nhanh"}
        </Button>
      </div>

      {rulePrecheck && (
        <div
          className={`space-y-2 rounded-lg border p-3 ${
            hasRuleIssues ? "border-rose-200 bg-rose-50/90 text-rose-950" : "border-emerald-200 bg-emerald-50/80 text-emerald-950"
          }`}
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-medium">Soi lỗi tức thì theo bộ luật</span>
            <StatusBadge tone={hasRuleIssues ? (rulePrecheck.high_count ? "error" : "warning") : "success"}>
              {hasRuleIssues ? `${rulePrecheck.total_issues} điểm nghi ngờ` : "Chưa thấy lỗi rõ rệt"}
            </StatusBadge>
          </div>
          <p className="text-xs">{rulePrecheck.summary}</p>
          {hasRuleIssues && (
            <ul className="max-h-48 space-y-1.5 overflow-auto pt-1 text-xs">
              {rulePrecheck.findings.map((item, idx) => (
                <li key={idx} className="rounded border border-rose-200/80 bg-white p-2 text-slate-800">
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge tone={item.severity === "high" ? "error" : "warning"}>
                      {item.severity === "high" ? "Mức cao" : "Trung bình"}
                    </StatusBadge>
                    <span className="font-medium text-slate-700">
                      Trang {item.page_number} ({item.method === "tesseract" ? "OCR ảnh" : "Lớp chữ PDF"})
                    </span>
                    <span className="text-slate-600">· {item.reason}</span>
                  </div>
                  <p className="mt-1 rounded bg-rose-100/80 px-2 py-1 font-mono text-[11px] text-rose-950 break-words">
                    {item.snippet}
                  </p>
                </li>
              ))}
            </ul>
          )}
          <p className="text-[11px] text-slate-600">{rulePrecheck.verdict_note}</p>
        </div>
      )}

      {aiError && (
        <p role="alert" className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
          Không thể chạy AI soi lỗi lúc này ({aiError}). Bạn vẫn có thể xem phần tô đỏ theo bộ luật và tự đối chiếu bản gốc để duyệt.
        </p>
      )}

      {aiPrecheck && (
        <div className="space-y-2 rounded-lg border border-indigo-200 bg-white p-3 text-slate-800">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-medium text-indigo-950">Gợi ý soi lỗi từ AI (chỉ đọc · không tự duyệt)</span>
            <StatusBadge tone={aiPrecheck.findings?.length ? "warning" : "success"}>
              {aiPrecheck.findings?.length ? `${aiPrecheck.findings.length} chỗ nên kiểm tra` : "Không phát hiện bất thường"}
            </StatusBadge>
          </div>
          <p className="text-xs text-slate-700">{aiPrecheck.summary}</p>
          {aiPrecheck.findings?.length > 0 && (
            <ul className="space-y-1.5 pt-1 text-xs">
              {aiPrecheck.findings.map((item, idx) => (
                <li key={idx} className="rounded border border-rose-200 bg-rose-50/50 p-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge tone={item.severity === "high" ? "error" : "warning"}>
                      {item.severity === "high" ? "Mức cao" : "Trung bình"}
                    </StatusBadge>
                    <span className="font-semibold text-slate-800">{item.location}</span>
                    <span className="text-slate-700">· {item.issue}</span>
                  </div>
                  {item.excerpt && (
                    <p className="mt-1 rounded bg-rose-100 px-2 py-1 font-mono text-[11px] text-rose-950 break-words">
                      “{item.excerpt}”
                    </p>
                  )}
                </li>
              ))}
            </ul>
          )}
          <p className="text-[11px] text-slate-500">
            {aiPrecheck.note} · Model: {aiPrecheck.model}
            {aiPrecheck.truncated ? " · Đã rút gọn phần đầu do tài liệu dài." : ""}
          </p>
        </div>
      )}
    </section>
  );
}
