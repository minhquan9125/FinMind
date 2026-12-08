import { useEffect, useMemo, useRef, useState } from "react";
import { AreaSeries, CandlestickSeries, createChart, HistogramSeries } from "lightweight-charts";
import { Button, EmptyState } from "../../shared/ui/index.js";
import useDialogFocus from "../../shared/ui/useDialogFocus.js";
import { formatChartPrice, priceUnitLabel } from "./priceFormat.js";
import "./priceHistory.css";

const integer = new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 0 });

function formatVolume(value) {
  return value == null || value === "" || !Number.isFinite(Number(value)) ? "—" : integer.format(Number(value));
}

function volumePoint(bar) {
  if (bar.volume == null) return { time: bar.time };
  return { time: bar.time, value: bar.volume, color: bar.close >= bar.open ? "rgba(13,148,136,.65)" : "rgba(225,29,72,.60)" };
}

const statusLabels = {
  open: "Phiên đang mở",
  closed: "Phiên đã chốt",
  pending_reconciliation: "Chờ đối soát",
};

function validBar(bar) {
  if ([bar.open, bar.high, bar.low, bar.close].some((value) => value === null || value === undefined || value === "")) return false;
  const values = [bar.open, bar.high, bar.low, bar.close].map(Number);
  return values.every(Number.isFinite) && values[1] >= Math.max(values[0], values[3])
    && values[2] <= Math.min(values[0], values[3]);
}

function sameBar(first, second) {
  if (!first || !second) return false;
  return first.time === second.time && first.open === second.open && first.high === second.high
    && first.low === second.low && first.close === second.close && first.volume === second.volume;
}

