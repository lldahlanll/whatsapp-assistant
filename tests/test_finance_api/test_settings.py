"""Pengaturan API: menolak jalan jika salah, tanpa membocorkan isinya."""

import pytest

from whatsapp_platform.finance_api.settings import load_settings

VALID = {
    "FINANCE_API_DATABASE_URL": "postgresql+asyncpg://finance_reader:Rahasia123@db:5432/whatsapp",
    "FINANCE_API_OWNER_JID": "6281234567890@s.whatsapp.net",
    "FINANCE_API_OWNER_PHONE": "6281234567890",
}


@pytest.fixture
def env(monkeypatch):
    def _set(**changes: str) -> None:
        for name, value in (VALID | changes).items():
            monkeypatch.setenv(name, value)

    return _set


def test_valid_settings(env) -> None:
    env()
    settings = load_settings()
    assert settings.owner_jid == VALID["FINANCE_API_OWNER_JID"]
    assert "Rahasia123" not in repr(settings)


def test_old_authenticator_secret_setting_is_ignored(env, monkeypatch) -> None:
    """Rahasia authenticator kini di database; baris lama di .env.finance-api tidak mengganggu."""
    env()
    monkeypatch.setenv("FINANCE_API_TOTP_SECRET", "bukan-rahasia-yang-sah")
    settings = load_settings()
    assert not hasattr(settings, "totp_secret")


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("FINANCE_API_DATABASE_URL", ""),
        ("FINANCE_API_DATABASE_URL", "postgresql+asyncpg://whatsapp_app:Rahasia123@db:5432/whatsapp"),
        ("FINANCE_API_DATABASE_URL", "sqlite+aiosqlite:///Rahasia123.db"),
        ("FINANCE_API_DATABASE_URL", "Rahasia123"),
        ("FINANCE_API_OWNER_PHONE", ""),
        ("FINANCE_API_OWNER_PHONE", "081234567890"),
        ("FINANCE_API_OWNER_PHONE", "+6281234567890"),
        ("FINANCE_API_OWNER_JID", ""),
        ("FINANCE_API_OWNER_JID", "081234567890"),
    ],
)
def test_bad_value_names_only_the_variable(env, name: str, value: str) -> None:
    env(**{name: value})
    with pytest.raises(SystemExit) as caught:
        load_settings()
    message = str(caught.value)
    assert name in message
    assert "Rahasia123" not in message
    assert all(other not in message for other in VALID if other != name)


def test_missing_variables_are_all_named(monkeypatch) -> None:
    for name in VALID:
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(SystemExit) as caught:
        load_settings()
    assert all(name in str(caught.value) for name in VALID)
