# CLAUDE.md — Campus SDN Fast-Failover Project

> Handoff / context file for Claude Code. Read this first in any new session.
> Last updated: 2026-11-23. Repo: `/home/nanda/OPENFLOW_PROJECT` (git, branch `main`).

---

## 1. What this project is

A **Software-Defined Networking (SDN) campus-resilience system** and its research
paper (`paper/campus_sdn.tex`, targeting the **NCC** conference). The core idea:
**link failover + multipath load-balancing + DiffServ QoS all collapse into one
first-hop "plane-selection" decision** taken over **two node-disjoint routing planes
(Plane A / Plane B)**, so every flow's backup path is structurally independent of its
primary.

Built on **Mininet + Open vSwitch (OVS 3.3.9) + Ryu (OpenFlow 1.3)**, emulated on a
single laptop (Intel Core i7, 16 GB).

**Authors on the paper:** A Somesh Ayyappan, Hari Shankar N, Nandakrishna J, Navin Kumar
(Amrita ECE, Bengaluru). User = Nandakrishna J.

---

## 2. Architecture (how it works)

- **Dual-plane topology.** The three tiers (access / distribution / core) are sliced
  into **Plane A** and **Plane B**. Half the cores belong to each plane; each pod has
  two distribution switches (one per plane); every access switch is **dual-homed**
  (one uplink per plane). Planes share **no** distribution or core switch → each flow's
  two plane-paths are **node-disjoint**. Cores are additionally full-meshed (incl.
  inter-plane links) used only as a cross-plane fallback.
