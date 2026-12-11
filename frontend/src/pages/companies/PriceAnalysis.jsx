// Price / volume / foreign-flow analysis. Every figure comes from the API as supplied;
// nothing financial is recomputed here.
import { useEffect, useState } from "react";
import { EmptyState, ErrorState, Skeleton, StatusBadge } from "../../shared/ui/index.js";
import { getPriceAnalysis } from "./marketDataApi.js";

const WARNINGS = {
  unadjusted_prices: "Giá chưa điều chỉnh theo sự kiện doanh nghiệp.",
  stale_prices: "Giá đã lưu chưa cập nhật đến ngày yêu cầu.",
  incomplete_price_metrics: "Chưa đủ phiên để tính một số chỉ tiêu giá.",
  prices_source_not_approved: "Nguồn giá chưa được phê duyệt.",
  activity_source_not_approved: "Nguồn khối ngoại chưa được phê duyệt.",
  benchmark_source_not_approved: "Nguồn VNINDEX chưa được phê duyệt.",
  prices_missing_provenance: "Một số phiên giá thiếu thông tin truy nguồn.",
  activity_pending_latest_observation: "Quan sát khối ngoại gần nhất chưa được xác nhận là số chốt cuối ngày.",
  activity_incomplete_window: "Chưa đủ dữ liệu khối ngoại đã đối soát để cộng theo kỳ.",
  activity_storage_unavailable: "Chưa có bảng lưu dữ liệu giao dịch theo ngày.",
  benchmark_incomplete_window: "VNINDEX thiếu phiên trùng ngày để so sánh.",
  price_calendar_gaps_not_inferred_as_missing_sessions: "Có khoảng cách giữa ngày dữ liệu; các ngày đó chưa được xác định là phiên thiếu.",
  activity_invalid_observation: "Có quan sát giao dịch không hợp lệ.",
  activity_latest_ambiguous: "Quan sát khối ngoại gần nhất có nhiều bản ghi cùng ngày.",
  benchmark_invalid_observation: "Có bản ghi chỉ số tham chiếu không hợp lệ.",
  trend_unavailable: "Chưa tính được xu hướng giá.",
};

const observationLabels = { intraday: "Trong phiên", after_close: "Sau đóng cửa" };
const qualityLabels = { validated: "Đã đối soát", pending_reconciliation: "Chờ đối soát" };
const approvalLabels = { APPROVED: "Đã phê duyệt", PENDING: "Chưa phê duyệt", REJECTED: "Từ chối phê duyệt" };
const summaryClass = "cursor-pointer select-none py-2 text-sm font-semibold text-blue-800 hover:text-blue-950";
const isEntradeText = (value) => typeof value === "string" && /entrade/i.test(value);
const visibleSourceName = (value) => (value && !isEntradeText(value) ? value : null);

function numSign(value) {
  if (value == null || value === "" || !Number.isFinite(Number(value))) return null;
  const n = Number(value);
  return n > 0 ? 1 : n < 0 ? -1 : 0;
}

function signedTextClass(value, fallback = "text-slate-900") {
  const sign = numSign(value);
  if (sign === 1) return "text-emerald-700";
  if (sign === -1) return "text-rose-700";
  return fallback;
}

function signedCardClass(value, emphasis = "default") {
  const sign = numSign(value);
  if (sign === 1) return "border-emerald-200 bg-emerald-50/60";
  if (sign === -1) return "border-rose-200 bg-rose-50/60";
  if (emphasis === "primary") return "border-blue-200 bg-blue-50/50";
  if (emphasis === "warning") return "border-amber-300 bg-amber-50/70";
  return "border-slate-200 bg-slate-50/80";
}

function Num({ value, unit = "", digits = 2, signed = false, showPlus = false, className = "" }) {
  if (value == null || value === "" || !Number.isFinite(Number(value))) {
    return (
      <span className="inline-block rounded bg-slate-100 px-1.5 py-0.5 text-xs font-medium text-slate-500">
        Chưa đủ dữ liệu
      </span>
    );
  }
  // Display rounding only; the exact API figure stays in the tooltip.
  const num = Number(value);
  const exact = String(value).match(/^(-?)(\d+)(?:\.(\d+))?$/);
  const formatted = num.toLocaleString("vi-VN", { maximumFractionDigits: digits });
  const tooltip = exact
    ? `${exact[1]}${exact[2].replace(/\B(?=(\d{3})+(?!\d))/g, ".")}${exact[3] ? "," + exact[3] : ""}`
    : formatted;
  const prefix = showPlus && num > 0 ? "+" : "";
  const color = signed ? signedTextClass(value, "") : "";
  return (
    <span className={`${color} ${className}`.trim()} title={`${tooltip}${unit}`}>
      {prefix}{formatted}{unit}
    </span>
  );
}

