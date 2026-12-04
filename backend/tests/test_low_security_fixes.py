"""Regression tests for Low/Info security and consistency fixes."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import jwt
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from src import main
from src.auth.authorization import Principal, current_principal
from src.auth.service import (
    ACCESS_AUDIENCE,
    JWT_ISSUER,
    RESET_AUDIENCE,
    create_access_token,
    create_password_reset_token,
    read_access_token_claims,
    read_password_reset_token,
)
from src.person_role.metadata_repository import GraphMetadataRepository


def test_health_endpoint_strips_internal_index_ids_and_timings():
    prev_research = getattr(main.app.state, "research_warmup", None)
    try:
        main.app.state.research_warmup = {
            "status": "ready",
            "backend": "hybrid",
            "index_version_id": "3c6866e4-2219-4d59-8ce3-5ce228f78073",
            "elapsed_seconds": 71.48,
        }
        client = TestClient(main.app, raise_server_exceptions=False)
        res = client.get("/api/health")
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "ok"
        assert body["research_warmup"] == {"status": "ready"}
        assert "index_version_id" not in res.text
        assert "elapsed_seconds" not in res.text
        root = client.get("/").json()
        assert "docs" not in root
    finally:
        main.app.state.research_warmup = prev_research


def test_jwt_stamps_and_verifies_issuer_and_audience():
    settings = SimpleNamespace(
        jwt_secret_key=SecretStr("x" * 40),
        access_token_minutes=15,
    )
    uid = uuid4()
    acc = create_access_token(uid, settings, ["RESEARCHER"])
    claims = read_access_token_claims(acc, settings)
    assert claims["iss"] == JWT_ISSUER
    assert claims["aud"] == ACCESS_AUDIENCE

    # Foreign issuer or wrong audience must be rejected
    now = datetime.now(timezone.utc)
    bad_iss = jwt.encode(
        {"sub": str(uid), "type": "access", "iss": "foreign-app", "iat": now, "exp": now + timedelta(minutes=5)},
        "x" * 40,
        algorithm="HS256",
    )
    with pytest.raises(jwt.InvalidTokenError):
        read_access_token_claims(bad_iss, settings)

    bad_aud = jwt.encode(
        {"sub": str(uid), "type": "access", "aud": RESET_AUDIENCE, "iat": now, "exp": now + timedelta(minutes=5)},
        "x" * 40,
        algorithm="HS256",
    )
    with pytest.raises(jwt.InvalidTokenError):
        read_access_token_claims(bad_aud, settings)

    # Reset token carries dedicated RESET_AUDIENCE and rejects wrong audience
    rst = create_password_reset_token(uid, "$argon2id$hash", settings)
    parsed_uid, _ = read_password_reset_token(rst, settings)
    assert parsed_uid == uid

    bad_rst_aud = jwt.encode(
        {
            "sub": str(uid),
            "type": "password_reset",
            "aud": ACCESS_AUDIENCE,
            "pwd_ver": "abc",
            "iat": now,
            "exp": now + timedelta(minutes=5),
        },
        "x" * 40,
        algorithm="HS256",
    )
    with pytest.raises(jwt.InvalidTokenError):
        read_password_reset_token(bad_rst_aud, settings)


def test_live_viewers_are_isolated_per_user_and_capped_per_account():
    from src.market_data.live import LiveCoordinator

    fake_live = LiveCoordinator(
        lambda _: {"fetched_at": "2026-10-08T10:00:00+07:00", "rows": []},
        lambda _: True,
        SimpleNamespace(get_ohlcv=lambda s, l: {"symbol": s, "bars": []}),
    )
    saved = dict(main.app.dependency_overrides)
    prev_live = getattr(main.app.state, "live", None)
    main.app.state.live = fake_live
    client = TestClient(main.app)
    try:
        user_a = uuid4()
        user_b = uuid4()
        shared_vid = uuid4()

        main.app.dependency_overrides[current_principal] = lambda: Principal(user_a, frozenset({"RESEARCHER"}))
        assert client.put(f"/api/market-data/live/viewers/{shared_vid}", json={"symbol": "FPT"}).status_code == 200
        assert f"{user_a}:{shared_vid}" in fake_live._viewers

        # User B deleting the same UUID cannot unwatch User A's viewer!
        main.app.dependency_overrides[current_principal] = lambda: Principal(user_b, frozenset({"RESEARCHER"}))
        assert client.delete(f"/api/market-data/live/viewers/{shared_vid}").status_code == 200
        assert f"{user_a}:{shared_vid}" in fake_live._viewers

        # Per-user cap: 20 viewers allowed for User B, 21st returns 429
        for _ in range(20):
            r = client.put(f"/api/market-data/live/viewers/{uuid4()}", json={"symbol": "FPT"})
            assert r.status_code == 200
        r_over = client.put(f"/api/market-data/live/viewers/{uuid4()}", json={"symbol": "FPT"})
        assert r_over.status_code == 429
    finally:
        main.app.state.live = prev_live
        main.app.dependency_overrides.clear()
        main.app.dependency_overrides.update(saved)


def test_metadata_repository_rejects_disallowed_table_and_column_identifiers():
    repo = GraphMetadataRepository(object())
    with pytest.raises(ValueError, match="Disallowed metadata table"):
        asyncio.run(repo._immutable_insert("users; DROP TABLE x", ["id"], {"id": 1}))
    with pytest.raises(ValueError, match="Disallowed SQL identifier"):
        asyncio.run(repo._immutable_insert("versions", ["graph_version_id"], {"graph_version_id": 1, "bad;col": 2}))
