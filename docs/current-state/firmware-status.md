# Firmware Status

Last updated: 2026-05-06 (post-dir-A). Authoritative for current phase and commit state.
For full narrative history see `docs/archive/phase2-log.md`.

---

## Milestone Matrix

| Milestone | Description | Status | Landing commit |
|-----------|-------------|--------|---------------|
| M1 | IPC byte bridge — staged delivery, TX accumulation, Config IPC | ✅ Done | — |
| M2 | Doorbell-driven IPC, graceful reboot (P2-10), flash write safety (P2-11) | ✅ Done | — |
| M3.1/3.2 | TFT display + LVGL v9 | ✅ Done | — |
| M3.3 | Keypad PIO+DMA scan, debounce, LVGL consumer, landscape 320×240 | ✅ Done | — |
| M3.4.1 | Shared I2C bus module (time-muxed i2c1, GPIO 6/7 + 34/35) | ✅ Done | — |
| M3.4.2 | BQ25622 charger driver (WD kick, TS/TDIE ADC, HIZ, BATFET) | ✅ Done | — |
| M3.4.3 | LM27965 LED driver (TFT BL / kbd BL / indicators) | ✅ Done | — |
| M3.4.4 | BQ27441 fuel gauge stub | ✅ Done | — |
| M3.4.5a | LPS22HH barometer + sensor-bus I2C baudrate fix (P2-14) | ✅ Done | — |
| M3.4.5b | LIS2MDL magnetometer (X/Y/Z µT×10, split read workaround) | ✅ Done | — |
| M3.4.5c | LSM6DSV16X 6-axis IMU (accel±2g / gyro±250dps, BDU single burst) | ✅ Done | — |
| M3.4.5d | Teseo-LIV3FL GNSS — NMEA parser, `$PSTMSETPAR` rate API, RF diag | ✅ Done | — |
| M3.6 | MIEF font driver (.incbin 831 KB, 19 320 glyphs, CJK+Bopomofo) | ✅ Done | — |
| Phase 1.6 | Personalised LRU cache 64-entry, flash-persisted, RTT key-inject | ✅ Done | — |
| Phase 1.6.1 | LRU bump 64→128 entries; scratch moved to FreeRTOS heap | ✅ Done | — |
| M3.5 Ph1 | IpcGpsBuf bridge + dummy NMEA injector, Meshtastic GPS stub | ✅ Done | — |
| M5 Ph1 | RX_TEXT Core 0→Core 1→LVGL one-way, messages_view | ✅ Done | — |
| M5 Ph2 | FIFO-8 inbox, scroll, outbound IPC_CMD_SEND_TEXT | ✅ Done | — |
| M5 closure | Cascade single-source-of-truth, dual-session race eliminated (P0-3) | ✅ Done | — |
| B2 | IPC config soft-reload — LoRa subset (3 keys, no MCU reset) | ✅ Done | — |
| B3 | IPC config surface — 88 keys / 15 groups, per-channel discriminator | ✅ Done | `728dfa59d` (sub) |
| Phase 6 | draft_store LFS migration (`/.draft_XXXXXXXX`) | ✅ Done | `937e98f` |
| Phase 7 | LRU persist LFS migration (`/.mie_lru.bin`) | ✅ Done | `d4ae366` |
| Phase 8 | Notification system (vib_motor, DnD/QuietHours, LFS persist) | ✅ Done | `5a0a392` |
| Phase 9 | Soft RTC (wall_clock UTC+TZ, GNSS sync toggle, SysDiag time page) | ✅ Done | — |
| Phase 9b | UTC unix-second DM timestamps (epoch in dm_store, HH:MM in UI) | ✅ Done | `0f3c5d4` |
| Phase 4.3 | HW Diag charge-control page (EN_CHG/HIZ/WD/SYSRESET) | ✅ Done | — |
| H-1 probe | GPIO 33 wake-source validation (button HW + IRQ + INTE4) | ✅ Done | `ed2ccb5` |
| H-1 | Power button driver (debounce + long-press, dormant_irq armed) | ✅ Done | — |
| Phase C-1 Sprint 1 | Core 1 dormant infrastructure (WFI loop, scheduler suspend, watchdog gate) | ✅ Done | `15200aa` |
| Phase C-1 Sprint 2 (lite) | Core 0 idle-hook WFI (gap-time savings, IDLE 44 → 42 mA) | ✅ Done | `671842b` |
| Phase C-1 Sprint 3a | IPC IDs 0x0A / 0x8D / 0x8E + Core 1 IPC-driven SLEEP entry | ✅ Done | `f912438` |
| Phase C-1 Sprint 3b | Core 0 dormant IPC handlers + SX1262 warm sleep + watchdog pause | ✅ Done (later pivoted, see dir-A row below) | `e5b9c90` |
| Phase C-1 Sprint 3b | Long-press PWR → SLEEP wiring (case 8 dispatch) | ✅ Done | `9b33c01` |
| Phase C-1 Sprint 3b | Wake-on-release guard in WFI loop | ✅ Done | `70ce264` |
| Phase C-1 Sprint 3b | Wake-to-ACTIVE post-SLEEP via LONG_PRESS_END | ✅ Done | `42f7fa5` |
| Phase C-1 dir-A pivot | Drop SX1262 sleep from dormant handler (peer DM delivery preserved); end-to-end DM-during-WFI verified with peer ebe7 | ✅ Done | parent `434872d` / submodule `fd5103217` |
| Phase C-1 cleanup | Remove case 9 / 10 SWD instrumentation (dead-weight after dir-A) | ✅ Done | `380e3b2` |
| Phase C-1 SLEEP USB-meter bench | Power-savings number not yet quantified; target re-evaluated after dir-A removed the radio sleep delta | ⏳ Pending — see TODO_NEXT M-9 | bench session |

