#!/bin/sh
# From a fresh clone to a working 2PixelPilot.app in one command.
#
#   scripts/install.sh            Python brain in .venv + 2PixelPilot.app (release build)
#   scripts/install.sh --debug    faster debug build of the app
#   scripts/install.sh --brain    only the Python brain (no Swift build)
#   scripts/install.sh --open     open 2PixelPilot.app when done
#   PIXELPILOT_VARIANT=dev scripts/install.sh
#                                 2PixelPilot Dev, put in the Applications folder (make dev)
#   PIXELPILOT_SIGNING=adhoc scripts/install.sh
#                                 ad-hoc signature (make app-adhoc)
#
# The app is signed with a stable identity by default, so macOS keeps its
# permissions when you rebuild (public #831; see app/scripts/bundle.sh for
# which identity, and the build output for how to undo it).
#
# Needs macOS 14+, the Command Line Tools (Swift 6) and Python 3.11+ (or uv,
# which fetches Python for you). Installs pinned dependencies only, into
# .venv inside this folder. Writes one small file that tells the app where
# its brain lives: ~/Library/Application Support/2PixelPilot/brain.json.
# Only 2PixelPilot Dev goes to the Applications folder; nothing else is
# installed system-wide and no key is asked for here.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

APP_BUILD=1
OPEN=0
for arg in "$@"; do
  case "$arg" in
    --debug) PIXELPILOT_CONFIG=debug; export PIXELPILOT_CONFIG ;;
    --brain) APP_BUILD=0 ;;
    --open) OPEN=1 ;;
    -h|--help) sed -n '2,22p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg (see --help)"; exit 2 ;;
  esac
done

step() { printf '\n==> %s\n' "$1"; }
fail() { printf '\nerror: %s\n' "$1" >&2; exit 1; }
START=$(date +%s)

[ "$(uname -s)" = Darwin ] || fail "2PixelPilot runs on macOS only."
MACOS_MAJOR=$(sw_vers -productVersion | cut -d. -f1)
[ "$MACOS_MAJOR" -ge 14 ] || fail "2PixelPilot needs macOS 14 or newer (this Mac has $(sw_vers -productVersion))."

# ---------------------------------------------------------------- Python brain
step "Python brain (.venv)"
VENV="$ROOT/.venv"
UV="$(command -v uv || true)"
pick_python() {
  for name in python3.13 python3.12 python3.11 python3; do
    p="$(command -v "$name" || true)"
    [ -n "$p" ] || continue
    if "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
      echo "$p"; return 0
    fi
  done
  return 1
}
if [ ! -x "$VENV/bin/python" ] || ! "$VENV/bin/python" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
  rm -rf "$VENV"
  if [ -n "$UV" ]; then
    # On-device speech has no wheels for 3.14 yet: prefer 3.12 or 3.13 if one is here.
    "$UV" venv --quiet --no-python-downloads --python ">=3.12,<3.14" "$VENV" 2>/dev/null \
      || "$UV" venv --quiet --python ">=3.11" "$VENV"
  else
    PY="$(pick_python)" || fail "Python 3.11 or newer is missing. Install uv (https://docs.astral.sh/uv/) or Python from python.org or Homebrew (brew install python)."
    "$PY" -m venv "$VENV"
  fi
fi
echo "    $("$VENV/bin/python" --version) at $VENV"
# On-device speech (the local-stt extra, pinned in pyproject.toml) is installed
# here when this Python has its wheels (3.12 or 3.13). Nothing installs Python
# packages later: Settings > Voice only downloads the model files.
TARGET="$ROOT"
if "$VENV/bin/python" -c 'import sys; sys.exit(0 if (3, 12) <= sys.version_info[:2] < (3, 14) else 1)' 2>/dev/null; then
  TARGET="$ROOT[local-stt]"
fi
if [ -n "$UV" ]; then
  "$UV" pip install --quiet --python "$VENV/bin/python" -e "$TARGET"
else
  "$VENV/bin/python" -m pip install --quiet --disable-pip-version-check -e "$TARGET"
fi
"$VENV/bin/python" -m pixelpilot.cli --version >/dev/null || fail "the brain did not import; see the pip output above"
echo "    brain installed (pinned dependencies)"

