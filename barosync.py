#!/usr/bin/env python3
"""Manage Barotrauma multiplayer saves: list, and sync to Google Drive via rclone."""

import argparse
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

DEFAULT_REMOTE = os.environ.get("BAROTRAUMA_REMOTE", "BazziteBackups:Barotrauma-Saves")


def save_dir() -> Path:
    if override := os.environ.get("BAROTRAUMA_SAVE_DIR"):
        return Path(override)
    sub = Path("Daedalic Entertainment GmbH") / "Barotrauma" / "Multiplayer"
    if os.name == "nt":
        base = Path(os.environ["LOCALAPPDATA"])
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / sub


def have_rclone() -> bool:
    return subprocess.run(["rclone", "version"], capture_output=True).returncode == 0


def rclone(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["rclone", *args], check=check)


class Save:
    def __init__(self, dot_save: Path):
        self.name = dot_save.stem
        self.save = dot_save
        self.chardata = dot_save.with_name(f"{self.name}_CharacterData.xml")

    @property
    def mtime(self) -> float:
        return self.save.stat().st_mtime

    @property
    def size(self) -> int:
        return self.save.stat().st_size + (
            self.chardata.stat().st_size if self.chardata.exists() else 0
        )

    @property
    def files(self) -> list[Path]:
        out = [self.save]
        if self.chardata.exists():
            out.append(self.chardata)
        return out


def local_saves() -> list[Save]:
    d = save_dir()
    if not d.is_dir():
        return []
    saves = [Save(p) for p in d.glob("*.save") if not p.name.startswith(".")]
    return sorted(saves, key=lambda s: s.mtime, reverse=True)


def fmt_age(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def fmt_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}TB"


def print_table(saves: list[Save]) -> None:
    if not saves:
        print(f"No saves found in {save_dir()}")
        return
    w = max(len(s.name) for s in saves)
    for i, s in enumerate(saves, 1):
        nochar = "" if s.chardata.exists() else "  (no CharacterData!)"
        print(f"{i:>2}. {s.name:<{w}}  {fmt_age(s.mtime)}  {fmt_size(s.size):>8}{nochar}")


def pick(saves: list[Save], prompt: str) -> Save | None:
    if not saves:
        print(f"No saves found in {save_dir()}")
        return None
    print_table(saves)
    raw = input(f"\n{prompt} [1-{len(saves)}, q to cancel]: ").strip()
    if raw.lower() in ("q", ""):
        return None
    try:
        idx = int(raw)
        if 1 <= idx <= len(saves):
            return saves[idx - 1]
    except ValueError:
        pass
    print("Invalid selection.")
    return None


def find_local(name: str | None, saves: list[Save], prompt: str) -> Save | None:
    if name:
        for s in saves:
            if s.name == name:
                return s
        print(f"No local save named {name!r}.")
        return None
    return pick(saves, prompt)


def cmd_list(args) -> int:
    print_table(local_saves())
    return 0


def cmd_upload(args) -> int:
    save = find_local(args.name, local_saves(), "Upload which save?")
    if not save:
        return 1
    dest = f"{args.remote}/{save.name}"
    print(f"Uploading {save.name} -> {dest}")
    for f in save.files:
        rclone("copyto", str(f), f"{dest}/{f.name}", "--progress")
    print("Done.")
    return 0


def cmd_sync(args) -> int:
    saves = local_saves()
    if not saves:
        print(f"No saves found in {save_dir()}")
        return 1
    for save in saves:
        dest = f"{args.remote}/{save.name}"
        print(f"Syncing {save.name} -> {dest}")
        for f in save.files:
            rclone("copyto", str(f), f"{dest}/{f.name}")
    print(f"Synced {len(saves)} save(s).")
    return 0


def remote_saves(remote: str) -> list[str]:
    r = subprocess.run(
        ["rclone", "lsf", "--dirs-only", remote], capture_output=True, text=True
    )
    if r.returncode != 0:
        return []
    return sorted(line.rstrip("/") for line in r.stdout.splitlines() if line.strip())


def cmd_download(args) -> int:
    names = remote_saves(args.remote)
    if not names:
        print(f"No saves found at {args.remote}")
        return 1
    if args.name:
        if args.name not in names:
            print(f"No remote save named {args.name!r}.")
            return 1
        name = args.name
    else:
        for i, n in enumerate(names, 1):
            print(f"{i:>2}. {n}")
        raw = input(f"\nDownload which save? [1-{len(names)}, q to cancel]: ").strip()
        if raw.lower() in ("q", ""):
            return 1
        try:
            name = names[int(raw) - 1]
        except (ValueError, IndexError):
            print("Invalid selection.")
            return 1
    d = save_dir()
    d.mkdir(parents=True, exist_ok=True)
    print(f"Downloading {name} -> {d}")
    rclone("copy", f"{args.remote}/{name}", str(d), "--progress")
    print("Done. Restart Barotrauma to see it.")
    return 0


def cmd_remote(args) -> int:
    names = remote_saves(args.remote)
    if not names:
        print(f"No saves found at {args.remote}")
        return 0
    for n in names:
        print(n)
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--remote",
        default=DEFAULT_REMOTE,
        help=f"rclone remote:path (default: {DEFAULT_REMOTE}; or set BAROTRAUMA_REMOTE)",
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="list local saves, newest first").set_defaults(fn=cmd_list)

    up = sub.add_parser("upload", help="upload one save (interactive if no name)")
    up.add_argument("name", nargs="?")
    up.set_defaults(fn=cmd_upload)

    dn = sub.add_parser("download", help="download one save from the remote")
    dn.add_argument("name", nargs="?")
    dn.set_defaults(fn=cmd_download)

    sub.add_parser("sync", help="upload all local saves to the remote").set_defaults(fn=cmd_sync)
    sub.add_parser("remote", help="list saves on the remote").set_defaults(fn=cmd_remote)

    args = p.parse_args()
    if args.cmd != "list" and not have_rclone():
        print("rclone not found on PATH. Install it and run `rclone config`.", file=sys.stderr)
        return 2
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
