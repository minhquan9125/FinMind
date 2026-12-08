"""Unit and HTTP contract tests for administrator user management, role filtering, and admin-first sorting."""
from __future__ import annotations

import asyncio
import copy
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import asyncpg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.routers import admin_users as router_module
from src.auth import admin_users as repository
from src.auth.authorization import Principal, current_principal

ROLE_PRIORITY = {
    "ADMINISTRATOR": 0,
    "DATA_ENGINEER": 1,
    "EVALUATOR": 2,
    "RESEARCHER": 3,
}

AVAILABLE_ROLES = [
    {"role_code": "ADMINISTRATOR", "description": "Quản trị viên"},
    {"role_code": "DATA_ENGINEER", "description": "Kỹ sư dữ liệu"},
    {"role_code": "EVALUATOR", "description": "Người đánh giá"},
    {"role_code": "RESEARCHER", "description": "Người dùng"},
]


class _FakeTx:
    def __init__(self, conn, readonly=False):
        self.conn = conn
        self.readonly = readonly
        self._snapshot = None
        self._audit_len = 0

    async def __aenter__(self):
        self.conn.in_readonly_tx = self.readonly
        if not self.readonly:
            self._snapshot = copy.deepcopy(self.conn.store.users)
            self._audit_len = len(self.conn.store.audit_history)
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self.conn.in_readonly_tx = False
        if exc_type is not None and not self.readonly and self._snapshot is not None:
            self.conn.store.users = self._snapshot
            del self.conn.store.audit_history[self._audit_len:]
        return False


