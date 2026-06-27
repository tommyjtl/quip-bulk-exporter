from __future__ import annotations

import json
from pathlib import Path

from quip_bulk_exporter.manifest_io import dumps_json, json_has_ascii_escapes, write_json
from quip_bulk_exporter.postprocess import postprocess_export


def test_dumps_json_writes_literal_cjk() -> None:
    text = dumps_json({"text": "今天"})
    assert "今天" in text
    assert "\\u" not in text


def test_postprocess_rewrites_chat_messages(tmp_path: Path) -> None:
    messages_path = tmp_path / "raw" / "chats" / "CHAT1234567" / "messages.json"
    messages_path.parent.mkdir(parents=True)
    messages_path.write_text(
        json.dumps({"messages": [{"text": "你好"}]}, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    assert json_has_ascii_escapes(messages_path.read_text(encoding="utf-8"))

    stats = postprocess_export(tmp_path)

    assert stats.scanned == 1
    assert stats.updated == 1
    rewritten = messages_path.read_text(encoding="utf-8")
    assert "你好" in rewritten
    assert not json_has_ascii_escapes(rewritten)


def test_postprocess_is_idempotent(tmp_path: Path) -> None:
    path = tmp_path / "raw" / "chats" / "CHAT1234567" / "messages.json"
    path.parent.mkdir(parents=True)
    write_json(path, {"messages": [{"text": "你好"}]})

    first = postprocess_export(tmp_path)
    second = postprocess_export(tmp_path)

    assert first.updated == 0
    assert second.updated == 0
    assert second.skipped == 1
