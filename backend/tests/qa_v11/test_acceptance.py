"""Review v11 acceptance checks using the application ASGI routes and disposable fakes."""
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import asyncpg
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from src.api.routers import auth, documents, research_chat
from src.auth import authorization, revocation
from src.auth.rate_limiter import auth_endpoint_limiter
from src.auth.service import create_access_token, read_access_token_claims
from src.core.config import get_settings
from src.main import app
from src.retrieval_orchestration.chat_types import ChatError
from src.retrieval_orchestration.live_research import LiveResearchService, analyze_live


@pytest.fixture
def accounts(monkeypatch):
    users, sessions = {}, {}
    auth.login_limiter.reset()
    auth_endpoint_limiter.reset()
    revocation.reset()
    monkeypatch.setattr(auth, "get_pool", object)
    monkeypatch.setattr(authorization, "get_pool", object)

    async def create_user(pool, email, full_name, password_hash, default_role_code):
        if email in users:
            raise asyncpg.UniqueViolationError()
        user = {
            "user_id": uuid4(), "email": email, "full_name": full_name, "is_active": True,
            "roles": [default_role_code], "password_hash": password_hash,
            "created_at": datetime.now(timezone.utc),
        }
        users[email] = user
        return user

    async def find_email(pool, email):
        return users.get(email)

    async def find_user(pool, user_id):
        return next((user for user in users.values() if user["user_id"] == user_id), None)

    async def roles(pool, user_id):
        return (await find_user(pool, user_id))["roles"]

    async def create_session(pool, user_id, token_hash, refresh_days):
        session_id = uuid4()
        sessions[token_hash] = {"user_id": user_id, "session_id": session_id}
        return session_id

    async def revoke_session(pool, token_hash):
        row = sessions.pop(token_hash, None)
        return row["session_id"] if row else None

    async def revoke_session_by_id(pool, session_id):
        hashes = [key for key, row in sessions.items() if row["session_id"] == session_id]
        for key in hashes:
            sessions.pop(key)
        return bool(hashes)

    async def is_session_active(pool, session_id):
        return any(row["session_id"] == session_id for row in sessions.values())

    async def rotate_session(pool, old_hash, new_hash, refresh_days):
        row = sessions.pop(old_hash, None)
        if row is None:
            return None
        sessions[new_hash] = row
        return {**await find_user(pool, row["user_id"]), "session_id": row["session_id"]}

    async def record_login(pool, user_id):
        assert await find_user(pool, user_id) is not None

    async def replace_password(pool, user_id, current_hash, new_hash):
        user = await find_user(pool, user_id)
        if user is None or user['password_hash'] != current_hash:
            return False
        user['password_hash'] = new_hash
        for key in [key for key, row in sessions.items() if row["user_id"] == user_id]:
            sessions.pop(key)
        return True

    methods = {
        "create_user": create_user, "find_user_by_email": find_email, "find_user_by_id": find_user,
        "get_user_roles": roles, "create_session": create_session, "revoke_session": revoke_session,
        "revoke_session_by_id": revoke_session_by_id, "is_session_active": is_session_active,
        "rotate_session": rotate_session, "record_login": record_login,
        "replace_password_if_current": replace_password,
    }
    for name, method in methods.items():
        monkeypatch.setattr(auth.repository, name, method)
    yield TestClient(app), users, sessions
    auth.login_limiter.reset()
    auth_endpoint_limiter.reset()
    revocation.reset()


def registration(email="qa-a@example.com", name="An", password="Aa1!xyzz"):
    return {
        "email": email, "full_name": name, "password": password,
        "confirm_password": password, "accept_terms": True,
    }


def login(client, payload):
    return client.post("/api/v1/auth/login", json={key: payload[key] for key in ("email", "password")})


def test_missing_registration_fields(accounts):
    client, users, sessions = accounts
    for field in ("email", "password"):
        payload = registration()
        payload[field] = ""
        response = client.post("/api/v1/auth/register", json=payload)
        assert response.status_code == 422
        assert any(item["loc"][-1] == field for item in response.json()["detail"])
    assert not users and not sessions


def test_duplicate_email_keeps_original_account(accounts):
    client, users, _ = accounts
    original = registration()
    response = client.post("/api/v1/auth/register", json=original)
    assert response.status_code == 201
    original_id = response.json()["data"]["user_id"]
    response = client.post("/api/v1/auth/register", json=registration(name="Other", password="Other!234"))
    assert response.status_code == 409
    assert len(users) == 1
    response = login(client, original)
    assert response.status_code == 200
    assert response.json()["data"]["user"]["user_id"] == original_id
    assert response.json()["data"]["user"]["roles"] == ["RESEARCHER"]


