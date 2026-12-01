import pytest
from pydantic import ValidationError
from src.core.config import Settings


def test_missing_jwt_key_prevents_startup(monkeypatch):
    monkeypatch.delenv('JWT_SECRET_KEY', raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.parametrize('secret', ['', 'short', 'replace-with-a-generated-secret', 'replace-' + 'x'*64])
def test_invalid_jwt_keys_are_rejected(secret):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, jwt_secret_key=secret)


def test_explicit_secret_is_preserved_and_redacted():
    secret = 'isolated-test-signing-key-0123456789abcdef'
    settings = Settings(_env_file=None, jwt_secret_key=secret)
    assert settings.jwt_secret_key.get_secret_value() == secret
    assert secret not in repr(settings)
