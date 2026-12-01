export function normalizeSearch(value) {
  return value.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/đ/g, "d").trim();
}

// Brand names people type that the registered company name does not contain.
const BRANDS = { VCB: "Vietcombank", BID: "BIDV", CTG: "VietinBank", MBB: "MB Bank MBBank", TCB: "Techcombank",
  CMG: "CMC", ELC: "Elcom", ITD: "Innovative Technology", ICT: "CTIN" };

export function companyPlaceholder(value) {
  const id = value.trim().toUpperCase();
  return /^[A-Z]{3}$/.test(id) ? {
    id, name: `Cổ phiếu ${id}`, sector: "Chưa có hồ sơ", exchange: null,
    periods: [], reports: [], sources: [],
  } : null;
}

export function searchCompanies(catalog, query) {
  const text = normalizeSearch(query);
  const matches = catalog.filter((item) => normalizeSearch(`${item.id} ${item.name} ${item.sector} ${BRANDS[item.id] || ""}`).includes(text));
  const candidate = companyPlaceholder(query);
  if (candidate && !matches.some((item) => item.id === candidate.id)) matches.unshift(candidate);
  return matches;
}
