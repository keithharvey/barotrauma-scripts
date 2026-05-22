#!/usr/bin/env bash
# One-time setup: rclone + your own Google auth, then verify access to the shared folder.
set -euo pipefail
cd "$(dirname "$0")"

if [[ ! -f .env ]]; then
  cp .env.example .env
  echo "Created .env from .env.example — edit BAROTRAUMA_REMOTE if your group uses a different value."
fi
set -a; . ./.env; set +a

remote_full="${BAROTRAUMA_REMOTE:-barotrauma:BAR-Saves}"
remote_name="${remote_full%%:*}"
flags=(${BAROTRAUMA_RCLONE_FLAGS:-})

if ! command -v rclone >/dev/null 2>&1; then
  echo "rclone is not installed. Install it, then re-run ./setup.sh:"
  case "$(uname -s)" in
    Darwin) echo "  brew install rclone" ;;
    Linux)  echo "  sudo -v && curl https://rclone.org/install.sh | sudo bash   (or your package manager)" ;;
    *)      echo "  https://rclone.org/downloads/  (Windows: run this in Git Bash)" ;;
  esac
  exit 1
fi

if rclone listremotes | grep -qx "${remote_name}:"; then
  echo "rclone remote '${remote_name}:' already configured."
else
  echo "Authorizing a Google Drive remote named '${remote_name}' against YOUR Google account."
  echo "A browser window will open for sign-in."
  rclone config create "$remote_name" drive scope=drive
fi

echo "Checking access to ${remote_full} ..."
if rclone lsd "${flags[@]}" "$remote_full" >/dev/null 2>&1; then
  echo "OK — reachable."
else
  echo "Folder not visible yet. Make sure the owner has shared it with this Google account"
  echo "and that you clicked 'Add shortcut to Drive' (or set BAROTRAUMA_RCLONE_FLAGS=--drive-shared-with-me)."
  echo "Trying to create ${remote_full} (works if it's your own folder)..."
  rclone mkdir "${flags[@]}" "$remote_full" && echo "Created."
fi

echo
echo "Done. Try:"
echo "  ./barosync.py list"
echo "  ./barosync.py track          # pick a campaign to keep in sync"
echo "  ./barosync.py watch          # auto-sync it"