class _FakeConn:
    def __init__(self, store: "FakeAdminStore"):
        self.store = store
        self.in_readonly_tx = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    def transaction(self, *, readonly: bool = False):
        return _FakeTx(self, readonly=readonly)

    def _filtered_users(self, pattern: str, role_code: str) -> list[dict]:
        needle = pattern.strip("%").lower()
        matched = []
        for u in self.store.users.values():
            haystack = f"{u.get('full_name') or ''} {u.get('email') or ''}".lower()
            if needle and needle not in haystack:
                continue
            roles = sorted(
                u["roles"],
                key=lambda r: (ROLE_PRIORITY.get(r, 4), r),
            )
            if role_code and role_code not in roles:
                continue
            matched.append({**u, "roles": roles})
        matched.sort(
            key=lambda u: (
                min((ROLE_PRIORITY.get(r, 4) for r in u["roles"]), default=4),
                -u["created_at"].timestamp(),
                (u["email"] or "").lower(),
                str(u["user_id"]),
            )
        )
        return matched

    async def fetchval(self, sql: str, *args):
        self.store.queries.append((sql, args))
        if "SELECT count(*) FROM public.users u" in sql:
            pattern, role_code = args
            return len(self._filtered_users(pattern, role_code))
        if "set_config('app.chat_user_id'" in sql:
            self.store.rls_user_id = args[0]
            return args[0]
        if "SELECT count(*) FROM research_chat.conversations" in sql:
            uid = args[0]
            return len(self.store.conversations_by_user.get(uid, []))
        raise AssertionError(f"Unexpected fetchval SQL: {sql}")

    async def fetch(self, sql: str, *args):
        self.store.queries.append((sql, args))
        if "FROM public.users u" in sql and "CROSS JOIN LATERAL" in sql:
            pattern, role_code, limit, offset = args
            items = self._filtered_users(pattern, role_code)[offset : offset + limit]
            return [
                {
                    k: v
                    for k, v in item.items()
                    if k != "password_hash"
                }
                for item in items
            ]
        if "WHERE u.is_active IS TRUE AND r.role_code = 'ADMINISTRATOR'" in sql:
            return [
                {"user_id": u["user_id"], "email": u["email"]}
                for u in self.store.users.values()
                if u["is_active"] and "ADMINISTRATOR" in u["roles"]
            ]
        if "NOT EXISTS" in sql and "r.role_code='ADMINISTRATOR'" in sql:
            candidates = [
                {
                    "user_id": u["user_id"],
                    "email": u["email"],
                    "full_name": u["full_name"],
                    "is_active": u["is_active"],
                    "updated_at": u["updated_at"],
                    "roles": sorted(u["roles"], key=lambda r: (ROLE_PRIORITY.get(r, 4), r)),
                }
                for u in self.store.users.values()
                if u["is_active"] and "ADMINISTRATOR" not in u["roles"]
            ]
            candidates.sort(
                key=lambda u: (
                    -self.store.users[u["user_id"]]["created_at"].timestamp(),
                    (u["email"] or "").lower(),
                    str(u["user_id"]),
                )
            )
            return candidates[:100]
        if "FROM public.roles" in sql:
            return list(AVAILABLE_ROLES)
        if "FROM research_chat.conversations" in sql:
            uid, limit, offset = args
            rows = self.store.conversations_by_user.get(uid, [])
            return rows[offset : offset + limit]
        raise AssertionError(f"Unexpected fetch SQL: {sql}")

    async def fetchrow(self, sql: str, *args):
        self.store.queries.append((sql, args))
        if "FROM public.users u WHERE u.user_id=$1" in sql:
            uid = args[0]
            user = self.store.users.get(uid)
            if not user:
                return None
            roles = sorted(user["roles"], key=lambda r: (ROLE_PRIORITY.get(r, 4), r))
            return {k: v for k, v in {**user, "roles": roles}.items() if k != "password_hash"}
        raise AssertionError(f"Unexpected fetchrow SQL: {sql}")

    async def execute(self, sql: str, *args):
        self.store.queries.append((sql, args))
        if sql == "SET LOCAL ROLE finmind_chat_runtime":
            assert self.in_readonly_tx is True
            self.store.local_role = "finmind_chat_runtime"
            return "SET"
        if "admin_ops.update_user_access" in sql:
            target, actor, is_active, roles, expected_updated_at, reason = args
            if self.store.raise_error_code is not None:
                raise asyncpg.RaiseError(self.store.raise_error_code)
            actor_user = self.store.users.get(actor)
            if not actor_user or not actor_user["is_active"] or "ADMINISTRATOR" not in actor_user["roles"]:
                raise asyncpg.RaiseError("ACTOR_NOT_ADMINISTRATOR")
            user = self.store.users.get(target)
            if user is None:
                raise asyncpg.RaiseError("USER_NOT_FOUND")
            if user["updated_at"] != expected_updated_at:
                raise asyncpg.RaiseError("USER_ACCESS_CHANGED")
            if target == actor and (not is_active or "ADMINISTRATOR" not in roles):
                raise asyncpg.RaiseError("CANNOT_REMOVE_OWN_ADMIN_ACCESS")
            if user["is_active"] and "ADMINISTRATOR" in user["roles"] and (not is_active or "ADMINISTRATOR" not in roles):
                admin_count = sum(
                    1 for u in self.store.users.values() if u["is_active"] and "ADMINISTRATOR" in u["roles"]
                )
                if admin_count <= 1:
                    raise asyncpg.RaiseError("LAST_ACTIVE_ADMIN_REQUIRED")
            user["is_active"] = is_active
            user["roles"] = list(roles)
            user["updated_at"] = user["updated_at"] + timedelta(seconds=1)
            entry = {
                "target": target,
                "actor": actor,
                "is_active": is_active,
                "roles": list(roles),
                "reason": reason,
            }
            self.store.last_audit = entry
            self.store.audit_history.append(entry)
            return "SELECT 1"
        raise AssertionError(f"Unexpected execute SQL: {sql}")


