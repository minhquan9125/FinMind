const decimal = new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 2 });
const index = new Intl.NumberFormat("vi-VN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const integer = new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 0 });

export function priceUnitLabel(unit) {
  if (unit === "points") return "điểm";
  if (unit === "thousand_vnd" || unit === "VND") return "VND";
  return null;
}

export function formatChartPrice(value, unit) {
  if (value == null || value === "" || !Number.isFinite(Number(value))) return "—";
  if (unit === "thousand_vnd") return integer.format(Number(value) * 1000);
  if (unit === "VND") return integer.format(Number(value));
  return (unit === "points" ? index : decimal).format(Number(value));
}
