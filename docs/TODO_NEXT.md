# TODO_NEXT

Prioritised work backlog as of 2026-05-02.
For bug details see `docs/current-state/known-issues.md`.

---

## HIGH — blocks shipping or core feature

| # | Item | Blocks | Files | Next step | Est. |
|---|------|--------|-------|-----------|------|
| ~~H-1~~ | ~~Power button (GPIO 33) driver~~ | ✅ 2026-05-04 — `firmware/core1/src/power/power_button.{c,h}` (ISR + debounce + long-press, callback API). SOS still blocked on UI + IPC plumbing, not the driver. | — | — |
| H-2 | BQ27441 cold-boot NACK workaround | Fuel gauge unreliable on 20% of cold boots | `fuel_gauge_task.c` | Investigate GPOUT pull-up; add 500 ms init retry | 1h |
| ~~H-3~~ | ~~Phase 9 RTC harness~~ | ✅ Session 2 (commit `aff0aa2`) — `scripts/test_l1_rtc.py` | — | — |
| ~~H-4~~ | ~~Phase 8 notification stress harness~~ | ✅ Session 2 — `scripts/test_l1_notif_stress.py` | — | — |
| ~~H-5~~ | ~~Phase 9b DM timestamp harness~~ | ✅ Session 2 — `scripts/test_l1_dm_timestamp.py` | — | — |

---

## MEDIUM — quality / completeness

| # | Item | Blocks | Files | Next step | Est. |
|---|------|--------|-------|-----------|------|
| ~~M-1~~ | ~~Master test runner + report generator~~ | ✅ Session 2 — `scripts/run_l1_suite.sh` (7/7, 56/56 PASS) | — | — |
| M-2 | Peer-loop DM PKI test | RF path confidence | `scripts/test_loop_dm_pki.py` | Write N-round PKI DM loop; verify 0 drops | 2–3h |
| M-3 | LFS truncate-recovery test (#59) | Crash-safety of LFS writes | `scripts/test_c1_lfs_truncate.py` | Mid-write reset + verify reformat/skip | 2h |
| M-4 | LFS metadata-corrupt test (#60) | Auto-format-on-corrupt path | `scripts/test_c1_lfs_meta_corrupt.py` | SWD-overwrite superblock + reboot + verify | 2h |
| M-5 | 30-minute DM soak (#61) | Message-persist reliability | `scripts/test_c1_dm_soak.py` | 360 messages @ 5 s intervals, heap + ack check | 1h setup + 30 min |
| M-6 | Persist-latency statistics (#67) | Flash wear baseline unknown | `scripts/test_c1_persist_latency.py` | p50/p90/max for dm_persist/lru/notif 100× | 2h |
| M-7 | B3-P4 ModuleConfig 15 keys SWD test | settings_view regression incomplete | `scripts/test_ipc_config.sh b3p4` | Extend existing b3p4 harness; run on Rev A | 1h |
| M-8 | TZ auto-detection (wall_clock) | Manual TZ set required on every boot | `wall_clock.{c,h}` | Define API + source (manual, or GNSS UBX-NAV-TIMEUTC) | 3–4h |
| M-9 | Phase C-1 SLEEP USB-meter bench | Power-savings number not yet quantified | `ipc_dormant_handler.cpp`, `sleep_core1.c` | After dir-A pivot (commits `434872d` / submodule `fd5103217`) the radio stays in continuous RX so the savings come only from Core 0 idle-hook WFI + Core 1 scheduler-suspend WFI loop.  Bench: USB meter on Rev A, ACTIVE / IDLE / case-8 SLEEP / wake.  Original "DORMANT validation via RTC wake" superseded — see `dormant-entry-design.md` §17. | 1h bench |
| M-9b | Phase C-2 RX_DUTY_CYCLE option | Dir-A trade-off recovers DM delivery at the cost of ~6 mA radio savings; `lora.startReceiveDutyCycle()` could partially restore radio savings while keeping DM wake.  Trade-off depends on LongFast preamble math + bench. | `ipc_dormant_handler.cpp` | Compute rx/sleep period for LongFast; switch 0x8D handler to startReceiveDutyCycle(); bench radio savings + verify no missed peer DMs over N rounds. | 3-4h |
| M-9c | DM-wake-screen UX | Dir-A queues DMs in c0→c1 ring during WFI but Core 1 only wakes on PWR button — incoming DM doesn't auto-wake screen.  Phone-style UX needs Core 1 WFI loop to also exit on cascade-decoded DM doorbell. | `sleep_core1.c`, `main_core1_bridge.c` | Add doorbell-driven exit condition to `core1_dormant_until_pwr_btn()` WFI loop; gate on cascade detecting a TEXT_MESSAGE_APP frame for self.  Avoid waking on every IPC. | 1-2h |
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
| ~~L-7~~ | ~~Bi-gram / context ranking for MIE LRU~~ | ~~Long-passage lift~~ — primary motivation (P1.6.1) closed 2026-05-07 as accepted limit; no current trigger to implement.  Keep design doc `archived/mie-smarten-ranking.md` for reference if scope re-opens. | — |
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

| Session | Scope | Status |
|---------|-------|--------|
| 1 | Full doc reorganization (Workstream A + C) | ✅ done (commit `8d9aaba`) |
| 2 | H-3 + H-4 + H-5 + M-1 (L1 harnesses + master runner) | ✅ done (commit `aff0aa2`, 7/7 + 56/56 PASS) |
| 3 (next) | M-2 (peer-loop PKI DM) — or H-1 (power button) for SOS unblock | 2–3h |
| 4 | M-3 + M-4 + M-5 + M-6 (LFS stress + latency) | 4–5h |
| 5 | 4-hour soak harness + run | 2h + 4h soak |
