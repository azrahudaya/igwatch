#!/usr/bin/env bash
# One radar run: status file, desktop notification, and a sleep lock when it is allowed.
set -u

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$HERE" || exit 1
mkdir -p logs

# Per machine settings: RADAR_EMAIL, RADAR_TARGETS, IGW_PROFILE, ...
if [ -f .env ]; then
  set -a
  . ./.env
  set +a
fi

export DISPLAY="${DISPLAY:-:0}"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=$XDG_RUNTIME_DIR/bus}"
if [ -z "${XAUTHORITY:-}" ]; then
  XAUTHORITY=$(ls "$XDG_RUNTIME_DIR"/.mutter-Xwaylandauth.* 2>/dev/null | head -1)
  export XAUTHORITY
fi

say() {
  if command -v notify-send >/dev/null 2>&1; then
    notify-send -a "Radar IG" -i "$1" "$2" "$3" 2>/dev/null || true
  fi
}

label="${RADAR_LABEL:-Radar IG}"
say system-search-symbolic "$label" "mulai $(date +%H:%M)"
printf '{"state":"running","step":"mulai","updated":"%s"}' "$(date -Iseconds)" \
  > data/run-status.json
echo $$ > data/radar.pid
trap 'rm -f data/radar.pid' EXIT

# Without a login session polkit refuses the lock and a blocking systemd-inhibit exits
# before the crawl starts, which is exactly what cron hits. Test the lock first.
INHIBIT=()
if systemd-inhibit --what=sleep:idle --who=radar-ig --why="panen info Instagram" \
     --mode=block true >/dev/null 2>&1; then
  INHIBIT=(systemd-inhibit --what=sleep:idle --who=radar-ig \
           --why="panen info Instagram" --mode=block)
fi

if [ ${#INHIBIT[@]} -gt 0 ]; then
  "${INHIBIT[@]}" .venv/bin/python nightly.py "$@" >> logs/nightly.log 2>&1
else
  .venv/bin/python nightly.py "$@" >> logs/nightly.log 2>&1
fi
code=$?

halaman=$(grep -o 'lolos saring: [0-9]*' logs/nightly.log | tail -1 | grep -o '[0-9]*')
wa=$(grep -o 'wa: [0-9]* lead' logs/nightly.log | tail -1 | grep -o '[0-9]*')
if [ $code -eq 0 ]; then
  say system-search-symbolic "$label selesai" "lead lolos ${halaman:-0}, terkirim ke WA ${wa:-0}, $(date +%H:%M)"
else
  say dialog-warning-symbolic "$label gagal" "kode $code, cek logs/nightly.log"
fi
exit $code
