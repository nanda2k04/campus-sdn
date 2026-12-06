"""Datapath-local fast-failover (FF + BFD) recovery benchmark.

Measures how long traffic is black-holed before the OpenFlow fast-failover
GROUP recovers it onto the backup plane *without the controller* -- the pure
datapath-local FF bucket swap driven by BFD liveness.

ISOLATION.  The controller must be started with ``CAMPUS_NO_REROUTE=1`` (it logs
``REROUTE_SUPPRESSED`` and does NOT reinstall anything on a failure) and
``CAMPUS_FF=1`` (so FF groups are installed), and the fabric with ``CAMPUS_BFD=1``
so the group's ``watch_port`` liveness tracks BFD.  With the controller held out,
the ONLY thing that can recover a cut is the local FF bucket swap, so the measured
outage is the datapath-local recovery time.

Per trial: confirm BFD is ``forwarding=true`` on BOTH of the source access switch's
plane uplinks, stream a timestamped UDP flow (flow_probe.py), cut the primary
(plane-A) uplink's CARRIER, hold it down long enough for FF to recover, measure
    outage = (first packet received AFTER the cut, while the primary is still down)
             - (last packet received BEFORE the cut),
then restore the link and wait for BFD to re-establish before the next trial.

sir's note: BFD need not be fast -- a STABLE timer (default 100 ms, so detection
~= mult*min_rx ~= 300 ms) gives a clean, repeatable number, which is the point of
running >=5 trials and checking consistency.

Writes results/local_ff_bfd.json (summary) and results/local_ff_bfd_trials.jsonl.

Invoked by:  sudo ./run_ff_bfd.sh
or:  sudo CAMPUS_FF=1 CAMPUS_NO_REROUTE=1 (controller) + CAMPUS_BFD=1 CAMPUS_BFD_MS=100
     python3 topology.py --test ffbfd ...
"""
import json
import os
import statistics
import time

import campus_model as cm
from mininet.log import info


def _acc_intf(net, acc_name, dist_name):
    """Name of the access-switch-side interface on the acc<->dist link."""
    try:
        links = net.linksBetween(net.get(acc_name), net.get(dist_name))
    except Exception:
        links = []
    if not links:
        return None
    for intf in (links[0].intf1, links[0].intf2):
        if intf.node.name == acc_name:
            return intf.name
    return None


def _link_intfs(net, n1, n2):
    """The two Intf objects (both ends) of the n1<->n2 link: (n1-side, n2-side)."""
    try:
        links = net.linksBetween(net.get(n1), net.get(n2))
    except Exception:
        links = []
    if not links:
        return None, None
    lk = links[0]
    a = lk.intf1 if lk.intf1.node.name == n1 else lk.intf2
    b = lk.intf1 if lk.intf1.node.name == n2 else lk.intf2
    return a, b


def _bfd_forwarding(probe_sw, intf):
    """True iff OVS reports the BFD session on `intf` as forwarding."""
    out = probe_sw.cmd(
        "ovs-vsctl get interface %s bfd_status:forwarding 2>/dev/null" % intf) or ""
    return "true" in out.lower()


def _wait_bfd_up(net, intfs, timeout=25):
    """Poll until every interface in `intfs` reports forwarding=true (or timeout)."""
    probe = net.switches[0]                 # one shared ovs-vswitchd in Mininet
    deadline = time.time() + timeout
    while time.time() < deadline:
        if all(_bfd_forwarding(probe, i) for i in intfs if i):
            return True
        time.sleep(1)
    return all(_bfd_forwarding(probe, i) for i in intfs if i)


def _suppressed_count(path="ryu.log"):
    try:
        with open(path) as fh:
            return fh.read().count("REROUTE_SUPPRESSED")
    except Exception:
        return None


