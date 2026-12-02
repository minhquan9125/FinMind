'use strict';
// JSON-lines bridge. Dated candles are authoritative; quote receipt time is not a trade date.
const readline = require('node:readline');
const { createClient } = require('vnstock-js');
const vn = createClient({ timeout: 12000, retries: 0 });
const allowed = new Set(['VCB','BID','CTG','MBB','TCB','FPT','CMG','ELC','ITD','ICT']);
const exchanges = Object.fromEntries([...allowed].map(s => [s, 'HOSE']));
const indices = { VNINDEX: 'VNINDEX', VN30: 'VN30', HNXINDEX: 'HNXINDEX', UPCOMINDEX: 'HNXUPCOMINDEX' };
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
function validBar(b) {
  return /^\d{4}-\d{2}-\d{2}$/.test(b.time) &&
    ['open','high','low','close'].every(k => Number.isFinite(b[k]) && b[k] > 0) &&
    Number.isSafeInteger(b.volume) && b.volume >= 0 &&
    b.low <= Math.min(b.open,b.close) && b.high >= Math.max(b.open,b.close);
}
async function history(symbol, days = 180, index = false) {
  if ((!index && !allowed.has(symbol)) || (index && !indices[symbol])) throw Error('Outside project universe');
  if (!Number.isInteger(days) || days < 1 || days > 400) throw Error('Invalid history window');
  const from = new Date(Date.now() - days * 86400000).toISOString().slice(0,10);
  const rows = await (index ? vn.index(indices[symbol]) : vn.stock(symbol)).history({ from, interval: '1d' });
  if (!rows.length || rows.some(b => !validBar(b))) throw Error('Invalid dated source candles');
  return rows;
}
async function handle(request) {
  if (['stock_history','index_history'].includes(request.action)) {
    const index = request.action === 'index_history';
    const rows = await history(request.symbol, request.days ?? 180, index);
    return { fetched_at: new Date().toISOString(), source: 'vnstock_js_vci',
      price_unit: index ? 'points' : 'thousand_vnd', rows: rows.map(b => ({ ...b,
        ...Object.fromEntries(['open','high','low','close'].map(k => [k,String(b[k] / (index ? 1 : 1000))])) })) };
  }
  const symbols = request.symbols;
  if (!Array.isArray(symbols) || !symbols.length || symbols.length > 10 ||
      new Set(symbols).size !== symbols.length || symbols.some(s => !allowed.has(s))) throw Error('Invalid project symbols');
  const rows = [];
  for (const symbol of symbols) {
    try {
      const bars = await history(symbol, 7);
      const b = bars.at(-1);
      rows.push({ symbol, exchange: exchanges[symbol], source: 'vnstock_js_vci',
        TD: b.time.slice(8,10)+'/'+b.time.slice(5,7)+'/'+b.time.slice(0,4),
        ...Object.fromEntries(['open','high','low','close'].map(k => [k+'_price',String(b[k])])),
        volume_accumulated: b.volume });
    } catch (e) { console.error(symbol + ': ' + e.message); }
    await sleep(250);
  }
  if (!rows.length) throw Error('No valid dated candles');
  return { fetched_at: new Date().toISOString(), source: 'vnstock_js_vci', mode: 'poll', rows };
}
async function main() {
  const input = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
  for await (const line of input) {
    try {
      if (line.length > 4096) throw Error('Request too large');
      console.log(JSON.stringify(await handle(JSON.parse(line))));
    } catch (e) { console.log(JSON.stringify({ error: e.message })); }
  }
}
if (require.main === module) main().catch(e => { console.error(e.message); process.exitCode=1; });
module.exports = { handle, validBar };