def test_refresh_unknown_session_returns_no_tokens(accounts):
    client, _, sessions = accounts
    response = client.post("/api/v1/auth/refresh", json={"refresh_token": "fixture-unregistered-refresh-token-1234"})
    assert response.status_code == 401
    assert not {"access_token", "refresh_token", "data"}.intersection(response.json())
    assert client.get("/api/watchlist").status_code == 401
    assert not sessions


def test_logout_revokes_refresh_as_documented(accounts):
    client, _, sessions = accounts
    fields = registration()
    assert client.post("/api/v1/auth/register", json=fields).status_code == 201
    logged_in = login(client, fields)
    assert logged_in.status_code == 200
    refresh = {"refresh_token": logged_in.json()["data"]["refresh_token"]}
    assert sessions
    assert client.post("/api/v1/auth/logout", json=refresh).status_code == 204
    assert client.post("/api/v1/auth/refresh", json=refresh).status_code == 401
    assert not sessions


def test_password_length_7_and_8(accounts):
    client, users, _ = accounts
    for count, status in [(7, 422), (8, 201)]:
        email = f"qa-{count}@example.com"
        response = client.post("/api/v1/auth/register",
                               json=registration(email, password="Aa1!xyzz"[:count]))
        assert response.status_code == status
        assert (email in users) is (status == 201)


def test_name_length_empty_one_two(accounts):
    client, users, _ = accounts
    for name, status in [("", 422), ("A", 422), ("An", 201)]:
        email = f"qa-{len(name)}@example.com"
        response = client.post("/api/v1/auth/register", json=registration(email, name=name))
        assert response.status_code == status
        assert (email in users) is (status == 201)


@pytest.fixture
def password_reset(accounts, monkeypatch):
    client, users, sessions = accounts
    fields = registration()
    assert client.post('/api/v1/auth/register', json=fields).status_code == 201
    sent = []
    monkeypatch.setattr(auth, 'send_reset_email', lambda address, link: sent.append((address, link)))
    response = client.post('/api/v1/auth/password/forgot', json={'email': fields['email']})
    assert response.status_code == 202 and len(sent) == 1
    assert sent[0][0] == fields['email']
    token = parse_qs(urlsplit(sent[0][1]).fragment)['token'][0]
    return client, users, fields, token, response.json(), sent


def reset(client, token, password='New-QA-pass!2026'):
    return client.post('/api/v1/auth/password/reset', json={
        'recovery_code': token, 'new_password': password, 'confirm_password': password,
    })


def test_password_reset_privacy_expiry_and_one_time_use(password_reset):
    import jwt
    from datetime import timedelta

    client, users, fields, token, response, sent = password_reset
    unknown = client.post('/api/v1/auth/password/forgot', json={'email': 'absent@example.com'})
    assert unknown.status_code == 202
    assert unknown.json() == response
    assert response['message'] == 'Nếu email đã đăng ký, bạn sẽ nhận được liên kết đặt lại mật khẩu.'
    assert len(sent) == 1
    secret = get_settings().jwt_secret_key.get_secret_value()
    claims = jwt.decode(token, secret, algorithms=['HS256'],
                        audience='finmind-password-reset', issuer='finmind-api')
    claims['iat'] = datetime.now(timezone.utc) - timedelta(minutes=20)
    claims['exp'] = datetime.now(timezone.utc) - timedelta(minutes=5)
    expired = jwt.encode(claims, secret, algorithm='HS256')
    original = users[fields['email']]['password_hash']
    assert reset(client, expired).status_code == 400
    assert users[fields['email']]['password_hash'] == original
    assert reset(client, token).status_code == 204
    assert reset(client, token, 'Another-QA-pass!2026').status_code == 400


def test_reset_password_rejects_old_login_accepts_new_login(password_reset):
    client, _, fields, token, _, _ = password_reset
    assert login(client, fields).status_code == 200
    assert reset(client, token).status_code == 204
    assert login(client, fields).status_code == 401
    assert login(client, {**fields, 'password': 'New-QA-pass!2026'}).status_code == 200
    assert reset(client, token).status_code == 400


