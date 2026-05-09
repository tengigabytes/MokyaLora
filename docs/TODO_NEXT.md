# TODO_NEXT

Prioritised work backlog as of 2026-05-07 (post-validation pass).
For bug details see `docs/current-state/known-issues.md`.
Test results: `docs/test-reports/2026-05-validation-report.md`.

---

## HIGH — blocks shipping or core feature

| # | Item | Blocks | Files | Next step | Est. |
|---|------|--------|-------|-----------|------|
| ~~P0-4~~ | ~~Core 1 boot regression — view_router never inits~~ | ✅ 2026-05-07 — bq25622 holds power-bus mutex while calling notification_event → lm27965 re-acquires same non-recursive mutex → same-task deadlock. Fix: snapshot ADC values + release mutex before notif block. L1 master suite 7/7 + 56/56 PASS confirmed. | — | — |
| ~~H-1~~ | ~~Power button (GPIO 33) driver~~ | ✅ 2026-05-04 — `firmware/core1/src/power/power_button.{c,h}` (ISR + debounce + long-press, callback API). SOS still blocked on UI + IPC plumbing, not the driver. | — | — |
| H-2 | BQ27441 cold-boot NACK workaround | Fuel gauge unreliable on 20% of cold boots | `fuel_gauge_task.c` | Investigate GPOUT pull-up; add 500 ms init retry | 1h |
| ~~H-3~~ | ~~Phase 9 RTC harness~~ | ✅ Session 2 (commit `aff0aa2`) — `scripts/test_l1_rtc.py` | — | — |
| ~~H-4~~ | ~~Phase 8 notification stress harness~~ | ✅ Session 2 — `scripts/test_l1_notif_stress.py` | — | — |
| ~~H-5~~ | ~~Phase 9b DM timestamp harness~~ | ✅ Session 2 — `scripts/test_l1_dm_timestamp.py` | — | — |

---

## MEDIUM — quality / completeness

