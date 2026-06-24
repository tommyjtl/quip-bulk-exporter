from quip_bulk_exporter.client import QuipAPIError
from quip_bulk_exporter.inventory import _fetch_folders
from unittest.mock import MagicMock


def test_fetch_folders_bisects_on_batch_failure() -> None:
    client = MagicMock()
    client.get_folders.side_effect = [
        QuipAPIError("batch failed", status_code=403),
        {"a": {"folder": {"id": "a", "title": "A"}}},
        QuipAPIError("denied", status_code=403),
    ]

    result = _fetch_folders(client, ["a", "b"], use_admin_api=False)

    assert result == {"a": {"folder": {"id": "a", "title": "A"}}}
    assert client.get_folders.call_count == 3
