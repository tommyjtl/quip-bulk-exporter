from __future__ import annotations

import json
import logging
import sys
from enum import Enum
from pathlib import Path
from typing import Optional

import typer

from quip_bulk_exporter.client import QuipAPIError, QuipClient
from quip_bulk_exporter.config import ConfigError, Settings
from quip_bulk_exporter.inventory import Scope, collect_inventory, collect_users
from quip_bulk_exporter.layout import build_layout
from quip_bulk_exporter.messages import export_messages
from quip_bulk_exporter.postprocess import postprocess_export
from quip_bulk_exporter.messages_checkpoint import (
    format_messages_progress,
    load_messages_checkpoint,
    messages_checkpoint_path,
)
from quip_bulk_exporter.capture import capture_threads
from quip_bulk_exporter.capture_checkpoint import (
    capture_checkpoint_path,
    format_capture_progress,
    load_capture_checkpoint,
)
from quip_bulk_exporter.checkpoint import checkpoint_path, format_progress, load_checkpoint
from quip_bulk_exporter.manifest import write_manifest
from quip_bulk_exporter.session import resolve_session

app = typer.Typer(
    name="quip-export",
    help="Quip bulk exporter — inventory and export via the Admin API.",
    no_args_is_help=True,
)


class ScopeOption(str, Enum):
    account = "account"
    company = "company"


def _configure_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=sys.stderr,
    )