| # | Item | Blocks | Files | Next step | Est. |
|---|------|--------|-------|-----------|------|
| ~~M-1~~ | ~~Master test runner + report generator~~ | ✅ Session 2 — `scripts/run_l1_suite.sh`. **Now 5/7 PASS, 45/56 criteria — see M-7b for the 2 stale tests.** | — | — |
| ~~M-2~~ | ~~Peer-loop DM PKI test~~ | ✅ 2026-05-07 — `scripts/test_loop_dm_pki.py` 30 rounds, 60/60 delivered, 0 drops. Validates dir-A pivot end-to-end. | — | — |
| ~~M-3~~ | ~~LFS truncate-recovery test~~ | ✅ 2026-05-07 — `scripts/test_l1_lfs_truncate.py` 3/3 cycles. N×J-Link reset never triggers auto-format; LFS journaling robust against ungraceful resets (brown-out, watchdog, power-button-during-write). | — |
| ~~M-4~~ | ~~LFS metadata-corrupt test~~ | ✅ 2026-05-07 — `scripts/test_l1_lfs_meta_corrupt.py` 4/4. Wipe superblock @ 0x10C20000 → reboot → c1_storage_init detects + auto-formats; fresh self_test passes. ⚠️ DESTRUCTIVE — wipes user data. | — |
| M-5 | 30-minute DM soak (#61) | Message-persist reliability | `scripts/test_loop_dm_pki.py --rounds 300 --interval 6` | Bidirectional 300×6s; pass run 2026-05-07. **Pending:** persist counter end-state + heap drift table — see validation report B4 | 30 min run |
| ~~M-6~~ | ~~Persist-latency statistics (#67)~~ | ✅ 2026-05-07 — `scripts/test_l1_persist_latency.py` 30 round per module. **Findings:** dm_persist mean 57 ms / max 187 ms (significantly slower than peers, possibly due to per-peer file path); lru_persist mean 7 ms / max 74 ms; notif_persist mean 10 ms / max 76 ms. All within usability bounds; tail latency dominated by flash erase blocks. Aggregate stats only (full 64×u32 ring per probe overflowed .bss → MSP guard). | — |
| M-7 | B3-P4 ModuleConfig 15 keys SWD test | settings_view regression incomplete | `scripts/test_ipc_config.sh b3p4` | Extend existing b3p4 harness; run on Rev A | 1h |
| ~~M-7b~~ | ~~L1.1 + L1.4 grid-menu rewrite~~ | ✅ 2026-05-07 — both tests PASS; L1 master suite 7/7 + 56/56 PASS confirmed post P0-4 fix | — | — |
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
| ~~L-6~~ | ~~Audio code removal~~ | ✅ 2026-05-07 — already excluded via `MESHTASTIC_EXCLUDE_AUDIO=1` in platformio.ini and no Core 1 audio driver exists. No actual code to remove. The audio GPIO defines in `mcu-gpio-allocation.md` are board-spec docs, not compiled code. RAM saved for F-11 came from BUFFER_SIZE_UP 4096 → 2048 instead. | — |
| ~~L-7~~ | ~~Bi-gram / context ranking for MIE LRU~~ | ~~Long-passage lift~~ — primary motivation (P1.6.1) closed 2026-05-07 as accepted limit; no current trigger to implement.  Keep design doc `archived/mie-smarten-ranking.md` for reference if scope re-opens. | — |
| L-8 | GNSS real NMEA → IpcGpsBuf (M3.5 Phase 2) | Location reporting from Teseo | 3h |
| L-9 | BATFET ship-mode out-of-box procedure | Manufacturing doc | 1h |
| L-10 | Watchdog postmortem 256 B buffer formal test | Current size appears sufficient | 1h |
| ~~W-1~~ | ~~Per-task watchdog coverage (Core 1 sub-task hangs)~~ | ✅ 2026-05-07 — `wd_task` now watches `s_watched[]` of 5 heartbeats (c0 + bridge + lvgl + ime + kpscan); each frozen task captures cause=WD_SILENT with `task_name` set. Regression: `scripts/test_l1_watchdog_chain_per_task.py` 28/28 PASS. Closes gap in `docs/design-notes/watchdog-coverage-gap.md`. | — |
| C-1 | UI charter — document BACK semantic (returns to BOOT_HOME, not launcher) | Surfaced 2026-05-07 by `test_rtt_uxnav.py`. Currently undocumented in `docs/ui/00-design-charter.md` Global rules. | 0.5h |
| C-2 | UI doc sync — UX coverage gaps | `docs/ui/10-status-bar.md` TX/RX still stubbed; `docs/ui/20-launcher-home.md` env-sensor (LPS22HH IPC) still pending; `docs/ui/01-page-architecture.md` notification + wall-clock pages already implemented but not yet recorded | 2h |
| C-3 | Extend RTT UX coverage to IME composition + DM reply round-trip | Build on `test_rtt_uxnav.py`. Currently covers 6 view transitions; add IME compose → commit text → send DM via Messages → peer ACK on the same harness | 2h |
| ~~F-1a~~ | ~~lvgl_task vTaskDelay cap 100 ms → 16 ms~~ | ✅ 2026-05-07 — fps 9 → 31 idle / 44 active; CPU 12 % → 23 %. L1 7/7 PASS. See `fps-bottleneck-analysis.md`. | — | — |
| ~~F-1b~~ | ~~lvgl_task notify-driven wake~~ | ⚠️ **2026-05-07 attempted, reverted.** Implementation worked correctly (idle 5.9 fps / 14 % CPU; scroll @ 60 keys/s gave **58 fps** — render rate cleanly tracked input rate). However the change made fps **input-rate-dependent** rather than refresh-rate-dependent: scroll @ 30 keys/s dropped from 44 → 32 fps. Acceptable trade-off in principle but represents a behavioural change for views with "free" animations (status bar tick) that don't currently call `lvgl_request_redraw`. Reverted to vTaskDelay cap=16 ms. To re-enable cleanly, would need to wire `lvgl_request_redraw` into every UI mutator path — bigger refactor than estimated. Re-open if idle CPU becomes a power concern. | 4–6h (deeper than first thought) |
| ~~F-2~~ | ~~Render-spike triage~~ | ✅ 2026-05-07 — diagnosed: spikes are **exclusively view transitions** (47 ms / 99 % screen / 3 flushes). Steady-state interactive workloads are spike-free. Tried `set_parent`-bypass optimisation; **regressed** IDLE fps 44 → 26 because cached widget tree walked every frame. Reverted. View transition cost is the price of caching; acceptable as-is at 15 fps for one frame on user-initiated nav. Deeper work (FB-snapshot cache in PSRAM) deferred — see `fps-bottleneck-analysis.md` end. | — | — |
| **F-3** | **Nodes list per-row invalidate on scroll** | Active scroll fps **11 → ~30+** | `firmware/core1/src/views/nodes_view.c` | LVGL benchmark 2026-05-07 (`docs/test-reports/2026-05-lvgl-benchmark.md`) shows Nodes view drops to 11.5 fps under continuous DOWN inject — render mean 43 ms per iter, 22 spikes in 2 s. Cause: cursor move re-renders the full visible list area instead of just the two rows whose focus changed. Fix: in the down/up handler, `lv_obj_invalidate` ONLY the old focus row + new focus row, not the parent list. | 1–2h |
| **F-4** | Settings tree per-row invalidate (same fix) | 22 → ~35 fps | `settings_app_view.c` | Same root cause as F-3. 16 spikes in 2 s. | 1–2h |
| **F-5** | Tools / Channels / Messages per-row invalidate (same fix) | 28–32 → ~38 fps | `tools_view.c`, `channels_view.c`, `messages_view.c` | Same root cause as F-3. 6–9 spikes per 2 s each. | 2h batch |
| F-6 | Status bar minute-change short-circuit | -2 ms idle | `status_bar.c` | refresh_time() invalidates the time label every tick; only invalidate when HH:MM actually changes. | 0.5h |
| ~~F-3~~ | ~~Nodes list per-row invalidate~~ | ✅ 11.5 → 16 fps active. Scroll-bound past that (every keypress repaints the list as visible nodes change — fundamental scroll cost). | — | — |
| ~~F-4~~ | ~~Settings tree per-row invalidate~~ | ✅ 22 → 30 fps active, spikes 16 → 5 | — | — |
| ~~F-5~~ | ~~Tools / Channels / Messages per-row invalidate~~ | ✅ 28 → 37, 32 → 37, 32 → 37; spikes all → 0 | — | — |
| ~~F-6~~ | ~~status_bar HH:MM short-circuit~~ | ✅ idle render -0.2~0.5 ms | — | — |
| ~~F-7~~ | ~~status_bar / hint_bar same-text guard~~ | ✅ wraps lv_label_set_text in strcmp guard | — | — |
| ~~F-11~~ | ~~DMA double-buffer in flush_cb~~ | ✅ 2026-05-07 — landed after BUFFER_SIZE_UP 4096 → 2048 freed 2 KB. Bench: Nodes active flush 10.7 → **8.9 ms** (-1.8), Settings active flush 3.2 → 2.5 ms. Other views' flush is single-row (h==1 fast-path) so unchanged. View-transition spike helps most on multi-row dirty rects (full-screen ~5 ms saved on the 9 ms flush portion). | — |
| F-9 | LVGL selector style → direct `lv_obj_set_style_*` | speculative — needs LVGL profiling first | several views | LVGL style cascade walks selector tree per widget per render. Direct sets bypass cascade. Unknown how much that contributes. | 2–3h after profiling |

---

## 4-hour stability soak (Session 5)

✅ **Done 2026-05-08** — `scripts/test_l1_soak_mixed.py --hours 4` PASS:
- duration 4h 0m 3s; heap drift -88 B (one-shot settle, locked thereafter)
- format_count=0, st_failures=0, postmortem c0/c1 magic=0
- 13758 keys 0 err / 465 DMs 0 err / 95 LRU saves / 462 DM persist saves
- vibration disabled in build for overnight quiet, reverted post-soak (DM/SOS → VIBRATE again, NOTIF_SETTINGS_VERSION 0x02)

Pass criteria all met. Production stability baseline established.

---

## Session schedule

| Session | Scope | Status |
|---------|-------|--------|
| 1 | Full doc reorganization (Workstream A + C) | ✅ done (commit `8d9aaba`) |
| 2 | H-3 + H-4 + H-5 + M-1 (L1 harnesses + master runner) | ✅ done (commit `aff0aa2`, 7/7 + 56/56 PASS — **claim now stale: 5/7 due to 904eb71 UI refactor**) |
| 3 | M-2 peer-loop PKI DM + B3 RTT UX nav + dir-A doc reconcile (Phase A) + 30-min DM soak | ✅ 2026-05-07 — see `docs/test-reports/2026-05-validation-report.md` |
| 4 (next) | M-7b (test rewrites) + M-3 + M-4 + M-6a (latency probes) | 4–5h |
| 5 | M-6 (latency stats) + 4-hour soak harness + run | 2h + 4h soak |
