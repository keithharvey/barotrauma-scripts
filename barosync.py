#!/usr/bin/env python3
"""Manage Barotrauma multiplayer saves: sync to cloud via rclone, grouped into projects
(a shared Drive folder + optional Discord webhook) that each hold tracked campaigns."""

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG_FILE = HERE / "barosync.json"
ENV_FILE = HERE / ".env"
DEFAULT_REMOTE = "BazziteBackups:Barotrauma-Saves"


def load_dotenv() -> None:
    if not ENV_FILE.exists():
        return
    for line in ENV_FILE.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def base_remote() -> str:
    return os.environ.get("BAROTRAUMA_REMOTE") or DEFAULT_REMOTE


def rclone_args(*args: str) -> list[str]:
    flags = shlex.split(os.environ.get("BAROTRAUMA_RCLONE_FLAGS", ""))
    return ["rclone", *flags, *args]


def cfg_load() -> dict:
    cfg = json.loads(CONFIG_FILE.read_text()) if CONFIG_FILE.exists() else {}
    cfg.setdefault("projects", {})
    cfg.setdefault("active", {})
    if "default" not in cfg["projects"]:
        cfg["projects"]["default"] = {"remote": base_remote(), "webhook": None, "thread_id": None, "campaigns": {}}
    cfg["active"].setdefault("project", "default")
    return cfg


def cfg_save(cfg: dict) -> None:
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2) + "\n")


def active_project(cfg: dict) -> dict:
    return cfg["projects"][cfg["active"]["project"]]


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


def rclone(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(rclone_args(*args), check=True)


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
    r = subprocess.run(rclone_args("lsf", "--dirs-only", remote), capture_output=True, text=True)
    if r.returncode != 0:
        return []
    return sorted(line.rstrip("/") for line in r.stdout.splitlines() if line.strip())


def remote_mtime(remote: str, name: str) -> float | None:
    r = subprocess.run(rclone_args("lsjson", f"{remote}/{name}"), capture_output=True, text=True)
    if r.returncode != 0:
        return None
    times = [_parse_modtime(it["ModTime"]) for it in json.loads(r.stdout) if not it.get("IsDir")]
    return max(times) if times else None


def drive_url(remote: str, name: str) -> str | None:
    """Deep link to the campaign folder on Google Drive (only opens for those with access)."""
    r = subprocess.run(rclone_args("lsjson", "--dirs-only", remote), capture_output=True, text=True)
    if r.returncode != 0:
        return None
    for it in json.loads(r.stdout):
        if it.get("Name") == name and it.get("ID"):
            return f"https://drive.google.com/drive/folders/{it['ID']}"
    return None


def fmt_age(ts: float | None) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else "—"


def fmt_size(n: int) -> str:
    val = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if val < 1024:
            return f"{val:.0f}{unit}" if unit == "B" else f"{val:.1f}{unit}"
        val /= 1024
    return f"{val:.1f}TB"


def notify(proj: dict, content: str) -> None:
    wh = proj.get("webhook") or os.environ.get("DISCORD_WEBHOOK")
    if not wh:
        return
    url = wh
    thread = proj.get("thread_id") or os.environ.get("DISCORD_THREAD_ID")
    if thread:
        url += ("&" if "?" in url else "?") + "thread_id=" + str(thread)
    data = json.dumps({"content": content}).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=10)
    except urllib.error.URLError as e:
        print(f"  (discord notify failed: {e})")


def print_saves(saves: list[Save], tracked: str | None) -> None:
    if not saves:
        print(f"No saves found in {save_dir()}")
        return
    w = max(len(s.name) for s in saves)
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


def project_remote(cfg: dict, override: str | None) -> str:
    return override or active_project(cfg)["remote"]


# --- save commands ----------------------------------------------------------


def cmd_list(args) -> int:
    cfg = cfg_load()
    print_saves(local_saves(), cfg["active"].get("campaign"))
    return 0


def cmd_upload(args) -> int:
    cfg = cfg_load()
    remote = project_remote(cfg, args.remote)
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
        print_saves(saves, cfg["active"].get("campaign"))
        i = prompt_index(len(saves), "Upload which save?")
        if i is None:
            return 1
        save = saves[i]
    do_push(save, remote)
    print("Done.")
    return 0


