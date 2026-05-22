# barotrauma-scripts

Sync Barotrauma multiplayer saves to Google Drive (or any [rclone](https://rclone.org/)
remote), so a friend group can keep a campaign in sync. A save is the pair
`<name>.save` + `<name>_CharacterData.xml` in the `Multiplayer` directory; `barosync.py`
always moves the pair together.

## Concepts

- **Project** — a shared Drive folder plus an optional Discord webhook. Campaigns nest
  under it as `<project-remote>/<campaign>/`. A `default` project is created
  automatically from `BAROTRAUMA_REMOTE`.
- **Campaign** — one save the group keeps in sync. `track` picks it (from local *or*
  remote), `status` shows drift, `watch` reconciles on an interval (newer side wins;
  a true two-sided conflict is refused unless you force a direction).

## Save directory (auto-detected per platform)

| Platform     | Path                                                                              |
|--------------|-----------------------------------------------------------------------------------|
| Windows      | `%LOCALAPPDATA%\Daedalic Entertainment GmbH\Barotrauma\Multiplayer`               |
| Linux (XDG)  | `$XDG_DATA_HOME/Daedalic Entertainment GmbH/Barotrauma/Multiplayer`               |
| macOS        | `~/Library/Application Support/Daedalic Entertainment GmbH/Barotrauma/Multiplayer`|

Override with `BAROTRAUMA_SAVE_DIR`.

## Setup (each person, once)

```bash
git clone <repo> && cd barotrauma-scripts
cp .env.example .env        # then set BAROTRAUMA_REMOTE to your group's value
./setup.sh                  # installs nothing destructive; authorizes YOUR Google account
```

`setup.sh` creates an rclone remote against **your own** Google account and checks it can
reach the shared folder. rclone's Google auth is per-account and per-machine, so it is
**not** copied between people — only the non-secret pointers in `.env` are shared.

### Sharing the Drive folder

- **Free Gmail (recommended):** the owner makes a folder in My Drive, **Shares** it with
  each friend's Google account, and each friend opens it and clicks **"Add shortcut to
  Drive"**. It then appears in their My Drive and plain rclone paths work for everyone.
- **Shared Drive (Team Drive):** cleaner, but requires paid **Google Workspace Business
  Standard or higher** (Business Starter and free Gmail do not have Shared Drives).

If you reference the folder via "Shared with me" instead of adding a shortcut, set
`BAROTRAUMA_RCLONE_FLAGS=--drive-shared-with-me` in `.env`.

## Usage

```bash
./barosync.py list                       # local saves, newest first (* = tracked)
./barosync.py upload [name]              # upload one save to the active project
./barosync.py download [name]            # pull one save from the active project
./barosync.py sync                       # upload all local saves
./barosync.py remote                     # list saves in the active project

./barosync.py track [name]               # pick a campaign to keep in sync
./barosync.py status                     # local vs remote vs last-sync verdict
./barosync.py watch [--interval 15]      # auto-sync; --force-push / --force-pull
./barosync.py untrack

./barosync.py project list
./barosync.py project new <name> [--remote PATH] [--webhook URL] [--thread-id ID]
./barosync.py project use <name>
./barosync.py project show [name]
./barosync.py project set <name> [--remote ...] [--webhook ...] [--thread-id ...]
./barosync.py project rm <name>
```

## Discord

Set a webhook per project (`project set <name> --webhook ...`) or globally via
`DISCORD_WEBHOOK` in `.env`. During `watch`, push/pull/conflict events are posted there.
To post into an existing thread, also set `--thread-id` / `DISCORD_THREAD_ID`.

## Config files

- `.env` — portable, shareable settings (remote, optional webhook). Gitignored.
- `barosync.json` — local state: projects, active selection, per-campaign last-sync.
  Gitignored (may contain a webhook URL).

## Windows

Run `setup.sh` from Git Bash (or WSL). `barosync.py` itself works under native Windows
Python; paths and `%LOCALAPPDATA%` are handled.
