# Known Issues

Last updated: 2026-05-07 (post-validation pass).
Active bugs and limitations that are not yet fixed.
Validation report: `docs/test-reports/2026-05-validation-report.md`.

---

## P0 — Critical (blocks core functionality)

| ID | Summary | Affected component | Workaround | Tracking |
|----|---------|-------------------|-----------|---------|
| P0-2 | Intermittent HardFault (not yet reproduced under stress) | Core 1 FreeRTOS scheduler? | 64-word stack snapshot infra in place; wait for natural trigger | `project_p0_2_pending.md` |
| P0-4 | Core 1 lvgl_task boot regression — `view_router_init` not reached after fresh flash | LVGL boot path in `firmware/core1/src/display/lvgl_glue.c:124` | Surfaced 2026-05-07 during M-7b test rework. SWD shows `s_view_router_active = UINT32_MAX` (initial sentinel) and `g_kp_scan_tick` incrementing (keypad task alive), but Core 1 PC sits in `tu_fifo_read` and the lvgl_task never completes `view_router_init`. **No known reliable repro yet** — same firmware (md5 `a6196b1723b4a844765e442086aa4768`) booted cleanly at start of session and was used for the validation report's PASS results. Investigation steps: 1) capture lvgl_task stack via SWD halt + bt to see where it's parked; 2) check `lvgl_init` trace point; 3) compare boot pre-vs-post heavy SWD-inject session; 4) check whether display init / SPI bus contention on shared `i2c1` mutex is starving lvgl_task. Tracked in next session as P0-4. |

---

## P1 — High (degrades usability)

| ID | Summary | Affected component | Workaround | Path to fix |
|----|---------|-------------------|-----------|------------|
| H-10 | Power button driver landed but no consumers wired | SOS Z-1/Z-2/Z-3 still blocked on UI side | Driver runs as SWD-observable counter; callback set to NULL by default | Wire SOS view + IPC_CMD_POWER_STATE to `power_button_set_callback()` |
| H-5 | BQ27441 cold-boot I2C NACK (~20% of boots) | fuel_gauge_task | 500 ms retry loop | Investigate GPOUT pull-up; deferred to Rev B |

---

## Accepted limits — closed without further work

These items were on the active backlog at one point but have been
explicitly accepted as design limits.  Re-open only when concrete
evidence demands it.

| ID | Summary | Closed | Reason |
|----|---------|--------|--------|
| P1.6.1 | MIE LRU long-passage warm lift flat | 2026-05-07 | `docs/design-notes/archived/mie-p1.6-lru-plan.md` "What we learned about long passages" already documents the structural reason: high-freq chars (的, 是, 一) are at rank 0 from the base dict so LRU can't lift them; non-rank-0 chars in long passages are mostly one-shots (`use_count == 1`) so LFU weighting and larger caches don't help them either (LFU experiment commit `01af1b9` was a null result).  The `kCap = 128` Phase 1.6.1 numbers (user1.txt: +9.7 pp warm-lift on 228 CJK, 5.54 keystrokes/char) are meaningful for the real use case.  Re-open if (a) a concrete typing scenario shows worse-than-baseline UX, OR (b) a new ranking architecture (cross-session histogram or bi-gram context) is approved as separate scope. |

---

## P2 — Medium (quality / completeness)

