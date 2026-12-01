"""Test isolation for process-wide state."""
import os
import secrets
import pytest

# Test processes need an explicit, disposable signing key before importing the
# application. Production Settings has no fallback. Security tests remove this
# environment variable explicitly when exercising missing-key startup.
os.environ.setdefault('JWT_SECRET_KEY', secrets.token_hex(32))
# Tests use disposable local state unless they explicitly opt into a test PG DSN.
os.environ.setdefault('ADMIN_STATE_BACKEND', 'sqlite')

from src.documents.shared_serving import shared_pointer


@pytest.fixture(autouse=True)
def _isolated_shared_serving_pointer():
    """The shared serving-corpus pointer is a process-wide cache; no test may inherit another's value."""
    shared_pointer().clear()
    yield
    shared_pointer().clear()
