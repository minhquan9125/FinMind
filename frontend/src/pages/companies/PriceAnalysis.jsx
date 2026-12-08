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
const summaryClass = "cursor-pointer py-2 text-sm font-semibold text-blue-800";
const isEntradeText = (value) => typeof value === "string" && /entrade/i.test(value);
const visibleSourceName = (value) => (value && !isEntradeText(value) ? value : null);

function Num({ value, unit = "", digits = 2 }) {
  if (value == null || value === "" || !Number.isFinite(Number(value))) return <span className="font-normal text-slate-600">Chưa đủ dữ liệu</span>;
  // Display rounding only; the exact API figure stays in the tooltip.
  const exact = String(value).match(/^(-?)(\d+)(?:\.(\d+))?$/);
  const formatted = Number(value).toLocaleString("vi-VN", { maximumFractionDigits: digits });
  const tooltip = exact ? `${exact[1]}${exact[2].replace(/\B(?=(\d{3})+(?!\d))/g, ".")}${exact[3] ? "," + exact[3] : ""}` : formatted;
  return <span title={`${tooltip}${unit}`}>{formatted}{unit}</span>;
}

function Item({ label, children, note, featured = false }) {
  return (
    <div className={featured ? "min-w-0 rounded-lg border border-slate-200 bg-slate-50 p-3" : "min-w-0 border-t border-slate-200 py-2"}>
      <dt className="text-sm text-slate-700">{label}</dt>
      <dd className={`mt-1 break-words font-semibold tabular-nums text-slate-900 ${featured ? "text-lg" : "text-sm"}`}>
        {children}
        {note && <p className="mt-1 text-sm font-normal text-slate-600">{note}</p>}
      </dd>
    </div>
  );
}

function Section({ title, children }) {
  return <section><h3 className="mb-2 text-base font-semibold text-slate-900">{title}</h3>{children}</section>;
}

const TREND_LABELS = {
  UP: ["Tăng", "success"], DOWN: ["Giảm", "error"], SIDEWAYS: ["Đi ngang/tích lũy", "info"],
  UNCLEAR: ["Chưa rõ xu hướng", "neutral"], INSUFFICIENT_DATA: ["Chưa đủ dữ liệu", "neutral"],
};
const HORIZON_NAMES = { "20": "Ngắn hạn", "60": "Trung hạn", "200": "Dài hạn" };

function vnd(value, scale) {
  return <Num value={value != null && scale != null ? Number(value) * Number(scale) : null} unit=" VND" digits={0} />;
}

export function TrendSection({ trend, metrics }) {
  if (!trend) return <p className="text-sm text-slate-700">Chưa tính được xu hướng giá từ dữ liệu đã lưu.</p>;
  const { context = {}, source = {}, horizons = {} } = trend;
  return (
    <Section title={`Xu hướng giá · đến phiên ${trend.as_of}`}>
      <div className="grid items-start gap-3 sm:grid-cols-3">
        {Object.entries(horizons).map(([sessions, item]) => {
          const [label, tone] = TREND_LABELS[item.label] || TREND_LABELS.UNCLEAR;
          const actions = (item.reasons || []).filter(code => code.startsWith("possible_corporate_action:")).map(code => code.split(":")[1]);
          const isShort = sessions === "20";
          const returns = item.return_percent ?? (isShort ? metrics?.return_20_percent : null);
          const vsAverage = item.close_vs_sma_percent ?? (isShort ? metrics?.close_vs_sma20_percent : null);
          return (
            <article key={sessions} className="min-w-0 rounded-lg border border-slate-200 p-3">
              <h4 className="mb-2 text-sm font-semibold text-slate-700">{HORIZON_NAMES[sessions] || "Xu hướng"} · {sessions} phiên</h4>
              <StatusBadge tone={tone}>{label}</StatusBadge>
              <p className="mt-2 text-lg font-semibold tabular-nums text-slate-900"><Num value={returns} unit="%" /></p>
              <p className="text-sm text-slate-600">Lợi suất {sessions} phiên</p>
              {(returns != null || vsAverage != null || actions.length > 0) && <details className="mt-2 border-t border-slate-200 text-sm text-slate-700">
                <summary className={summaryClass}>Chi tiết xu hướng</summary>
                <div className="space-y-1">
                  <p>Tham chiếu {trend.benchmark} <Num value={item.index_return_percent} unit="%" /></p>
                  <p>Giá so với SMA{sessions} <Num value={vsAverage} unit="%" /></p>
                  <p>Độ dốc SMA{item.lookback ? ` qua ${item.lookback} phiên` : ""} <Num value={item.slope_percent} unit="%" /></p>
                  <p>Biên độ cao–thấp <Num value={item.range_percent} unit="%" /></p>
                  <p>SMA{sessions} là giá đóng cửa bình quân {sessions} phiên.</p>
                  {actions.length > 0 && <p className="text-amber-800">Biến động vượt biên độ sàn vào {actions.join(", ")}. Có thể liên quan đến chia tách hoặc cổ tức cổ phiếu.</p>}
                </div>
              </details>}
            </article>
          );
        })}
      </div>
      <details className="mt-2 text-sm text-slate-700">
        <summary className={summaryClass}>Bối cảnh và nguồn xu hướng</summary>
        <div className="space-y-1">
          {context.high_52w != null && <p>Đỉnh 52 tuần {vnd(context.high_52w, source.price_scale)} ({context.high_52w_date})</p>}
          {context.low_52w != null && <p>Đáy 52 tuần {vnd(context.low_52w, source.price_scale)} ({context.low_52w_date})</p>}
          {context.rsi14 != null && <p>RSI14 <Num value={context.rsi14} /></p>}
          {context.volume20_vs_volume60 != null && <p>Khối lượng bình quân 20/60 phiên <Num value={context.volume20_vs_volume60} unit=" lần" /></p>}
          {(source.name || source.approval_status) && (
            <p>
              {visibleSourceName(source.name) ? `Nguồn ${source.name} · ` : ""}
              {approvalLabels[source.approval_status] || "Chưa rõ phê duyệt"}
            </p>
          )}
        </div>
      </details>
      <p className="text-sm text-slate-600">Mô tả từ dữ liệu giá đã lưu, không phải khuyến nghị.</p>
    </Section>
  );
}