class FakeAdminStore:
    def __init__(self):
        now = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
        self.admin_old_id = UUID(int=101)
        self.admin_multi_id = UUID(int=102)
        self.engineer_id = UUID(int=103)
        self.evaluator_id = UUID(int=104)
        self.researcher_newest_id = UUID(int=105)
        self.users: dict[UUID, dict] = {
            self.researcher_newest_id: {
                "user_id": self.researcher_newest_id,
                "email": "newest.user@finmind.vn",
                "full_name": "Trần Văn Người Dùng",
                "is_active": True,
                "created_at": now + timedelta(hours=5),
                "updated_at": now + timedelta(hours=5),
                "last_login_at": now + timedelta(hours=5),
                "roles": ["RESEARCHER"],
                "trace_count": 4,
                "password_hash": "$argon2id$secret",
            },
            self.evaluator_id: {
                "user_id": self.evaluator_id,
                "email": "evaluator@finmind.vn",
                "full_name": "Lê Thị Đánh Giá",
                "is_active": True,
                "created_at": now + timedelta(hours=4),
                "updated_at": now + timedelta(hours=4),
                "last_login_at": None,
                "roles": ["EVALUATOR"],
                "trace_count": 2,
                "password_hash": "$argon2id$secret",
            },
            self.engineer_id: {
                "user_id": self.engineer_id,
                "email": "engineer@finmind.vn",
                "full_name": "Phạm Kỹ Sư Dữ Liệu",
                "is_active": True,
                "created_at": now + timedelta(hours=3),
                "updated_at": now + timedelta(hours=3),
                "last_login_at": None,
                "roles": ["DATA_ENGINEER"],
                "trace_count": 7,
                "password_hash": "$argon2id$secret",
            },
            self.admin_old_id: {
                "user_id": self.admin_old_id,
                "email": "root.admin@finmind.vn",
                "full_name": "Nguyễn Quản Trị Gốc",
                "is_active": True,
                "created_at": now,
                "updated_at": now,
                "last_login_at": now + timedelta(hours=1),
                "roles": ["ADMINISTRATOR"],
                "trace_count": 12,
                "password_hash": "$argon2id$secret",
            },
            self.admin_multi_id: {
                "user_id": self.admin_multi_id,
                "email": "lead.admin@finmind.vn",
                "full_name": "Hoàng Quản Trị Kiêm Nghiệm",
                "is_active": True,
                "created_at": now + timedelta(hours=2),
                "updated_at": now + timedelta(hours=2),
                "last_login_at": now + timedelta(hours=2),
                "roles": ["RESEARCHER", "ADMINISTRATOR"],
                "trace_count": 9,
                "password_hash": "$argon2id$secret",
            },
        }
        self.conversations_by_user: dict[UUID, list[dict]] = {
            self.researcher_newest_id: [
                {
                    "conversation_id": uuid4(),
                    "preview": "Phân tích doanh thu FPT năm 2025",
                    "saved_at": now + timedelta(hours=6),
                    "turns": 3,
                }
            ]
        }
        self.queries: list[tuple[str, tuple]] = []
        self.raise_error_code: str | None = None
        self.last_audit: dict | None = None
        self.audit_history: list[dict] = []
        self.local_role: str | None = None
        self.rls_user_id: str | None = None

    def acquire(self):
        return _FakeConn(self)


@pytest.fixture
def admin_env(monkeypatch):
    store = FakeAdminStore()
    monkeypatch.setattr(router_module, "get_pool", lambda: store)
    app = FastAPI()
    app.include_router(router_module.router)
    app.dependency_overrides[current_principal] = lambda: Principal(
        store.admin_old_id, frozenset({"ADMINISTRATOR"})
    )
    with TestClient(app) as client:
        yield client, app, store


def test_admin_users_requires_administrator_role(admin_env):
    client, app, store = admin_env
    app.dependency_overrides.clear()
    assert client.get("/api/v1/admin/users").status_code == 401

    for non_admin in ("RESEARCHER", "DATA_ENGINEER", "EVALUATOR"):
        app.dependency_overrides[current_principal] = lambda r=non_admin: Principal(
            store.researcher_newest_id, frozenset({r})
        )
        assert client.get("/api/v1/admin/users").status_code == 403


