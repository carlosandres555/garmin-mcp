#!/bin/bash
# Instala garmin-mcp como LaunchDaemon de macOS: arranca al encender el equipo (sin iniciar sesión),
# corre con TU usuario (no root) y se reinicia solo si se cae.
# Uso: sudo ./deploy/install-launchd.sh        Desinstalar: sudo ./deploy/install-launchd.sh --uninstall
set -euo pipefail

LABEL="com.garmin-mcp.server"
PLIST="/Library/LaunchDaemons/${LABEL}.plist"

if [[ $EUID -ne 0 ]]; then echo "Ejecuta con sudo"; exit 1; fi
RUN_USER="${SUDO_USER:?Ejecuta con sudo desde tu usuario, no como root directo}"
RUN_HOME=$(dscl . -read "/Users/$RUN_USER" NFSHomeDirectory | awk '{print $2}')
REPO="$(cd "$(dirname "$0")/.." && pwd)"
BIN="$REPO/.venv/bin/garmin-mcp"
LOG="$RUN_HOME/Library/Logs/garmin-mcp.log"

if [[ "${1:-}" == "--uninstall" ]]; then
  launchctl bootout system "$PLIST" 2>/dev/null || true
  rm -f "$PLIST"; echo "Desinstalado."; exit 0
fi

[[ -x "$BIN" ]] || { echo "No existe $BIN. Instala primero: python3 -m venv .venv && .venv/bin/pip install -e ."; exit 1; }
[[ -f "$REPO/.env" ]] || { echo "Falta $REPO/.env (copia .env.example)"; exit 1; }

cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>${LABEL}</string>
  <key>ProgramArguments</key><array><string>${BIN}</string></array>
  <key>WorkingDirectory</key><string>${REPO}</string>
  <key>UserName</key><string>${RUN_USER}</string>
  <key>EnvironmentVariables</key><dict><key>HOME</key><string>${RUN_HOME}</string></dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>StandardOutPath</key><string>${LOG}</string>
  <key>StandardErrorPath</key><string>${LOG}</string>
</dict>
</plist>
PLIST
chown root:wheel "$PLIST"; chmod 644 "$PLIST"
sudo -u "$RUN_USER" touch "$LOG"

launchctl bootout system "$PLIST" 2>/dev/null || true
launchctl bootstrap system "$PLIST"
sleep 3
if curl -fsS "http://127.0.0.1:$(grep -E '^MCP_PORT=' "$REPO/.env" | cut -d= -f2 || echo 8765)/health" >/dev/null; then
  echo "✓ garmin-mcp corriendo. Logs: $LOG"
else
  echo "✗ No responde todavía. Revisa: tail -50 $LOG"
fi
