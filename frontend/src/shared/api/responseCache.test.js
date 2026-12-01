import test from "node:test";
import assert from "node:assert/strict";
import { clearResponseCache, staleFirst } from "./responseCache.js";

const as = id => { globalThis.localStorage = { getItem: () => JSON.stringify({ token: "t", user: { id }, expiresAtTimestamp: Date.now() + 60000 }) }; };

test("the second visit shows the previous answer first and then the fresh one", async () => {
  clearResponseCache(); as("a");
  const seen = [];
  const apply = (value, stale) => seen.push([value, stale]);
  await staleFirst("k", async () => 1, apply);
  await staleFirst("k", async () => 2, apply);
  assert.deepEqual(seen, [[1, false], [1, true], [2, false]]);
});

test("another account never sees the previous owner's answer", async () => {
  clearResponseCache(); as("a");
  await staleFirst("k", async () => "private", () => {});
  as("b");
  const seen = [];
  await staleFirst("k", async () => "b", (value, stale) => seen.push([value, stale]));
  assert.deepEqual(seen, [["b", false]]);
});

test("a response for a signed-out owner is not stored for the next one", async () => {
  clearResponseCache(); as("a");
  await staleFirst("k", async () => { as("b"); return "late"; }, () => {});
  const seen = [];
  await staleFirst("k", async () => "b", (value, stale) => seen.push([value, stale]));
  assert.deepEqual(seen, [["b", false]]);
});

test("a failed refresh keeps the shown answer and still reports the error", async () => {
  clearResponseCache(); as("a");
  await staleFirst("k", async () => 1, () => {});
  const seen = [];
  await assert.rejects(staleFirst("k", async () => { throw new Error("down"); }, value => seen.push(value)), /down/);
  assert.deepEqual(seen, [1]);
});
