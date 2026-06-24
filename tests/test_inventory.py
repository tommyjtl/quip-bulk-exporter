from __future__ import annotations

import pytest

from quip_bulk_exporter.records import (
    ThreadRecord,
    classify_export_support,
    normalize_thread_type,
)


@pytest.mark.parametrize(
    ("thread_type", "thread_class", "supported", "reason"),
    [
        ("document", "document", True, None),
        ("spreadsheet", "spreadsheet", True, None),
        ("chat", "group_chat", True, None),
        ("slides", "slides", False, "slides_not_supported"),
        ("slide", "deck", False, "slides_not_supported"),
    ],
)
def test_classify_export_support(
    thread_type: str,
    thread_class: str,
    supported: bool,
    reason: str | None,
) -> None:
    result_supported, result_reason = classify_export_support(thread_type, thread_class)
    assert result_supported is supported
    assert result_reason == reason


def test_thread_record_manifest_entry() -> None:
    record = ThreadRecord(
        thread_id="abc123",
        sources={"owned", "folder:fold1"},
        folder_ids={"fold1"},
        meta={
            "title": "Notes",
            "type": "document",
            "thread_class": "document",
            "updated_usec": 123,
        },
    )
    entry = record.to_manifest_entry()
    assert entry["thread_id"] == "abc123"
    assert entry["supported"] is True
    assert entry["export_status"] == "pending"
    assert entry["sources"] == ["folder:fold1", "owned"]


def test_normalize_thread_type() -> None:
    assert normalize_thread_type({"type": "DOCUMENT"}) == "document"