| ID | Summary | Affected component | Notes |
|----|---------|-------------------|-------|
| H-12 | LRU persist `last_err = -5 (LFS_ERR_IO)` carried in from boot | lru_persist | Surfaces in `test_l1_lru_lfs.py` info line; one save attempt at boot lands before c1_storage finishes mounting. Counter does not increment on subsequent saves; functional impact = 0. Investigate mount-order race in next session. |
| H-9 | Both I2C buses share i2c1 on Rev A (GPIO mod-4 constraint) | All I2C drivers | Time-mux mutex in place; Rev B fix planned |
| H-11 | Phase C-1 SLEEP design pivoted to direction A (radio stays in RX) | power_task, ipc_dormant_handler | Sprint 3b's `RadioLibInterface::sleep()` call dropped after bench test (2026-05-06) showed peer DMs were lost during the SLEEP window — chip in warm sleep can't decode RF or fire DIO1.  Now follows upstream Meshtastic pattern (nRF52/RP2040/ESP32): SX1262 in continuous RX, MCU savings via `mainDelay.delay()` + idle-hook WFI.  DMs during WFI now queue in the c0→c1 ring and drain on wake — verified end-to-end via peer ebe7 (`dormant-entry-design.md` §17).  Trade-off: ~6 mA radio sleep saving lost; ~0 mA radio savings now.  IPC handshake + Core 1 WFI loop + watchdog pause infrastructure retained for future Phase C-2 (RX_DUTY_CYCLE).  GPIO 33 dormant wake-source already validated 2026-05-04. |
| H-14 | Teseo `$PSTMLOWPOWERONOFF` LP modes all unreliable on Rev A — engine degrades after multiple IDLE/ACTIVE cycles | teseo_set_full_lowpower, teseo_set_cyclic_lowpower, power_state | **Mode 3** (Standby Periodic): UM2229 §9.2.1 power-gates ARM core + I2C slave, single cycle leaves chip in zombie state on wake (engine dead until VCC cycle). Reaches 25 mA IDLE but unrecoverable. **Mode 1** (Active Periodic, fp=300 s): first cycle looks fine — IDLE 33 mA, post-wake ACTIVE 107 mA. But after 3-4 IDLE/ACTIVE cycles the GNSS engine progressively degrades: post-wake ACTIVE drops to ~91 mA, teseo `online=0` (I2C drain fails > FAIL_DISCONNECT_COUNT), `sentence_count` stops incrementing — engine dead, only USB power-cycle restores it. **Cyclic mode** (dutyEn=1, dutyPeriod=3): IDLE 48 mA, worse than GPSSUSPEND. Wake recovers cleanly on first cycle; multi-cycle reliability not characterised but likely similar to Mode 1. **None of the `$PSTMLOWPOWERONOFF` modes are usable in production on Rev A.** Production stays at GPSSUSPEND (44 mA IDLE). All three flag values (1=Mode1, 2=Cyclic) retained as SWD-opt-in for Rev B re-validation only. **Rev B fix:** route Teseo pin 5 (WAKEUP) or pin 9 (nReset) to a free RP2350 GPIO so Mode 3 wake works through a hardware path; this is the only way to reach the bench-validated 25 mA target without long-term degradation. |
| — | TZ auto-detection missing (wall_clock TZ must be set manually) | wall_clock | Manual set via SysDiag time page |
| — | GNSS-based RTC sync not automatic (manual toggle only) | wall_clock, gps_task | Planned for Phase 9c when GNSS outdoor fix available |
| — | B3-P4 ModuleConfig 15 keys not end-to-end tested | settings_view, ipc_config_handler | Functional path exists; SWD regression missing |
| — | cascade FR_TAG_MODULE_CONFIG walk-down deferred | phoneapi_decode | Falls back to IPC GET path; 4 ModuleConfig groups affected |
| H-15 | L1 suite tests `test_l1_notif.py` + `test_l1_hwdiag_chgctrl.py` stale | Test scripts (firmware OK) | HW Diag UI refactor in commit `904eb71` (2026-05-03) replaced LEFT/RIGHT page-cycle with 3×5 grid menu. Tests still cycle RIGHT expecting `g_hw_diag_cur_page` to advance; it only updates inside `enter_page()`. Also CHARGE_CTRL page index moved 11→12 after GNSS sub-pages were added. Suite drops from 7/7 to 5/7 tests, 56→45 criteria. **Firmware behaviour validated correct via `test_rtt_uxnav.py` 2026-05-07.** Fix tracked as **TODO M-7b**. |
| — | UI design charter missing BACK semantic | `docs/ui/00-design-charter.md` | BACK from any app returns to BOOT_HOME (id=0), not the launcher modal. This is intentional (launcher auto-closes on app entry) but undocumented. Discovered by `test_rtt_uxnav.py`. Tracked as TODO C-1. |

---

## P3 — Low (polish / future)

| ID | Summary | Notes |
|----|---------|-------|
| — | Audio code not removed (NAU8315 mic/speaker deferred) | Deferred to Rev C or removal; no active code paths |
| — | USB VID/PID not applied | Required before any production run |
| — | FPC connector fit issue (Rev A mechanical) | Rev B mechanical revision planned |
| — | RF performance outdoor measurement not done | GNSS TTFF outdoor also unmeasured |
| — | 64+64 KB unused flash partitions (legacy raw flash for LRU + draft) | Post-LFS-migration cleanup; low urgency |
| — | Watchdog postmortem 256 B buffer size not formally verified | `project_postmortem_capture.md`; appears sufficient in practice |

---

## DONE-but-untested

Items that are implemented but lack a full end-to-end hardware regression:

| Item | What's missing | Session planned |
|------|---------------|----------------|
| Phase 9 RTC cross-reboot persist | `test_l1_rtc.py` | Session 2 |
| Phase 8 notification eviction (slot-full, SOS bypass) | `test_l1_notif_stress.py` | Session 2 |
| Phase 9b DM timestamp after boot | `test_l1_dm_timestamp.py` | Session 2 |
| Phase 1.6.1 LRU full corpus regression | All user*.txt passages | MIE test suite (future) |
| Phase 4.3 chgctrl end-to-end with real battery | Requires BQ27441 cold-boot fix | After H-5 resolved |
| Phase 5 (LFS persist) 30-second DM soak on Rev A | 360-message live test | Session 4 (#61) |
