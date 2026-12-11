import { FACTS, formatFact, verification } from "./financials.js";

function numVal(fact) {
  if (!fact || fact.value == null || !Number.isFinite(Number(fact.value))) return null;
  return Number(fact.value);
}

function FinancialTrend({ periods, metric, title, selectedPeriod, teal = false }) {
  const values = periods.map((period) => {
    const fact = period.facts?.[metric];
    const confirmedUnit =
      fact?.unit === "VND" || fact?.unit === "SOURCE_NATIVE";
    return confirmedUnit &&
      fact.value != null &&
      Number.isFinite(Number(fact.value))
      ? Number(fact.value) / 1e9
      : null;
  });
  const actual = values.filter((value) => value !== null);
  const min = Math.min(0, ...actual),
    max = Math.max(0, ...actual);
  const scale = (value) => 115 - ((value - min) / (max - min || 1)) * 100;
  const baseline = scale(0),
    width = 300 / Math.max(1, periods.length);
  return (
    <section className={`approved-financial-trend ${teal ? "teal" : ""}`}>
      <div className="flex items-center justify-between gap-2">
        <h3>{title}</h3>
        <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600">
          Đơn vị: Tỷ đồng
        </span>
      </div>
      <p>Theo kỳ báo cáo · Cột đậm là kỳ đang chọn, cột đỏ là giá trị âm</p>
      {actual.length ? (
        <svg
          viewBox="0 0 340 160"
          role="img"
          aria-label={`${title} theo ${periods.length} kỳ báo cáo, đơn vị tỷ đồng`}
        >
          <line x1="15" x2="325" y1={baseline} y2={baseline} stroke="#cbd5e1" strokeDasharray="3 2" />
          {periods.map((period, index) => {
            const value = values[index],
              x = 20 + (index + 0.5) * width;
            const isSelected = period.period === selectedPeriod;
            const isNegative = value !== null && value < 0;
            const barFill = isNegative
              ? "#e11d48"
              : teal
                ? "#0d9488"
                : "#2563eb";
            const labelFill = isNegative
              ? "#be123c"
              : isSelected
                ? "#0f172a"
                : "#64748b";
            return (
              <g key={period.period}>
                <title>
                  {period.label || period.period}:{" "}
                  {value === null
                    ? "Chưa có số liệu cùng đơn vị"
                    : formatFact(period.facts[metric], "money")}
                </title>
                {value !== null && (
                  <rect
                    x={x - Math.min(16, width * 0.3)}
                    y={Math.min(baseline, scale(value))}
                    width={Math.min(32, width * 0.6)}
                    height={Math.max(2, Math.abs(baseline - scale(value)))}
                    rx="3.5"
                    fill={barFill}
                    fillOpacity={isSelected ? 1 : 0.72}
                  />
                )}
                <text
                  x={x}
                  y={
                    value === null
                      ? 70
                      : value >= 0
                        ? Math.max(10, scale(value) - 6)
                        : Math.min(128, scale(value) + 10)
                  }
                  textAnchor="middle"
                  fontSize={isSelected ? "8.5" : "8"}
                  fontWeight={isSelected || isNegative ? "700" : "500"}
                  fill={labelFill}
                >
                  {value === null
                    ? "—"
                    : value.toLocaleString("vi-VN", {
                        maximumFractionDigits: 0,
                      })}
                </text>
                <text
                  x={x}
                  y="148"
                  textAnchor="middle"
                  fontSize="8"
                  fontWeight={isSelected ? "700" : "500"}
                  fill={isSelected ? "#1d4ed8" : "#8a97a9"}
                >
                  {period.period.replace("-YEAR", "")}
                </text>
              </g>
            );
          })}
        </svg>
      ) : (
        <p className="approved-financial-no-data">
          Chưa có số liệu cùng đơn vị để vẽ biểu đồ.
        </p>
      )}
    </section>
  );
}

export default function CompanyFinancialSummary({ company, selected }) {
  if (!selected) return null;
  const annual = selected.period.endsWith("YEAR");
  const periods = (company.periods || [])
    .filter(
      (period) =>
        period.period.endsWith("YEAR") === annual &&
        period.period <= selected.period,
    )
    .sort((a, b) => a.period.localeCompare(b.period))
    .slice(-6);
  return (
    <>
      <div className="approved-financial-kpis">
        {["revenue", "netProfit", "totalAssets", "roe"].map((key) => {
          const fact = FACTS.find((item) => item.key === key);
          const rawEntry = selected.facts?.[key];
          const numeric = numVal(rawEntry);
          const isSignedMetric = key === "netProfit" || key === "roe";
          const isNegative = numeric !== null && numeric < 0;
          const isPositive = isSignedMetric && numeric !== null && numeric > 0;
          const state = rawEntry?.status ? verification(rawEntry.status) : null;
          const accentClass = isNegative
            ? "!border-rose-200 !border-t-2 !border-t-rose-500 !bg-rose-50/40"
            : isPositive
              ? "!border-emerald-200 !border-t-2 !border-t-emerald-500 !bg-emerald-50/30"
              : "!border-blue-200 !border-t-2 !border-t-blue-500 !bg-blue-50/20";
          const valueColor = isNegative
            ? "text-rose-700"
            : isPositive
              ? "text-emerald-700"
              : "text-slate-900";
          return (
            <div className={`approved-financial-kpi ${accentClass}`} key={key}>
              <span>
                {key === "revenue"
                  ? "Doanh thu / Thu nhập hoạt động"
                  : fact.label}
              </span>
              <strong className={`tabular-nums ${valueColor}`}>
                {formatFact(rawEntry, fact.kind)}
              </strong>
              <div className="flex flex-wrap items-center justify-between gap-1">
                <small>{selected.label || selected.period}</small>
                {state && rawEntry?.status === "MISMATCH" && (
                  <span className="rounded bg-rose-100 px-1.5 py-0.5 text-[10px] font-semibold text-rose-800">
                    ⚠ Lệch BCTC
                  </span>
                )}
                {state && rawEntry?.status === "PARTIAL" && (
                  <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-medium text-amber-900">
                    Đối chiếu 1 phần
                  </span>
                )}
              </div>
            </div>
          );
        })}
      </div>
      <div className="approved-financial-trends">
        <FinancialTrend
          title="Doanh thu / Thu nhập hoạt động"
          metric="revenue"
          periods={periods}
          selectedPeriod={selected.period}
        />
        <FinancialTrend
          title="Lợi nhuận sau thuế"
          metric="netProfit"
          periods={periods}
          selectedPeriod={selected.period}
          teal
        />
      </div>
    </>
  );
}
