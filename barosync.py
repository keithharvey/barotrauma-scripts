#!/usr/bin/env python3
"""Manage Barotrauma multiplayer saves: list, sync to cloud via rclone, track a shared campaign."""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parent / ".env"
DEFAULT_REMOTE = "BazziteBackups:Barotrauma-Saves"


def env_load() -> dict[str, str]:
    cfg: dict[str, str] = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            cfg[k.strip()] = v.strip().strip('"').strip("'")
    return cfg


def env_set(updates: dict[str, str | None]) -> None:
    cfg = env_load()
    for k, v in updates.items():
        if v is None:
            cfg.pop(k, None)
        else:
            cfg[k] = v
    ENV_FILE.write_text("".join(f"{k}={v}\n" for k, v in cfg.items()))


CONFIG = env_load()


def resolve_remote(arg: str | None) -> str:
    return arg or os.environ.get("BAROTRAUMA_REMOTE") or CONFIG.get("BAROTRAUMA_REMOTE") or DEFAULT_REMOTE


def save_dir() -> Path:
    if override := os.environ.get("BAROTRAUMA_SAVE_DIR") or CONFIG.get("BAROTRAUMA_SAVE_DIR"):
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


def rclone(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["rclone", *args], check=True)


class Save:
    def __init__(self, dot_save: Path):
        self.name = dot_save.stem
        self.save = dot_save
        self.chardata = dot_save.with_name(f"{self.name}_CharacterData.xml")

    @property
    def files(self) -> list[Path]:
        out = [self.save]
        if self.chardata.exists():
            out.append(self.chardata)
        return out

    @property
    def mtime(self) -> float:
        return max(f.stat().st_mtime for f in self.files)

    @property
    def size(self) -> int:
        return sum(f.stat().st_size for f in self.files)


def local_saves() -> list[Save]:
    d = save_dir()
    if not d.is_dir():
        return []
    saves = [Save(p) for p in d.glob("*.save") if not p.name.startswith(".")]
    return sorted(saves, key=lambda s: s.mtime, reverse=True)


def find_save(name: str) -> Save | None:
    return next((s for s in local_saves() if s.name == name), None)


def local_mtime(name: str) -> float | None:
    s = find_save(name)
    return s.mtime if s else None


def _parse_modtime(s: str) -> float:
    s = re.sub(r"(\.\d{6})\d+", r"\1", s)
    return datetime.fromisoformat(s).timestamp()


def remote_saves(remote: str) -> list[str]:
    r = subprocess.run(["rclone", "lsf", "--dirs-only", remote], capture_output=True, text=True)
    if r.returncode != 0:
        return []
    return sorted(line.rstrip("/") for line in r.stdout.splitlines() if line.strip())


def remote_mtime(remote: str, name: str) -> float | None:
    r = subprocess.run(["rclone", "lsjson", f"{remote}/{name}"], capture_output=True, text=True)
    if r.returncode != 0:
        return None
    times = [_parse_modtime(it["ModTime"]) for it in json.loads(r.stdout) if not it.get("IsDir")]
    return max(times) if times else None


def fmt_age(ts: float | None) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else "—"


def fmt_size(n: int) -> str:
    val = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if val < 1024:
            return f"{val:.0f}{unit}" if unit == "B" else f"{val:.1f}{unit}"
        val /= 1024
    return f"{val:.1f}TB"


def print_table(saves: list[Save]) -> None:
    if not saves:
        print(f"No saves found in {save_dir()}")
        return
    w = max(len(s.name) for s in saves)
    tracked = CONFIG.get("BAROTRAUMA_CAMPAIGN")
    for i, s in enumerate(saves, 1):
        mark = " *" if s.name == tracked else "  "
        nochar = "  (no CharacterData!)" if not s.chardata.exists() else ""
        print(f"{i:>2}.{mark}{s.name:<{w}}  {fmt_age(s.mtime)}  {fmt_size(s.size):>8}{nochar}")


def prompt_index(count: int, prompt: str) -> int | None:
    raw = input(f"\n{prompt} [1-{count}, q to cancel]: ").strip()
    if raw.lower() in ("q", ""):
        return None
    try:
        idx = int(raw)
        if 1 <= idx <= count:
            return idx - 1
    except ValueError:
        pass
    print("Invalid selection.")
    return None