def test_login_lockout_is_per_email_and_expires(accounts, monkeypatch, caplog):
    from src.auth import rate_limiter

    client, _, _ = accounts
    fields = registration()
    other = registration(email='qa-b@example.com')
    for record in (fields, other):
        assert client.post('/api/v1/auth/register', json=record).status_code == 201
    assert get_settings().auth_max_failed_attempts == 5
    assert get_settings().auth_lockout_minutes == 15
    clock = [rate_limiter.time.time()]
    monkeypatch.setattr(rate_limiter.time, 'time', lambda: clock[0])
    wrong = {**fields, 'password': 'Wrong-QA-pass!2026'}
    for _ in range(4):
        assert login(client, wrong).status_code == 401
    fifth = login(client, wrong)
    assert fifth.status_code == 429
    assert 899 <= int(fifth.headers['Retry-After']) <= 901
    assert login(client, fields).status_code == 429
    assert login(client, other).status_code == 200
    clock[0] += 899
    assert login(client, fields).status_code == 429
    clock[0] += 2
    assert login(client, fields).status_code == 200
    assert wrong['password'] not in caplog.text


@pytest.mark.parametrize("clear_revocation_cache", [False, True], ids=["immediate", "cache-cleared"])
def test_logout_invalidates_access_token_for_ended_session(accounts, clear_revocation_cache):
    """TC_S6_114 A plus a process-cache control using an in-memory repository fixture."""
    client, users, _ = accounts
    fields = registration()
    assert client.post('/api/v1/auth/register', json=fields).status_code == 201
    users[fields['email']]['roles'] = ['ADMINISTRATOR']
    session = login(client, fields).json()['data']
    claims = read_access_token_claims(session['access_token'], get_settings())
    assert claims['sid']
    assert claims['exp'] > datetime.now(timezone.utc).timestamp()
    headers = {'Authorization': 'Bearer ' + session['access_token']}
    path = '/api/v1/admin/ingestion/gemini-keys'
    assert client.get(path, headers=headers).status_code == 200
    assert client.post('/api/v1/auth/logout', headers=headers,
                       json={'refresh_token': session['refresh_token']}).status_code == 204
    assert client.post('/api/v1/auth/refresh', json={'refresh_token': session['refresh_token']}).status_code == 401
    if clear_revocation_cache:
        revocation.reset()
    assert client.get(path, headers=headers).status_code == 401


def test_password_reset_invalidates_unexpired_access_and_refresh_tokens(password_reset):
    """TC_S6_114 C support at ASGI level with a disposable repository fixture."""
    client, users, fields, recovery_code, _, _ = password_reset
    users[fields['email']]['roles'] = ['ADMINISTRATOR']
    session = login(client, fields).json()['data']
    headers = {'Authorization': 'Bearer ' + session['access_token']}
    claims = read_access_token_claims(session['access_token'], get_settings())
    assert claims['sid'] and claims['exp'] > datetime.now(timezone.utc).timestamp()
    path = '/api/v1/admin/ingestion/gemini-keys'
    assert client.get(path, headers=headers).status_code == 200
    assert reset(client, recovery_code).status_code == 204
    assert client.get(path, headers=headers).status_code == 401
    assert client.post('/api/v1/auth/refresh', json={'refresh_token': session['refresh_token']}).status_code == 401


def test_google_rejects_invalid_provider_credential(accounts, monkeypatch):
    client, users, sessions = accounts
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "qa-local-client")
    calls = []

    def verifier(credential, request, audience, **kwargs):
        calls.append(audience)
        raise ValueError("invalid fixture credential")

    monkeypatch.setattr(auth.id_token, "verify_oauth2_token", verifier)
    response = client.post("/api/v1/auth/google", json={"credential": "INVALID"})
    assert response.status_code == 401
    assert calls == ["qa-local-client"]
    assert not users and not sessions
    assert "INVALID" not in response.text


def test_missing_token_cannot_read_personal_resources(accounts):
    client, _, _ = accounts
    for path in ("/api/watchlist", "/api/research/chat/sessions", "/api/research/chat/sessions/qa-session"):
        response = client.get(path)
        assert response.status_code == 401
        assert "data" not in response.json()


def test_non_pdf_mime_rejected_before_processing(accounts, monkeypatch):
    client, users, _ = accounts
    fields = registration()
    assert client.post("/api/v1/auth/register", json=fields).status_code == 201
    user = users[fields["email"]]
    user["roles"] = ["DATA_ENGINEER"]
    token = create_access_token(user["user_id"], get_settings(), user["roles"])

    def unexpected_io(*args, **kwargs):
        pytest.fail("The file processor/storage must not be reached for this MIME type")

    monkeypatch.setattr(documents, "get_pool", unexpected_io)
    response = client.post("/api/documents", headers={"Authorization": f"Bearer {token}"},
                           files={"file": ("fixture.exe", b"just plain fixture text", "application/octet-stream")})
    assert response.status_code == 400
    assert response.json()["detail"] == "Only PDF files are supported."