def test_list_users_places_administrators_first_and_orders_by_role_priority(admin_env):
    client, _, store = admin_env
    res = client.get("/api/v1/admin/users")
    assert res.status_code == 200
    body = res.json()

    assert body["total"] == 5
    returned_ids = [ UUID(item["user_id"]) for item in body["items"] ]
    # Even though researcher_newest_id was created 5 hours after admin_old_id,
    # both ADMINISTRATOR accounts MUST appear first (newer admin before older admin),
    # followed by DATA_ENGINEER -> EVALUATOR -> RESEARCHER.
    assert returned_ids == [
        store.admin_multi_id,
        store.admin_old_id,
        store.engineer_id,
        store.evaluator_id,
        store.researcher_newest_id,
    ]
    # Multi-role admin has ADMINISTRATOR sorted first in its roles list and never leaks password_hash
    assert body["items"][0]["roles"] == ["ADMINISTRATOR", "RESEARCHER"]
    assert all("password_hash" not in item for item in body["items"])

    # Verify SQL emitted by repository.list_users explicitly orders ADMINISTRATOR first
    select_sql = next(sql for sql, _ in store.queries if "CROSS JOIN LATERAL" in sql)
    assert "WHEN 'ADMINISTRATOR' = ANY(role_list.roles) THEN 0" in select_sql
    assert "WHEN 'DATA_ENGINEER' = ANY(role_list.roles) THEN 1" in select_sql
    assert "WHEN 'EVALUATOR' = ANY(role_list.roles) THEN 2" in select_sql
    assert "WHEN 'RESEARCHER' = ANY(role_list.roles) THEN 3" in select_sql


def test_list_users_role_filter_and_backward_compatibility(admin_env):
    client, _, store = admin_env

    # Empty role query is 100% backward-compatible with omitting role
    empty_res = client.get("/api/v1/admin/users?role=")
    assert empty_res.status_code == 200
    assert empty_res.json()["total"] == 5

    # Direct repository call without role kwarg remains backward-compatible
    direct = asyncio.run(repository.list_users(store, search="finmind.vn"))
    assert direct["total"] == 5

    # Filtering by ADMINISTRATOR returns both single-role and multi-role admins
    admins = client.get("/api/v1/admin/users?role=ADMINISTRATOR").json()
    assert admins["total"] == 2
    assert [UUID(i["user_id"]) for i in admins["items"]] == [
        store.admin_multi_id,
        store.admin_old_id,
    ]

    # Filtering by DATA_ENGINEER (case/whitespace tolerant)
    engineers = client.get("/api/v1/admin/users?role=%20data_engineer%20").json()
    assert engineers["total"] == 1
    assert UUID(engineers["items"][0]["user_id"]) == store.engineer_id

    # Filtering by EVALUATOR
    evaluators = client.get("/api/v1/admin/users?role=EVALUATOR").json()
    assert evaluators["total"] == 1
    assert UUID(evaluators["items"][0]["user_id"]) == store.evaluator_id

    # Filtering by RESEARCHER includes multi-role user who also holds ADMINISTRATOR (admin still first!)
    researchers = client.get("/api/v1/admin/users?role=RESEARCHER").json()
    assert researchers["total"] == 2
    assert [UUID(i["user_id"]) for i in researchers["items"]] == [
        store.admin_multi_id,
        store.researcher_newest_id,
    ]

    # Combining search + role + pagination
    paged = client.get("/api/v1/admin/users?role=ADMINISTRATOR&limit=1&offset=1").json()
    assert paged["total"] == 2
    assert len(paged["items"]) == 1
    assert UUID(paged["items"][0]["user_id"]) == store.admin_old_id

    # Validation: overly long role query parameter rejected with 422
    assert client.get(f"/api/v1/admin/users?role={'X' * 41}").status_code == 422