def cmd_sync(args) -> int:
    cfg = cfg_load()
    remote = project_remote(cfg, args.remote)
    saves = local_saves()
    if not saves:
        print(f"No saves found in {save_dir()}")
        return 1
    for save in saves:
        do_push(save, remote)
    print(f"Synced {len(saves)} save(s) -> {remote}")
    return 0


def cmd_remote(args) -> int:
    cfg = cfg_load()
    remote = project_remote(cfg, args.remote)
    names = remote_saves(remote)
    if not names:
        print(f"No saves found at {remote}")
        return 0
    for n in names:
        print(n)
    return 0


def cmd_download(args) -> int:
    cfg = cfg_load()
    remote = project_remote(cfg, args.remote)
    names = remote_saves(remote)
    if not names:
        print(f"No saves found at {remote}")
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
    do_pull(name, remote)
    print("Done. Restart Barotrauma to see it.")
    return 0


# --- project commands -------------------------------------------------------


def cmd_project_list(args) -> int:
    cfg = cfg_load()
    active = cfg["active"]["project"]
    for name, p in cfg["projects"].items():
        mark = "*" if name == active else " "
        wh = "discord" if p.get("webhook") else "no-webhook"
        print(f"{mark} {name}  ({p['remote']})  [{wh}, {len(p.get('campaigns', {}))} campaign(s)]")
    return 0


def cmd_project_new(args) -> int:
    cfg = cfg_load()
    if args.name in cfg["projects"]:
        print(f"Project {args.name!r} already exists.")
        return 1
    cfg["projects"][args.name] = {
        "remote": args.proj_remote or f"{base_remote()}/{args.name}",
        "webhook": args.webhook,
        "thread_id": args.thread_id,
        "campaigns": {},
    }
    cfg["active"]["project"] = args.name
    cfg["active"].pop("campaign", None)
    cfg_save(cfg)
    print(f"Created and switched to project {args.name!r} -> {cfg['projects'][args.name]['remote']}")
    return 0


def cmd_project_use(args) -> int:
    cfg = cfg_load()
    if args.name not in cfg["projects"]:
        print(f"No project named {args.name!r}.")
        return 1
    cfg["active"]["project"] = args.name
    cfg["active"].pop("campaign", None)
    cfg_save(cfg)
    print(f"Switched to project {args.name!r}.")
    return 0


def cmd_project_set(args) -> int:
    cfg = cfg_load()
    if args.name not in cfg["projects"]:
        print(f"No project named {args.name!r}.")
        return 1
    p = cfg["projects"][args.name]
    if args.proj_remote is not None:
        p["remote"] = args.proj_remote
    if args.webhook is not None:
        p["webhook"] = args.webhook or None
    if args.thread_id is not None:
        p["thread_id"] = args.thread_id or None
    cfg_save(cfg)
    print(f"Updated project {args.name!r}.")
    return 0


def cmd_project_show(args) -> int:
    cfg = cfg_load()
    name = args.name or cfg["active"]["project"]
    if name not in cfg["projects"]:
        print(f"No project named {args.name!r}.")
        return 1
    p = cfg["projects"][name]
    wh = p.get("webhook")
    masked = (wh[:38] + "…") if wh else "—"
    print(f"project   : {name}{'  (active)' if name == cfg['active']['project'] else ''}")
    print(f"remote    : {p['remote']}")
    print(f"webhook   : {masked}")
    print(f"thread_id : {p.get('thread_id') or '—'}")
    camps = p.get("campaigns", {})
    print(f"campaigns : {', '.join(camps) if camps else '—'}")
    return 0


def cmd_project_rm(args) -> int:
    cfg = cfg_load()
    if args.name == "default":
        print("Cannot remove the default project.")
        return 1
    if args.name not in cfg["projects"]:
        print(f"No project named {args.name!r}.")
        return 1
    del cfg["projects"][args.name]
    if cfg["active"]["project"] == args.name:
        cfg["active"]["project"] = "default"
        cfg["active"].pop("campaign", None)
    cfg_save(cfg)
    print(f"Removed project {args.name!r} (Drive folder left untouched).")
    return 0