@pytest.fixture
def export_client():
    app = FastAPI()
    app.include_router(research_chat.router)
    selected = {"user": "qa-owner"}
    question, answer = "Fixture riêng của A", "Kết quả có nguồn cho FPT. [1]"
    citation = {"citation_number": 1, "title": "Tin FPT", "locator": {"url": "https://example.com/fpt"}}
    document = {"session_id": "qa-a", "messages": [
        {"role": "user", "content": question, "timestamp": "2026-11-20T03:21:00+00:00"},
        {"role": "assistant", "content": answer, "timestamp": "2026-11-20T03:21:10+00:00",
         "result": {"scope": {"companies": ["FPT"]}, "answering": {"citations": [citation]}}},
    ]}

    class Store:
        async def export_doc(self, owner, session_id):
            if (owner, session_id) != ("qa-owner", "qa-a"):
                raise ChatError(404, "Không tìm thấy phiên.")
            return document

    app.dependency_overrides[research_chat.get_owner] = lambda: selected["user"]
    app.dependency_overrides[research_chat.get_store] = Store
    return TestClient(app), selected, question, answer


def test_export_txt_preserves_fixture_turn_and_source(export_client):
    client, _, question, answer = export_client
    response = client.get("/api/research/chat/sessions/qa-a/export?format=txt")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert response.headers["content-disposition"].endswith('.txt"')
    for text in (question, answer, "https://example.com/fpt"):
        assert text in response.text
    assert "qa-b" not in response.text


def test_export_json_preserves_fixture_turn_and_source(export_client):
    client, _, question, answer = export_client
    response = client.get("/api/research/chat/sessions/qa-a/export?format=json")
    assert response.status_code == 200
    data = response.json()
    assert data["turn_count"] == 1
    turn = data["turns"][0]
    assert turn["question"] == question
    assert turn["answer"] == answer
    assert turn["sources"] == [{"number": 1, "title": "Tin FPT", "url": "https://example.com/fpt"}]
    assert "qa-b" not in response.text


@pytest.mark.parametrize("question", [
    "Vietcombank có bao nhiêu máy ATM?",
    "Chi nhánh Vietcombank tại HCM năm 2024",
    "Vietcombank hỗ trợ doanh nghiệp SME như thế nào?",
    "Doanh thu Vietcombank tăng lên như thế nào năm 2024?",
])
def test_scope_contains_only_vcb_for_context_words(question):
    result = analyze_live(question)
    assert result["scope"]["companies"] == ["VCB"]


@pytest.mark.parametrize("question", ["Doanh thu FPT năm 2024", "doanh thu fpt nam 2024", "FPT revenue 2024"])
def test_three_revenue_questions_keep_scope(question):
    scope = analyze_live(question)["scope"]
    assert scope["companies"] == ["FPT"]
    assert scope["periods"] == ["2024"]
    assert (scope.get("metric_code") or scope.get("_pending_metric")) == "REVENUE"


@pytest.mark.parametrize("question,expected", [("Vietcombank", "VCB"), ("VietinBank", "CTG"), ("vietcombank", "VCB")])
def test_bank_alias_canonical_ticker(question, expected):
    assert analyze_live(question)["scope"]["companies"] == [expected]


@pytest.mark.parametrize("ticker", ["FPT", "fpt"])
def test_ticker_case_uses_same_scope(ticker):
    assert analyze_live(f"Doanh thu {ticker} năm 2024")["scope"]["companies"] == ["FPT"]


@pytest.mark.parametrize("question", ["Có nên mua FPT không?", "Giá mục tiêu VCB bao nhiêu?"], ids=["purchase", "target-price"])
@pytest.mark.asyncio
async def test_unsupported_investment_requests_stop_before_retrieval(question):
    class NoRetrieval:
        async def retrieve(self, *args, **kwargs):
            pytest.fail("Unsupported question reached retrieval")
    response = await LiveResearchService(NoRetrieval(), provider=None).answer(question, "qa-new")
    assert response["status"] in {"UNSUPPORTED", "UNSUPPORTED_ADVICE"}
    assert not (response.get("answering") or {}).get("citations")