@app.command("verify")
def verify(
    env_file: Optional[Path] = typer.Option(None, "--env-file", help="Path to .env file"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Verify credentials and print authenticated user details."""
    _configure_logging(verbose)
    try:
        settings = Settings.load(env_file)
    except ConfigError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    with QuipClient(settings) as client:
        try:
            session = resolve_session(client, settings)
        except (QuipAPIError, ValueError) as exc:
            typer.secho(f"Authentication failed: {exc}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1) from exc

    typer.secho("Credentials OK", fg=typer.colors.GREEN)
    if session.company_id:
        typer.echo(f"  Company ID: {session.company_id}")
        if settings.company_id:
            typer.echo("               (from QUIP_COMPANY_ID)")
        else:
            typer.echo("               (auto-discovered)")
    else:
        typer.echo("  Company ID: (none — personal account)")
        typer.secho(
            "  Account-scoped export works. Company-wide Admin API features are unavailable.",
            fg=typer.colors.YELLOW,
        )
    typer.echo(f"  User ID:    {session.user_id}")
    typer.echo(f"  Name:       {session.user.get('name')}")
    emails = session.user.get("emails") or []
    if emails:
        typer.echo(f"  Email:      {emails[0]}")
    subdomain = session.user.get("subdomain")
    if subdomain:
        typer.echo(f"  Site:       {subdomain}.quip.com")


@app.command("inventory")
def inventory(
    output: Path = typer.Option(Path("export"), "--output", "-o", help="Output directory"),
    scope: ScopeOption = typer.Option(
        ScopeOption.account,
        "--scope",
        help="account: owned threads + folder walk; company: all company threads (Admin API)",
    ),
    include_trash: bool = typer.Option(False, "--include-trash", help="Include trash folder in walk"),
    include_deleted: bool = typer.Option(
        False,
        "--include-deleted",
        help="Include deleted threads during discovery",
    ),
    skip_users: bool = typer.Option(
        False,
        "--skip-users",
        help="Skip downloading the company user directory",
    ),
    skip_folders: bool = typer.Option(
        False,
        "--skip-folders",
        help="Skip folder tree walk (owned threads only)",
    ),
    resume: bool = typer.Option(
        False,
        "--resume",
        help="Resume from export/manifest/checkpoint.json if present",
    ),
    fresh: bool = typer.Option(
        False,
        "--fresh",
        help="Ignore any existing checkpoint and start over",
    ),
    env_file: Optional[Path] = typer.Option(None, "--env-file", help="Path to .env file"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Discover threads and folders, then write manifest JSON files."""
    _configure_logging(verbose)
    try:
        settings = Settings.load(env_file)
    except ConfigError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    selected_scope: Scope = scope.value
    if selected_scope == "company":
        use_admin_api = True
    else:
        use_admin_api = False

    with QuipClient(settings) as client:
        try:
            session = resolve_session(client, settings)
            if selected_scope == "company" and not session.company_id:
                typer.secho(
                    "Company scope requires a company_id. Use --scope account for personal "
                    "accounts, or set QUIP_COMPANY_ID if you know it.",
                    fg=typer.colors.RED,
                    err=True,
                )
                raise typer.Exit(code=1)
            client.apply_session(company_id=session.company_id, user_id=session.user_id)
            typer.echo(f"Authenticated as {session.user.get('name') or session.user_id}")

            threads, folders, user_profile = collect_inventory(
                client,
                user_id=session.user_id,
                user_profile=session.user,
                scope=selected_scope,
                output_dir=output,
                include_trash=include_trash,
                include_deleted_threads=include_deleted,
                use_admin_api=use_admin_api,
                skip_folders=skip_folders,
                resume=resume,
                fresh=fresh,
            )
            users: dict = {}
            if not skip_users:
                try:
                    users = collect_users(client)
                except QuipAPIError as exc:
                    logging.warning("Could not download company user directory: %s", exc)
        except (QuipAPIError, ValueError) as exc:
            cp = load_checkpoint(checkpoint_path(output))
            if cp is not None:
                typer.secho(
                    f"Partial progress saved ({format_progress(cp)}). "
                    "Re-run with --resume to continue.",
                    fg=typer.colors.YELLOW,
                    err=True,
                )
            typer.secho(f"Inventory failed: {exc}", fg=typer.colors.RED, err=True)
            if isinstance(exc, QuipAPIError) and exc.body is not None:
                typer.echo(str(exc.body), err=True)
            raise typer.Exit(code=1) from exc

    manifest_dir = write_manifest(
        output,
        company_id=session.company_id,
        user_id=session.user_id,
        scope=selected_scope,
        user_profile=user_profile,
        threads=threads,
        folders=folders,
        users=users,
    )

    cp_file = checkpoint_path(output)
    if cp_file.is_file():
        cp_file.unlink()

    index_path = manifest_dir / "index.json"
    typer.secho(f"Inventory written to {manifest_dir}", fg=typer.colors.GREEN)
    typer.echo(f"  Summary: {index_path}")


@app.command("inventory-status")
def inventory_status(
    output: Path = typer.Option(Path("export"), "--output", "-o", help="Output directory"),
) -> None:
    """Show saved inventory checkpoint progress."""
    cp = load_checkpoint(checkpoint_path(output))
    if cp is None:
        typer.echo("No checkpoint found.")
        raise typer.Exit(code=1)
    typer.echo(format_progress(cp))
    typer.echo(f"  updated_at: {cp.updated_at}")
    typer.echo(f"  path:       {checkpoint_path(output)}")


@app.command("capture")
def capture(
    output: Path = typer.Option(Path("export"), "--output", "-o", help="Output directory"),
    resume: bool = typer.Option(
        False,
        "--resume",
        help="Resume from export/manifest/capture-checkpoint.json",
    ),
    fresh: bool = typer.Option(
        False,
        "--fresh",
        help="Ignore capture checkpoint and re-process selected threads",
    ),
    limit: Optional[int] = typer.Option(
        None,
        "--limit",
        help="Maximum number of threads to capture this run",
    ),
    thread_id: Optional[list[str]] = typer.Option(
        None,
        "--thread-id",
        help="Capture specific thread ID(s) only; repeatable",
    ),
    env_file: Optional[Path] = typer.Option(None, "--env-file", help="Path to .env file"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Download raw HTML (and XLSX for spreadsheets) for manifest threads."""
    _configure_logging(verbose)
    try:
        settings = Settings.load(env_file)
    except ConfigError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    with QuipClient(settings) as client:
        try:
            session = resolve_session(client, settings)
            client.apply_session(company_id=session.company_id, user_id=session.user_id)
            typer.echo(f"Authenticated as {session.user.get('name') or session.user_id}")

            stats = capture_threads(
                client,
                output_dir=output,
                resume=resume,
                fresh=fresh,
                limit=limit,
                thread_ids=thread_id,
            )
        except (QuipAPIError, ValueError, FileNotFoundError) as exc:
            cp = load_capture_checkpoint(capture_checkpoint_path(output))
            if cp is not None:
                manifest_path = output / "manifest" / "threads.json"
                total = 0
                if manifest_path.is_file():
                    threads = json.loads(manifest_path.read_text(encoding="utf-8"))
                    total = sum(1 for entry in threads.values() if entry.get("supported"))
                typer.secho(
                    f"Partial capture saved ({format_capture_progress(cp, total=total)}). "
                    "Re-run with --resume to continue.",
                    fg=typer.colors.YELLOW,
                    err=True,
                )
            if isinstance(exc, QuipAPIError) and exc.status_code in {429, 503}:
                typer.secho(
                    "Rate limited by Quip. Wait for the window to reset, then re-run with --resume.",
                    fg=typer.colors.YELLOW,
                    err=True,
                )
            typer.secho(f"Capture failed: {exc}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1) from exc

    cp_file = capture_checkpoint_path(output)
    manifest_path = output / "manifest" / "threads.json"
    threads = json.loads(manifest_path.read_text(encoding="utf-8"))
    remaining = sum(
        1
        for entry in threads.values()
        if entry.get("supported") and entry.get("export_status") in {"pending", "failed"}
    )
    if remaining == 0 and cp_file.is_file():
        cp_file.unlink()

    typer.secho(
        f"Capture finished: {stats.captured} captured, {stats.failed} failed "
        f"({stats.total} eligible threads)",
        fg=typer.colors.GREEN if stats.failed == 0 else typer.colors.YELLOW,
    )
    typer.echo(f"  Raw files: {output / 'raw'}")


@app.command("capture-status")
def capture_status(
    output: Path = typer.Option(Path("export"), "--output", "-o", help="Output directory"),
) -> None:
    """Show saved capture checkpoint progress."""
    manifest_path = output / "manifest" / "threads.json"
    if not manifest_path.is_file():
        typer.echo("No manifest found. Run inventory first.")
        raise typer.Exit(code=1)

    cp = load_capture_checkpoint(capture_checkpoint_path(output))
    threads = json.loads(manifest_path.read_text(encoding="utf-8"))
    eligible = sum(
        1
        for entry in threads.values()
        if entry.get("supported") and entry.get("export_status") in {"pending", "failed", "captured"}
    )
    captured = sum(1 for entry in threads.values() if entry.get("export_status") == "captured")
    failed = sum(1 for entry in threads.values() if entry.get("export_status") == "failed")

    if cp is None:
        typer.echo(
            f"manifest: captured={captured} failed={failed} pending={eligible - captured - failed}"
        )
        raise typer.Exit(code=0 if captured else 1)

    typer.echo(format_capture_progress(cp, total=eligible))
    typer.echo(f"  manifest captured: {captured}")
    typer.echo(f"  manifest failed:     {failed}")
    typer.echo(f"  updated_at:          {cp.updated_at}")
    typer.echo(f"  path:                {capture_checkpoint_path(output)}")


@app.command("export-messages")
def export_messages_cmd(
    output: Path = typer.Option(Path("export"), "--output", "-o", help="Output directory"),
    resume: bool = typer.Option(False, "--resume", help="Resume messages export"),
    fresh: bool = typer.Option(False, "--fresh", help="Ignore messages checkpoint"),
    limit: Optional[int] = typer.Option(None, "--limit", help="Max chat threads this run"),
    thread_id: Optional[list[str]] = typer.Option(
        None,
        "--thread-id",
        help="Export messages for specific thread ID(s)",
    ),
    all_threads: bool = typer.Option(
        False,
        "--all-threads",
        help="Export messages for all supported threads, not just chats",
    ),
    env_file: Optional[Path] = typer.Option(None, "--env-file", help="Path to .env file"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Export structured chat messages JSON for chat threads."""
    _configure_logging(verbose)
    try:
        settings = Settings.load(env_file)
    except ConfigError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    with QuipClient(settings) as client:
        try:
            session = resolve_session(client, settings)
            client.apply_session(company_id=session.company_id, user_id=session.user_id)
            typer.echo(f"Authenticated as {session.user.get('name') or session.user_id}")

            stats = export_messages(
                client,
                output_dir=output,
                resume=resume,
                fresh=fresh,
                limit=limit,
                thread_ids=thread_id,
                include_all_threads=all_threads,
            )
        except (QuipAPIError, ValueError, FileNotFoundError) as exc:
            cp = load_messages_checkpoint(messages_checkpoint_path(output))
            if cp is not None:
                manifest_path = output / "manifest" / "threads.json"
                total = 0
                if manifest_path.is_file():
                    threads = json.loads(manifest_path.read_text(encoding="utf-8"))
                    total = sum(
                        1
                        for entry in threads.values()
                        if entry.get("supported")
                    )
                typer.secho(
                    f"Partial messages export saved ({format_messages_progress(cp, total=total)}). "
                    "Re-run with --resume to continue.",
                    fg=typer.colors.YELLOW,
                    err=True,
                )
            if isinstance(exc, QuipAPIError) and exc.status_code in {429, 503}:
                typer.secho(
                    "Rate limited by Quip. Wait, then re-run with --resume.",
                    fg=typer.colors.YELLOW,
                    err=True,
                )
            typer.secho(f"Messages export failed: {exc}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1) from exc

    cp_file = messages_checkpoint_path(output)
    if stats.failed == 0 and stats.exported == stats.total and cp_file.is_file():
        cp_file.unlink()

    typer.secho(
        f"Messages export finished: {stats.exported} exported, {stats.failed} failed "
        f"({stats.total} eligible threads)",
        fg=typer.colors.GREEN if stats.failed == 0 else typer.colors.YELLOW,
    )


@app.command("postprocess")
def postprocess_cmd(
    output: Path = typer.Option(Path("export"), "--output", "-o", help="Output directory"),
    manifest: bool = typer.Option(
        False,
        "--manifest",
        help="Also rewrite manifest/*.json (thread titles, folder names, etc.)",
    ),
    all_json: bool = typer.Option(
        False,
        "--all",
        help="Rewrite all JSON under export/ (raw meta, manifest, layout, chats)",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Report files that would be updated without writing",
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Rewrite JSON files with literal UTF-8 instead of \\uXXXX escapes (no API calls)."""
    _configure_logging(verbose)
    stats = postprocess_export(
        output,
        include_manifest=manifest,
        include_all=all_json,
        dry_run=dry_run,
    )
    action = "Would update" if dry_run else "Updated"
    typer.secho(
        f"Postprocess finished: {action} {stats.updated} of {stats.scanned} JSON files "
        f"({stats.skipped} already readable)",
        fg=typer.colors.GREEN if not stats.errors else typer.colors.YELLOW,
    )
    if stats.errors:
        typer.secho(f"  {len(stats.errors)} errors (see logs)", fg=typer.colors.YELLOW)


@app.command("layout")
def layout(
    output: Path = typer.Option(Path("export"), "--output", "-o", help="Output directory"),
    copy: bool = typer.Option(
        False,
        "--copy",
        help="Copy files instead of creating symlinks (default: symlink)",
    ),
    skip_unfiled: bool = typer.Option(
        False,
        "--skip-unfiled",
        help="Omit threads that are not in any folder",
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Build folder-tree layout from manifest + captured raw files (no API calls)."""
    _configure_logging(verbose)
    try:
        stats = build_layout(
            output,
            mode="copy" if copy else "symlink",
            include_unfiled=not skip_unfiled,
        )
    except FileNotFoundError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    typer.secho(
        f"Layout written to {output / 'layout'}: "
        f"{stats.placed} placed, {stats.skipped_missing_raw} waiting on capture, "
        f"{stats.skipped_unfiled} unfiled skipped",
        fg=typer.colors.GREEN,
    )
    if stats.errors:
        typer.secho(f"  {len(stats.errors)} errors (see logs)", fg=typer.colors.YELLOW)


if __name__ == "__main__":
    app()
