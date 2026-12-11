// Price / volume / foreign-flow analysis. Every figure comes from the API as supplied;
// nothing financial is recomputed here. Sections and rows without real figures are omitted.
import { useEffect, useState } from "react";
import { EmptyState, ErrorState, Skeleton, StatusBadge } from "../../shared/ui/index.js";
import { getPriceAnalysis } from "./marketDataApi.js";

const observationLabels = { intraday: "Trong phiên", after_close: "Sau đóng cửa" };
const qualityLabels = { validated: "Đã đối soát", pending_reconciliation: "Chờ đối soát" };
const summaryClass = "cursor-pointer select-none py-2 text-sm font-semibold text-blue-800 hover:text-blue-950";
const isEntradeText = (value) => typeof value === "string" && /entrade/i.test(value);

function hasNumber(value) {
  return value != null && value !== "" && Number.isFinite(Number(value));
}

function numSign(value) {
  if (!hasNumber(value)) return null;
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
  return "border-slate-200 bg-slate-50/80";
}

function Num({ value, unit = "", digits = 2, signed = false, showPlus = false, className = "" }) {
  if (!hasNumber(value)) return null;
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

function Section({ title, children }) {
  return (
    <section>
      <h3 className="mb-2.5 text-base font-semibold text-slate-900">{title}</h3>
      {children}
    </section>
  );
}

const TREND_LABELS = {
  UP: ["Tăng", "success"],
  DOWN: ["Giảm", "error"],
  SIDEWAYS: ["Đi ngang/tích lũy", "info"],
  UNCLEAR: ["Chưa rõ xu hướng", "neutral"],
};
const HORIZON_NAMES = { "20": "Ngắn hạn", "60": "Trung hạn", "200": "Dài hạn" };

function vnd(value, scale) {
  if (!hasNumber(value) || !hasNumber(scale)) return null;
  return <Num value={Number(value) * Number(scale)} unit=" VND" digits={0} />;
}

function describeReturnSummary(returns, sessions) {
  const sign = numSign(returns);
  if (sign === 1) return `Giá tăng so với cách đây ${sessions} phiên`;
  if (sign === -1) return `Giá giảm so với cách đây ${sessions} phiên`;
  if (sign === 0) return `Giá không đổi so với cách đây ${sessions} phiên`;
  return null;
}

function describeVsSma(vsAverage, sessions) {
  const sign = numSign(vsAverage);
  if (sign === 1) return `Đang cao hơn giá trung bình ${sessions} phiên gần nhất`;
  if (sign === -1) return `Đang thấp hơn giá trung bình ${sessions} phiên gần nhất`;
  if (sign === 0) return `Đang ngang bằng mức giá trung bình ${sessions} phiên`;
  return null;
}

function describeSlope(slope, lookback) {
  const sign = numSign(slope);
  const span = lookback ? `${lookback} phiên gần đây` : "giai đoạn gần đây";
  if (sign === 1) return `Đường giá bình quân đang hướng lên trong ${span}`;
  if (sign === -1) return `Đường giá bình quân đang dốc xuống trong ${span}`;
  if (sign === 0) return `Đường giá bình quân đang đi ngang trong ${span}`;
  return null;
}

function describeBenchmarkContext(stockReturn, indexReturn, benchmarkName) {
  const idxSign = numSign(indexReturn);
  if (idxSign === null) return null;
  if (numSign(stockReturn) !== null) {
    const s = Number(stockReturn);
    const b = Number(indexReturn);
    if (s > b) return `Diễn biến tích cực hơn ${benchmarkName} cùng kỳ`;
    if (s < b) return `Diễn biến yếu hơn mức chung của ${benchmarkName}`;
    return `Biến động tương đương với ${benchmarkName}`;
  }
  if (idxSign === 1) return `Chỉ số ${benchmarkName} tăng trong cùng giai đoạn`;
  if (idxSign === -1) return `Chỉ số ${benchmarkName} giảm trong cùng giai đoạn`;
  return `Chỉ số ${benchmarkName} đi ngang trong cùng giai đoạn`;
}

function describeRsi(rsiValue) {
  if (!hasNumber(rsiValue)) return null;
  const n = Number(rsiValue);
  if (n >= 70) return { text: "Vùng quá mua (≥ 70)", className: "bg-amber-100 text-amber-900" };
  if (n <= 30) return { text: "Vùng quá bán (≤ 30)", className: "bg-rose-100 text-rose-800" };
  return { text: "Vùng cân bằng (30 – 70)", className: "bg-slate-100 text-slate-700" };
}

function describeVolumeRatio(ratioValue) {
  if (!hasNumber(ratioValue)) return null;
  const n = Number(ratioValue);
  if (n >= 1.25) return { text: "Thanh khoản cao hơn trung bình 60 phiên", className: "text-emerald-700" };
  if (n <= 0.75) return { text: "Thanh khoản thấp hơn trung bình 60 phiên", className: "text-amber-700" };
  return { text: "Tương đương mức bình quân 60 phiên", className: "text-slate-600" };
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
  if (!trend) return null;
  const { context = {}, source = {}, horizons = {} } = trend;
  const benchmarkName = trend.benchmark || "VNINDEX";

  const visibleHorizons = Object.entries(horizons)
    .map(([sessions, item]) => {
      const isShort = sessions === "20";
      const returns = item.return_percent ?? (isShort ? metrics?.return_20_percent : null);
      const vsAverage = item.close_vs_sma_percent ?? (isShort ? metrics?.close_vs_sma20_percent : null);
      const actions = (item.reasons || [])
        .filter((code) => code.startsWith("possible_corporate_action:"))
        .map((code) => code.split(":")[1]);
      return { sessions, item, returns, vsAverage, actions };
    })
    .filter(({ item, returns, vsAverage }) => item.label !== "INSUFFICIENT_DATA" && (hasNumber(returns) || hasNumber(vsAverage)));

  const allActionDates = [...new Set(visibleHorizons.flatMap((h) => h.actions))];
  const hasHigh52 = hasNumber(context.high_52w) && hasNumber(source.price_scale);
  const hasLow52 = hasNumber(context.low_52w) && hasNumber(source.price_scale);
  const hasRsi = hasNumber(context.rsi14);
  const hasVolRatio = hasNumber(context.volume20_vs_volume60);
  const hasContext = hasHigh52 || hasLow52 || hasRsi || hasVolRatio;

  if (!visibleHorizons.length && !hasContext) return null;

  const rsiMeta = describeRsi(context.rsi14);
  const volMeta = describeVolumeRatio(context.volume20_vs_volume60);
  const gridCols =
    visibleHorizons.length >= 3
      ? "sm:grid-cols-3"
      : visibleHorizons.length === 2
        ? "sm:grid-cols-2"
        : "sm:grid-cols-1 max-w-md";

  return (
    <Section title={`Xu hướng giá · đến phiên ${trend.as_of}`}>
      {allActionDates.length > 0 && (
        <div className="mb-3 rounded-xl border border-amber-300 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-950">
          <p className="font-semibold text-amber-900">⚠ Cảnh báo biến động giá bất thường</p>
          <p className="mt-0.5 leading-relaxed">
            Phiên <strong className="font-semibold">{allActionDates.join(", ")}</strong> biến động vượt biên độ sàn. Do dữ liệu là giá chưa điều chỉnh, mức lệch này có thể đến từ chia tách hoặc trả cổ tức cổ phiếu.
          </p>
        </div>
      )}

      {visibleHorizons.length > 0 && (
        <div className={`grid items-start gap-3 ${gridCols}`}>
          {visibleHorizons.map(({ sessions, item, returns, vsAverage }) => {
            const [label, tone] = TREND_LABELS[item.label] || TREND_LABELS.UNCLEAR;
            const primaryValue = hasNumber(returns) ? returns : vsAverage;
            const primarySign = numSign(primaryValue);
            const cardAccent =
              primarySign === 1
                ? "border-emerald-200 bg-emerald-50/20"
                : primarySign === -1
                  ? "border-rose-200 bg-rose-50/20"
                  : "border-slate-200 bg-white";
            const hasDetailRows =
              hasNumber(item.index_return_percent) ||
              hasNumber(vsAverage) ||
              hasNumber(item.slope_percent) ||
              hasNumber(item.range_percent);

            return (
              <article key={sessions} className={`min-w-0 rounded-xl border p-3.5 ${cardAccent}`}>
                <div className="mb-2 flex flex-wrap items-center justify-between gap-1.5">
                  <h4 className="text-sm font-semibold text-slate-800">
                    {HORIZON_NAMES[sessions] || "Xu hướng"} · {sessions} phiên
                  </h4>
                  <StatusBadge tone={tone}>{label}</StatusBadge>
                </div>

                <div className="rounded-lg bg-white/90 px-3 py-2.5 ring-1 ring-slate-200/70">
                  <p className="text-xs font-medium text-slate-500">
                    {hasNumber(returns) ? `Lợi suất ${sessions} phiên` : `So với trung bình ${sessions} phiên`}
                  </p>
                  <p className={`mt-0.5 text-2xl font-bold tabular-nums ${signedTextClass(primaryValue)}`}>
                    {primarySign === 1 && <span aria-hidden="true" className="mr-1 text-sm">▲</span>}
                    {primarySign === -1 && <span aria-hidden="true" className="mr-1 text-sm">▼</span>}
                    <Num value={primaryValue} unit="%" signed showPlus />
                  </p>
                  <p className="mt-1 text-xs text-slate-600">
                    {hasNumber(returns)
                      ? describeReturnSummary(returns, sessions)
                      : describeVsSma(vsAverage, sessions)}
                  </p>
                </div>

                {hasDetailRows && (
                  <details className="mt-2.5 border-t border-slate-200/80 pt-1 text-sm text-slate-700">
                    <summary className={summaryClass}>Chi tiết xu hướng</summary>
                    <div className="mt-1.5 space-y-2">
                      {hasNumber(item.index_return_percent) && (
                        <TrendMetricRow
                          label={`Thị trường chung (${benchmarkName})`}
                          hint={describeBenchmarkContext(returns, item.index_return_percent, benchmarkName)}
                        >
                          <Num value={item.index_return_percent} unit="%" signed showPlus />
                        </TrendMetricRow>
                      )}

                      {hasNumber(vsAverage) && (
                        <TrendMetricRow
                          label={`Giá so với SMA${sessions}`}
                          hint={describeVsSma(vsAverage, sessions)}
                        >
                          <Num value={vsAverage} unit="%" signed showPlus />
                        </TrendMetricRow>
                      )}

                      {hasNumber(item.slope_percent) && (
                        <TrendMetricRow
                          label={`Hướng trung bình (Độ dốc${item.lookback ? ` ${item.lookback} phiên` : ""})`}
                          hint={describeSlope(item.slope_percent, item.lookback)}
                        >
                          <Num value={item.slope_percent} unit="%" signed showPlus />
                        </TrendMetricRow>
                      )}

                      {hasNumber(item.range_percent) && (
                        <TrendMetricRow
                          label="Biên độ dao động (cao–thấp)"
                          hint="Chênh lệch giữa mức giá cao nhất và thấp nhất trong kỳ"
                        >
                          <Num value={item.range_percent} unit="%" />
                        </TrendMetricRow>
                      )}

                      {hasNumber(vsAverage) && (
                        <p className="rounded-md bg-slate-100/80 px-2.5 py-1.5 text-[11px] leading-relaxed text-slate-600">
                          SMA{sessions} là mức giá đóng cửa trung bình của {sessions} phiên gần nhất.
                        </p>
                      )}
                    </div>
                  </details>
                )}
              </article>
            );
          })}
        </div>
      )}

      {hasContext && (
        <details className="mt-3 rounded-xl border border-slate-200 bg-slate-50/60 px-3.5 text-sm text-slate-700">
          <summary className={summaryClass}>Bối cảnh xu hướng</summary>
          <div className="grid gap-2.5 pb-3 pt-1 sm:grid-cols-2">
            {hasHigh52 && (
              <div className="rounded-lg border border-emerald-200/80 bg-white px-3 py-2">
                <span className="text-xs text-slate-500">
                  Đỉnh 52 tuần{context.high_52w_date ? ` (${context.high_52w_date})` : ""}
                </span>
                <p className="mt-0.5 font-bold tabular-nums text-emerald-700">{vnd(context.high_52w, source.price_scale)}</p>
              </div>
            )}
            {hasLow52 && (
              <div className="rounded-lg border border-rose-200/80 bg-white px-3 py-2">
                <span className="text-xs text-slate-500">
                  Đáy 52 tuần{context.low_52w_date ? ` (${context.low_52w_date})` : ""}
                </span>
                <p className="mt-0.5 font-bold tabular-nums text-rose-700">{vnd(context.low_52w, source.price_scale)}</p>
              </div>
            )}
            {hasRsi && (
              <div className="rounded-lg border border-slate-200 bg-white px-3 py-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs text-slate-500">Chỉ báo sức mạnh giá (RSI14)</span>
                  {rsiMeta && <span className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${rsiMeta.className}`}>{rsiMeta.text}</span>}
                </div>
                <p className="mt-0.5 font-bold tabular-nums text-slate-900"><Num value={context.rsi14} /></p>
              </div>
            )}
            {hasVolRatio && (
              <div className="rounded-lg border border-slate-200 bg-white px-3 py-2">
                <span className="text-xs text-slate-500">Thanh khoản gần đây (Khối lượng bình quân 20/60 phiên)</span>
                <p className="mt-0.5 font-bold tabular-nums text-slate-900">
                  <Num value={context.volume20_vs_volume60} unit=" lần" />
                </p>
                {volMeta && <p className={`mt-0.5 text-[11px] ${volMeta.className}`}>{volMeta.text}</p>}
              </div>
            )}
          </div>
        </details>
      )}
      <p className="mt-2 text-xs text-slate-500">Mô tả từ dữ liệu giá đã lưu, không phải khuyến nghị.</p>
    </Section>
  );
}

export function PriceAnalysisResult({ data }) {
  if (!data || data.status === "no_data" || !data.metrics) {
    return <EmptyState title="Chưa có dữ liệu giá đã lưu để phân tích" />;
  }
  const { metrics, activity, benchmark, freshness, trend } = data;
  const latest = activity?.latest_observation;

  const ret1Sign = numSign(metrics.return_1_percent);
  const ret5Sign = numSign(metrics.return_5_percent);
  const netVolSign = numSign(latest?.foreign_net_volume);

  const hasHeadline20Fallback =
    !trend?.horizons?.["20"] && (hasNumber(metrics.return_20_percent) || hasNumber(metrics.close_vs_sma20_percent));
  const hasPriceDetailItems =
    hasHeadline20Fallback ||
    hasNumber(metrics.volume_vs_prior20) ||
    hasNumber(metrics.daily_volatility20_percent) ||
    hasNumber(metrics.average_volume_latest5) ||
    hasNumber(metrics.average_volume_prior5);

  const validBenchmarkWindows = Object.entries(benchmark?.windows || {}).filter(
    ([, w]) => w?.status === "complete" && (hasNumber(w.difference_percentage_points) || hasNumber(w.return_percent)),
  );

  const hasLatestForeign =
    latest &&
    (hasNumber(latest.foreign_buy_volume) ||
      hasNumber(latest.foreign_sell_volume) ||
      hasNumber(latest.foreign_net_volume) ||
      hasNumber(latest.total_value_vnd));

  const hasLatestForeignValues =
    latest &&
    (hasNumber(latest.foreign_buy_value_vnd) ||
      hasNumber(latest.foreign_sell_value_vnd) ||
      hasNumber(latest.foreign_net_value_vnd));

  const validActivityWindows = Object.entries(activity?.windows || {}).filter(
    ([, w]) =>
      hasNumber(w?.foreign_net_volume) || hasNumber(w?.foreign_net_value_vnd) || hasNumber(w?.total_value_vnd),
  );

  const hasForeignDetails = Boolean(hasLatestForeignValues || validActivityWindows.length > 0);

  return (
    <div className="space-y-6">
      <Section title="Giá và khối lượng">
        <div className="mb-3 flex flex-wrap items-center gap-2 text-sm text-slate-700">
          <span>
            Dữ liệu đến phiên{" "}
            <time className="font-semibold text-slate-900" dateTime={data.as_of}>
              {data.as_of}
            </time>
          </span>
          {freshness?.stale && freshness.staleness_calendar_days > 0 && (
            <StatusBadge tone="warning">
              Cách ngày hiện tại {freshness.staleness_calendar_days} ngày
            </StatusBadge>
          )}
          {metrics.is_adjusted === false && (
            <StatusBadge tone="neutral">Giá chưa điều chỉnh</StatusBadge>
          )}
        </div>

        <dl className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 xl:grid-cols-5">
          {hasNumber(metrics.close_vnd) && (
            <Item featured tone="primary" label="Giá đóng cửa">
              <Num value={metrics.close_vnd} unit=" VND" digits={0} />
            </Item>
          )}
          {hasNumber(metrics.return_1_percent) && (
            <Item featured tone={toneFromSign(metrics.return_1_percent)} label="Lợi suất 1 phiên">
              {ret1Sign === 1 && <span aria-hidden="true" className="mr-1 text-xs">▲</span>}
              {ret1Sign === -1 && <span aria-hidden="true" className="mr-1 text-xs">▼</span>}
              <Num value={metrics.return_1_percent} unit="%" signed showPlus />
            </Item>
          )}
          {hasNumber(metrics.return_5_percent) && (
            <Item featured tone={toneFromSign(metrics.return_5_percent)} label="Lợi suất 5 phiên">
              {ret5Sign === 1 && <span aria-hidden="true" className="mr-1 text-xs">▲</span>}
              {ret5Sign === -1 && <span aria-hidden="true" className="mr-1 text-xs">▼</span>}
              <Num value={metrics.return_5_percent} unit="%" signed showPlus />
            </Item>
          )}
          {hasNumber(metrics.volume) && (
            <Item featured label="Khối lượng phiên">
              <Num value={metrics.volume} unit=" cổ phiếu" digits={0} />
            </Item>
          )}
          {hasNumber(metrics.intraday_range_percent) && (
            <Item featured label="Biên độ phiên">
              <Num value={metrics.intraday_range_percent} unit="%" />
            </Item>
          )}
        </dl>

        {hasPriceDetailItems && (
          <details className="mt-2.5 rounded-xl border border-slate-200 bg-slate-50/50 px-3.5">
            <summary className={summaryClass}>Chi tiết giá và khối lượng</summary>
            <div className="pb-3">
              {data.session_count && data.first_date && (
                <p className="mb-2 text-xs text-slate-600">
                  Tổng hợp từ {data.session_count} phiên giao dịch (từ {data.first_date})
                </p>
              )}
              <dl className="grid gap-x-4 sm:grid-cols-2">
                {!trend?.horizons?.["20"] && hasNumber(metrics.return_20_percent) && (
                  <Item label="Lợi suất 20 phiên">
                    <Num value={metrics.return_20_percent} unit="%" signed showPlus />
                  </Item>
                )}
                {!trend?.horizons?.["20"] && hasNumber(metrics.close_vs_sma20_percent) && (
                  <Item label="Giá so với SMA20" note="Giá đóng cửa so với bình quân 20 phiên">
                    <Num value={metrics.close_vs_sma20_percent} unit="%" signed showPlus />
                  </Item>
                )}
                {hasNumber(metrics.volume_vs_prior20) && (
                  <Item label="So với khối lượng bình quân 20 phiên trước" note="Không gồm phiên hiện tại">
                    <Num value={metrics.volume_vs_prior20} unit=" lần" />
                  </Item>
                )}
                {hasNumber(metrics.daily_volatility20_percent) && (
                  <Item label="Biến động 20 phiên" note="Độ lệch chuẩn lợi suất ngày">
                    <Num value={metrics.daily_volatility20_percent} unit="%" />
                  </Item>
                )}
                {hasNumber(metrics.average_volume_latest5) && (
                  <Item label="Khối lượng bình quân 5 phiên gần nhất">
                    <Num value={metrics.average_volume_latest5} unit=" cổ phiếu" digits={0} />
                  </Item>
                )}
                {hasNumber(metrics.average_volume_prior5) && (
                  <Item label="Khối lượng bình quân 5 phiên trước đó">
                    <Num value={metrics.average_volume_prior5} unit=" cổ phiếu" digits={0} />
                  </Item>
                )}
              </dl>
            </div>
          </details>
        )}
      </Section>

      <TrendSection trend={trend} metrics={metrics} />

      {validBenchmarkWindows.length > 0 && (
        <details className="rounded-xl border border-slate-200 bg-white px-3.5">
          <summary className={summaryClass}>
            So sánh với {benchmark.index_symbol || "VNINDEX"} · đến phiên {data.as_of}
          </summary>
          <dl className="grid gap-3 pb-3.5 pt-1 sm:grid-cols-3">
            {validBenchmarkWindows.map(([sessions, window]) => {
              const diffSign = numSign(window.difference_percentage_points);
              return (
                <div
                  key={sessions}
                  className={`rounded-xl border p-3 ${signedCardClass(window.difference_percentage_points)}`}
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
                    {hasNumber(window.return_percent) && trend?.horizons?.[sessions]?.index_return_percent == null && (
                      <div className="flex items-center justify-between gap-2 text-xs text-slate-600">
                        <span>Chỉ số {benchmark.index_symbol || "VNINDEX"}</span>
                        <strong className="font-semibold">
                          <Num value={window.return_percent} unit="%" signed showPlus />
                        </strong>
                      </div>
                    )}
                    {hasNumber(window.difference_percentage_points) && (
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-medium text-slate-700">Chênh lệch</span>
                        <strong className="text-base font-bold">
                          <Num value={window.difference_percentage_points} unit=" điểm %" signed showPlus />
                        </strong>
                      </div>
                    )}
                  </dd>
                </div>
              );
            })}
          </dl>
        </details>
      )}

      {(hasLatestForeign || hasForeignDetails) && (
        <Section title="Khối ngoại và giá trị giao dịch">
          {hasLatestForeign && (
            <>
              <div className="mb-3 flex flex-wrap items-center gap-2 text-sm text-slate-700">
                <span>
                  Quan sát ngày{" "}
                  <time className="font-semibold text-slate-900" dateTime={latest.trade_date}>
                    {latest.trade_date}
                  </time>
                </span>
                {observationLabels[latest.observation_status] && (
                  <StatusBadge tone={latest.observation_status === "after_close" ? "info" : "warning"}>
                    {observationLabels[latest.observation_status]}
                  </StatusBadge>
                )}
                {latest.quality_status && latest.quality_status !== "validated" && (
                  <StatusBadge tone="warning">
                    {qualityLabels[latest.quality_status] || "Chờ đối soát"}
                  </StatusBadge>
                )}
              </div>

              <dl className="grid gap-2.5 sm:grid-cols-2 xl:grid-cols-4">
                {hasNumber(latest.foreign_buy_volume) && (
                  <Item featured tone="positive" label="Khối ngoại mua">
                    <Num value={latest.foreign_buy_volume} unit=" cổ phiếu" digits={0} className="text-emerald-700" />
                  </Item>
                )}
                {hasNumber(latest.foreign_sell_volume) && (
                  <Item featured tone="negative" label="Khối ngoại bán">
                    <Num value={latest.foreign_sell_volume} unit=" cổ phiếu" digits={0} className="text-rose-700" />
                  </Item>
                )}
                {hasNumber(latest.foreign_net_volume) && (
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
                )}
                {hasNumber(latest.total_value_vnd) && (
                  <Item featured tone="primary" label="Giá trị giao dịch">
                    <Num value={latest.total_value_vnd} unit=" VND" digits={0} />
                  </Item>
                )}
              </dl>

              {latest.fetched_at && (
                <p className="mt-2 text-xs text-slate-500">
                  {!isEntradeText(latest.source_name) && latest.source_name ? `Nguồn ${latest.source_name} · ` : ""}
                  Cập nhật lúc {new Date(latest.fetched_at).toLocaleString("vi-VN", { timeZone: "Asia/Ho_Chi_Minh" })}
                </p>
              )}
            </>
          )}

          {hasForeignDetails && (
            <details className="mt-2.5 rounded-xl border border-slate-200 bg-slate-50/50 px-3.5">
              <summary className={summaryClass}>Chi tiết giá trị giao dịch khối ngoại</summary>
              <div className="space-y-3 pb-3.5">
                {hasLatestForeignValues && (
                  <dl className="grid gap-2.5 sm:grid-cols-3">
                    {hasNumber(latest.foreign_buy_value_vnd) && (
                      <Item featured tone="positive" label="Giá trị mua">
                        <Num value={latest.foreign_buy_value_vnd} unit=" VND" digits={0} />
                      </Item>
                    )}
                    {hasNumber(latest.foreign_sell_value_vnd) && (
                      <Item featured tone="negative" label="Giá trị bán">
                        <Num value={latest.foreign_sell_value_vnd} unit=" VND" digits={0} />
                      </Item>
                    )}
                    {hasNumber(latest.foreign_net_value_vnd) && (
                      <Item featured tone={toneFromSign(latest.foreign_net_value_vnd)} label="Giá trị mua bán ròng">
                        <Num value={latest.foreign_net_value_vnd} unit=" VND" digits={0} signed showPlus />
                      </Item>
                    )}
                  </dl>
                )}

                {validActivityWindows.length > 0 && (
                  <>
                    <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                      Tổng hợp lũy kế đến phiên {data.as_of}
                    </p>
                    <dl className="grid gap-3 sm:grid-cols-3">
                      {validActivityWindows.map(([sessions, window]) => (
                        <div key={sessions} className="rounded-xl border border-slate-200 bg-white p-3">
                          <dt className="text-xs font-semibold text-slate-700">Lũy kế {sessions} phiên</dt>
                          <dd className="mt-2 space-y-1.5 text-xs tabular-nums text-slate-700">
                            {hasNumber(window.foreign_net_volume) && (
                              <div className="flex items-center justify-between gap-2">
                                <span>Khối lượng ròng</span>
                                <strong className="font-bold">
                                  <Num value={window.foreign_net_volume} unit=" cổ phiếu" digits={0} signed showPlus />
                                </strong>
                              </div>
                            )}
                            {hasNumber(window.foreign_net_value_vnd) && (
                              <div className="flex items-center justify-between gap-2">
                                <span>Giá trị khối ngoại ròng</span>
                                <strong className="font-bold">
                                  <Num value={window.foreign_net_value_vnd} unit=" VND" digits={0} signed showPlus />
                                </strong>
                              </div>
                            )}
                            {hasNumber(window.total_value_vnd) && (
                              <div className="flex items-center justify-between gap-2">
                                <span>Giá trị giao dịch</span>
                                <strong className="font-semibold text-slate-900">
                                  <Num value={window.total_value_vnd} unit=" VND" digits={0} />
                                </strong>
                              </div>
                            )}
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
      )}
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
