from quip_bulk_exporter.config import Settings


def test_settings_token_only() -> None:
    settings = Settings(token="test-token")
    assert settings.token == "test-token"
    assert settings.company_id is None


def test_settings_with_company_id() -> None:
    settings = Settings(token="test-token", company_id="abc123")
    assert settings.company_id == "abc123"