def test_get_user_and_conversations_routes(admin_env):
    client, _, store = admin_env
    missing_id = uuid4()

    assert client.get(f"/api/v1/admin/users/{missing_id}").status_code == 404
    assert client.get(f"/api/v1/admin/users/{missing_id}/conversations").status_code == 404

    detail = client.get(f"/api/v1/admin/users/{store.researcher_newest_id}")
    assert detail.status_code == 200
    assert detail.json()["email"] == "newest.user@finmind.vn"
    assert "password_hash" not in detail.json()

    convs = client.get(f"/api/v1/admin/users/{store.researcher_newest_id}/conversations?offset=0&limit=10")
    assert convs.status_code == 200
    assert convs.json()["total"] == 1
    assert store.local_role == "finmind_chat_runtime"
    assert store.rls_user_id == str(store.researcher_newest_id)


def test_change_access_validations_conflict_mappings_and_self_protection(admin_env):
    client, _, store = admin_env
    target = store.users[store.researcher_newest_id]

    # Timezone-naive expected_updated_at -> 422
    bad_tz = client.put(
        f"/api/v1/admin/users/{store.researcher_newest_id}/access",
        json={
            "is_active": True,
            "roles": ["DATA_ENGINEER"],
            "expected_updated_at": "2026-12-01T09:00:00",
            "reason": "Cập nhật vai trò",
        },
    )
    assert bad_tz.status_code == 422

    # Blank/whitespace reason -> 422
    bad_reason = client.put(
        f"/api/v1/admin/users/{store.researcher_newest_id}/access",
        json={
            "is_active": True,
            "roles": ["DATA_ENGINEER"],
            "expected_updated_at": target["updated_at"].isoformat(),
            "reason": "   ",
        },
    )
    assert bad_reason.status_code == 422

    # Valid role reassignment (e.g. from quick-select dropdown) succeeds and trims reason
    ok = client.put(
        f"/api/v1/admin/users/{store.researcher_newest_id}/access",
        json={
            "is_active": True,
            "roles": ["DATA_ENGINEER", "DATA_ENGINEER"],
            "expected_updated_at": target["updated_at"].isoformat(),
            "reason": "  Phân công sang kỹ sư dữ liệu  ",
        },
    )
    assert ok.status_code == 200
    assert ok.json()["roles"] == ["DATA_ENGINEER"]
    assert store.last_audit["reason"] == "Phân công sang kỹ sư dữ liệu"

    # Self-demotion blocked with 409 CANNOT_REMOVE_OWN_ADMIN_ACCESS
    own = store.users[store.admin_old_id]
    self_demote = client.put(
        f"/api/v1/admin/users/{store.admin_old_id}/access",
        json={
            "is_active": True,
            "roles": ["RESEARCHER"],
            "expected_updated_at": own["updated_at"].isoformat(),
            "reason": "Thử tự gỡ quyền admin",
        },
    )
    assert self_demote.status_code == 409
    assert self_demote.json()["detail"] == "CANNOT_REMOVE_OWN_ADMIN_ACCESS"

    # Error mappings: USER_NOT_FOUND -> 404, ACTOR_NOT_ADMINISTRATOR -> 403, LAST_ACTIVE_ADMIN_REQUIRED -> 409
    missing = client.put(
        f"/api/v1/admin/users/{uuid4()}/access",
        json={
            "is_active": True,
            "roles": ["RESEARCHER"],
            "expected_updated_at": own["updated_at"].isoformat(),
            "reason": "Không tồn tại",
        },
    )
    assert missing.status_code == 404
    assert missing.json()["detail"] == "USER_NOT_FOUND"

    store.raise_error_code = "ACTOR_NOT_ADMINISTRATOR"
    forbidden = client.put(
        f"/api/v1/admin/users/{store.engineer_id}/access",
        json={
            "is_active": True,
            "roles": ["EVALUATOR"],
            "expected_updated_at": store.users[store.engineer_id]["updated_at"].isoformat(),
            "reason": "Kiểm tra quyền actor",
        },
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["detail"] == "ACTOR_NOT_ADMINISTRATOR"

    store.raise_error_code = "LAST_ACTIVE_ADMIN_REQUIRED"
    conflict = client.put(
        f"/api/v1/admin/users/{store.admin_multi_id}/access",
        json={
            "is_active": False,
            "roles": ["RESEARCHER"],
            "expected_updated_at": store.users[store.admin_multi_id]["updated_at"].isoformat(),
            "reason": "Kiểm tra admin cuối cùng",
        },
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == "LAST_ACTIVE_ADMIN_REQUIRED"

    # Unexpected database RaiseError is re-raised rather than masked as 409
    store.raise_error_code = "UNEXPECTED_DB_FAILURE"
    with pytest.raises(asyncpg.RaiseError, match="UNEXPECTED_DB_FAILURE"):
        asyncio.run(
            repository.update_access(
                store,
                store.engineer_id,
                store.admin_old_id,
                is_active=True,
                roles=["EVALUATOR"],
                expected_updated_at=store.users[store.engineer_id]["updated_at"],
                reason="Lỗi bất ngờ",
            )
        )


def test_last_real_admin_requires_promoting_another_user_before_removal(admin_env):
    client, _, store = admin_env
    now = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)

    # Seed synthetic .test accounts like live DB (admin.team@finmind.test + user.team@finmind.test)
    synthetic_admin_id = UUID(int=901)
    synthetic_user_id = UUID(int=902)
    store.users[synthetic_admin_id] = {
        "user_id": synthetic_admin_id,
        "email": "admin.team.20261105@finmind.test",
        "full_name": "Seed Admin Test",
        "is_active": True,
        "created_at": now,
        "updated_at": now,
        "last_login_at": None,
        "roles": ["ADMINISTRATOR"],
        "trace_count": 0,
        "password_hash": "$argon2id$secret",
    }
    store.users[synthetic_user_id] = {
        "user_id": synthetic_user_id,
        "email": "researcher.team.20261105@finmind.test",
        "full_name": "Seed Researcher Test",
        "is_active": True,
        "created_at": now,
        "updated_at": now,
        "last_login_at": None,
        "roles": ["RESEARCHER"],
        "trace_count": 0,
        "password_hash": "$argon2id$secret",
    }

    listing = client.get("/api/v1/admin/users").json()
    # Synthetic .test admin does NOT inflate active_admin_count (still 2 real admins)
    assert listing["active_admin_count"] == 2
    candidate_emails = [c["email"] for c in listing["admin_candidates"]]
    assert "researcher.team.20261105@finmind.test" not in candidate_emails
    assert candidate_emails == [
        "newest.user@finmind.vn",
        "evaluator@finmind.vn",
        "engineer@finmind.vn",
    ]

    # Step 1: With 2 real admins, admin_old_id CAN directly demote admin_multi_id
    demote_second = client.put(
        f"/api/v1/admin/users/{store.admin_multi_id}/access",
        json={
            "is_active": True,
            "roles": ["RESEARCHER"],
            "expected_updated_at": store.users[store.admin_multi_id]["updated_at"].isoformat(),
            "reason": "Chuyển quản trị phụ về người dùng",
        },
    )
    assert demote_second.status_code == 200

    # Now ONLY 1 real active Administrator (admin_old_id) remains!
    listing_after = client.get("/api/v1/admin/users").json()
    assert listing_after["active_admin_count"] == 1

    # Direct removal of the last real Admin MUST fail with 409 LAST_ACTIVE_ADMIN_REQUIRED
    # (even if attempted by another actor such as the synthetic .test admin)
    direct_remove = client.put(
        f"/api/v1/admin/users/{store.admin_old_id}/access",
        json={
            "is_active": True,
            "roles": ["RESEARCHER"],
            "expected_updated_at": store.users[store.admin_old_id]["updated_at"].isoformat(),
            "reason": "Thử hủy admin cuối cùng trực tiếp",
        },
    )
    assert direct_remove.status_code == 409
    assert direct_remove.json()["detail"] == "LAST_ACTIVE_ADMIN_REQUIRED"

    # Reject handing over to synthetic .test user or self
    bad_synthetic = client.post(
        f"/api/v1/admin/users/{store.admin_old_id}/handover-admin",
        json={
            "replacement_user_id": str(synthetic_user_id),
            "is_active": True,
            "roles": ["RESEARCHER"],
            "expected_updated_at": store.users[store.admin_old_id]["updated_at"].isoformat(),
            "reason": "Thử bàn giao cho tài khoản test",
        },
    )
    assert bad_synthetic.status_code == 409
    assert bad_synthetic.json()["detail"] == "REPLACEMENT_ADMIN_REQUIRED"

    # Atomic rollback check: stale expected_updated_at must NOT leave replacement promoted!
    stale_ts = (store.users[store.admin_old_id]["updated_at"] - timedelta(minutes=5)).isoformat()
    stale_handover = client.post(
        f"/api/v1/admin/users/{store.admin_old_id}/handover-admin",
        json={
            "replacement_user_id": str(store.researcher_newest_id),
            "is_active": True,
            "roles": ["RESEARCHER"],
            "expected_updated_at": stale_ts,
            "reason": "Thử bàn giao với timestamp cũ",
        },
    )
    assert stale_handover.status_code == 409
    assert stale_handover.json()["detail"] == "USER_ACCESS_CHANGED"
    assert store.users[store.researcher_newest_id]["roles"] == ["RESEARCHER"]
    assert store.users[store.admin_old_id]["roles"] == ["ADMINISTRATOR"]

    # Valid handover: promotes researcher_newest_id to ADMINISTRATOR FIRST, then demotes admin_old_id!
    store.audit_history.clear()
    handover_ok = client.post(
        f"/api/v1/admin/users/{store.admin_old_id}/handover-admin",
        json={
            "replacement_user_id": str(store.researcher_newest_id),
            "is_active": True,
            "roles": ["RESEARCHER"],
            "expected_updated_at": store.users[store.admin_old_id]["updated_at"].isoformat(),
            "reason": "Bàn giao quyền quản trị cho nhân sự mới",
        },
    )
    assert handover_ok.status_code == 200
    payload = handover_ok.json()
    assert payload["replacement_admin"]["user_id"] == str(store.researcher_newest_id)
    assert payload["replacement_admin"]["roles"] == ["ADMINISTRATOR"]
    assert payload["user"]["user_id"] == str(store.admin_old_id)
    assert payload["user"]["roles"] == ["RESEARCHER"]
    assert len(store.audit_history) == 2
    assert store.audit_history[0]["target"] == store.researcher_newest_id
    assert store.audit_history[0]["roles"] == ["ADMINISTRATOR"]
    assert store.audit_history[1]["target"] == store.admin_old_id
    assert store.audit_history[1]["actor"] == store.researcher_newest_id
    assert store.audit_history[1]["roles"] == ["RESEARCHER"]


def test_list_users_route_is_backward_compatible_with_legacy_doubles_without_role_arg(admin_env, monkeypatch):
    client, _, _ = admin_env
    seen = {}

    async def legacy_list_users(pool, *, search="", offset=0, limit=20):
        seen["args"] = (search, offset, limit)
        return {"items": [], "total": 1, "offset": offset, "limit": limit, "available_roles": []}

    monkeypatch.setattr(router_module.repository, "list_users", legacy_list_users)
    res = client.get("/api/v1/admin/users?search=researcher")
    assert res.status_code == 200
    assert res.json()["total"] == 1
    assert seen["args"] == ("researcher", 0, 20)
