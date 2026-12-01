// Last successful responses of this tab, kept in memory only. A page shows them at once and is always refreshed.
import { AUTH_CHANGED_EVENT, readAuthSession } from "./authSession.js";

const MAX_ENTRIES = 80;
const entries = new Map();
const ownerKey = key => {
  const session = readAuthSession();
  return `${session?.user?.id || session?.user?.email || "anonymous"} ${key}`;
};

export const clearResponseCache = () => entries.clear();
if (typeof window !== "undefined") window.addEventListener(AUTH_CHANGED_EVENT, clearResponseCache);

/**
 * apply(value, stale) runs at once with the previous answer (stale = true) when there is one, then with the fresh
 * answer. The promise settles with the fresh request, so errors and loading flags keep their meaning.
 */
export async function staleFirst(key, load, apply) {
  let scoped;
  try { scoped = ownerKey(key); } catch { scoped = null; }
  if (scoped && entries.has(scoped)) apply(entries.get(scoped), true);
  const value = await load();
  // A response that arrives after the account changed belongs to the previous owner.
  if (scoped && scoped === ownerKey(key)) {
    entries.delete(scoped);
    entries.set(scoped, value);
    if (entries.size > MAX_ENTRIES) entries.delete(entries.keys().next().value);
  }
  apply(value, false);
  return value;
}
