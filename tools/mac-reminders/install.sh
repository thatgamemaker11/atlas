#!/bin/zsh
# ATLAS: send Apple Reminders from this Mac to the ATLAS dashboard every 15 minutes.
# Run on the Mac:  zsh install.sh
# Needs: Homebrew, and the Mac able to reach ATLAS (e.g. Tailscale).
# Point it at your ATLAS dashboard:  ATLAS_URL=http://<atlas-host>:8800 zsh install.sh Undo with:  zsh install.sh --uninstall
set -euo pipefail

URL="${ATLAS_URL:-http://atlas.local:8800}/api/reminders/sync"
DIR="$HOME/.atlas"
PLIST="$HOME/Library/LaunchAgents/com.atlas.reminders-sync.plist"
LOG="$HOME/Library/Logs/atlas-reminders.log"
LABEL="com.atlas.reminders-sync"

if [[ "${1:-}" == "--uninstall" ]]; then
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  rm -rf "$PLIST" "$DIR/reminders-sync.sh" "$DIR/reminders.key" "$DIR/AtlasReminders.app"
  echo "Removed. (reminders-cli itself is still installed: brew uninstall reminders-cli)"
  exit 0
fi

# 1. The CLI
if ! command -v reminders >/dev/null; then
  command -v brew >/dev/null || { echo "Install Homebrew first: https://brew.sh"; exit 1; }
  echo "Installing reminders-cli…"
  brew install keith/formulae/reminders-cli
fi
BIN="$(command -v reminders)"

# 2. The shared key (same REMINDERS_KEY the iPhone Shortcut uses)
mkdir -p "$DIR"; chmod 700 "$DIR"
if [[ ! -s "$DIR/reminders.key" ]]; then
  echo -n "Paste the ATLAS reminders key (input hidden): "
  read -rs KEY; echo
  [[ -n "$KEY" ]] || { echo "No key given."; exit 1; }
  print -r -- "$KEY" > "$DIR/reminders.key"; chmod 600 "$DIR/reminders.key"
fi

# 3. The sync script
cat > "$DIR/reminders-sync.sh" <<EOF
#!/bin/zsh
# Sends open reminders as reminders-cli JSON to ATLAS.
set -o pipefail
echo "\$(date '+%F %T') syncing"
"$BIN" show-all --format json \\
  | /usr/bin/curl -fsS -m 30 -H "X-Atlas-Key: \$(cat "$DIR/reminders.key")" \\
      -H "Content-Type: application/json" --data-binary @- "$URL"
echo
EOF
chmod 700 "$DIR/reminders-sync.sh"

# 4. First run here in Terminal: macOS asks for Reminders access now. Click OK / Allow.
echo "Running a first sync (allow Reminders access if macOS asks)…"
if ! "$DIR/reminders-sync.sh"; then
  echo "First sync failed. Check: Tailscale is connected, the key is right,"
  echo "and System Settings > Privacy & Security > Reminders allows Terminal."
  exit 1
fi

# 5. A tiny app that runs the sync. macOS silently denies Reminders to scripts started in the
#    background, but it asks once for an app and remembers the answer.
APP="$DIR/AtlasReminders.app"
rm -rf "$APP"
osacompile -o "$APP" \
  -e 'try' \
  -e "do shell script \"/bin/zsh '$DIR/reminders-sync.sh' >> '$LOG' 2>&1\"" \
  -e 'end try'
PL="$APP/Contents/Info.plist"
WHY="ATLAS reads your open reminders to show them on the dashboard."
plutil -replace LSUIElement -bool true "$PL"   # no Dock icon
plutil -replace CFBundleIdentifier -string "com.atlas.reminders" "$PL"
plutil -replace NSRemindersUsageDescription -string "$WHY" "$PL"
plutil -replace NSRemindersFullAccessUsageDescription -string "$WHY" "$PL"
codesign --force --sign - "$APP" >/dev/null 2>&1 || true

echo "Running the sync app once: click OK / Allow when macOS asks about Reminders…"
open -W -g "$APP"
echo "Last log lines:"; tail -3 "$LOG"

# 6. Every 15 minutes in the background, and at login
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>/usr/bin/open</string><string>-g</string><string>-j</string><string>$APP</string></array>
  <key>StartInterval</key><integer>900</integer>
  <key>RunAtLoad</key><true/>
</dict></plist>
EOF
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"

echo "Done. Background sync every 15 min. Log: $LOG"
