const openedKey = (userId) => `finmind_revealed_companies:${userId}`;
const normalizeTicker = (ticker) => typeof ticker === "string" ? ticker.trim().toUpperCase() : "";

export function visibleCompanies(catalog, revealed, followed) {
  const visibleTickers = new Set([...revealed, ...followed].map(normalizeTicker));
  return catalog.filter(({ id, latestPeriod }) => latestPeriod != null || visibleTickers.has(normalizeTicker(id)));
}

export function getRevealed(userId) {
  if (!userId) return [];
  try {
    const tickers = JSON.parse(localStorage.getItem(openedKey(userId)));
    return Array.isArray(tickers) ? [...new Set(tickers.map(normalizeTicker).filter(Boolean))] : [];
  } catch {
    return [];
  }
}

export function addRevealed(userId, ticker) {
  const id = normalizeTicker(ticker);
  if (!userId || !id) return;
  try {
    const tickers = getRevealed(userId);
    if (!tickers.includes(id)) localStorage.setItem(openedKey(userId), JSON.stringify([...tickers, id]));
  } catch {
    // The current page is still usable when storage is unavailable.
  }
}

const recentKey = userId => `finmind_recent_companies:${userId}`;
const recentLimit = 5;

function recentCompany(rawTicker, name) {
  const ticker = normalizeTicker(rawTicker);
  if (!/^[A-Z0-9][A-Z0-9.-]*$/.test(ticker)) return null;
  return { ticker, name: (typeof name === 'string' && name.trim()) || ticker };
}

export function getRecentCompanies(userId) {
  if (!userId) return [];
  try {
    const rows = JSON.parse(localStorage.getItem(recentKey(userId)));
    if (!Array.isArray(rows)) return [];
    const companies = new Map();
    for (const row of rows) {
      const company = recentCompany(row?.ticker, row?.name);
      if (company && !companies.has(company.ticker)) companies.set(company.ticker, company);
      if (companies.size === recentLimit) break;
    }
    return [...companies.values()];
  } catch {
    return [];
  }
}

export function recordCompanyVisit(userId, detail) {
  const company = recentCompany(detail?.id, detail?.name);
  if (!userId || !company) return;
  try {
    const previous = getRecentCompanies(userId).filter(item => item.ticker !== company.ticker);
    localStorage.setItem(recentKey(userId), JSON.stringify([company, ...previous].slice(0, recentLimit)));
  } catch {
    // Opening a company still works when storage is unavailable.
  }
}