export default function PriceHistory({ data, variant = "candles", compact = false, embedded = false }) {
  const containerRef = useRef(null);
  const panelRef = useRef(null);
  const volumeLabelRef = useRef(null);
  const chartRef = useRef(null);
  const candlesRef = useRef(null);
  const volumesRef = useRef(null);
  const shownRef = useRef([]);
  const barsRef = useRef([]);
  const [selectedDate, setSelectedDate] = useState(null);
  const [newerAvailable, setNewerAvailable] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const bars = useMemo(() => (data?.bars || []).filter(validBar), [data]);
  const hasBars = bars.length > 0;
  const selected = bars.find((bar) => bar.date === selectedDate) || bars.at(-1);
  const latest = bars.at(-1);
  const unit = data?.price_unit;
  const priceUnit = priceUnitLabel(unit);
  useDialogFocus(expanded && hasBars, panelRef, panelRef, () => setExpanded(false));

  useEffect(() => {
    if (!hasBars || !containerRef.current) return;
    const container = containerRef.current;
    const chart = createChart(container, {
      width: container.clientWidth,
      height: container.clientHeight,
      layout: {
        background: { color: "#ffffff" }, textColor: "#475569", attributionLogo: false,
        fontFamily: "Inter, Segoe UI, sans-serif", fontSize: 12,
        panes: { separatorColor: "#CBD5E1", separatorHoverColor: "#CBD5E1", enableResize: false },
      },
      localization: { locale: "vi-VN" },
      grid: { vertLines: { color: "#f1f5f9" }, horzLines: { color: "#e2e8f0" } },
      timeScale: { borderColor: "#cbd5e1", timeVisible: false, rightOffset: 2 },
      rightPriceScale: { borderColor: "#cbd5e1" },
      crosshair: { mode: 0 },
      handleScroll: { mouseWheel: false, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
      handleScale: { mouseWheel: !embedded, pinch: true, axisPressedMouseMove: true },
    });
    const priceFormat = {
      type: "custom", minMove: unit === "thousand_vnd" ? 0.001 : unit === "VND" ? 1 : 0.01,
      formatter: value => formatChartPrice(value, unit),
    };
    const candles = variant === "area" ? chart.addSeries(AreaSeries, {
      priceFormat,
      lineColor: "#2868f6", topColor: "rgba(40,104,246,.14)", bottomColor: "rgba(40,104,246,0)", lineWidth: 2,
      priceLineVisible: false,
    }) : chart.addSeries(CandlestickSeries, {
      priceFormat, upColor: "#0d9488", downColor: "#f43f5e", borderVisible: false,
      wickUpColor: "#0d9488", wickDownColor: "#f43f5e",
    });
    candles.priceScale().applyOptions({ scaleMargins: { top: 0.17, bottom: 0.08 } });
    const volumes = chart.addSeries(HistogramSeries, {
      priceScaleId: "right", priceFormat: { type: "custom", minMove: 1, formatter: formatVolume },
      priceLineVisible: false, lastValueVisible: false,
    }, 1);
    volumes.priceScale().applyOptions({ scaleMargins: { top: 0.32, bottom: 0 } });
    const [pricePane, volumePane] = chart.panes();
    pricePane.setStretchFactor(2.7);
    volumePane.setStretchFactor(1);
    const selectBar = (point) => {
      if (!point.time) return;
      const date = typeof point.time === "string" ? point.time : `${point.time.year}-${String(point.time.month).padStart(2, "0")}-${String(point.time.day).padStart(2, "0")}`;
      if (barsRef.current.some((bar) => bar.date === date)) setSelectedDate(date);
    };
    chart.subscribeCrosshairMove(selectBar);
    chart.subscribeClick(selectBar);
    function positionVolumeLabel() {
      const pane = volumePane.getHTMLElement();
      if (pane && volumeLabelRef.current) {
        const top = pane.getBoundingClientRect().top - container.getBoundingClientRect().top;
        volumeLabelRef.current.style.top = `${top + 4}px`;
        volumeLabelRef.current.style.visibility = "visible";
      }
    }
    const labelResize = new ResizeObserver(positionVolumeLabel);
    const resize = new ResizeObserver(() => chart.resize(container.clientWidth, container.clientHeight));
    resize.observe(container);
    const frame = requestAnimationFrame(() => {
      const pane = pricePane.getHTMLElement();
      if (pane) labelResize.observe(pane);
      positionVolumeLabel();
    });
    chartRef.current = chart;
    candlesRef.current = candles;
    volumesRef.current = volumes;
    return () => {
      resize.disconnect();
      labelResize.disconnect();
      cancelAnimationFrame(frame);
      chart.unsubscribeCrosshairMove(selectBar);
      chart.unsubscribeClick(selectBar);
      chart.remove();
      chartRef.current = null;
      candlesRef.current = null;
      volumesRef.current = null;
      shownRef.current = [];
    };
  }, [hasBars, variant, embedded, unit]);

  useEffect(() => {
    if (!chartRef.current || !hasBars) return;
    barsRef.current = bars;
    const next = bars.map((bar) => ({
      time: bar.date, open: Number(bar.open), high: Number(bar.high),
      low: Number(bar.low), close: Number(bar.close),
      volume: bar.volume == null || bar.volume === "" || !Number.isFinite(Number(bar.volume)) ? null : Number(bar.volume),
    }));
    const old = shownRef.current;
    if (old.length === next.length && old.every((bar, index) => sameBar(bar, next[index]))) return;

    const scale = chartRef.current.timeScale();
    const visible = scale.getVisibleLogicalRange();
    const atLatest = !visible || visible.to >= old.length - 0.6;
    const prefixSame = old.length > 0 && old.slice(0, -1).every((bar, index) => sameBar(bar, next[index]));
    const append = next.length === old.length + 1 && old.every((bar, index) => sameBar(bar, next[index]));
    const updateLast = next.length === old.length && prefixSame && old.at(-1)?.time === next.at(-1)?.time;

    if (append || updateLast) {
      const last = next.at(-1);
      candlesRef.current.update(variant === "area" ? { time: last.time, value: last.close } : last);
      volumesRef.current.update(volumePoint(last));
    } else {
      candlesRef.current.setData(variant === "area" ? next.map(bar => ({ time: bar.time, value: bar.close })) : next);
      volumesRef.current.setData(next.map(volumePoint));
    }
    shownRef.current = next;
    if (!old.length) {
      scale.setVisibleLogicalRange({ from: Math.max(0, next.length - 30) - 0.5, to: next.length - 0.5 });
    } else if (atLatest) {
      scale.scrollToRealTime();
      setNewerAvailable(false);
    } else {
      if (visible) scale.setVisibleLogicalRange(visible);
      if (!sameBar(old.at(-1), next.at(-1))) setNewerAvailable(true);
    }
  }, [bars, hasBars, variant, embedded, unit]);

  function showRange(count) {
    const scale = chartRef.current?.timeScale();
    if (!scale) return;
    if (count === "all") scale.fitContent();
    else scale.setVisibleLogicalRange({ from: Math.max(0, bars.length - count) - 0.5, to: bars.length - 0.5 });
    setNewerAvailable(false);
  }

  function zoom(factor) {
    const scale = chartRef.current?.timeScale();
    const visible = scale?.getVisibleLogicalRange();
    if (!visible) return;
    const center = (visible.from + visible.to) / 2;
    const half = Math.max(2, ((visible.to - visible.from) * factor) / 2);
    scale.setVisibleLogicalRange({ from: center - half, to: center + half });
  }

  function goToLatest() {
    chartRef.current?.timeScale().scrollToRealTime();
    setNewerAvailable(false);
    setSelectedDate(null);
  }

  if (!data?.bars?.length) return <EmptyState title="Chưa có dữ liệu giá đã lưu cho mã này" />;
  if (!hasBars) return <EmptyState title="Chưa có nến OHLC hợp lệ để vẽ biểu đồ" />;

  const price = value => formatChartPrice(value, unit);
  const rawSource = latest.source || data.source;
  const sourceLabel = rawSource && !/entrade/i.test(String(rawSource)) ? String(rawSource) : null;
  const controlClass = "min-h-9 px-2.5 py-1 text-xs";
  return (
    <div className={`price-history ${compact ? "price-history--compact" : ""}`}>
      {!embedded && <p className="text-sm text-slate-700">
        Dữ liệu đến <time dateTime={latest.date} className="font-semibold">{latest.date}</time> · {statusLabels[latest.status] || "Trạng thái chưa rõ"} · {bars.length} phiên{sourceLabel ? ` · Nguồn: ${sourceLabel}` : ""}
      </p>}
      {!compact && <div className="grid gap-3 sm:grid-cols-2">
        <div className="rounded-lg border border-slate-200 bg-slate-50 p-3"><p className="text-sm text-slate-700">Giá đóng cửa gần nhất</p><strong className="text-lg">{price(latest.close)} {priceUnit}</strong></div>
        <div className="rounded-lg border border-slate-200 bg-slate-50 p-3"><p className="text-sm text-slate-700">Khối lượng ghi nhận</p><strong className="text-lg">{formatVolume(latest.volume)} cổ phiếu</strong></div>
      </div>
      }
      {expanded && <div className="fixed inset-0 z-40 bg-slate-900/60" onClick={() => setExpanded(false)} aria-hidden="true" />}
      <div ref={panelRef} role={expanded ? "dialog" : undefined} aria-modal={expanded || undefined}
        aria-label={expanded ? `Biểu đồ mở rộng ${data.symbol}` : undefined} tabIndex={expanded ? -1 : undefined}
        className={expanded ? "fixed inset-3 z-50 flex flex-col overflow-y-auto rounded-xl border border-slate-200 bg-white p-4 shadow-xl sm:inset-8" : "price-history-panel"}>
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap gap-2">
            <Button variant="secondary" onClick={() => showRange(30)} className={controlClass}>30 phiên</Button>
            <Button variant="secondary" onClick={() => showRange(90)} className={controlClass}>90 phiên</Button>
            <Button variant="secondary" onClick={() => showRange("all")} className={controlClass}>Tất cả</Button>
            <Button variant="secondary" onClick={() => zoom(0.75)} className={controlClass} aria-label="Phóng to biểu đồ">＋</Button>
            <Button variant="secondary" onClick={() => zoom(1.3)} className={controlClass} aria-label="Thu nhỏ biểu đồ">−</Button>
          </div>
          <div className="flex gap-2">
            <Button variant="secondary" onClick={goToLatest} className={controlClass}>{newerAvailable ? "Có dữ liệu mới · Về mới nhất" : "Về mới nhất"}</Button>
            <Button variant="secondary" onClick={() => setExpanded((value) => !value)} className={controlClass}>{expanded ? "Thu gọn" : "Mở rộng"}</Button>
          </div>
        </div>
        <div className={`price-history-plot ${expanded ? "price-history-plot--expanded" : ""}`} role="group" aria-label={`Biểu đồ giá và khối lượng ${data.symbol}`}>
          <div ref={containerRef} className="h-full w-full" />
          <span className="price-history-pane-label">Giá · {priceUnit || "chưa rõ đơn vị"}</span>
          <span ref={volumeLabelRef} className="price-history-pane-label price-history-pane-label--volume">Khối lượng · cổ phiếu</span>
        </div>
        <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-sm text-slate-700">
          <strong>Phiên {selected.date}</strong><span>{statusLabels[selected.status] || "Trạng thái chưa rõ"}</span>
          <span>Mở: {price(selected.open)}</span><span>Cao: {price(selected.high)}</span><span>Thấp: {price(selected.low)}</span><span>Đóng: {price(selected.close)} {priceUnit}</span><span>Khối lượng: {formatVolume(selected.volume)} cổ phiếu</span>
        </div>
        <p className="mt-1 text-xs text-slate-600">{!embedded && "Cuộn chuột để thu phóng, kéo ngang để xem lịch sử · "}TradingView Lightweight Charts™ · © 2025 <a href="https://www.tradingview.com/" target="_blank" rel="noopener noreferrer" className="underline">TradingView, Inc.</a></p>
      </div>
    </div>
  );
}
