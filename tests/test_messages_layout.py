from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from quip_bulk_exporter.layout import build_layout
from quip_bulk_exporter.manifest_io import sanitize_path_segment, thread_display_name
from quip_bulk_exporter.messages import fetch_all_messages


def test_fetch_all_messages_paginates() -> None:
    client = MagicMock()
    client.get_messages.side_effect = [
        [{"id": "m2", "created_usec": 200}, {"id": "m1", "created_usec": 100}],
        [{"id": "m0", "created_usec": 50}],
        [],
    ]

    messages = fetch_all_messages(client, "CHAT1234567")

    assert [message["id"] for message in messages] == ["m0", "m1", "m2"]
    assert client.get_messages.call_args_list[1].kwargs["max_created_usec"] == 99


def test_sanitize_path_segment() -> None:
    assert sanitize_path_segment('foo/bar:baz') == "foo_bar_baz"
    assert sanitize_path_segment("") == "untitled"


def test_thread_display_name() -> None:
    name = thread_display_name({"title": "Notes", "thread_id": "ABC123"})
    assert name == "Notes [ABC123]"


def test_build_layout_symlink(tmp_path: Path) -> None:
    manifest_dir = tmp_path / "manifest"
    manifest_dir.mkdir()
    (manifest_dir / "threads.json").write_text(
        """
        {
          "DOC12345678": {
            "thread_id": "DOC12345678",
            "title": "Hello",
            "type": "document",
            "supported": true,
            "export_status": "captured"
          }
        }
        """.strip(),
        encoding="utf-8",
    )
    (manifest_dir / "folders.json").write_text(
        """
        {
          "FOLD1": {
            "folder_id": "FOLD1",
            "title": "Projects",
            "path": ["desktop", "Projects"],
            "child_thread_ids": ["DOC12345678"],
            "child_folder_ids": []
          }
        }
        """.strip(),
        encoding="utf-8",
    )
    raw_dir = tmp_path / "raw" / "documents" / "DOC12345678"
    raw_dir.mkdir(parents=True)
    (raw_dir / "content.html").write_text("<p>hi</p>", encoding="utf-8")

    stats = build_layout(tmp_path, mode="symlink")

    assert stats.placed == 1
    dest = tmp_path / "layout" / "desktop" / "Projects" / "Hello [DOC12345678]"
    assert dest.is_symlink()
    assert (dest / "content.html").read_text(encoding="utf-8") == "<p>hi</p>"