def do_push(save: Save, remote: str) -> None:
    dest = f"{remote}/{save.name}"
    print(f"  push {save.name} -> {dest}")
    for f in save.files:
        rclone("copyto", str(f), f"{dest}/{f.name}")


def do_pull(name: str, remote: str) -> None:
    d = save_dir()
    d.mkdir(parents=True, exist_ok=True)
    print(f"  pull {name} -> {d}")
    rclone("copy", f"{remote}/{name}", str(d))


# --- commands ---------------------------------------------------------------


def cmd_list(args) -> int:
    print_table(local_saves())
    return 0


def cmd_upload(args) -> int:
    saves = local_saves()
    if args.name:
        save = find_save(args.name)
        if not save:
            print(f"No local save named {args.name!r}.")
            return 1
    else:
        if not saves:
            print(f"No saves found in {save_dir()}")
            return 1
        print_table(saves)
        i = prompt_index(len(saves), "Upload which save?")
        if i is None:
            return 1
        save = saves[i]
    do_push(save, args.remote)
    print("Done.")
    return 0


def cmd_sync(args) -> int:
    saves = local_saves()
    if not saves:
        print(f"No saves found in {save_dir()}")
        return 1
    for save in saves:
        do_push(save, args.remote)
    print(f"Synced {len(saves)} save(s).")
    return 0


def cmd_remote(args) -> int:
    names = remote_saves(args.remote)
    if not names:
        print(f"No saves found at {args.remote}")
        return 0
    for n in names:
        print(n)
    return 0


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
        i = prompt_index(len(names), "Download which save?")
        if i is None:
            return 1
        name = names[i]
    do_pull(name, args.remote)
    print("Done. Restart Barotrauma to see it.")
    return 0


def cmd_track(args) -> int:
    if args.name:
        name = args.name
    else:
        locals_ = local_saves()
        rems = remote_saves(args.remote)
        order = [s.name for s in locals_]
        order += [n for n in rems if n not in order]
        if not order:
            print("No saves found locally or on the remote.")
            return 1
        loc = {s.name for s in locals_}
        rem = set(rems)
        for i, n in enumerate(order, 1):
            where = "/".join(w for w, ok in (("local", n in loc), ("remote", n in rem)) if ok)
            print(f"{i:>2}. {n}  [{where}]")
        i = prompt_index(len(order), "Track which campaign?")
        if i is None:
            return 1
        name = order[i]
    env_set({"BAROTRAUMA_CAMPAIGN": name, "BAROTRAUMA_REMOTE": args.remote, "BAROTRAUMA_LAST_SYNC": "0"})
    print(f"Tracking campaign {name!r} on {args.remote}.")
    print("Run `barosync.py status` to check sync, or `barosync.py watch` to auto-sync.")
    return 0


def cmd_untrack(args) -> int:
    env_set({"BAROTRAUMA_CAMPAIGN": None, "BAROTRAUMA_LAST_SYNC": None})
    print("Stopped tracking.")
    return 0


def tracked_campaign() -> str | None:
    return CONFIG.get("BAROTRAUMA_CAMPAIGN")


def reconcile(name: str, remote: str, force: str | None) -> str:
    """Sync one campaign. Returns a status word. Mutates BAROTRAUMA_LAST_SYNC."""
    lm = local_mtime(name)
    rm = remote_mtime(remote, name)
    if lm is None and rm is None:
        return "missing"
    if force == "push" or rm is None:
        do_push(find_save(name), remote)
        env_set({"BAROTRAUMA_LAST_SYNC": str(local_mtime(name))})
        return "pushed"
    if force == "pull" or lm is None:
        do_pull(name, remote)
        env_set({"BAROTRAUMA_LAST_SYNC": str(remote_mtime(remote, name))})
        return "pulled"
    if abs(lm - rm) <= 2:
        return "in-sync"
    last = float(CONFIG.get("BAROTRAUMA_LAST_SYNC") or 0)
    local_changed = lm > last + 2
    remote_changed = rm > last + 2
    if local_changed and remote_changed:
        return "conflict"
    if lm > rm:
        do_push(find_save(name), remote)
        env_set({"BAROTRAUMA_LAST_SYNC": str(lm)})
        return "pushed"
    do_pull(name, remote)
    env_set({"BAROTRAUMA_LAST_SYNC": str(remote_mtime(remote, name))})
    return "pulled"