const ITEM_TONES = {
  primary: {
    card: "border-blue-200 bg-blue-50/50 ring-1 ring-blue-100",
    value: "text-blue-950",
  },
  positive: {
    card: "border-emerald-200 bg-emerald-50/60",
    value: "text-emerald-700",
  },
  negative: {
    card: "border-rose-200 bg-rose-50/60",
    value: "text-rose-700",
  },
  warning: {
    card: "border-amber-300 bg-amber-50/70",
    value: "text-amber-950",
  },
  neutral: {
    card: "border-slate-200 bg-slate-50/80",
    value: "text-slate-900",
  },
};

function toneFromSign(value) {
  const sign = numSign(value);
  if (sign === 1) return "positive";
  if (sign === -1) return "negative";
  return "neutral";
}

function Item({ label, children, note, featured = false, tone = "neutral", badge = null }) {
  const style = ITEM_TONES[tone] || ITEM_TONES.neutral;
  return (
    <div
      className={
        featured
          ? `min-w-0 rounded-xl border p-3.5 transition-colors ${style.card}`
          : "min-w-0 border-t border-slate-200 py-2.5"
      }
    >
      <div className="flex items-center justify-between gap-1.5">
        <dt className="text-xs font-medium text-slate-600">{label}</dt>
        {badge}
      </div>
      <dd
        className={`mt-1 break-words font-bold tabular-nums ${style.value} ${
          featured ? "text-lg" : "text-sm"
        }`}
      >
        {children}
        {note && <div className="mt-1.5 text-xs font-normal text-slate-600">{note}</div>}
      </dd>
    </div>
  );
}

function Section({ title, subtitle, children }) {
  return (
    <section>
      <div className="mb-2.5">
        <h3 className="text-base font-semibold text-slate-900">{title}</h3>
        {subtitle && <p className="mt-0.5 text-xs text-slate-500">{subtitle}</p>}
      </div>
      {children}
    </section>
  );
}

const TREND_LABELS = {
  UP: ["Tăng", "success"],
  DOWN: ["Giảm", "error"],
  SIDEWAYS: ["Đi ngang/tích lũy", "info"],
  UNCLEAR: ["Chưa rõ xu hướng", "neutral"],
  INSUFFICIENT_DATA: ["Chưa đủ dữ liệu", "neutral"],
};
const HORIZON_NAMES = { "20": "Ngắn hạn", "60": "Trung hạn", "200": "Dài hạn" };

function vnd(value, scale) {
  return <Num value={value != null && scale != null ? Number(value) * Number(scale) : null} unit=" VND" digits={0} />;
}

function describeReturnSummary(returns, sessions) {
  const sign = numSign(returns);
  if (sign === 1) return `Giá tăng so với cách đây ${sessions} phiên`;
  if (sign === -1) return `Giá giảm so với cách đây ${sessions} phiên`;
  if (sign === 0) return `Giá không đổi so với cách đây ${sessions} phiên`;
  return `Chưa đủ ${sessions} phiên giao dịch để tính lợi suất`;
}

function describeVsSma(vsAverage, sessions) {
  const sign = numSign(vsAverage);
  if (sign === 1) return `Đang cao hơn giá trung bình ${sessions} phiên gần nhất (tích cực)`;
  if (sign === -1) return `Đang thấp hơn giá trung bình ${sessions} phiên gần nhất (áp lực giảm)`;
  if (sign === 0) return `Đang ngang bằng mức giá trung bình ${sessions} phiên`;
  return `Cần đủ ${sessions} phiên để tính mức giá trung bình`;
}

function describeSlope(slope, lookback) {
  const sign = numSign(slope);
  const span = lookback ? `${lookback} phiên gần đây` : "giai đoạn gần đây";
  if (sign === 1) return `Đường giá bình quân đang hướng lên trong ${span}`;
  if (sign === -1) return `Đường giá bình quân đang dốc xuống trong ${span}`;
  if (sign === 0) return `Đường giá bình quân đang đi ngang trong ${span}`;
  return "Chưa đủ dữ liệu để đo hướng đi đường trung bình";
}

function describeBenchmarkContext(stockReturn, indexReturn, benchmarkName) {
  const idxSign = numSign(indexReturn);
  if (idxSign === null) return `Chưa đủ dữ liệu ${benchmarkName} cùng kỳ để đối chiếu`;
  if (numSign(stockReturn) !== null) {
    const s = Number(stockReturn);
    const b = Number(indexReturn);
    if (s > b) return `Cổ phiếu đang diễn biến tích cực hơn ${benchmarkName}`;
    if (s < b) return `Cổ phiếu đang yếu hơn mức chung của ${benchmarkName}`;
    return `Biến động tương đương với ${benchmarkName}`;
  }
  if (idxSign === 1) return `Chỉ số ${benchmarkName} tăng trong cùng giai đoạn`;
  if (idxSign === -1) return `Chỉ số ${benchmarkName} giảm trong cùng giai đoạn`;
  return `Chỉ số ${benchmarkName} đi ngang trong cùng giai đoạn`;
}

