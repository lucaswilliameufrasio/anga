#!/usr/bin/env bash
# Desktop prototype without new dependencies: start (or reuse) the Compose
# distribution and open the web client in a chromeless app window of an
# installed Chromium-family browser, with its own profile directory.
#   prototypes/desktop/launch.sh
# ANGA_BROWSER overrides the browser binary. Without a display, verify it with
#   xvfb-run -a sh -c 'prototypes/desktop/launch.sh & sleep 20; import -window root out.png'
# See docs/desktop.md.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
URL="http://${ANGA_WEB_BIND:-127.0.0.1}:${ANGA_WEB_PORT:-3000}/"
PROFILE="${XDG_DATA_HOME:-$HOME/.local/share}/anga/desktop-profile"

if ! curl -fsS -o /dev/null "$URL" 2>/dev/null; then
    "$ROOT/scripts/dist.sh" secrets >/dev/null
    "$ROOT/scripts/dist.sh" up
fi
browser="${ANGA_BROWSER:-}"
if [ -z "$browser" ]; then
    for candidate in chromium chromium-browser google-chrome brave brave-browser microsoft-edge; do
        if command -v "$candidate" >/dev/null; then browser="$candidate"; break; fi
    done
fi
if [ -z "$browser" ]; then
    echo "no Chromium-family browser found; opening the default browser" >&2
    exec xdg-open "$URL"
fi
mkdir -p "$PROFILE"
exec "$browser" --user-data-dir="$PROFILE" --app="$URL" --window-size=1440,900