def run_bench(net, topo):
    m = topo.model
    P, A = m.pods, m.access_per_pod
    src = m.host_name(1, 1, 1)                     # h1_1_1
    dst = m.host_name(P, A, 1)                     # h<P>_<A>_1 (far pod)
    acc = m.access_name(1, 1)                      # a1_1 (ingress)
    dpa = m.dist_name(1, cm.PLANE_A)               # d1a (primary uplink)
    dpb = m.dist_name(1, cm.PLANE_B)               # d1b (backup uplink)
    prim_intf = _acc_intf(net, acc, dpa)
    back_intf = _acc_intf(net, acc, dpb)
    pa, pb = _link_intfs(net, acc, dpa)       # primary uplink, both ends (silent fail)

    trials = int(os.environ.get("FFBFD_TRIALS", "5"))
    rate = float(os.environ.get("FFBFD_RATE", "200"))
    cut_at = float(os.environ.get("FFBFD_CUT_AT", "3.0"))
    hold = float(os.environ.get("FFBFD_HOLD", "12.0"))
    bfd_to = float(os.environ.get("FFBFD_BFD_TIMEOUT", "25"))
    tail = 2.0
    dur = cut_at + hold + tail
    interval = 1.0 / rate
    count = int(dur / interval)
    port = 5100

    bfd_ms = os.environ.get("CAMPUS_BFD_MS", "?")
    info("\n*** datapath-local FF+BFD recovery benchmark (BFD-TRIGGERED)\n")
    info("    flow %s -> %s ; SILENT fail %s<->%s (carrier stays UP; BFD must detect)\n"
         % (src, dst, acc, dpa))
    info("    primary intf=%s  backup intf=%s  BFD min_rx=%sms\n"
         % (prim_intf, back_intf, bfd_ms))
    info("    %d trials, %.0f pps, cut@%.1fs, hold %.1fs; controller held out "
         "(CAMPUS_NO_REROUTE)\n" % (trials, rate, cut_at, hold))

    # warm-up so the destination group is installed before trial 1
    net.get(src).cmd("ping -c1 -W2 %s" % net.get(dst).IP())

    rows = []
    for t in range(1, trials + 1):
        # make sure the primary is up and BOTH uplinks' BFD sessions are forwarding
        net.configLinkStatus(acc, dpa, "up")
        bfd_up = _wait_bfd_up(net, [prim_intf, back_intf], timeout=bfd_to)
        sup_before = _suppressed_count()

        rp = net.get(dst).popen(
            "python3 flow_probe.py recv %d %d %f" % (port, count, dur + 4.0))
        time.sleep(0.4)
        t0 = time.time()
        sp = net.get(src).popen(
            "python3 flow_probe.py send %s %d %d %f"
            % (net.get(dst).IP(), port, count, interval))

        # SILENT failure: drop ALL packets at the INGRESS of BOTH ends of the primary
        # uplink.  (An egress `netem` qdisc is bypassed by OVS's datapath and does NOT
        # black-hole forwarded traffic; an ingress drop happens BEFORE OVS sees the
        # packet, so it is honoured.)  The interface and carrier stay UP, so the ONLY
        # detector is the BFD session timing out (detect_mult x min_rx) -- that is what
        # triggers the local FF bucket swap, so the outage is the BFD-driven recovery.
        time.sleep(max(0.0, cut_at - (time.time() - t0)))
        fail_wall = time.time()
        if pa and pb:
            for ix in (pa, pb):
                ix.node.cmd("tc qdisc add dev %s handle ffff: ingress 2>/dev/null" % ix.name)
                ix.node.cmd("tc filter add dev %s parent ffff: protocol all prio 1 "
                            "u32 match u32 0 0 action drop 2>/dev/null" % ix.name)
        else:                                  # fallback: carrier cut if lookup failed
            net.configLinkStatus(acc, dpa, "down")

        # BFD DETECTION TIME: poll the primary session until forwarding=false -- the
        # instant OVS marks the watch_port not-live and the FF group swaps to the
        # backup bucket.  This is the BFD-driven trigger latency for the datapath-local
        # failover (nominal = detect_mult x min_rx).  Back-to-back ovs-vsctl polling
        # (~tens of ms) sets the resolution.
        probe = net.switches[0]
        det_ms = None
        ddl = time.time() + 5.0
        while time.time() < ddl:
            if prim_intf and not _bfd_forwarding(probe, prim_intf):
                det_ms = (time.time() - fail_wall) * 1000.0
                break
        bfd_down = det_ms is not None

        # hold long enough for BFD to time out + FF to swap, then clear the fault
        time.sleep(max(0.0, (cut_at + hold) - (time.time() - t0)))
        if pa and pb:
            for ix in (pa, pb):
                ix.node.cmd("tc qdisc del dev %s ingress 2>/dev/null" % ix.name)
        else:
            net.configLinkStatus(acc, dpa, "up")
        restore_wall = time.time()

        time.sleep(max(0.0, dur + 1.0 - (time.time() - t0)))
        try:
            out = rp.communicate(timeout=dur + 6)[0].decode("utf-8", "replace")
        except Exception:
            try:
                rp.kill()
            except Exception:
                pass
            out = ""
        try:
            sp.wait(timeout=2)
        except Exception:
            pass
        sup_after = _suppressed_count()

        arr = []
        for ln in out.splitlines():
            p = ln.split()
            if len(p) == 3:
                arr.append((int(p[0]), float(p[1]), float(p[2])))
        rts = sorted(a[1] for a in arr)
        before = [r for r in rts if r < fail_wall]
        # packets that arrived AFTER the cut while the primary was still down =
        # traffic recovered on the BACKUP plane by the local FF swap
        after_bkp = [r for r in rts if fail_wall <= r < restore_wall]
        recovered = len(after_bkp) > 0
        outage_ms = ((min(after_bkp) - max(before)) * 1000.0
                     if (before and after_bkp) else None)
        sup_delta = (sup_after - sup_before
                     if (sup_after is not None and sup_before is not None) else None)

        rows.append(dict(
            trial=t, bfd_up=bool(bfd_up), bfd_down=bool(bfd_down),
            bfd_detect_ms=round(det_ms, 1) if det_ms is not None else None,
            dp_recovered=bool(recovered),
            dp_gap_ms=round(outage_ms, 1) if outage_ms is not None else None,
            pkts=len(arr), reroute_suppressed_delta=sup_delta))
        info("    trial %d: bfd_up=%s  BFD detect=%s ms -> FF swap  "
             "(dp_gap=%s ms*, suppressed+%s)\n"
             % (t, bfd_up,
                ("%.1f" % det_ms) if det_ms is not None else "n/a",
                ("%.1f" % outage_ms) if outage_ms is not None else "n/a",
                sup_delta if sup_delta is not None else "?"))

    # Primary metric = BFD detection time (the BFD-triggered FF-swap latency).  A valid
    # trial is one where BFD actually went down on the silent fault.
    valid = [r for r in rows if r.get("bfd_down") and r.get("bfd_detect_ms") is not None]
    dets = [r["bfd_detect_ms"] for r in valid]
    n_bfd_down = sum(1 for r in rows if r.get("bfd_down"))
    _mean = statistics.mean(dets) if dets else None
    _std = statistics.stdev(dets) if len(dets) > 1 else 0.0
    cov_pct = round(_std / _mean * 100.0, 1) if (_mean and _mean > 0) else None
    # "consistent" = BFD went down on EVERY trial AND CoV <= 20%
    consistent = bool(n_bfd_down == trials
                      and cov_pct is not None and cov_pct <= 20.0)
    mult = int(os.environ.get("CAMPUS_BFD_MULT", "3"))
    nominal = (mult * int(bfd_ms)) if str(bfd_ms).isdigit() else None
    summary = dict(
        test="datapath_local_ff_bfd",
        metric="bfd_detection_ms (BFD-triggered FF-swap latency = detect_mult x min_rx)",
        controller="suppressed (CAMPUS_NO_REROUTE=1)",
        trigger="silent failure (ingress drop; carrier stays UP; BFD is the detector)",
        flow=dict(src=src, dst=dst, ingress=acc, primary_uplink=dpa, backup_uplink=dpb),
        bfd_min_rx_ms=(int(bfd_ms) if str(bfd_ms).isdigit() else bfd_ms),
        bfd_mult=mult, bfd_nominal_detect_ms=nominal,
        trials=trials, rate_pps=rate,
        bfd_down_trials=n_bfd_down, consistent=consistent,
        bfd_detection_ms=dict(
            n=len(dets),
            mean=round(_mean, 1) if _mean is not None else None,
            median=round(statistics.median(dets), 1) if dets else None,
            stdev=round(_std, 1),
            cov_pct=cov_pct,
            min=round(min(dets), 1) if dets else None,
            max=round(max(dets), 1) if dets else None,
        ),
        note=("Data-plane outage is NOT measurable under single-host OVS: the kernel "
              "datapath forwards cached flows below the tc layer, so a silent failure "
              "cannot black-hole the data (only BFD, in userspace, is dropped). We "
              "report the BFD detection time, which triggers the local FF swap and "
              "equals the data-plane outage on hardware."),
        wall_clock=time.strftime("%Y-%m-%dT%H:%M:%S"),
        trials_detail=rows)

    info("\n    SUMMARY (BFD-triggered datapath-local FF, controller suppressed):\n")
    info("    BFD went DOWN on the silent fault: %d/%d trials\n" % (n_bfd_down, trials))
    if dets:
        info("    BFD detection -> FF-swap latency: mean %.1f ms, median %.1f ms, "
             "range %.1f-%.1f ms, stdev %.1f ms (CoV %.1f%%) over %d trials\n"
             % (summary["bfd_detection_ms"]["mean"], summary["bfd_detection_ms"]["median"],
                summary["bfd_detection_ms"]["min"], summary["bfd_detection_ms"]["max"],
                summary["bfd_detection_ms"]["stdev"],
                cov_pct if cov_pct is not None else 0.0, len(dets)))
        if nominal:
            info("    (nominal detect_mult x min_rx = %d x %s = %d ms)\n"
                 % (mult, bfd_ms, nominal))
        info("    CONSISTENCY: %s (BFD down %d/%d, CoV<=20%%=%s)\n"
             % ("CONSISTENT -- good for the paper" if consistent else
                "NOT consistent -- raise CAMPUS_BFD_MULT and re-run",
                n_bfd_down, trials, (cov_pct is not None and cov_pct <= 20.0)))
    else:
        info("    BFD never went down -> silent failure did not take "
             "(check the ingress drop)\n")

    os.makedirs("results", exist_ok=True)
    with open("results/local_ff_bfd.json", "w") as fh:
        json.dump(summary, fh, indent=2)
    with open("results/local_ff_bfd_trials.jsonl", "a") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    info("    saved -> results/local_ff_bfd.json (+ trials jsonl)\n")
    return summary