# --- campaign tracking ------------------------------------------------------


def cmd_track(args) -> int:
    cfg = cfg_load()
    proj = active_project(cfg)
    remote = proj["remote"]
    if args.name:
        name = args.name
    else:
        locals_ = local_saves()
        rems = remote_saves(remote)
        order = [s.name for s in locals_] + [n for n in rems if n not in {s.name for s in locals_}]
        if not order:
            print(f"No saves found locally or at {remote}.")
            return 1
        loc, rem = {s.name for s in locals_}, set(rems)
        for i, n in enumerate(order, 1):
            where = "/".join(w for w, ok in (("local", n in loc), ("remote", n in rem)) if ok)
            print(f"{i:>2}. {n}  [{where}]")
        i = prompt_index(len(order), "Track which campaign?")
        if i is None:
            return 1
        name = order[i]
    proj.setdefault("campaigns", {})[name] = {"last_sync": 0}
    cfg["active"]["campaign"] = name
    cfg_save(cfg)
    print(f"Tracking {name!r} in project {cfg['active']['project']!r} ({remote}/{name}).")
    print("`barosync.py status` to check, `barosync.py watch` to auto-sync.")
    return 0


def cmd_untrack(args) -> int:
    cfg = cfg_load()
    cfg["active"].pop("campaign", None)
    cfg_save(cfg)
    print("Stopped tracking the active campaign.")
    return 0


def reconcile(cfg: dict, name: str, force: str | None) -> str:
    """Sync one campaign in the active project. Returns a status word; persists last_sync."""
    proj = active_project(cfg)
    remote = proj["remote"]
    lm = local_mtime(name)
    rm = remote_mtime(remote, name)
    rec = proj.setdefault("campaigns", {}).setdefault(name, {"last_sync": 0})

    def mark(ts):
        rec["last_sync"] = ts
        cfg_save(cfg)

    if lm is None and rm is None:
        return "missing"
    if force == "push" or rm is None:
        do_push(find_save(name), remote)
        mark(local_mtime(name))
        return "pushed"
    if force == "pull" or lm is None:
        do_pull(name, remote)
        mark(remote_mtime(remote, name))
        return "pulled"
    if abs(lm - rm) <= 2:
        return "in-sync"
    last = float(rec.get("last_sync") or 0)
    if lm > last + 2 and rm > last + 2:
        return "conflict"
    if lm > rm:
        do_push(find_save(name), remote)
        mark(lm)
        return "pushed"
    do_pull(name, remote)
    mark(remote_mtime(remote, name))
    return "pulled"


def report(cfg: dict, name: str, status: str) -> str:
    remote = active_project(cfg)["remote"]
    msgs = {
        "missing": f"campaign {name!r} not found locally or at {remote}",
        "in-sync": f"{name}: in sync",
        "pushed": f"📤 {name}: uploaded local changes",
        "pulled": f"📥 {name}: downloaded remote changes (restart Barotrauma to see them)",
        "conflict": (
            f"⚠️ {name}: CONFLICT — local and remote both changed since last sync.\n"
            f"  Resolve with `barosync.py watch --force-push` or `--force-pull`."
        ),
    }
    msg = msgs.get(status, f"{name}: {status}")
    print(msg)
    return msg


def cmd_status(args) -> int:
    cfg = cfg_load()
    proj = active_project(cfg)
    remote = proj["remote"]
    name = args.campaign or cfg["active"].get("campaign")
    if not name:
        print("No campaign tracked. Run `barosync.py track`.")
        return 1
    lm = local_mtime(name)
    rm = remote_mtime(remote, name)
    last = float(proj.get("campaigns", {}).get(name, {}).get("last_sync") or 0)
    print(f"project  : {cfg['active']['project']}")
    print(f"campaign : {name}")
    print(f"remote   : {remote}/{name}")
    if url := drive_url(remote, name):
        print(f"drive    : {url}")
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
        verdict = "CONFLICT (both changed since last sync)"
    elif lm > rm:
        verdict = "local newer — would push"
    else:
        verdict = "remote newer — would pull"
    print(f"verdict  : {verdict}")
    return 0


