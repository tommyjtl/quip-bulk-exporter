from quip_bulk_exporter.capture_checkpoint import CaptureCheckpoint, format_capture_progress


def test_format_capture_progress_scopes_to_candidates() -> None:
    checkpoint = CaptureCheckpoint(
        completed_thread_ids=["done1", "done2", "done3"],
        failed_threads={"fail1": "404", "fail2": "502"},
    )
    candidates = {"fail1", "fail2"}

    progress = format_capture_progress(checkpoint, total=2, candidate_ids=candidates)

    assert progress == "captured=0/2 failed=2 pending=0"