# Tell the app where its brain is. Paths only, never keys.
APP_TITLE="2PixelPilot"
if [ "${PIXELPILOT_VARIANT:-}" = dev ]; then APP_TITLE="2PixelPilot Dev"; fi  # make dev
SUPPORT="$HOME/Library/Application Support/$APP_TITLE"
mkdir -p "$SUPPORT"
"$VENV/bin/python" -c 'import json, sys; json.dump({"python": sys.argv[1], "root": sys.argv[2]}, open(sys.argv[3], "w"), indent=2)' \
  "$VENV/bin/python" "$ROOT" "$SUPPORT/brain.json"
echo "    recorded in $SUPPORT/brain.json"

# ---------------------------------------------------------------- Swift app
if [ "$APP_BUILD" = 1 ]; then
  step "2PixelPilot.app (Swift)"
  command -v swift >/dev/null 2>&1 || fail "Swift is missing. Install the Command Line Tools: xcode-select --install"
  SWIFT_VERSION=$(swift --version 2>/dev/null | sed -n 's/.*Swift version \([0-9]*\)\..*/\1/p' | head -1)
  [ "${SWIFT_VERSION:-0}" -ge 6 ] || fail "Swift 6 or newer is needed (found: $(swift --version 2>&1 | head -1)). Update the Command Line Tools."
  # A source build keeps its permissions across rebuilds unless told otherwise.
  PIXELPILOT_SIGNING="${PIXELPILOT_SIGNING:-stable}" "$ROOT/app/scripts/bundle.sh"
fi

# 2PixelPilot Dev goes to the Applications folder. macOS finds no app that sits
# in a temporary folder, and System Settings then leaves it out of the privacy
# lists without a word; the + button there opens on Applications too.
BUILT="$ROOT/app/build/$APP_TITLE.app"
APP="$BUILT"
if [ "$APP_BUILD" = 1 ] && [ "${PIXELPILOT_VARIANT:-}" = dev ]; then
  APPS="${PIXELPILOT_APPLICATIONS:-/Applications}"
  [ -w "$APPS" ] || APPS="$HOME/Applications"
  mkdir -p "$APPS"
  APP="$APPS/$APP_TITLE.app"
  step "$APP"
  # A copy still running would keep the old build (and only come to the front).
  running() { pgrep -f "/$APP_TITLE.app/Contents/MacOS/" >/dev/null 2>&1; }
  if running; then
    osascript -e "tell application id \"io.github.tamanhansalia.pixelpilot.app.dev\" to quit" >/dev/null 2>&1 || true
    for _ in 1 2 3 4 5; do running || break; sleep 1; done
    # macOS may not let this terminal ask the app to quit.
    if running; then pkill -f "/$APP_TITLE.app/Contents/MacOS/" 2>/dev/null || true; sleep 1; fi
  fi
  # Whole copy first, then swap, so a failed copy leaves the old app in place.
  rm -rf "$APPS/.$APP_TITLE.new"
  ditto "$BUILT" "$APPS/.$APP_TITLE.new"
  codesign --verify --strict "$APPS/.$APP_TITLE.new" || fail "the copy in $APPS is damaged; the old app was kept"
  rm -rf "$APP"
  mv "$APPS/.$APP_TITLE.new" "$APP"
  rm -rf "$BUILT"  # one copy only: two with the same id confuse the privacy lists
  /System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$APP" || true
  echo "    installed, so System Settings can list it"
fi

# ---------------------------------------------------------------- done
END=$(date +%s)
step "Ready in $((END - START)) s"
if [ "$APP_BUILD" = 1 ]; then
  echo "    open \"${APP#"$ROOT/"}\"     the app starts its brain by itself"
fi
echo "    make doctor                     check permissions and keys, with fixes in plain words"
echo "    make brain                      run the brain by hand (for the CLI or another client)"
if [ "$OPEN" = 1 ] && [ "$APP_BUILD" = 1 ]; then
  # A copy still running from the last build would only come to the front.
  if pgrep -f "$APP/Contents/MacOS/" >/dev/null 2>&1; then
    osascript -e "tell application \"$APP\" to quit" >/dev/null 2>&1 || true
    for _ in 1 2 3 4 5 6 7 8 9 10; do pgrep -f "$APP/Contents/MacOS/" >/dev/null 2>&1 || break; sleep 1; done
  fi
  # macOS may not let this terminal ask the app to quit.
  pkill -f "$APP/Contents/MacOS/" 2>/dev/null && sleep 1
  open "$APP"
fi