function describeRsi(rsiValue) {
  if (rsiValue == null || !Number.isFinite(Number(rsiValue))) return null;
  const n = Number(rsiValue);
  if (n >= 70) return { text: "Vùng tăng nóng (quá mua ≥ 70)", className: "bg-amber-100 text-amber-900" };
  if (n <= 30) return { text: "Vùng giảm sâu (quá bán ≤ 30)", className: "bg-rose-100 text-rose-800" };
  return { text: "Vùng cân bằng (30 – 70)", className: "bg-slate-100 text-slate-700" };
}

function describeVolumeRatio(ratioValue) {
  if (ratioValue == null || !Number.isFinite(Number(ratioValue))) return null;
  const n = Number(ratioValue);
  if (n >= 1.25) return { text: "Thanh khoản sôi động hơn trung bình 60 phiên", className: "text-emerald-700" };
  if (n <= 0.75) return { text: "Thanh khoản trầm lắng hơn trung bình 60 phiên", className: "text-amber-700" };
  return { text: "Thanh khoản tương đương mức bình quân 60 phiên", className: "text-slate-600" };
}

function TrendMetricRow({ label, hint, children }) {
  return (
    <div className="rounded-lg border border-slate-100 bg-white px-2.5 py-2">
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-xs font-medium text-slate-700">{label}</span>
        <span className="shrink-0 text-sm font-bold tabular-nums text-slate-900">{children}</span>
      </div>
      {hint && <p className="mt-0.5 text-[11px] leading-snug text-slate-500">{hint}</p>}
    </div>
  );
}

