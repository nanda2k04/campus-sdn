#!/usr/bin/env bash
# HA detection-latency probe. Run this in a SECOND terminal while run_ha.sh is
# up in the first (and sitting at its Mininet CLI). It finds the primary Ryu
# controller, kills it, and measures how long the backup takes to promote --
# the controller-failover detection latency for the current CAMPUS_HB_MS /
# CAMPUS_HB_MISSES setting.
#
#   sudo ./ha_probe.sh
#
# (sudo because run_ha.sh runs the controllers as root, so the kill and the
#  log reads need root.)  After it reports PROMOTED, go to the Mininet CLI and
#  run  pingall  to confirm the promoted backup still forwards the data plane,
#  then paste the "*** Results: X% dropped (R/S received)" line back.
#
# The measured latency is saved to results/ha_failover.json (latest run) and
# appended to results/ha_failover_trials.jsonl (one line per run), so the HA
# number is file-backed and reproducible. Re-run run_ha.sh + this probe a few
# times to collect a mean.
set -u
cd "$(dirname "$0")"
PRIMARY_PORT=6653
BACKUP_PORT=6654
BACKUP_LOG=ryu-backup.log
HB_MS="${CAMPUS_HB_MS:-300}"
HB_MISSES="${CAMPUS_HB_MISSES:-3}"
mkdir -p results

P=$(pgrep -f "ofp-tcp-listen-port ${PRIMARY_PORT}" || true)
B=$(pgrep -f "ofp-tcp-listen-port ${BACKUP_PORT}" || true)
if [ -z "$P" ]; then
  echo "[probe] ERROR: no primary controller on :${PRIMARY_PORT}. Is run_ha.sh up?"
  exit 1
fi
if [ -z "$B" ]; then
  echo "[probe] ERROR: no backup controller on :${BACKUP_PORT}. Is run_ha.sh up?"
  exit 1
fi
echo "[probe] primary PID=$P  backup PID=$B  (HB=${HB_MS}ms x ${HB_MISSES} misses)"

# baseline: how many promotions already in the log (should be 0).
# NB: grep -c prints 0 AND exits 1 on no matches, so DON'T use "|| echo 0"
# (that would append a second 0 and corrupt the integer compare below).
BEFORE=$(grep -c CONTROLLER_PROMOTED "$BACKUP_LOG" 2>/dev/null)
BEFORE=${BEFORE:-0}
echo "[probe] promotions in log before kill: $BEFORE  (expect 0 = no false positive)"

T_KILL=$(date +%s.%N)
echo "[probe] killing primary at ${T_KILL}"
kill "$P"

# wait for the backup to log a NEW CONTROLLER_PROMOTED
PROMO_TS=""
for _ in $(seq 1 40); do          # up to ~12s
  LINE=$(grep CONTROLLER_PROMOTED "$BACKUP_LOG" 2>/dev/null | tail -1)
  if [ -n "$LINE" ]; then
    COUNT=$(grep -c CONTROLLER_PROMOTED "$BACKUP_LOG" 2>/dev/null); COUNT=${COUNT:-0}
    if [ "$COUNT" -gt "$BEFORE" ]; then
      PROMO_TS=$(echo "$LINE" | grep -oE '"ts": [0-9.]+' | grep -oE '[0-9.]+')
      break
    fi
  fi
  sleep 0.3
done

echo
if [ -z "$PROMO_TS" ]; then
  echo "[probe] NO promotion within timeout. Primary state:"
  pgrep -f "ofp-tcp-listen-port ${PRIMARY_PORT}" >/dev/null \
      && echo "        primary STILL ALIVE (kill failed -- run this with sudo)" \
      || echo "        primary dead but backup never promoted (REAL finding)"
  echo "[probe] last backup events:"; grep EVENT "$BACKUP_LOG" | tail -6
  exit 2
fi

LAT=$(awk -v a="$T_KILL" -v b="$PROMO_TS" 'BEGIN{printf "%.3f", b-a}')
echo "[probe] PROMOTED. event ts=${PROMO_TS}  kill ts=${T_KILL}"
echo "[probe] detection latency = ${LAT} s  (ceiling = HB_MS x misses = $(awk -v m="$HB_MS" -v n="$HB_MISSES" 'BEGIN{printf "%.3f", m*n/1000.0}') s)"
pgrep -f "ofp-tcp-listen-port ${PRIMARY_PORT}" >/dev/null \
    && echo "[probe] WARNING: primary still alive?" \
    || echo "[probe] primary confirmed dead."

# ---- persist the measurement so the HA number is file-backed ----
python3 - "$T_KILL" "$PROMO_TS" "$LAT" "$HB_MS" "$HB_MISSES" "$BEFORE" <<'PY'
import json, sys, time, os
kill_ts, promo_ts, lat, hb_ms, hb_misses, before = sys.argv[1:7]
rec = {
    "kill_ts": float(kill_ts),
    "promo_ts": float(promo_ts),
    "detection_latency_s": float(lat),
    "hb_ms": int(hb_ms),
    "hb_misses": int(hb_misses),
    "ceiling_s": round(int(hb_ms) * int(hb_misses) / 1000.0, 3),
    "promotions_before_kill": int(before),
    "false_promotion": int(before) != 0,
    "wall_clock": time.strftime("%Y-%m-%dT%H:%M:%S"),
    "note": "controller-failover detection latency; data-plane pingall captured separately in Mininet CLI",
}
with open("results/ha_failover.json", "w") as fh:
    json.dump(rec, fh, indent=2)
with open("results/ha_failover_trials.jsonl", "a") as fh:
    fh.write(json.dumps(rec) + "\n")
print(f"[probe] saved -> results/ha_failover.json  (+ appended trial to results/ha_failover_trials.jsonl)")
PY

echo "[probe] NOW: in the Mininet CLI run 'pingall' to confirm the data plane,"
echo "[probe]      then paste the '*** Results: X% dropped (R/S received)' line."