- **First-hop plane selection.** The ingress access switch picks Plane A or B, and that
  single choice settles failover, load-balancing, and QoS at once (because the planes
  don't touch until the destination access switch).
- **Proactive group tables.** Controller computes per-destination sink trees through
  both planes (`paths.py:plan_dest_tree`) and installs them up front as OpenFlow 1.3
  groups — so switches forward from installed state even if the controller is down.
  - **FF groups** (`OFPGT_FF`): bucket0=primary, bucket1=backup (used when `CAMPUS_FF`).
  - **Select groups** (`OFPGT_SELECT`): ECMP/WCMP spread (used when `CAMPUS_LB`).
- **QoS.** EF traffic (DSCP 46) pinned to the least-loaded plane; `linux-htb` queues
  (low/med/high = 10/30/60% min-rate) enforce bandwidth floors.
- **Controller HA.** Two Ryu processes (primary + backup), every switch connected to
  both; backup polls primary's REST health every 300 ms, promotes after 3 misses.

---

## 3. Key files

| File | Purpose |
|---|---|
| `controller.py` | Ryu OpenFlow 1.3 app. Plane selection, FF/select groups, QoS, HA, reroute. |
| `topology.py` | Mininet builder + test harness (`--test <mode>`). `enable_bfd()`, `enable_qos_queues()`. |
| `campus_model.py` | Deterministic topology model; `PLANE_A`/`PLANE_B`, params, port maps. |
| `paths.py` | `plan_dest_tree()` — per-destination sink trees over the live graph. |
| `qos.py` | `PlaneBalancer`, `DSCP_EF`, `APP_SIGS`, `wcmp_weights()`. |
| `paper/campus_sdn.tex` | **The paper** (IEEEtran conference). Compiles on Overleaf only (no local LaTeX). |
| `eval_suite.py` | Recovery benchmark (5 scenarios × 20 trials) → `results/eval/`. |
| `failover_bench.py` | Concurrent multi-flow failover → `results/failover_bench.json`. |
| `multifail_proof.py` | Offline exhaustive double-fault proof → `results/multifail_proof.json`. |
| `topo_study.py` / `topo_sweep.py` | Topology comparison / core-count sweep. |
| `run_demo.sh` | Scripted live failure-and-recovery demo, then Mininet CLI. |
| `run_ha.sh` | Dual-controller HA setup (primary :6653/:8080, backup :6654/:8081). |
| `ha_probe.sh` | Kills primary, measures promotion latency → `results/ha_failover*.json`. |

---

## 4. Environment flags (set before the controller / topology)

| Flag | Default | Effect |
|---|---|---|
| `CAMPUS_PODS` / `CAMPUS_ACCESS_PER_POD` / `CAMPUS_HOSTS_PER_ACCESS` / `CAMPUS_CORES` | 6 / 6 / 2 / 4 | Topology size (→ 52 sw, 72 hosts, 102 links). |
| `CAMPUS_FF` | off | Use FF groups (primary/backup). |
| `CAMPUS_LB` | off | ECMP/WCMP select groups (load balancing). |
| `CAMPUS_QOS` | off | EF (DSCP 46) steered to least-loaded plane. |
| `CAMPUS_DPI` | off | App-aware L4 classification. |
| `CAMPUS_QOS_QUEUES` | off | Mark packets into HTB queues (needs queues built by topology.py). |
| `CAMPUS_HA` + `CAMPUS_ROLE` + `CAMPUS_PEER_API` + `CAMPUS_PORT2` | off | Controller HA (set by `run_ha.sh`). |
| `CAMPUS_HB_MS` / `CAMPUS_HB_MISSES` | 300 / 3 | HA heartbeat interval & miss threshold (set by `run_ha.sh`). |
| `CAMPUS_NO_REROUTE` | off | **Isolation flag**: controller does NOT reroute on failure (logs `REROUTE_SUPPRESSED`). Used to prove whether datapath-local FF recovers on its own. |
| `CAMPUS_BFD` / `CAMPUS_BFD_MS` / `CAMPUS_BFD_SETTLE` | off / 15 / 20 | Enable per-link BFD (`enable_bfd` in topology.py). |

---

## 5. How to run (⚠️ PIN THE CPU FIRST)

**Recovery timing is Ryu-Python-CPU-bound. ALWAYS pin the governor before any timing run**
or numbers vary wildly (this caused a 20/140/40 ms variance that cost days):

```bash
sudo cpupower frequency-set -g performance
```

- **Live demo:** `sudo ./run_demo.sh`  (then Mininet CLI; try `link a1_1 d1a down`)
- **Recovery eval (Table I):** `sudo python3 topology.py --test eval` → `results/eval/`
- **Multi-flow bench:** `sudo python3 topology.py --test bench` → `results/failover_bench.json`
- **Offline proof:** `python3 multifail_proof.py` (no sudo; graph-theoretic)
- **HA test (two terminals):**
  - T1: `sudo ./run_ha.sh`  (wait for `mininet>`)
  - T2: `sudo ./ha_probe.sh`  (kills primary, saves latency to `results/ha_failover.json`)
  - T1 at `mininet>`: `pingall`  (expect `0% dropped (5112/5112 received)`)

---

## 6. Validated numbers (ALL file-backed — do not change without re-running)

| Metric | Value | Data file |
|---|---|---|
| Topology | 52 sw (4 core, 12 dist, 36 access), 72 hosts, 102 ISL | `multifail_proof.json` |
| Recovery | **20–80 ms**, detection ~25 ms, 100% over 100 trials | `eval/summary_stats.json` |
| — Table I outages | 40 / 20 / 20 / 40 / 80 ms (p95 41/21/40/40/121), reroute 13.0/17.0/17.7/19.7/174.8 | same |
| Controller overhead | **2.7% avg CPU, 77.9% peak, 63.1 MB**, 2238 rules (~43/sw) | `eval/resources.csv` |
| Multi-flow | **0.34%** loss (44/12,800), 33.2 ms mean, 36.1 ms worst, latency 0.236→0.219 ms, 6 uplinks cut | `failover_bench.json` |
| HA failover | **0.73 s mean** (0.61, 0.84; < 0.9 s ceiling), pingall 5112/5112 zero loss | `ha_failover_trials.jsonl` |
| Local FF+BFD | **284.8 ms mean** detection→swap (median 288.3, CoV 7.5%, BFD-detected 10/10, nominal mult×min_rx=300) | `local_ff_bfd.json` |
| Proof | 510 single + **25,755 double** = 26,265 cases, **0 loops, 0 black holes**, PASS | `multifail_proof.json` |
| Topology study (Table III) | hybrid 102/234, ring 42/84 (90% 2-fail), Clos 144/432, full mesh 630/630 | `topo_study.json` |
| Core sweep | cost/access 7.75 (C=4) → 10.38 → 13.50 → 17.12; invariants edge=2, disj=2.0, surv¹=100%, diam=4 | `topo_sweep.json` |

---

## 7. Key findings & gotchas (important)

- **Recovery is CONTROLLER-DRIVEN, not local FF.** In software OVS the FF bucket does not
  swap cleanly on carrier-down. With `CAMPUS_NO_REROUTE=1` + BFD we proved FF *does*
  eventually recover datapath-locally, **but** BFD sessions flap under the CPU contention
  of 276 sessions on one host (`flap_count` rising, "Control Detection Time Expired"), so
  the local swap takes **seconds** vs the controller's 20–80 ms. **Root cause = single-host
  emulation** (one `ovs-vswitchd` doing all 52 switches' BFD on one CPU). On real hardware,
  per-switch BFD engines give sub-ms. This is a *measured trade-off*, not a bug.
- **BFD config:** the OVS knob is `bfd:mult` (NOT `bfd:detect_mult` — OVS silently ignores
  that). 15 ms min_rx/min_tx negotiates; 50 ms+ was needlessly flaky. See `enable_bfd()`.
- **CPU governor** = the #1 source of timing variance. Pin to `performance` always.
- **Don't fabricate references.** Every ref in the paper was web-verified (we caught and
  fixed fabricated author names earlier). Verify any new citation's existence + content.

---

## 8. Paper state (`paper/campus_sdn.tex`)

- **Structure** (coordinator's template): ~150-word abstract → 5-para intro → §II System
  Architecture (TikZ block diagram) → §III Design (topology model, plane selection, group
  tables, HA) → §IV Results (8 subsections, each with an inference) → single-para Conclusion.
- **All numbers validated & file-backed** (see §6). HA = 0.73 s, CPU = 2.7% (corrected from
  a wrong 4.3%).
- **Figures are BLACK & WHITE.** Plane A = **solid**, Plane B = **dashed**, inter-plane =
  **dotted**; gray fills. Bar charts use `black!25` / `black!35`.
- **References: 7, all ≥2020, each cited once, in citation order:**
  1. Paillisse et al., "SD-Access…", ACM CoNEXT 2020 — https://arxiv.org/abs/2010.15236
  2. Isyaku et al., "Dynamic Routing and Failure Recovery… OpenFlow-SDN: A Survey," IEEE Access 10:121791-121815, 2022 — https://pureportal.bcu.ac.uk/en/publications/dynamic-routing-and-failure-recovery-approaches-for-efficient-res/
  3. Alhiyari, Hamid, Daud, "A Survey of Link Failure Detection and Recovery in SDN," CMC 82(1):103-137, 2025 — https://www.techscience.com/cmc/v82n1/59258/html
  4. Petale, Thangaraj, "Link Failure Recovery Mechanism in SDN," IEEE JSAC 38(7):1285-1292, 2020 — https://doi.org/10.1109/JSAC.2020.2986668
  5. Hamdan et al., "A Comprehensive Survey of Load Balancing Techniques in SDN," Elsevier JNCA 174:102856, 2021 — https://doi.org/10.1016/j.jnca.2020.102856
  6. Cheng, Jia, "NAMP: Network-Aware Multipathing…," IEEE/ACM ToN 28(2):846-859, 2020 — https://doi.org/10.1109/TNET.2020.2971587
  7. Kamboj, Pal, Bera, Misra, "QoS-Aware Multipath Routing in SDN," IEEE TNSE 10(2):723-732, 2023 — https://doi.org/10.1109/TNSE.2022.3219417

### Reviewer feedback status
- #1 novelty too strong → **done** (reframed as unification; prior-art acknowledged via ref [3]).
- #2 BFD/local-FF claim → **DONE** (2026-11-30). All four "FF does not swap autonomously"
  spots softened to the measured "controller preempts under carrier-down; BFD-driven local
  swap recovers autonomously at 284.8 ms (CoV 7.5%, 10/10) when controller held out" version;
  new §IV subsection "Datapath-Local Fast Failover with BFD" (`\label{sec:bfdff}`) added, file-
  backed by `results/local_ff_bfd.json`. van Adrichem (2014) NOT cited (<2020 rule).
- #3 planes not disjoint → **done**.
- #4 Table II legacy values uncited → **OPEN** (would add 1–2 refs; order-of-magnitude values).

---

## 9. Open items / TODO

- [x] Reviewer #2: DONE (2026-11-30) — softened all 4 "FF does not swap autonomously" spots
      + added §IV-"Datapath-Local Fast Failover with BFD" (284.8 ms, CoV 7.5%, `local_ff_bfd.json`).
- [ ] Reviewer #4: add citation(s) for Table II legacy convergence values (keep ≥2020).
- [ ] Fig. 3 caption says "26–36 ms band" but lowest bar is 25.7 — change to "25.7–36.1 ms" or "~26–36".
- [ ] Core-sweep baseline note: sweep uses P6/A4/H24 (40 sw) vs main P6/A6/H2 (52 sw) —
      add half-sentence or re-run sweep at A6/H2 for consistency.
- [ ] **Commit** the uncommitted work (see git status): `controller.py`, `topology.py`,
      `run_ha.sh`, `ha_probe.sh`, `paper/campus_sdn.tex`, plus new `results/ha_failover*.json`.
- [ ] Confirm page count = 6 and similarity <7% on Overleaf.

---

## 10. Conventions (read before committing)

- **NO `Co-Authored-By: Claude` / "Generated with Claude Code" trailer on commits** —
  standing user preference. Commit messages stay clean.
- Commit/push **only when the user asks**.
- **Pin CPU governor** before any timing measurement.
- **Verify every reference** exists (authors/venue/year) before citing — never fabricate.
- Re-validate any changed number against its `results/*.json` data file.

---

## 11. If you are a fresh CLI session

Read, in order: **this file → `README.md` → `paper/campus_sdn.tex` → `results/*.json`**.
The paper is submission-ready pending the §9 open items. Everything in §6 is file-backed;
don't invent or alter numbers without re-running the matching script in §5.