function coverage(window) {
  const matched = `${window.available_sessions}/${window.required_sessions} phiên`;
  const missing = window.missing_dates?.length ? ` · Thiếu ngày ${window.missing_dates.join(", ")}` : "";
  return window.status === "complete" ? `Đủ dữ liệu · ${matched}` : `Chưa đủ dữ liệu · ${matched}${missing}`;
}

function Sources({ sources, warnings }) {
  const groups = Object.entries({ prices: "Giá", activity: "Khối ngoại", benchmark: "Chỉ số tham chiếu" })
    .filter(([key]) => sources?.[key]?.length);
  if (!groups.length && !warnings.length) return null;
  return <details className="rounded-lg border border-slate-200 px-3 text-sm text-slate-700">
    <summary className={summaryClass}>Nguồn và lưu ý{warnings.length ? ` · ${warnings.length} lưu ý` : ""}</summary>
    <div className="space-y-3 pb-3">
      {warnings.length > 0 && <ul className="list-disc space-y-1 pl-5">{warnings.map(note => <li key={note}>{note}</li>)}</ul>}
      {groups.map(([key, label]) => <details key={key}>
        <summary className={summaryClass}>{label} · {sources[key].length} bản ghi nguồn</summary>
        <ul className="max-h-56 space-y-2 overflow-y-auto break-words">
          {sources[key].map((row, index) => {
            const isEntradeRow = isEntradeText(row.source_name) || isEntradeText(row.source_id);
            const rowSource = isEntradeRow
              ? null
              : visibleSourceName(row.source_name) || visibleSourceName(row.source_id) || "Chưa rõ nguồn";
            const payloadId = !isEntradeRow && row.payload_id && !isEntradeText(row.payload_id) ? row.payload_id : null;
            const priceId = !isEntradeRow && row.price_id && !isEntradeText(row.price_id) ? row.price_id : null;
            return (
              <li key={`${row.trade_date}-${index}`} className="border-t border-slate-200 pt-2">
                {row.trade_date}
                {rowSource && <> · {rowSource}</>}
                {" · "}
                {approvalLabels[row.approval_status] || "Chưa rõ phê duyệt"}
                {payloadId && <> · Bản ghi gốc <code className="break-all">{payloadId}</code></>}
                {priceId && <> · Bản ghi giá <code className="break-all">{priceId}</code></>}
                {Object.entries(row.field_payload_ids || {})
                  .filter(([, id]) => id && !isEntradeRow && !isEntradeText(id))
                  .map(([field, id]) => <p key={field}>{field} · <code className="break-all">{id}</code></p>)}
              </li>
            );
          })}
        </ul>
      </details>)}
    </div>
  </details>;
}

