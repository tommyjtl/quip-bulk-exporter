from quip_bulk_exporter.session import QuipSession, _normalize_id


def test_normalize_id() -> None:
    assert _normalize_id(None) is None
    assert _normalize_id("") is None
    assert _normalize_id("  ") is None
    assert _normalize_id("abc123") == "abc123"


def test_personal_session_flag() -> None:
    session = QuipSession(user_id="user1", user={"name": "Test"}, company_id=None)
    assert session.is_personal is True

    session = QuipSession(user_id="user1", user={"name": "Test"}, company_id="co1")
    assert session.is_personal is False
