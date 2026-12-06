#!/usr/bin/env bash
# Datapath-local fast-failover (FF + BFD) recovery benchmark, with the controller
# HELD OUT (CAMPUS_NO_REROUTE=1) so the ONLY thing that can recover a cut is the
# local FF bucket swap driven by BFD liveness.  Runs >=5 trials and reports the
# recovery time + consistency.  Results -> results/local_ff_bfd.json.
#
#   sudo cpupower frequency-set -g performance     # pin CPU first (timing)
#   sudo ./run_ff_bfd.sh
#
# sir's note: BFD need not be fast -- a STABLE 100 ms timer (detection ~300 ms)
# gives a clean, repeatable number.  Override with CAMPUS_BFD_MS / FFBFD_TRIALS.
set -u
cd "$(dirname "$0")"
PORT=6653; API=8080
export CAMPUS_PODS=6 CAMPUS_ACCESS_PER_POD=6 CAMPUS_HOSTS_PER_ACCESS=2 CAMPUS_CORES=4
# controller: install FF groups, but do NOT reroute on failure (isolate local FF)
export CAMPUS_FF=1 CAMPUS_NO_REROUTE=1

echo "[ffbfd] cleaning stale state"; mn -c >/dev/null 2>&1
echo "[ffbfd] starting Ryu (CAMPUS_NO_REROUTE=1, FF groups) -> ryu.log"
./ryu-venv/bin/ryu-manager --observe-links --ofp-tcp-listen-port "$PORT" \
    --wsapi-port "$API" controller.py > ryu.log 2>&1 &
RYU_PID=$!
trap 'kill $RYU_PID 2>/dev/null; mn -c >/dev/null 2>&1' EXIT
for _ in $(seq 1 30); do ss -ltn 2>/dev/null | grep -q ":$PORT" && break; sleep 0.5; done
echo "[ffbfd] Ryu up (OpenFlow :$PORT). Running the local-FF+BFD benchmark..."

# topology: BFD ON, SCOPED to the ingress access switch's uplinks (CAMPUS_BFD_ONLY=
# a1_1) so the sessions stay rock-stable -- arming all 276 interfaces on one host
# makes BFD flap under CPU contention and wrecks consistency.  The benchmark injects
# a SILENT failure (carrier stays up), so the BFD timeout (mult x min_rx ~= 300 ms)
# is the ONLY detector -> BFD genuinely triggers the local FF swap, repeatably.
CAMPUS_BFD=1 CAMPUS_BFD_MS="${CAMPUS_BFD_MS:-100}" \
  CAMPUS_BFD_MULT="${CAMPUS_BFD_MULT:-3}" \
  CAMPUS_BFD_ONLY="${CAMPUS_BFD_ONLY:-a1_1}" \
  CAMPUS_BFD_SETTLE="${CAMPUS_BFD_SETTLE:-20}" \
  FFBFD_TRIALS="${FFBFD_TRIALS:-10}" \
  python3 topology.py --test ffbfd --controller-port "$PORT" \
    --pods 6 --access-per-pod 6 --hosts-per-access 2 --cores 4

echo "[ffbfd] done -> results/local_ff_bfd.json"