export function PriceAnalysisResult({ data }) {
  if (!data || data.status === "no_data" || !data.metrics) return <EmptyState title="Chưa có dữ liệu giá đã lưu để phân tích" />;
  const { metrics, activity, benchmark, freshness, trend } = data;
  const latest = activity?.latest_observation;
  const priceSource = data.sources?.prices?.at(-1);
  const notes = [...new Set((data.warnings || []).map(code => {
    const [name, argument] = code.split(":");
    return WARNINGS[name] || (name === "possible_corporate_action" && argument ? `Có thể có sự kiện doanh nghiệp vào ${argument}.` : code);
  }))];
  return (
    <div className="space-y-6">
      <Section title="Giá và khối lượng">
        <div className="mb-3 flex flex-wrap items-center gap-2 text-sm text-slate-700">
          <span>Dữ liệu đến phiên <time className="font-semibold text-slate-900" dateTime={data.as_of}>{data.as_of}</time></span>
          <StatusBadge tone={data.status === "ok" ? "success" : "warning"}>{data.status === "ok" ? "Đủ dữ liệu phân tích" : "Thiếu một phần dữ liệu"}</StatusBadge>
          {freshness?.stale && <StatusBadge tone="warning">{freshness.staleness_calendar_days == null ? "Dữ liệu cũ" : `Cách ngày hiện tại ${freshness.staleness_calendar_days} ngày`}</StatusBadge>}
          {priceSource && <StatusBadge tone={priceSource.approval_status === "APPROVED" ? "success" : "neutral"}>{approvalLabels[priceSource.approval_status] || "Chưa rõ phê duyệt"}</StatusBadge>}
        </div>
        <dl className="grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-5">
          <Item featured label="Giá đóng cửa"><Num value={metrics.close_vnd} unit=" VND" digits={0} /></Item>
          <Item featured label="Lợi suất 1 phiên"><Num value={metrics.return_1_percent} unit="%" /></Item>
          <Item featured label="Lợi suất 5 phiên"><Num value={metrics.return_5_percent} unit="%" /></Item>
          <Item featured label="Khối lượng phiên"><Num value={metrics.volume} unit=" cổ phiếu" digits={0} /></Item>
          <Item featured label="Biên độ phiên"><Num value={metrics.intraday_range_percent} unit="%" /></Item>
        </dl>
        <details className="mt-2">
          <summary className={summaryClass}>Chi tiết giá và khối lượng</summary>
          <p className="mb-2 text-sm text-slate-700">{data.session_count} phiên từ {data.first_date} · Ngày yêu cầu {data.requested_as_of}{metrics.is_adjusted === false && " · Giá chưa điều chỉnh"}</p>
          <dl className="grid gap-x-4 sm:grid-cols-2">
            {!trend?.horizons?.["20"] && <>
              <Item label="Lợi suất 20 phiên"><Num value={metrics.return_20_percent} unit="%" /></Item>
              <Item label="Giá so với SMA20" note="Giá đóng cửa so với bình quân 20 phiên"><Num value={metrics.close_vs_sma20_percent} unit="%" /></Item>
            </>}
            <Item label="So với khối lượng bình quân 20 phiên trước" note="Không gồm phiên hiện tại"><Num value={metrics.volume_vs_prior20} unit=" lần" /></Item>
            <Item label="Biến động 20 phiên" note="Độ lệch chuẩn lợi suất ngày, chưa quy năm"><Num value={metrics.daily_volatility20_percent} unit="%" /></Item>
            <Item label="Khối lượng bình quân 5 phiên gần nhất"><Num value={metrics.average_volume_latest5} unit=" cổ phiếu" digits={0} /></Item>
            <Item label="Khối lượng bình quân 5 phiên trước đó"><Num value={metrics.average_volume_prior5} unit=" cổ phiếu" digits={0} /></Item>
          </dl>
          <p className="text-sm text-slate-600">Biên độ phiên tính theo chênh lệch giá cao nhất và thấp nhất, chia cho giá đóng cửa phiên trước.</p>
        </details>
      </Section>

      <TrendSection trend={trend} metrics={metrics} />
      {Object.keys(benchmark?.windows || {}).length > 0 && <details>
        <summary className={summaryClass}>So sánh với {benchmark.index_symbol || "VNINDEX"} · đến phiên {data.as_of}</summary>
        <dl className="grid gap-x-4 sm:grid-cols-3">
          {Object.entries(benchmark.windows).map(([sessions, window]) => <Item key={sessions} label={`${sessions} phiên`} note={coverage(window)}>
            {trend?.horizons?.[sessions]?.index_return_percent == null && <>Chỉ số <Num value={window.return_percent} unit="%" /> · </>}
            Chênh lệch <Num value={window.difference_percentage_points} unit=" điểm %" />
          </Item>)}
        </dl>
      </details>}

      <Section title="Khối ngoại và giá trị giao dịch">
        {latest ? (
          <>
            <div className="mb-2 flex flex-wrap items-center gap-2 text-sm text-slate-700">
              <span>Quan sát ngày <time className="font-semibold text-slate-900" dateTime={latest.trade_date}>{latest.trade_date}</time></span>
              <StatusBadge tone={latest.observation_status === "after_close" ? "info" : "warning"}>{observationLabels[latest.observation_status] || "Chưa rõ thời điểm trong phiên"}</StatusBadge>
              <StatusBadge tone={latest.quality_status === "validated" ? "success" : "warning"}>{qualityLabels[latest.quality_status] || "Chưa rõ đối soát"}</StatusBadge>
            </div>
            <dl className="grid gap-x-4 sm:grid-cols-2">
              <Item label="Khối ngoại mua"><Num value={latest.foreign_buy_volume} unit=" cổ phiếu" digits={0} /></Item>
              <Item label="Khối ngoại bán"><Num value={latest.foreign_sell_volume} unit=" cổ phiếu" digits={0} /></Item>
              <Item label="Khối ngoại ròng"><Num value={latest.foreign_net_volume} unit=" cổ phiếu" digits={0} /></Item>
              <Item label="Giá trị giao dịch"><Num value={latest.total_value_vnd} unit=" VND" digits={0} /></Item>
            </dl>
            {isEntradeText(latest.source_name) ? (
              latest.fetched_at && (
                <p className="text-sm text-slate-700">
                  Lấy lúc {new Date(latest.fetched_at).toLocaleString("vi-VN", { timeZone: "Asia/Ho_Chi_Minh" })}
                </p>
              )
            ) : (
              <p className="text-sm text-slate-700">
                Nguồn {latest.source_name || "chưa rõ"}
                {latest.fetched_at ? ` · lấy lúc ${new Date(latest.fetched_at).toLocaleString("vi-VN", { timeZone: "Asia/Ho_Chi_Minh" })}` : ""}
              </p>
            )}
          </>
        ) : <p className="text-sm text-slate-700">Chưa có quan sát khối ngoại được lưu cho mã này.</p>}
        {(latest || Object.keys(activity?.windows || {}).length > 0) && <details className="mt-2">
          <summary className={summaryClass}>Chi tiết khối ngoại và đối soát</summary>
          {latest && <>
            <dl className="grid gap-x-4 sm:grid-cols-3">
              <Item label="Giá trị mua"><Num value={latest.foreign_buy_value_vnd} unit=" VND" digits={0} /></Item>
              <Item label="Giá trị bán"><Num value={latest.foreign_sell_value_vnd} unit=" VND" digits={0} /></Item>
              <Item label="Giá trị mua bán ròng"><Num value={latest.foreign_net_value_vnd} unit=" VND" digits={0} /></Item>
            </dl>
            {(latest.quality_status !== "validated" || latest.observation_status !== "after_close") && <p className="text-sm text-slate-700">Số liệu tại thời điểm quan sát, chưa được xác nhận là số chốt cuối ngày.</p>}
            {latest.value_basis === "unknown" && <p className="text-sm text-slate-700">Chưa rõ giá trị giao dịch có gồm giao dịch thỏa thuận.</p>}
          </>}
          {Object.keys(activity?.windows || {}).length > 0 && <p className="mt-2 text-sm text-slate-700">Tổng hợp đến phiên giá {data.as_of}</p>}
          <dl className="grid gap-x-4 sm:grid-cols-3">
            {Object.entries(activity?.windows || {}).map(([sessions, window]) => <Item key={sessions} label={`Cộng ${sessions} phiên đã đối soát`} note={coverage(window)}>
              Khối lượng ròng <Num value={window.foreign_net_volume} unit=" cổ phiếu" digits={0} /> ·
              Giá trị khối ngoại ròng <Num value={window.foreign_net_value_vnd} unit=" VND" digits={0} /> ·
              Giá trị giao dịch <Num value={window.total_value_vnd} unit=" VND" digits={0} />
            </Item>)}
          </dl>
        </details>}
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
      .catch((error) => { if (error.name !== "AbortError") setState({ symbol, error }); });
    return () => controller.abort();
  }, [symbol, retry]);

  // A late response for the previous ticker is never shown under the current one.
  const { data, error } = state.symbol === symbol ? state : {};
  if (error?.status === 404) return <EmptyState title="Chưa có dữ liệu giá đã lưu để phân tích" />;
  if (error) return <ErrorState message={error.message} onRetry={() => setRetry((count) => count + 1)} />;
  if (!data) return <Skeleton rows={3} />;
  return <PriceAnalysisResult data={data} />;
}
