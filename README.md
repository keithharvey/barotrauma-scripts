# barotrauma-scripts

List Barotrauma multiplayer saves and sync them to cloud storage via [rclone](https://rclone.org/).

A Barotrauma multiplayer save is a pair of files in the `Multiplayer` directory:
`<name>.save` and `<name>_CharacterData.xml`. To share a save, both files must
land in your friend's `Multiplayer` directory. `barosync.py` moves the pair as a
unit.

## Save directory

Resolved automatically per platform (override with `BAROTRAUMA_SAVE_DIR`):

| Platform        | Path                                                                              |
|-----------------|-----------------------------------------------------------------------------------|
| Windows         | `%LOCALAPPDATA%\Daedalic Entertainment GmbH\Barotrauma\Multiplayer`               |
| Linux (XDG)     | `$XDG_DATA_HOME/Daedalic Entertainment GmbH/Barotrauma/Multiplayer`               |
| macOS           | `~/Library/Application Support/Daedalic Entertainment GmbH/Barotrauma/Multiplayer`|

## Setup

1. Install rclone and run `rclone config` to add a Google Drive remote.
2. Note the remote name (e.g. `gdrive:`). The default target is
   `BazziteBackups:Barotrauma-Saves`; override per-run with `--remote` or set
   `BAROTRAUMA_REMOTE`.

## Usage

```bash
./barosync.py list                 # local saves, newest first
./barosync.py upload               # pick a save interactively, upload it
./barosync.py upload re            # upload the save named "re"
./barosync.py sync                 # upload every local save
./barosync.py remote               # list saves already on the remote
./barosync.py download             # pick a remote save, pull it into the save dir
./barosync.py download re          # pull the save named "re"

./barosync.py --remote gdrive:Baro sync   # different remote/folder
```

Uploads write to `<remote>/<savename>/{<name>.save,<name>_CharacterData.xml}`.
After downloading, restart Barotrauma to see the save.
