#!/bin/bash
set -euo pipefail

umask 077
BOLO_DIR="$(cd "$(dirname "$0")" && pwd)"

echo "Installing Bolo - voice dictation for macOS"
echo "============================================"

if ! command -v cargo &>/dev/null; then
  echo "ERROR: Rust/Cargo is required. Install from https://rustup.rs"
  exit 1
fi

if ! command -v python3 &>/dev/null; then
  echo "ERROR: Python 3 is required. Install it from https://www.python.org/downloads/macos/"
  exit 1
fi

# whisper.cpp builds with cmake, the audio processing library with meson and
# ninja. Check here so a missing tool does not fail the build minutes later.
missing_tools=()
# The Rust build runs $CMAKE instead of cmake when it is set.
command -v "${CMAKE:-cmake}" &>/dev/null || missing_tools+=(cmake)
for tool in meson ninja; do
  command -v "$tool" &>/dev/null || missing_tools+=("$tool")
done
if [ "${#missing_tools[@]}" -gt 0 ]; then
  echo "ERROR: Bolo needs these build tools: ${missing_tools[*]}"
  echo "Install them with Homebrew (https://brew.sh), then run ./install.sh again:"
  echo "  brew install ${missing_tools[*]}"
  exit 1
fi

chmod +x "$BOLO_DIR/ensure-python-env.sh"
helper_python="$("$BOLO_DIR/ensure-python-env.sh" --sync)"

echo "Building Rust binary..."
cargo build --release

# Key resolution: TELNYX_API_KEY exported in the environment, then the
# value already saved in ~/.bolo/env, then an
# interactive prompt. Telnyx is the only speech provider.
existing_key="${TELNYX_API_KEY:-}"
if [ -z "$existing_key" ] && [ -f "$HOME/.bolo/env" ]; then
  existing_key="$(grep '^TELNYX_API_KEY=' "$HOME/.bolo/env" 2>/dev/null | head -1 | cut -d= -f2- | sed 's/^"//; s/"$//' || true)"
fi

mkdir -p "$HOME/.bolo"
chmod 700 "$HOME/.bolo"

if [ -z "$existing_key" ]; then
  echo ""
  echo "You need a TELNYX_API_KEY to use Bolo (get one at https://telnyx.com)."
  while [ -z "$existing_key" ]; do
    if ! IFS= read -r -s -p "Paste your TELNYX_API_KEY here: " key; then
      echo ""
      echo "Install cancelled. An API key is required."
      exit 1
    fi
    echo ""
    if [[ "$key" =~ [^[:space:]] ]]; then
      existing_key="$key"
    else
      echo "API key is required. Paste a nonempty key or press Control-C to cancel."
    fi
  done
fi

key_name="TELNYX_API_KEY"
echo "Writing ${key_name} to ~/.bolo/env..."
escaped_key="${existing_key//\\/\\\\}"
escaped_key="${escaped_key//\"/\\\"}"
env_file="$HOME/.bolo/env"
env_tmp="$(mktemp "$HOME/.bolo/env.tmp.XXXXXX")"
key_written=false
if [ -f "$env_file" ]; then
  while IFS= read -r line || [ -n "$line" ]; do
    if [[ "$line" == "$key_name="* ]]; then
      printf '%s="%s"\n' "$key_name" "$escaped_key" >> "$env_tmp"
      key_written=true
    else
      printf '%s\n' "$line" >> "$env_tmp"
    fi
  done < "$env_file"
fi
if [ "$key_written" = false ]; then
  printf '%s="%s"\n' "$key_name" "$escaped_key" >> "$env_tmp"
fi
chmod 600 "$env_tmp"
mv "$env_tmp" "$env_file"

COMMAND_FILE="$BOLO_DIR/start-bolo.command"
chmod +x "$COMMAND_FILE" "$BOLO_DIR/start-bolo.sh" "$BOLO_DIR/restart.sh" "$BOLO_DIR/update.sh" "$BOLO_DIR/ensure-python-env.sh"

if ! osascript - "$COMMAND_FILE" <<'APPLESCRIPT'
on run argv
  set commandPath to item 1 of argv
  tell application "System Events"
    repeat with loginItem in every login item
      try
        -- Install hygiene: a stale DMG bundle's login item must never
        -- race this launcher at boot (2026-10-19 incident: the bundle
        -- launched first, held the microphone, and failed every
        -- dictation). Only the app-bundle spelling is removed; the
        -- command launcher being registered below is this script's own.
        if path of loginItem is "/Applications/Bolo.app" then delete loginItem
      end try
    end repeat
    repeat with loginItem in every login item
      try
        if path of loginItem is commandPath then delete loginItem
      end try
    end repeat
    make new login item at end of login items with properties {path:commandPath, hidden:false}
  end tell
end run
APPLESCRIPT
then
  echo "ERROR: Bolo could not register its login item."
  exit 1
fi

echo ""
echo "Starting Bolo now..."
if ! open "$COMMAND_FILE"; then
  echo "ERROR: Bolo could not be launched."
  exit 1
fi
RUNTIME_DIR="${BOLO_RUNTIME_DIR:-/tmp}"
BIN="$BOLO_DIR/target/release/bolo"
launch_verified=false
for _ in {1..20}; do
  supervisor_pid="$(cat "$RUNTIME_DIR/bolo-supervisor.pid" 2>/dev/null || true)"
  if [ -n "$supervisor_pid" ] && kill -0 "$supervisor_pid" 2>/dev/null && pgrep -f "$BIN" >/dev/null 2>&1; then
    launch_verified=true
    break
  fi
  sleep 0.25
done
if [ "$launch_verified" = false ]; then
  echo "ERROR: Bolo did not stay running. Check $RUNTIME_DIR/bolo.log"
  exit 1
fi
echo ""
echo "Done. Bolo is running from the Rust runtime."
echo ""
echo "Provider: Telnyx. Dictation streams Deepgram flux live and finalizes"
echo "with Telnyx-hosted whisper-large-v3-turbo; the Telnyx inference API"
echo "handles LLM cleanup."
echo "Grant two permissions when prompted or in System Settings:"
echo " 1. Accessibility for the Python interpreter Bolo uses:"
echo "    $helper_python"
echo "    Add that executable in Privacy & Security > Accessibility."
echo " 2. Microphone"
echo ""
echo "Usage: Hold your selected hotkey anywhere to dictate. Release to transcribe and paste."
echo ""
echo "First run will ask you to pick a hotkey. You can change it later in ~/.bolo/env"
echo "Bolo automatically copies text to your clipboard. Nothing is lost."
echo "Restart later with: ./restart.sh"
echo "Logs: tail -f /tmp/bolo.log"
