# TODO_NEXT

Prioritised work backlog as of 2026-05-01.
For bug details see `docs/current-state/known-issues.md`.

---

## HIGH — blocks shipping or core feature

| # | Item | Blocks | Files | Next step | Est. |
|---|------|--------|-------|-----------|------|
| H-1 | Power button (GPIO 33) driver | SOS Z-1/Z-2/Z-3 entirely | `firmware/core1/src/power/` | Implement `power_button.{c,h}` with ISR + debounce | 2–3h |
| H-2 | BQ27441 cold-boot NACK workaround | Fuel gauge unreliable on 20% of cold boots | `fuel_gauge_task.c` | Investigate GPOUT pull-up; add 500 ms init retry | 1h |
| H-3 | Phase 9 RTC harness | Known-good confidence in RTC cross-reboot | `scripts/test_l1_rtc.py` | Write + run on Rev A | 2h |
| H-4 | Phase 8 notification stress harness | Slot-eviction + SOS bypass unverified | `scripts/test_l1_notif_stress.py` | Write + run on Rev A | 2h |
| H-5 | Phase 9b DM timestamp harness | Epoch field regression unverified | `scripts/test_l1_dm_timestamp.py` | Write + run on Rev A | 1h |

---

## MEDIUM — quality / completeness

| # | Item | Blocks | Files | Next step | Est. |
|---|------|--------|-------|-----------|------|
| M-1 | Master test runner + report generator | No single pass/fail gate | `scripts/run_l1_suite.sh` | Implement + integrate all test_l1_*.py | 2h |
| M-2 | Peer-loop DM PKI test | RF path confidence | `scripts/test_loop_dm_pki.py` | Write N-round PKI DM loop; verify 0 drops | 2–3h |
| M-3 | LFS truncate-recovery test (#59) | Crash-safety of LFS writes | `scripts/test_c1_lfs_truncate.py` | Mid-write reset + verify reformat/skip | 2h |
| M-4 | LFS metadata-corrupt test (#60) | Auto-format-on-corrupt path | `scripts/test_c1_lfs_meta_corrupt.py` | SWD-overwrite superblock + reboot + verify | 2h |
| M-5 | 30-minute DM soak (#61) | Message-persist reliability | `scripts/test_c1_dm_soak.py` | 360 messages @ 5 s intervals, heap + ack check | 1h setup + 30 min |
| M-6 | Persist-latency statistics (#67) | Flash wear baseline unknown | `scripts/test_c1_persist_latency.py` | p50/p90/max for dm_persist/lru/notif 100× | 2h |
| M-7 | B3-P4 ModuleConfig 15 keys SWD test | settings_view regression incomplete | `scripts/test_ipc_config.sh b3p4` | Extend existing b3p4 harness; run on Rev A | 1h |
| M-8 | TZ auto-detection (wall_clock) | Manual TZ set required on every boot | `wall_clock.{c,h}` | Define API + source (manual, or GNSS UBX-NAV-TIMEUTC) | 3–4h |
| M-9 | DORMANT mode wake-up validation | Battery life improvement blocked | `power_task.c` | Trigger DORMANT; verify RTC-based wake | 2h |
| M-10 | LRU full corpus regression (#P1.6.1) | MIE accuracy confidence | `firmware/mie/tests/` | Add all user*.txt to host test sweep | 1–2h |

---

## LOW — polish / Rev B / future

| # | Item | Notes | Est. |
|---|------|-------|------|
| L-1 | Remove 64+64 KB legacy raw flash partitions | Post-LFS cleanup; low urgency | 1h |
| L-2 | USB VID/PID application | Required before production | External (USB IF) |
| L-3 | FPC connector revision | Rev B mechanical fix | Hardware |
| L-4 | RF outdoor performance measurement | Confirm link budget | 0.5h (outdoor trip) |
| L-5 | GNSS TTFF outdoor measurement | Baseline for future GNSS Phase | 0.5h |
| L-6 | Audio code removal (NAU8315 deferred) | Dead code cleanup | 1h |
| L-7 | Bi-gram / context ranking for MIE LRU | Long-passage lift | 5–8h |
| L-8 | GNSS real NMEA → IpcGpsBuf (M3.5 Phase 2) | Location reporting from Teseo | 3h |
| L-9 | BATFET ship-mode out-of-box procedure | Manufacturing doc | 1h |
| L-10 | Watchdog postmortem 256 B buffer formal test | Current size appears sufficient | 1h |

---

## 4-hour stability soak (Session 5)

Run `scripts/soak_long.py` (to be written) for 4 hours with:
- RTT key-inject: ~5 keys/s mixed Chinese/Latin input
- Every 30 min: forced LRU save, verify no new failures
- Metrics: heap_free drift, WD kick count, g_c1_storage_blocks_used, bq25622 vsys/vbat

Pass criteria: heap_free decline < 500 B over 4 h, WD silent count = 0, failures counters unchanged.

---

## Session schedule

| Session | Scope | Estimated |
|---------|-------|----------|
| 1 (current) | Full doc reorganization (Workstream A + C) | ✅ in progress |
| 2 | H-3 + H-4 + H-5 + M-1 (L1 harnesses + master runner) | 5–6h |
| 3 | M-2 (peer-loop PKI DM) | 2–3h |
| 4 | M-3 + M-4 + M-5 + M-6 (LFS stress + latency) | 4–5h |
| 5 | 4-hour soak harness + run | 2h + 4h soak |
