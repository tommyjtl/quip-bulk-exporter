from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from quip_bulk_exporter.capture import (
    _select_capture_targets,
    capture_threads,
)
from quip_bulk_exporter.client import QuipAPIError


def _write_manifest(path: Path, threads: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(threads, indent=2), encoding="utf-8")


def test_select_capture_targets_pending_only() -> None:
    threads = {
        "a": {"supported": True, "export_status": "pending"},
        "b": {"supported": True, "export_status": "captured"},
        "c": {"supported": False, "export_status": "pending"},
    }
    assert _select_capture_targets(threads, thread_ids=None) == ["a"]


def test_capture_document_writes_html_and_meta(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest" / "threads.json"
    _write_manifest(
        manifest,
        {
            "DOC12345678": {
                "thread_id": "DOC12345678",
                "title": "Notes",
                "type": "document",
                "supported": True,
                "export_status": "pending",
            }
        },
    )

    client = MagicMock()
    client.get_thread_html.return_value = ("<p>hello</p>", 1)

    stats = capture_threads(client, output_dir=tmp_path, thread_ids=["DOC12345678"])

    assert stats.captured == 1
    assert stats.failed == 0
    dest = tmp_path / "raw" / "documents" / "DOC12345678"
    assert (dest / "content.html").read_text(encoding="utf-8") == "<p>hello</p>"
    meta = json.loads((dest / "meta.json").read_text(encoding="utf-8"))
    assert meta["capture"]["html_pages"] == 1
    assert meta["export_status"] == "pending"

    updated = json.loads(manifest.read_text(encoding="utf-8"))
    assert updated["DOC12345678"]["export_status"] == "captured"


def test_capture_spreadsheet_writes_xlsx_and_html(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest" / "threads.json"
    _write_manifest(
        manifest,
        {
            "SHEET1234567": {
                "thread_id": "SHEET1234567",
                "title": "Budget",
                "type": "spreadsheet",
                "supported": True,
                "export_status": "pending",
            }
        },
    )

    client = MagicMock()
    client.export_spreadsheet_xlsx.return_value = b"xlsx-bytes"
    client.get_thread_html.return_value = ("<table></table>", 1)

    capture_threads(client, output_dir=tmp_path, thread_ids=["SHEET1234567"])

    dest = tmp_path / "raw" / "spreadsheets" / "SHEET1234567"
    assert (dest / "content.xlsx").read_bytes() == b"xlsx-bytes"
    assert (dest / "content.html").is_file()


def test_capture_resume_skips_completed(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest" / "threads.json"
    _write_manifest(
        manifest,
        {
            "DOC12345678": {
                "thread_id": "DOC12345678",
                "type": "document",
                "supported": True,
                "export_status": "pending",
            }
        },
    )
    dest = tmp_path / "raw" / "documents" / "DOC12345678"
    dest.mkdir(parents=True)
    (dest / "content.html").write_text("<p>cached</p>", encoding="utf-8")
    (dest / "meta.json").write_text("{}", encoding="utf-8")

    client = MagicMock()
    stats = capture_threads(
        client,
        output_dir=tmp_path,
        resume=True,
        thread_ids=["DOC12345678"],
    )

    assert stats.captured == 1
    client.get_thread_html.assert_not_called()


def test_capture_resume_retries_failed_threads(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest" / "threads.json"
    _write_manifest(
        manifest,
        {
            "DOC12345678": {
                "thread_id": "DOC12345678",
                "type": "document",
                "supported": True,
                "export_status": "failed",
            }
        },
    )
    cp_path = tmp_path / "manifest" / "capture-checkpoint.json"
    cp_path.parent.mkdir(parents=True, exist_ok=True)
    cp_path.write_text(
        json.dumps(
            {
                "version": 1,
                "updated_at": "",
                "completed_thread_ids": [],
                "failed_threads": {"DOC12345678": "404"},
            }
        ),
        encoding="utf-8",
    )

    client = MagicMock()
    client.get_thread_html.return_value = ("<p>ok</p>", 1)

    stats = capture_threads(client, output_dir=tmp_path, resume=True)

    assert stats.captured == 1
    client.get_thread_html.assert_called_once()


def test_capture_records_api_failure(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest" / "threads.json"
    _write_manifest(
        manifest,
        {
            "DOC12345678": {
                "thread_id": "DOC12345678",
                "type": "document",
                "supported": True,
                "export_status": "pending",
            }
        },
    )

    client = MagicMock()
    client.get_thread_html.side_effect = QuipAPIError("denied", status_code=403)

    stats = capture_threads(client, output_dir=tmp_path, thread_ids=["DOC12345678"])

    assert stats.failed == 1
    updated = json.loads(manifest.read_text(encoding="utf-8"))
    assert updated["DOC12345678"]["export_status"] == "failed"