---

## B-cut Detail

| Cut | Keys added | Commit |
|-----|-----------|--------|
| B2 | `LORA_REGION`, `LORA_TX_POWER`, `LORA_HOP_LIMIT` | `ed6fa3ee5` (sub) |
| B3-P1 | 30 Device/LoRa/Position/Display extras | `4f9e7d8` / `582c213` / `7e950cd` |
| B3-P2 | 14 Power/Security/Owner/Channel-module-on-primary | `b962573` |
| B3-P3 | 14 ModuleConfig (Telemetry/NeighborInfo/RangeTest) | `d637bf5` / `f2e5149` |
| B3-P4 | 15 DetectionSensor/CannedMessage/AmbientLighting/Paxcounter | `5c45c69` |

---

## SWD Test Coverage

| Script | Phase | Last result |
|--------|-------|------------|
| `test_l1_notif.py` | Phase 8 | 8/8 PASS — 2026-05-07 (post P0-4 fix + grid-nav rewrite) |
| `test_l1_draft_lfs.py` | Phase 6 | 9/9 PASS |
| `test_l1_lru_lfs.py` | Phase 7 | 8/8 PASS (boot last_err=-5 carry, see H-12) |
| `test_l1_hwdiag_chgctrl.py` | Phase 4.3 | 9/9 PASS (HIZ destructive toggle skipped on battery-less bench) |
| `test_l1_rtc.py` | Phase 9 | 10/10 PASS |
| `test_l1_dm_timestamp.py` | Phase 9b | 5/5 PASS |
| `test_l1_notif_stress.py` | Phase 8 | 7/7 PASS — T3 throughput now 220 ms/fire (was 5 ms) because F-1a vTaskDelay cap reduction made lvgl_task 40 % CPU, leaving bridge_task only ~50 %. Per-test timeout bumped 90 s → 300 s in `run_l1_suite.sh` to fit 1000-event burst comfortably. |
| `run_l1_suite.sh` (master) | — | **7/7 tests, 56/56 criteria PASS** — 2026-05-07 (post F-1a + notif_stress timeout bump 90 s → 300 s) |
| `test_l1_persist_latency.py` | M-6 | Informational. dm_persist mean 57 ms / max 187 ms; lru mean 7 ms / max 74 ms; notif mean 10 ms / max 76 ms (30 saves each). |
| `test_l1_lfs_truncate.py` | M-3 | 3/3 cycles PASS — N×J-Link reset never triggers an auto-format; LFS journaling is robust against ungraceful resets. |
| `test_l1_lfs_meta_corrupt.py` | M-4 | 4/4 PASS — wipe LFS superblock (0x10C20000, 4 KB) → reboot → c1_storage_init detects + auto-formats; fresh self_test passes. **DESTRUCTIVE — wipes user data**. |
| `test_l1_postmortem.py` | postmortem chain | 7/7 PASS — SWD-trigger `udf #0` via `g_mokya_pm_test_force_fault` → fault handler captures (cause=2 HARDFAULT, pc/sp/cfsr/hfsr all valid, 64 stack words) → SYSRESETREQ → boot surface clears magic, payload preserved at 0x2007FC80. **DESTRUCTIVE**. |
| `test_l1_watchdog_chain.py` | watchdog liveness | 9/9 PASS — set `g_mokya_wd_test_freeze_heartbeat=1` on Core 0 → idle hook stops bumping c0_heartbeat → wd_task on Core 1 detects 4 s silence → snapshots cause=WD_SILENT into postmortem c1 → stops kicking → HW watchdog (3 s) auto-resets the chip → boot surfaces the slot. **DESTRUCTIVE**. |
| `test_l1_watchdog_chain_per_task.py` | W-1 per-task wd | 28/28 PASS (4 tasks × 7 assertions) — exercises bridge / lvgl / ime / kpscan freeze flags individually; each one captures cause=WD_SILENT with `task_name` set correctly, HW WD auto-resets within 7 s, postmortem cause+name preserved post-reboot. **DESTRUCTIVE × 4**. |
| `test_l1_postmortem_c0.py` | Core 0 fault path | 6/6 PASS — JLink halt + `SetPC 0xFFFFFFFE` + go → Core 0 takes IACCVIOL (PC has Thumb bit clear, fetches unmapped) → MEMMANAGE → mokya_pm_fault_capture_c0 writes postmortem_c0 (0x2007FB00) with cause=3, core=0, pc=0xFFFFFFFE, cfsr=0x1 → SYSRESETREQ → boot surface clears magic. **DESTRUCTIVE**. |
| `test_l1_postmortem_graceful.py` | graceful reboot | 3/3 PASS — `meshtastic --reboot` triggers Meshtastic admin reboot path → RebootNotifier::onReboot fires `mokya_pm_snapshot_graceful_reboot()` → postmortem c0 cause=7 (GRACEFUL_REBOOT). Distinguishes a soft reboot from a fault when triaging field unit reboot history. |
| `test_l1_soak_mixed.py` | mixed-workload soak | **4 hr full run PASS — 2026-05-08**. heap drift -88 B (one-shot settle, then locked), format_count=0, st_failures=0, postmortem c0/c1 magic=0, 13758 keys 0 err, 465 DMs 0 err, 95 LRU saves, 462 DM persist saves. Single-threaded design (pylink doesn't tolerate concurrent SWD). Vibration disabled in build for unattended overnight run; reverted post-soak. |
| `test_ipc_config.sh` | B3 | PASS (all 4 phases) |

---

## Resolved P-x Bugs

| ID | Summary | Fix |
|----|---------|-----|
| P2-2 | Core 0 FreeRTOS SMP → HardFault | `configNUMBER_OF_CORES=1` + patch_arduinopico.py |
| P2-10 | Graceful reboot via RebootNotifier + tud_disconnect | M2 |
| P2-11 | Flash write HardFault (XIP off + interrupt + Core 1 running) | M2 wrap + core park |
| P2-12 | detachInterrupt ISR-unsafe → CoreMutex malloc panic | M2 |
| P2-13 | XIP cache disabled since boot → 16× throughput gap | Cache re-enable at boot |
| P2-14 | Sensor bus I2C baudrate incorrect | M3.4.5a fix |
| P2-15 | PSRAM MAX_SELECT=0 → 93.75% read error | APS6404L tCEM fix |
| P2-16 | Flash @75 MHz transient ~1e-5 error rate | CLKDIV=2 (37.5 MHz) |
| P2-17 | IPC byte bridge mid-frame truncate | yield-until-full backpressure |
| P2-18 | Meshtastic perhapsSetRTC clobbers wall_clock | submodule patch |
| P2-19 | PhoneAPI LOG_DEBUG clobbers txBuf after encode | submodule patch (LOG before encode) |
| P2-20 | c1_ready race: Core 0 flash op before Core 1 ready | defer Core 1 launch to vApplicationIdleHook |
| P0-1 | cascade encoder wrote packet.id as varint (should FIXED32) | nanopb field tag fix |
| P0-2 | Intermittent HardFault | 64-word stack snapshot infra ready; not yet reproduced |
| P0-3.1/3.3 | Dual-session race (was actually hardcoded my_node_num) | removed hardcode |
| G-4 | poll_low_batt false-positive latch on no-battery boards | fixed 2026-04-30 `7852fe6` |
| P3-5 | MDBL v2 dict collision with v4 build | v2 retired; MIE4 v4 only |

---

## Build Quick Reference

```sh
# Core 1 only
bash scripts/build_and_flash.sh --core1

# Both cores
bash scripts/build_and_flash.sh

# MIE host tests (Windows)
cmake -S firmware/mie -B build/mie-host -G "Visual Studio 16 2019" -A x64
cmake --build build/mie-host --config Debug --target RUN_TESTS
```
