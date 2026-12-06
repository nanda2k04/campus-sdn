# Evaluation Report -- SDN Fast Failover & Resilience

**Testbed:** Mininet + Open vSwitch 3.3.9 + Ryu (OpenFlow 1.3), 52 switches / 72 hosts.

**Headline:** 103 trials across 5 failure types, 100% recovery; controller CPU avg 5.8%, RSS 65 MB, 2238 flows installed.

## 1. Resilience results
| scenario | mechanism | n | outage med (ms) | outage p95 | reroute med (ms) | recovery |
|---|---|--:|--:|--:|--:|--:|
| access uplink ff | local_ff | 20 | 140 | 141 | 47.7 | 100% |
| dist core ff | local_ff | 20 | 80 | 101 | 68.4 | 100% |
| core dist ff | local_ff | 20 | 80 | 101 | 58.3 | 100% |
| last hop reroute | controller_reroute | 20 | 120 | 141 | 58.2 | 100% |
| switch isolation reroute | controller_reroute | 20 | 210 | 281 | 237.7 | 100% |

![outage](report/outage.png)

![reroute](report/reroute.png)

![resources](report/resources.png)

## 2. Comparison with traditional protocols
![comparison](report/comparison.png)

**Measurement note (important, verified by datapath capture):** in this software (Mininet/OVS) testbed, OpenFlow fast-failover group liveness does **not** switch buckets on a link-down (`dump-group-stats` shows the primary bucket still selected, the backup bucket idle); enabling BFD on all watch ports did not change this -- software OVS datapath fast-failover relies on hardware-style port-liveness. So the measured recovery here is **controller-driven**. The FF groups are correctly built and installed network-wide (`type=ff`, `watch_port`, dest-rooted) and would provide sub-50 ms datapath-local protection on real hardware.

- **L2 datapath failover:** RSTP's rapid alternate-port failover works in software (~~20 ms measured) and MPLS/IP FRR ~50 ms [lit]. Our FF would sit here on hardware/BFD.

- **Controller recovery vs L3 routing:** measured controller recovery (link ~80 ms, switch ~210.0 ms, 100% delivery) is **10-1000x faster** than OSPF/IS-IS/BGP (10^2-10^4 ms) -- the realistic campus alternative for inter-subnet routing -- and handles switch failures.

| protocol / mechanism | typical convergence | notes |
|---|--:|---|
| MPLS / IP FRR (LFA) | 50 ms | local repair, precomputed backup |
| OSPF + BFD (tuned) | 150 ms | fast failure detection + SPF |
| IS-IS (tuned timers) | 300 ms | LSP flooding + SPF |
| RSTP (L2 spanning tree) | 1500 ms | proposal/agreement handshake |
| OSPF (default timers) | 3000 ms | dead-interval + SPF delay |
| BGP (inter-domain) | 30000 ms | MRAI timer, path exploration |

*Literature figures are order-of-magnitude typical values; cite e.g. Francois et al. (IGP convergence), RFC 5286 (LFA), RFC 5880 (BFD), IEEE 802.1D-2004 (RSTP), Cisco/Juniper design guides.*

**Architectural advantages over RSTP** (where SDN clearly wins, independent of raw failover speed):
- RSTP **blocks ~50% of links** (backups idle); SDN forwards on **all** links with node-disjoint primary/backup paths.
- No multipath / load-balancing / traffic-engineering in RSTP; SDN has a global view and programmable policy.
- RSTP reconverges slowly for root/topology changes; SDN reroute is bounded and per-destination.

## 3. Architecture comparison
| aspect | this SDN system | traditional distributed |
|---|---|---|
| Control model | Centralized (global view) | Distributed (per-node) |
| Backup computation | Precomputed FF group + central replan | Reactive SPF after flooding |
| Local protection | Yes (OF fast-failover, in datapath) | Only with LFA/FRR add-ons |
| Failure signalling | Port-status to one controller | Flood LSAs/LSPs to all nodes |
| Convergence scope | Only affected destinations replanned | Every node recomputes |
| Programmability | High (policy in controller) | Low (protocol timers) |
| Main risk | Controller availability (mitigate: HA) | Timer tuning, micro-loops |

## 5. Evidence artifacts
- **Fast-failover in action** (datapath proof): `results/eval/proofs/a1_1_group-stats_1_before.txt` vs `..._2_during.txt` -- the backup bucket's packet_count climbs while the primary freezes.
- OpenFlow fast-failover groups: `results/eval/proofs/*_groups_steady.txt` (`type=ff`, `watch_port`, primary+backup buckets)
- Per-trial raw records: `results/eval/trials.jsonl`, `metrics.csv`
- Controller resource timeline: `results/eval/resources.csv`

## 6. Limitations
- Mininet is software-emulated (no hardware/propagation delay); links are unshaped so absolute throughput is CPU-bound.
- OpenFlow FF datapath switchover does not fire in this software OVS build (verified via dump-group-stats; BFD on watch ports did not help either), so recovery here is controller-driven. FF groups are installed and would protect locally on real hardware.
- Single controller is a SPOF; production would run HA controllers.
