# Quip Bulk Exporter

Export Quip documents, spreadsheets, and chats using the [Quip Admin API](https://quip.com/dev/admin/documentation/current).

## Why this exists

Salesforce is [retiring all Quip products](https://help.salesforce.com/s/articleView?id=005299603&type=1). Subscriptions cannot be renewed after **March 1, 2027**, and each site remains available only until its current subscription term ends. There is no automatic migration of your content—you need to export it yourself before access is restricted and data is deleted.

After subscription expiry, Salesforce describes a phased shutdown: a read-only period, then blocked logins, then permanent data deletion. See the [Quip retirement announcement](https://help.salesforce.com/s/articleView?id=005299603&type=1) for official timelines and guidance.

Quip’s UI exports documents one at a time. For large libraries, Salesforce documents [bulk export via the Admin API](https://help.salesforce.com/s/articleView?id=005318935&type=1). This project wraps that API (and related Automation endpoints) into a resumable pipeline: inventory your account, capture raw content, export chat messages, and lay files out in your original folder structure—so you can archive or move content to Notion, Confluence, Slack, or plain files on disk before the deadline.

This tool follows a multi-layer export architecture:

1. **Inventory** — discover threads, folders, and users; write a manifest
2. **Raw capture** — API HTML + metadata JSON (+ XLSX for spreadsheets)
3. **Messages** — structured conversation JSON for chats
4. **Layout** — mirror Quip folder tree from manifest + raw capture
5. **Rendered export** — bulk HTML / XLSX *(planned)*

## Requirements

- Python 3.11+
- Quip Admin API access (admin token, Admin API enabled for your site)
- Company ID from **Quip Admin Console → Settings → Site Settings** (optional — auto-discovered from your token)

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"  # or: pip install -e .
cp .env.example .env
# Edit .env with QUIP_TOKEN (company ID is optional)
```

## Usage

Verify credentials:

```bash
quip-export verify
```

Run inventory discovery (default: account scope — owned threads + folder walk):

```bash
quip-export inventory --output export
```

Options:

```bash
quip-export inventory \
  --output export \
  --scope account \        # account (default) or company
  --include-trash \        # include trash folder in walk
  --include-deleted \      # include deleted threads
  --skip-users \           # skip company user directory download
  --skip-folders \         # skip folder walk (owned threads only)
  --resume \               # continue from checkpoint after interruption
  --fresh \                # ignore checkpoint and start over
  -v                       # verbose logging
```

Check progress after an interrupted run:

```bash
quip-export inventory-status --output export
```

If inventory fails (e.g. rate limit), partial progress is saved to `export/manifest/checkpoint.json`. Re-run with `--resume` to continue without re-fetching completed phases.

**Note:** Quip thread-list cursors are opaque and expire after ~30 minutes. Checkpoints save discovered thread IDs and folder-walk state so resume does not depend on the original cursor.

### Raw capture

Download raw HTML for documents/chats and HTML + XLSX for spreadsheets:

```bash
# Smoke test on a few threads first
quip-export capture --output export --limit 5

# Full run (~4000 threads; takes a while; throttled to respect rate limits)
quip-export capture --output export

# Resume after interruption
quip-export capture --output export --resume

# Check progress
quip-export capture-status --output export
```

Capture output:

```
export/raw/
├── documents/{thread_id}/
│   ├── meta.json
│   └── content.html
├── spreadsheets/{thread_id}/
│   ├── meta.json
│   ├── content.html
│   └── content.xlsx
└── chats/{thread_id}/
    ├── meta.json
    ├── content.html
    └── messages.json   # from export-messages
```

### Chat messages

Export structured message history for chat threads (28 in a typical account):

```bash
quip-export export-messages --output export
quip-export export-messages --output export --resume
```

### Folder layout

Build a browsable folder tree from `folders.json` + captured raw files. **No API calls** — safe to run while rate-limited:

```bash
quip-export layout --output export
quip-export layout --output export --copy   # copy instead of symlink
```

Output:

```
export/layout/
├── index.json
├── desktop/
│   └── Projects/
│       └── Hello [DOC12345678]/ -> ../../raw/documents/DOC12345678
└── _unfiled/
    └── Orphan doc [ABC123]/ -> ...
```

Re-run `layout` after more threads are captured to pick up new files.

## Output

```
export/manifest/
├── index.json        # run summary and stats
├── threads.json      # thread index with types, folder placement, export status
├── folders.json      # folder tree with paths
├── users.json        # company user directory (id → name, emails)
└── checkpoint.json   # resume state (written during inventory; removed on success)
```

Each thread entry includes `supported`, `export_status`, `sources` (how it was discovered), and `folder_ids`.

## Scope modes

| Mode | Behavior |
|------|----------|
| `account` | Union of user-owned threads + recursive folder walk from desktop/private/shared/group roots |
| `company` | All company threads via `threads/list`, plus folder walk for hierarchy |

## Development

```bash
pip install -e .
pytest
```