export function TrendSection({ trend, metrics }) {
  if (!trend) return <p className="text-sm text-slate-700">Chưa tính được xu hướng giá từ dữ liệu đã lưu.</p>;
  const { context = {}, source = {}, horizons = {} } = trend;
  const benchmarkName = trend.benchmark || "VNINDEX";
  const rsiMeta = describeRsi(context.rsi14);
  const volMeta = describeVolumeRatio(context.volume20_vs_volume60);

  return (
    <Section
      title={`Xu hướng giá · đến phiên ${trend.as_of}`}
      subtitle="Tổng hợp biến động ngắn, trung và dài hạn · Xanh là tăng, đỏ là giảm"
    >
      <div className="grid items-start gap-3 sm:grid-cols-3">
        {Object.entries(horizons).map(([sessions, item]) => {
          const [label, tone] = TREND_LABELS[item.label] || TREND_LABELS.UNCLEAR;
          const actions = (item.reasons || [])
            .filter((code) => code.startsWith("possible_corporate_action:"))
            .map((code) => code.split(":")[1]);
          const isShort = sessions === "20";
          const returns = item.return_percent ?? (isShort ? metrics?.return_20_percent : null);
          const vsAverage = item.close_vs_sma_percent ?? (isShort ? metrics?.close_vs_sma20_percent : null);
          const retSign = numSign(returns);
          const cardAccent =
            actions.length > 0
              ? "border-amber-300 bg-amber-50/25 ring-1 ring-amber-100"
              : retSign === 1
                ? "border-emerald-200 bg-emerald-50/20"
                : retSign === -1
                  ? "border-rose-200 bg-rose-50/20"
                  : "border-slate-200 bg-white";

          return (
            <article key={sessions} className={`min-w-0 rounded-xl border p-3.5 ${cardAccent}`}>
              <div className="mb-2 flex flex-wrap items-center justify-between gap-1.5">
                <h4 className="text-sm font-semibold text-slate-800">
                  {HORIZON_NAMES[sessions] || "Xu hướng"} · {sessions} phiên
                </h4>
                <StatusBadge tone={tone}>{label}</StatusBadge>
              </div>

              <div className="rounded-lg bg-white/90 px-3 py-2.5 ring-1 ring-slate-200/70">
                <p className="text-xs font-medium text-slate-500">Lợi suất {sessions} phiên</p>
                <p className={`mt-0.5 text-2xl font-bold tabular-nums ${signedTextClass(returns)}`}>
                  {retSign === 1 && <span aria-hidden="true" className="mr-1 text-sm">▲</span>}
                  {retSign === -1 && <span aria-hidden="true" className="mr-1 text-sm">▼</span>}
                  <Num value={returns} unit="%" signed showPlus />
                </p>
                <p className="mt-1 text-xs text-slate-600">{describeReturnSummary(returns, sessions)}</p>
              </div>

              {actions.length > 0 && (
                <div className="mt-2.5 rounded-lg border border-amber-300 bg-amber-50 px-2.5 py-2 text-xs text-amber-950">
                  <p className="font-semibold text-amber-900">⚠ Cảnh báo biến động giá bất thường</p>
                  <p className="mt-0.5 leading-relaxed">
                    Phiên <strong className="font-semibold">{actions.join(", ")}</strong> biến động vượt biên độ sàn. Do giá chưa điều chỉnh, mức lệch này có thể đến từ chia tách hoặc trả cổ tức cổ phiếu.
                  </p>
                </div>
              )}

              {(returns != null || vsAverage != null || actions.length > 0) && (
                <details className="mt-2.5 border-t border-slate-200/80 pt-1 text-sm text-slate-700">
                  <summary className={summaryClass}>Chi tiết xu hướng (giải thích dễ hiểu)</summary>
                  <div className="mt-1.5 space-y-2">
                    <TrendMetricRow
                      label={`Thị trường chung (${benchmarkName})`}
                      hint={describeBenchmarkContext(returns, item.index_return_percent, benchmarkName)}
                    >
                      <Num value={item.index_return_percent} unit="%" signed showPlus />
                    </TrendMetricRow>

                    <TrendMetricRow
                      label={`Giá so với SMA${sessions}`}
                      hint={describeVsSma(vsAverage, sessions)}
                    >
                      <Num value={vsAverage} unit="%" signed showPlus />
                    </TrendMetricRow>

                    <TrendMetricRow
                      label={`Hướng trung bình (Độ dốc${item.lookback ? ` ${item.lookback} phiên` : ""})`}
                      hint={describeSlope(item.slope_percent, item.lookback)}
                    >
                      <Num value={item.slope_percent} unit="%" signed showPlus />
                    </TrendMetricRow>

                    <TrendMetricRow
                      label="Biên độ dao động (cao–thấp)"
                      hint="Chênh lệch giữa mức giá cao nhất và thấp nhất trong kỳ"
                    >
                      <Num value={item.range_percent} unit="%" />
                    </TrendMetricRow>

                    <p className="rounded-md bg-slate-100/80 px-2.5 py-1.5 text-[11px] leading-relaxed text-slate-600">
                      <strong>Ghi chú:</strong> SMA{sessions} là mức giá đóng cửa trung bình của {sessions} phiên gần nhất — thường dùng làm mốc tham chiếu xem giá đang cao hay thấp hơn mặt bằng chung.
                    </p>
                  </div>
                </details>
              )}
            </article>
          );
        })}
      </div>

      <details className="mt-3 rounded-xl border border-slate-200 bg-slate-50/60 px-3.5 text-sm text-slate-700">
        <summary className={summaryClass}>Bối cảnh và nguồn xu hướng</summary>
        <div className="grid gap-2.5 pb-3 pt-1 sm:grid-cols-2">
          {context.high_52w != null && (
            <div className="rounded-lg border border-emerald-200/80 bg-white px-3 py-2">
              <span className="text-xs text-slate-500">Đỉnh 52 tuần ({context.high_52w_date})</span>
              <p className="mt-0.5 font-bold tabular-nums text-emerald-700">{vnd(context.high_52w, source.price_scale)}</p>
            </div>
          )}
          {context.low_52w != null && (
            <div className="rounded-lg border border-rose-200/80 bg-white px-3 py-2">
              <span className="text-xs text-slate-500">Đáy 52 tuần ({context.low_52w_date})</span>
              <p className="mt-0.5 font-bold tabular-nums text-rose-700">{vnd(context.low_52w, source.price_scale)}</p>
            </div>
          )}
          {context.rsi14 != null && (
            <div className="rounded-lg border border-slate-200 bg-white px-3 py-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs text-slate-500">Chỉ báo sức mạnh giá (RSI14)</span>
                {rsiMeta && <span className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${rsiMeta.className}`}>{rsiMeta.text}</span>}
              </div>
              <p className="mt-0.5 font-bold tabular-nums text-slate-900"><Num value={context.rsi14} /></p>
            </div>
          )}
          {context.volume20_vs_volume60 != null && (
            <div className="rounded-lg border border-slate-200 bg-white px-3 py-2">
              <span className="text-xs text-slate-500">Thanh khoản gần đây (Khối lượng bình quân 20/60 phiên)</span>
              <p className="mt-0.5 font-bold tabular-nums text-slate-900">
                <Num value={context.volume20_vs_volume60} unit=" lần" />
              </p>
              {volMeta && <p className={`mt-0.5 text-[11px] ${volMeta.className}`}>{volMeta.text}</p>}
            </div>
          )}
          {(source.name || source.approval_status) && (
            <div className="flex flex-wrap items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2 sm:col-span-2">
              <span className="text-xs text-slate-600">
                {visibleSourceName(source.name) ? `Nguồn ${source.name}` : "Trạng thái nguồn dữ liệu"}
              </span>
              <StatusBadge tone={source.approval_status === "APPROVED" ? "success" : "warning"}>
                {approvalLabels[source.approval_status] || "Chưa rõ phê duyệt"}
              </StatusBadge>
            </div>
          )}
        </div>
      </details>
      <p className="mt-2 text-xs text-slate-500">Mô tả từ dữ liệu giá đã lưu, không phải khuyến nghị.</p>
    </Section>
  );
}

function CoverageNotice({ window }) {
  const matched = `${window.available_sessions}/${window.required_sessions} phiên`;
  if (window.status === "complete") {
    return (
      <span className="inline-flex items-center gap-1 rounded bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700">
        ✓ Đủ dữ liệu · {matched}
      </span>
    );
  }
  const dates = window.missing_dates || [];
  return (
    <div className="mt-1.5 rounded-md border border-amber-200 bg-amber-50/90 px-2.5 py-1.5 text-[11px] text-amber-950">
      <p className="font-semibold text-amber-900">
        ⚠ Chưa đủ dữ liệu · {matched}
        {dates.length > 0 && ` (thiếu ${dates.length} phiên)`}
      </p>
      {dates.length > 0 && dates.length <= 3 && (
        <p className="mt-0.5 text-amber-800">Thiếu ngày {dates.join(", ")}</p>
      )}
      {dates.length > 3 && (
        <details className="mt-0.5">
          <summary className="cursor-pointer font-medium text-amber-800 underline">
            Xem {dates.length} ngày thiếu ({dates[0]} → {dates.at(-1)})
          </summary>
          <p className="mt-1 leading-relaxed text-amber-800">Thiếu ngày {dates.join(", ")}</p>
        </details>
      )}
    </div>
  );
}

function Sources({ sources, warnings }) {
  const groups = Object.entries({ prices: "Giá", activity: "Khối ngoại", benchmark: "Chỉ số tham chiếu" })
    .filter(([key]) => sources?.[key]?.length);
  if (!groups.length && !warnings.length) return null;
  return (
    <details
      className={`rounded-xl border px-3.5 text-sm ${
        warnings.length
          ? "border-amber-300 bg-amber-50/50 text-amber-950"
          : "border-slate-200 bg-slate-50/50 text-slate-700"
      }`}
    >
      <summary className={summaryClass}>
        Nguồn và lưu ý kiểm tra dữ liệu{warnings.length ? ` · ⚠ ${warnings.length} lưu ý cần chú ý` : ""}
      </summary>
      <div className="space-y-3 pb-3">
        {warnings.length > 0 && (
          <ul className="list-disc space-y-1 rounded-lg border border-amber-200 bg-white/90 py-2 pl-7 pr-3 text-xs text-amber-900">
            {warnings.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        )}
        {groups.map(([key, label]) => (
          <details key={key} className="rounded-lg border border-slate-200 bg-white px-3">
            <summary className={summaryClass}>{label} · {sources[key].length} bản ghi nguồn</summary>
            <ul className="max-h-56 space-y-2 overflow-y-auto break-words pb-2 text-xs text-slate-700">
              {sources[key].map((row, index) => {
                const isEntradeRow = isEntradeText(row.source_name) || isEntradeText(row.source_id);
                const rowSource = isEntradeRow
                  ? null
                  : visibleSourceName(row.source_name) || visibleSourceName(row.source_id) || "Chưa rõ nguồn";
                const payloadId = !isEntradeRow && row.payload_id && !isEntradeText(row.payload_id) ? row.payload_id : null;
                const priceId = !isEntradeRow && row.price_id && !isEntradeText(row.price_id) ? row.price_id : null;
                return (
                  <li key={`${row.trade_date}-${index}`} className="border-t border-slate-100 pt-2">
                    <span className="font-medium text-slate-900">{row.trade_date}</span>
                    {rowSource && <> · {rowSource}</>}
                    {" · "}
                    <span className={row.approval_status === "APPROVED" ? "text-emerald-700" : "font-medium text-amber-700"}>
                      {approvalLabels[row.approval_status] || "Chưa rõ phê duyệt"}
                    </span>
                    {payloadId && <> · Bản ghi gốc <code className="break-all rounded bg-slate-100 px-1">{payloadId}</code></>}
                    {priceId && <> · Bản ghi giá <code className="break-all rounded bg-slate-100 px-1">{priceId}</code></>}
                    {Object.entries(row.field_payload_ids || {})
                      .filter(([, id]) => id && !isEntradeRow && !isEntradeText(id))
                      .map(([field, id]) => (
                        <p key={field}>{field} · <code className="break-all rounded bg-slate-100 px-1">{id}</code></p>
                      ))}
                  </li>
                );
              })}
            </ul>
          </details>
        ))}
      </div>
    </details>
  );
}

export function PriceAnalysisResult({ data }) {
  if (!data || data.status === "no_data" || !data.metrics) {
    return <EmptyState title="Chưa có dữ liệu giá đã lưu để phân tích" />;
  }
  const { metrics, activity, benchmark, freshness, trend } = data;
  const latest = activity?.latest_observation;
  const priceSource = data.sources?.prices?.at(-1);
  const notes = [
    ...new Set(
      (data.warnings || []).map((code) => {
        const [name, argument] = code.split(":");
        return (
          WARNINGS[name] ||
          (name === "possible_corporate_action" && argument
            ? `Có thể có sự kiện doanh nghiệp vào ${argument}.`
            : code)
        );
      }),
    ),
  ];

  const hasPriceCaveat =
    data.status !== "ok" || freshness?.stale || (priceSource && priceSource.approval_status !== "APPROVED");
  const ret1Sign = numSign(metrics.return_1_percent);
  const ret5Sign = numSign(metrics.return_5_percent);
  const netVolSign = numSign(latest?.foreign_net_volume);

  return (
    <div className="space-y-6">
      <Section title="Giá và khối lượng">
        <div
          className={`mb-3 flex flex-wrap items-center gap-2 rounded-lg border px-3 py-2 text-sm ${
            hasPriceCaveat
              ? "border-amber-200 bg-amber-50/70 text-amber-950"
              : "border-emerald-200 bg-emerald-50/50 text-slate-700"
          }`}
        >
          <span>
            Dữ liệu đến phiên{" "}
            <time className="font-semibold text-slate-900" dateTime={data.as_of}>
              {data.as_of}
            </time>
          </span>
          <StatusBadge tone={data.status === "ok" ? "success" : "warning"}>
            {data.status === "ok" ? "Đủ dữ liệu phân tích" : "Thiếu một phần dữ liệu"}
          </StatusBadge>
          {freshness?.stale && (
            <StatusBadge tone="warning">
              {freshness.staleness_calendar_days == null
                ? "Dữ liệu cũ"
                : `Cách ngày hiện tại ${freshness.staleness_calendar_days} ngày`}
            </StatusBadge>
          )}
          {priceSource && (
            <StatusBadge tone={priceSource.approval_status === "APPROVED" ? "success" : "warning"}>
              {approvalLabels[priceSource.approval_status] || "Chưa rõ phê duyệt"}
            </StatusBadge>
          )}
        </div>

        <dl className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 xl:grid-cols-5">
          <Item featured tone="primary" label="Giá đóng cửa">
            <Num value={metrics.close_vnd} unit=" VND" digits={0} />
          </Item>
          <Item featured tone={toneFromSign(metrics.return_1_percent)} label="Lợi suất 1 phiên">
            {ret1Sign === 1 && <span aria-hidden="true" className="mr-1 text-xs">▲</span>}
            {ret1Sign === -1 && <span aria-hidden="true" className="mr-1 text-xs">▼</span>}
            <Num value={metrics.return_1_percent} unit="%" signed showPlus />
          </Item>
          <Item featured tone={toneFromSign(metrics.return_5_percent)} label="Lợi suất 5 phiên">
            {ret5Sign === 1 && <span aria-hidden="true" className="mr-1 text-xs">▲</span>}
            {ret5Sign === -1 && <span aria-hidden="true" className="mr-1 text-xs">▼</span>}
            <Num value={metrics.return_5_percent} unit="%" signed showPlus />
          </Item>
          <Item featured label="Khối lượng phiên">
            <Num value={metrics.volume} unit=" cổ phiếu" digits={0} />
          </Item>
          <Item featured label="Biên độ phiên">
            <Num value={metrics.intraday_range_percent} unit="%" />
          </Item>
        </dl>

        <details className="mt-2.5 rounded-xl border border-slate-200 bg-slate-50/50 px-3.5">
          <summary className={summaryClass}>Chi tiết giá và khối lượng</summary>
          <div className="pb-3">
            <p className="mb-2 text-xs text-slate-600">
              {data.session_count} phiên từ {data.first_date} · Ngày yêu cầu {data.requested_as_of}
              {metrics.is_adjusted === false && (
                <span className="ml-1.5 inline-block rounded bg-amber-100 px-1.5 py-0.5 font-medium text-amber-900">
                  ⚠ Giá chưa điều chỉnh sự kiện
                </span>
              )}
            </p>
            <dl className="grid gap-x-4 sm:grid-cols-2">
              {!trend?.horizons?.["20"] && (
                <>
                  <Item label="Lợi suất 20 phiên">
                    <Num value={metrics.return_20_percent} unit="%" signed showPlus />
                  </Item>
                  <Item label="Giá so với SMA20" note="Giá đóng cửa so với bình quân 20 phiên">
                    <Num value={metrics.close_vs_sma20_percent} unit="%" signed showPlus />
                  </Item>
                </>
              )}
              <Item label="So với khối lượng bình quân 20 phiên trước" note="Không gồm phiên hiện tại">
                <Num value={metrics.volume_vs_prior20} unit=" lần" />
              </Item>
              <Item label="Biến động 20 phiên" note="Độ lệch chuẩn lợi suất ngày, chưa quy năm">
                <Num value={metrics.daily_volatility20_percent} unit="%" />
              </Item>
              <Item label="Khối lượng bình quân 5 phiên gần nhất">
                <Num value={metrics.average_volume_latest5} unit=" cổ phiếu" digits={0} />
              </Item>
              <Item label="Khối lượng bình quân 5 phiên trước đó">
                <Num value={metrics.average_volume_prior5} unit=" cổ phiếu" digits={0} />
              </Item>
            </dl>
            <p className="mt-2 text-xs text-slate-500">
              Biên độ phiên tính theo chênh lệch giá cao nhất và thấp nhất, chia cho giá đóng cửa phiên trước.
            </p>
          </div>
        </details>
      </Section>

      <TrendSection trend={trend} metrics={metrics} />

      {Object.keys(benchmark?.windows || {}).length > 0 && (
        <details className="rounded-xl border border-slate-200 bg-white px-3.5">
          <summary className={summaryClass}>
            So sánh với {benchmark.index_symbol || "VNINDEX"} · đến phiên {data.as_of}
          </summary>
          <dl className="grid gap-3 pb-3.5 pt-1 sm:grid-cols-3">
            {Object.entries(benchmark.windows).map(([sessions, window]) => {
              const diffSign = numSign(window.difference_percentage_points);
              const incomplete = window.status !== "complete";
              return (
                <div
                  key={sessions}
                  className={`rounded-xl border p-3 ${
                    incomplete
                      ? "border-amber-200 bg-amber-50/40"
                      : signedCardClass(window.difference_percentage_points)
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <dt className="text-xs font-semibold uppercase tracking-wide text-slate-600">
                      Kỳ {sessions} phiên
                    </dt>
                    {diffSign === 1 && (
                      <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-[11px] font-semibold text-emerald-800">
                        Mạnh hơn chỉ số
                      </span>
                    )}
                    {diffSign === -1 && (
                      <span className="rounded bg-rose-100 px-1.5 py-0.5 text-[11px] font-semibold text-rose-800">
                        Yếu hơn chỉ số
                      </span>
                    )}
                  </div>
                  <dd className="mt-2 space-y-1 text-sm tabular-nums">
                    {trend?.horizons?.[sessions]?.index_return_percent == null && (
                      <div className="flex items-center justify-between gap-2 text-xs text-slate-600">
                        <span>Chỉ số {benchmark.index_symbol || "VNINDEX"}</span>
                        <strong className="font-semibold">
                          <Num value={window.return_percent} unit="%" signed showPlus />
                        </strong>
                      </div>
                    )}
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-medium text-slate-700">Chênh lệch</span>
                      <strong className="text-base font-bold">
                        <Num value={window.difference_percentage_points} unit=" điểm %" signed showPlus />
                      </strong>
                    </div>
                    <CoverageNotice window={window} />
                  </dd>
                </div>
              );
            })}
          </dl>
        </details>
      )}

      <Section title="Khối ngoại và giá trị giao dịch">
        {latest ? (
          <>
            <div
              className={`mb-3 flex flex-wrap items-center gap-2 rounded-lg border px-3 py-2 text-sm ${
                latest.quality_status !== "validated" || latest.observation_status !== "after_close"
                  ? "border-amber-200 bg-amber-50/70 text-amber-950"
                  : "border-slate-200 bg-slate-50 text-slate-700"
              }`}
            >
              <span>
                Quan sát ngày{" "}
                <time className="font-semibold text-slate-900" dateTime={latest.trade_date}>
                  {latest.trade_date}
                </time>
              </span>
              <StatusBadge tone={latest.observation_status === "after_close" ? "info" : "warning"}>
                {observationLabels[latest.observation_status] || "Chưa rõ thời điểm trong phiên"}
              </StatusBadge>
              <StatusBadge tone={latest.quality_status === "validated" ? "success" : "warning"}>
                {qualityLabels[latest.quality_status] || "Chờ đối soát"}
              </StatusBadge>
            </div>

            <dl className="grid gap-2.5 sm:grid-cols-2 xl:grid-cols-4">
              <Item featured tone="positive" label="Khối ngoại mua">
                <Num value={latest.foreign_buy_volume} unit=" cổ phiếu" digits={0} className="text-emerald-700" />
              </Item>
              <Item featured tone="negative" label="Khối ngoại bán">
                <Num value={latest.foreign_sell_volume} unit=" cổ phiếu" digits={0} className="text-rose-700" />
              </Item>
              <Item
                featured
                tone={toneFromSign(latest.foreign_net_volume)}
                label="Khối ngoại ròng"
                badge={
                  netVolSign !== null && netVolSign !== 0 ? (
                    <span
                      className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                        netVolSign === 1 ? "bg-emerald-100 text-emerald-800" : "bg-rose-100 text-rose-800"
                      }`}
                    >
                      {netVolSign === 1 ? "Mua ròng" : "Bán ròng"}
                    </span>
                  ) : null
                }
              >
                <Num value={latest.foreign_net_volume} unit=" cổ phiếu" digits={0} signed showPlus />
              </Item>
              <Item featured tone="primary" label="Giá trị giao dịch">
                <Num value={latest.total_value_vnd} unit=" VND" digits={0} />
              </Item>
            </dl>

            {isEntradeText(latest.source_name) ? (
              latest.fetched_at && (
                <p className="mt-2 text-xs text-slate-500">
                  Lấy lúc {new Date(latest.fetched_at).toLocaleString("vi-VN", { timeZone: "Asia/Ho_Chi_Minh" })}
                </p>
              )
            ) : (
              <p className="mt-2 text-xs text-slate-500">
                Nguồn {latest.source_name || "chưa rõ"}
                {latest.fetched_at
                  ? ` · lấy lúc ${new Date(latest.fetched_at).toLocaleString("vi-VN", { timeZone: "Asia/Ho_Chi_Minh" })}`
                  : ""}
              </p>
            )}
          </>
        ) : (
          <p className="text-sm text-slate-700">Chưa có quan sát khối ngoại được lưu cho mã này.</p>
        )}

        {(latest || Object.keys(activity?.windows || {}).length > 0) && (
          <details className="mt-2.5 rounded-xl border border-slate-200 bg-slate-50/50 px-3.5">
            <summary className={summaryClass}>Chi tiết khối ngoại và đối soát</summary>
            <div className="space-y-3 pb-3.5">
              {latest && (
                <>
                  <dl className="grid gap-2.5 sm:grid-cols-3">
                    <Item featured tone="positive" label="Giá trị mua">
                      <Num value={latest.foreign_buy_value_vnd} unit=" VND" digits={0} />
                    </Item>
                    <Item featured tone="negative" label="Giá trị bán">
                      <Num value={latest.foreign_sell_value_vnd} unit=" VND" digits={0} />
                    </Item>
                    <Item featured tone={toneFromSign(latest.foreign_net_value_vnd)} label="Giá trị mua bán ròng">
                      <Num value={latest.foreign_net_value_vnd} unit=" VND" digits={0} signed showPlus />
                    </Item>
                  </dl>
                  {(latest.quality_status !== "validated" || latest.observation_status !== "after_close") && (
                    <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
                      ⚠ Số liệu tại thời điểm quan sát, chưa được xác nhận là số chốt cuối ngày.
                    </p>
                  )}
                  {latest.value_basis === "unknown" && (
                    <p className="text-xs text-slate-600">
                      Chưa rõ giá trị giao dịch có gồm giao dịch thỏa thuận.
                    </p>
                  )}
                </>
              )}

              {Object.keys(activity?.windows || {}).length > 0 && (
                <>
                  <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                    Tổng hợp đến phiên giá {data.as_of}
                  </p>
                  <dl className="grid gap-3 sm:grid-cols-3">
                    {Object.entries(activity?.windows || {}).map(([sessions, window]) => (
                      <div
                        key={sessions}
                        className={`rounded-xl border bg-white p-3 ${
                          window.status !== "complete" ? "border-amber-200" : "border-slate-200"
                        }`}
                      >
                        <dt className="text-xs font-semibold text-slate-700">
                          Cộng {sessions} phiên đã đối soát
                        </dt>
                        <dd className="mt-2 space-y-1.5 text-xs tabular-nums text-slate-700">
                          <div className="flex items-center justify-between gap-2">
                            <span>Khối lượng ròng</span>
                            <strong className="font-bold">
                              <Num value={window.foreign_net_volume} unit=" cổ phiếu" digits={0} signed showPlus />
                            </strong>
                          </div>
                          <div className="flex items-center justify-between gap-2">
                            <span>Giá trị khối ngoại ròng</span>
                            <strong className="font-bold">
                              <Num value={window.foreign_net_value_vnd} unit=" VND" digits={0} signed showPlus />
                            </strong>
                          </div>
                          <div className="flex items-center justify-between gap-2">
                            <span>Giá trị giao dịch</span>
                            <strong className="font-semibold text-slate-900">
                              <Num value={window.total_value_vnd} unit=" VND" digits={0} />
                            </strong>
                          </div>
                          <CoverageNotice window={window} />
                        </dd>
                      </div>
                    ))}
                  </dl>
                </>
              )}
            </div>
          </details>
        )}
      </Section>

      <Sources sources={data.sources} warnings={notes} />
    </div>
  );
}

export default function PriceAnalysis({ symbol }) {
  const [state, setState] = useState({ symbol });
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setState({ symbol });
    getPriceAnalysis(symbol, undefined, controller.signal)
      .then((data) => setState({ symbol, data }))
      .catch((error) => {
        if (error.name !== "AbortError") setState({ symbol, error });
      });
    return () => controller.abort();
  }, [symbol, retry]);

  // A late response for the previous ticker is never shown under the current one.
  const { data, error } = state.symbol === symbol ? state : {};
  if (error?.status === 404) return <EmptyState title="Chưa có dữ liệu giá đã lưu để phân tích" />;
  if (error) return <ErrorState message={error.message} onRetry={() => setRetry((count) => count + 1)} />;
  if (!data) return <Skeleton rows={3} />;
  return <PriceAnalysisResult data={data} />;
}