def cmd_watch(args) -> int:
    cfg = cfg_load()
    name = args.campaign or cfg["active"].get("campaign")
    if not name:
        print("No campaign tracked. Run `barosync.py track` first.")
        return 1
    force = "push" if args.force_push else "pull" if args.force_pull else None
    remote = active_project(cfg)["remote"]
    print(f"Watching {name!r} ({remote}/{name}) every {args.interval}s. Ctrl-C to stop.", flush=True)
    last_status = None
    try:
        while True:
            cfg = cfg_load()
            status = reconcile(cfg, name, force)
            force = None
            if status != last_status or status in ("pushed", "pulled", "conflict"):
                print(f"[{datetime.now():%H:%M:%S}] ", end="")
                msg = report(cfg, name, status)
                if status in ("pushed", "pulled", "conflict"):
                    notify(active_project(cfg), msg)
                last_status = status
                sys.stdout.flush()
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--remote", default=None, help="override the active project's rclone remote:path")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="list local saves, newest first").set_defaults(fn=cmd_list)

    up = sub.add_parser("upload", help="upload one save to the active project (interactive if no name)")
    up.add_argument("name", nargs="?")
    up.set_defaults(fn=cmd_upload)

    dn = sub.add_parser("download", help="download one save from the active project")
    dn.add_argument("name", nargs="?")
    dn.set_defaults(fn=cmd_download)

    sub.add_parser("sync", help="upload all local saves to the active project").set_defaults(fn=cmd_sync)
    sub.add_parser("remote", help="list saves in the active project's remote").set_defaults(fn=cmd_remote)

    pj = sub.add_parser("project", help="manage projects (shared Drive folder + Discord webhook)")
    pjs = pj.add_subparsers(dest="paction", required=True)
    pjs.add_parser("list", help="list projects").set_defaults(fn=cmd_project_list)
    for verb, fn in (("new", cmd_project_new), ("set", cmd_project_set)):
        sp = pjs.add_parser(verb, help=f"{verb} a project")
        sp.add_argument("name")
        sp.add_argument("--remote", dest="proj_remote", help="rclone path to the shared Drive folder")
        sp.add_argument("--webhook", help="Discord webhook URL ('' to clear)")
        sp.add_argument("--thread-id", dest="thread_id", help="Discord thread id to post into ('' to clear)")
        sp.set_defaults(fn=fn)
    use = pjs.add_parser("use", help="switch active project")
    use.add_argument("name")
    use.set_defaults(fn=cmd_project_use)
    show = pjs.add_parser("show", help="show a project (default: active)")
    show.add_argument("name", nargs="?")
    show.set_defaults(fn=cmd_project_show)
    rm = pjs.add_parser("rm", help="remove a project (Drive folder untouched)")
    rm.add_argument("name")
    rm.set_defaults(fn=cmd_project_rm)

    tr = sub.add_parser("track", help="pick a campaign in the active project to keep in sync")
    tr.add_argument("name", nargs="?")
    tr.set_defaults(fn=cmd_track)
    sub.add_parser("untrack", help="stop tracking the active campaign").set_defaults(fn=cmd_untrack)

    st = sub.add_parser("status", help="show sync state of the tracked campaign")
    st.add_argument("campaign", nargs="?")
    st.set_defaults(fn=cmd_status)

    w = sub.add_parser("watch", help="auto-sync the tracked campaign on an interval")
    w.add_argument("campaign", nargs="?")
    w.add_argument("--interval", type=int, default=15, help="poll seconds (default 15)")
    w.add_argument("--force-push", action="store_true", help="first tick: upload local, ignore conflict")
    w.add_argument("--force-pull", action="store_true", help="first tick: download remote, ignore conflict")
    w.set_defaults(fn=cmd_watch)

    load_dotenv()
    args = p.parse_args()
    if args.cmd != "list" and not have_rclone():
        print("rclone not found on PATH. Install it and run `rclone config`.", file=sys.stderr)
        return 2
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