def report(name: str, status: str, remote: str) -> None:
    msgs = {
        "missing": f"campaign {name!r} not found locally or on {remote}",
        "in-sync": f"{name}: in sync",
        "pushed": f"{name}: uploaded local changes",
        "pulled": f"{name}: downloaded remote changes (restart Barotrauma to see them)",
        "conflict": (
            f"{name}: CONFLICT — local and remote both changed since last sync.\n"
            f"  Resolve with `barosync.py status` then `--force-push` or `--force-pull`."
        ),
    }
    print(msgs.get(status, f"{name}: {status}"))


def cmd_status(args) -> int:
    name = args.campaign or tracked_campaign()
    if not name:
        print("No campaign tracked. Run `barosync.py track`.")
        return 1
    lm = local_mtime(name)
    rm = remote_mtime(args.remote, name)
    last = float(CONFIG.get("BAROTRAUMA_LAST_SYNC") or 0)
    print(f"campaign : {name}")
    print(f"remote   : {args.remote}/{name}")
    print(f"local    : {fmt_age(lm)}")
    print(f"remote at: {fmt_age(rm)}")
    print(f"last sync: {fmt_age(last) if last else '—'}")
    if lm is None and rm is None:
        verdict = "not found anywhere"
    elif lm is None:
        verdict = "remote only — would pull"
    elif rm is None:
        verdict = "local only — would push"
    elif abs(lm - rm) <= 2:
        verdict = "in sync"
    elif lm > last + 2 and rm > last + 2:
        verdict = "CONFLICT (both changed)"
    elif lm > rm:
        verdict = "local newer — would push"
    else:
        verdict = "remote newer — would pull"
    print(f"verdict  : {verdict}")
    return 0


def cmd_watch(args) -> int:
    name = args.campaign or tracked_campaign()
    if not name:
        print("No campaign tracked. Run `barosync.py track` first.")
        return 1
    force = "push" if args.force_push else "pull" if args.force_pull else None
    print(f"Watching {name!r} on {args.remote} every {args.interval}s. Ctrl-C to stop.", flush=True)
    last_status = None
    try:
        while True:
            global CONFIG
            CONFIG = env_load()
            status = reconcile(name, args.remote, force)
            force = None  # forced direction applies once
            if status != last_status or status in ("pushed", "pulled", "conflict"):
                print(f"[{datetime.now():%H:%M:%S}] ", end="")
                report(name, status, args.remote)
                last_status = status
                sys.stdout.flush()
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--remote", default=None, help=f"rclone remote:path (default: tracked, env, or {DEFAULT_REMOTE})")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="list local saves, newest first").set_defaults(fn=cmd_list)

    up = sub.add_parser("upload", help="upload one save (interactive if no name)")
    up.add_argument("name", nargs="?")
    up.set_defaults(fn=cmd_upload)

    dn = sub.add_parser("download", help="download one save from the remote")
    dn.add_argument("name", nargs="?")
    dn.set_defaults(fn=cmd_download)

    sub.add_parser("sync", help="upload all local saves").set_defaults(fn=cmd_sync)
    sub.add_parser("remote", help="list saves on the remote").set_defaults(fn=cmd_remote)

    tr = sub.add_parser("track", help="pick a campaign to keep in sync (local or remote)")
    tr.add_argument("name", nargs="?")
    tr.set_defaults(fn=cmd_track)

    sub.add_parser("untrack", help="stop tracking a campaign").set_defaults(fn=cmd_untrack)

    st = sub.add_parser("status", help="show sync state of the tracked campaign")
    st.add_argument("campaign", nargs="?")
    st.set_defaults(fn=cmd_status)

    w = sub.add_parser("watch", help="auto-sync the tracked campaign on an interval")
    w.add_argument("campaign", nargs="?")
    w.add_argument("--interval", type=int, default=15, help="poll seconds (default 15)")
    w.add_argument("--force-push", action="store_true", help="first tick: upload local, ignore conflict")
    w.add_argument("--force-pull", action="store_true", help="first tick: download remote, ignore conflict")
    w.set_defaults(fn=cmd_watch)

    args = p.parse_args()
    args.remote = resolve_remote(args.remote)
    if args.cmd != "list" and not have_rclone():
        print("rclone not found on PATH. Install it and run `rclone config`.", file=sys.stderr)
        return 2
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
