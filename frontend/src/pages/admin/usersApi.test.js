import test from "node:test";
import assert from "node:assert/strict";
import { usersRequest } from "./usersApi.js";

test("account changes send authentication, version and reason", async () => {
  const oldFetch = globalThis.fetch, oldStorage = globalThis.localStorage;
  globalThis.localStorage = { getItem: () => JSON.stringify({ token: "test-token" }) };
  const body = { is_active: false, roles: ["RESEARCHER"], expected_updated_at: "2026-11-29T00:00:00Z", reason: "Test suspension" };
  globalThis.fetch = async (url, options) => {
    assert.equal(url, "/api/v1/admin/users/test-id/access");
    assert.equal(options.headers.Authorization, "Bearer test-token");
    assert.equal(options.method, "PUT");
    assert.deepEqual(JSON.parse(options.body), body);
    return { ok: true, json: async () => ({ is_active: false }) };
  };
  try { assert.equal((await usersRequest("/test-id/access", undefined, { method: "PUT", body })).is_active, false); }
  finally { globalThis.fetch = oldFetch; globalThis.localStorage = oldStorage; }
});

test("account conflicts and last-admin refusals remain visible", async () => {
  const oldFetch = globalThis.fetch;
  try {
    globalThis.fetch = async () => ({ ok: false, status: 409, json: async () => ({ detail: "USER_ACCESS_CHANGED" }) });
    await assert.rejects(usersRequest("/id/access"), /đã thay đổi/);
    globalThis.fetch = async () => ({ ok: false, status: 409, json: async () => ({ detail: "LAST_ACTIVE_ADMIN_REQUIRED" }) });
    await assert.rejects(usersRequest("/id/access"), /ít nhất một quản trị viên/);
    globalThis.fetch = async () => ({ ok: false, status: 403, json: async () => ({}) });
    await assert.rejects(usersRequest(""), /không có quyền/);
  } finally { globalThis.fetch = oldFetch; }
});
