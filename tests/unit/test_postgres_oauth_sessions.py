from dataclasses import replace
from unittest.mock import MagicMock, Mock

import pytest
from cryptography.fernet import Fernet

from hr_ai.domain.ports.oauth_session_store import OAuthTokens
from hr_ai.infrastructure.persistence.postgres_oauth_sessions import PostgresOAuthSessionStore


def test_postgres_stores_ciphertext_and_recovers_it_after_restart(monkeypatch) -> None:
    connect = MagicMock()
    connection = connect.return_value.connection.return_value.__enter__.return_value
    monkeypatch.setattr(
        "hr_ai.infrastructure.persistence.postgres_oauth_sessions.ConnectionPool", connect
    )
    key = Fernet.generate_key().decode()
    url = "postgresql://localhost/test"
    tokens = OAuthTokens("employee@example.test", "record", "test-access", "test-refresh", 3600)
    store = PostgresOAuthSessionStore(url, key)
    store.create("opaque-session", "E1001", 7000, tokens, now=1000)
    session_hash, _, _, _, ciphertext = connection.execute.call_args.args[1]
    assert session_hash != b"opaque-session"
    assert b"test-access" not in ciphertext
    assert b"test-refresh" not in ciphertext

    restarted = PostgresOAuthSessionStore(url, key)
    cursor = connection.execute.return_value
    cursor.fetchone.return_value = ("E1001",)
    assert restarted.resolve("opaque-session", 1050) == "E1001"
    assert connection.execute.call_args.args[1] == (session_hash, 1050)
    cursor.fetchone.return_value = (session_hash, ciphertext)
    assert restarted.tokens("E1001", 1050) == tokens
    refresh = Mock(return_value=replace(tokens, access_token="refreshed", expires_at=7200))
    updated = restarted.tokens("E1001", 3550, refresh)
    refresh.assert_called_once_with(tokens)
    refreshed_ciphertext, updated_hash = connection.execute.call_args.args[1]
    assert updated_hash == session_hash
    assert b"refreshed" not in refreshed_ciphertext
    cursor.fetchone.return_value = (session_hash, refreshed_ciphertext)
    assert restarted.tokens("E1001", 3550) == updated
    wrong_key = PostgresOAuthSessionStore(url, Fernet.generate_key().decode())
    with pytest.raises(PermissionError, match="Sign in again"):
        wrong_key.tokens("E1001", 1050)

    restarted.delete("opaque-session")
    assert connection.execute.call_args.args[1] == (session_hash,)
    cursor.fetchone.return_value = None
    assert restarted.resolve("opaque-session", 7000) is None
    with pytest.raises(PermissionError, match="unavailable"):
        restarted.tokens("E1001", 7000)
