# DORMANT Entry Design (Phase C)

**Status:** Phase C-1 landed; pivoted to direction A on 2026-05-06.
See **§17** for the as-built design and end-to-end test data.  Earlier
sections (§2–§14, §16) are kept as historical context for the design
exploration; **claims about SX1262 sleep / radio current savings in
those sections were superseded** when the radio sleep call was removed
from the 0x8D handler.

**Target:** Production IDLE 44 mA → DORMANT ~150 µA (−290×)  
**Owner:** Core 1 (state machine), Core 0 (LoRa cooperation)  
**References:**
- `docs/requirements/software-requirements.md` §3 (Power FSM spec)
- `docs/design-notes/firmware-architecture.md` §4.5 (FSM diagram)
- `docs/design-notes/power-architecture.md` §8.5 (mA budget)
- `docs/current-state/known-issues.md` H-11 (Phase C-1 dir-A landed; bench measurement pending)
- Project memory `project_rp2350_bootrom_resets_core1.md`

---

## 1. Overview

The MokyaLora power FSM has four states defined in software-requirements §3:
`ACTIVE / IDLE / SLEEP / SHIPPING`. Today only `ACTIVE ↔ IDLE` is implemented.
This document plans the rollout of `SLEEP` (true RP2350 DORMANT entry) and the
prerequisites for `SHIPPING`.

`SLEEP` requires both Cortex-M33 cores to park and the system clock to be
gated. Since Core 0 owns Meshtastic + LoRa + USB CDC and Core 1 owns the
power FSM, an **IPC-driven two-core handshake** is required.

The wake sources are documented in §3 of software-requirements:

| Source         | Trigger                    | Status on Rev A      |
|----------------|----------------------------|----------------------|
| Power button   | GPIO 33 falling edge       | ✓ validated `ed2ccb5` |
| LoRa interrupt | SX1262 DIO1                | needs DIO1→GPIO route check |
| USB insertion  | VBUS detect                | GPIO 1 IRQ exists     |
| IMU WoM        | LSM6DSV16X INT1            | GPIO route TBD        |

GPIO 33 has been bench-validated to fire `DORMANT_WAKE_INTE4` bit 6 in normal
mode (`firmware/core1/src/power/power_button_probe.c`). The remaining work is
the two-core handshake plus the actual `POWMAN` configuration.

## 2. Phased Rollout

### Phase C-1 — SLEEP, PWR_BTN-only wake (simplest)

Long-press power button (or eventually 5-min IDLE timeout) parks both cores
into RP2350 DORMANT. Wake on GPIO 33 falling edge only. LoRa cold-restarts
on wake — accept ~5 s wake latency.

**Scope:**
- IPC additions: `IPC_CMD_DORMANT_REQUEST` (C1→C0), `IPC_CMD_DORMANT_ACK` (C0→C1)
- Core 0: ACK request → SX1262 cold sleep → suspend Meshtastic loop → WFI
- Core 1: wait Core 0 ACK → snapshot peripherals → POWMAN DORMANT
- Wake: GPIO 33 → POWMAN restores Core 1 sys_clk → Core 1 wakes Core 0 via doorbell → both re-init

**Acceptance criteria:**
- Bench measurement < 5 mA during SLEEP (Rev A floor; 3.3 V LDO Iq + Teseo VCC residual cap is well above the 150 µA absolute target)
- Wake latency < 5 s end-to-end
- DM not lost across SLEEP cycle (when device wakes, queued messages still send)
- USB CDC re-enumerates ≤ 3 s after wake
- SWD-driven SYSRESET (`swd_request=4`) still recoverable as escape hatch

### Phase C-2 — SLEEP with LoRa wake

SX1262 stays in "sleep with warm restart" so its config + Rx state survive.
DIO1 routed to a `DORMANT_WAKE_INTE`-capable GPIO. Both GPIO 33 and DIO1 are
wake sources.

**New HW dependency:** confirm SX1262 DIO1 connects to an MCU GPIO (read schematic + `mcu-gpio-allocation.md`).

**Acceptance criteria:**
- All C-1 criteria
- Incoming LoRa packet wakes the device + delivers notification
- Mesh continuity: peer nodes don't drop MokyaLora's NodeInfo within typical advertise interval

### Phase C-3 — Full FSM + automatic timeouts

Per software-requirements §3:

```
ACTIVE ─60s no key─► IDLE ─5min no wake─► SLEEP
   ▲                  │ │                   │
   │                  │ └─any key/IPC─────► ACTIVE
   │                  │
   │                  └─ IMU WoM ────────► ACTIVE  (deferrable)
   │
   └── PWR 3 s long-press ──► SHIPPING (BQ25622 ship mode latch)
```

- Timer-based automatic descent
- IMU WoM wake source via LSM6DSV16X INT1 (deferrable)
- SHIPPING via BQ25622 BATFET = SHIP — chip releases BATFET on next VBUS plug

## 3. Sprint Plan

| Sprint | Scope | Status |
|---|---|---|
| **1** | Core-1-only DORMANT validation: peripheral snapshot + WFI loop + GPIO 33 wake. No Core 0 cooperation. | ✓ landed `15200aa` (no bench Δ — Core 1 share too small) |
| **2 (lite)** | Core 0 `__wfi()` in `vApplicationIdleHook`. No IPC, no main-loop pause. | ✓ landed `671842b` (IDLE 44 → 42 mA) |
| **3a** | IPC IDs 0x0A / 0x8D / 0x8E + Core 1 IPC-driven entry path. SWD-injected ACK validates Core 1 half. | ✓ landed `f912438` (timeout path SWD-verified) |
| **3b** | Core 0 0x8D handler + Meshtastic main-loop pause + SX1262 cold sleep + 0x8E wake. End-to-end SLEEP with bench < 5 mA. | ✓ landed `e5b9c90` (sub `628bc3f5`); 4 polish commits then **pivoted to dir-A** (`434872d` sub `fd5103217`) — radio sleep dropped, DM delivery preserved. See §17. |
| **4** | Phase C-2: SX1262 warm sleep + DIO1 wake routing + Core 0 fast Rx restore. | deferred — RX_DUTY_CYCLE option opened by dir-A pivot, see §17 follow-up |
| **5** | Phase C-3: 5-min IDLE timer + SHIPPING + (optional) IMU WoM. | deferred |

Totals: ~6-7 sessions, mostly Core 0 work from here.

## 4. IPC Additions (for Sprint 3)

The IPC numbering convention in `ipc_protocol.h` reserves the 0x0x range
for Core 0 → Core 1 notifications and the 0x8x range for Core 1 → Core 0
commands. The dormant handshake follows that convention:

```c
/* ipc_protocol.h */
IPC_MSG_DORMANT_ACK     = 0x0A,  /* Core 0 → Core 1: ready to be parked */
IPC_CMD_DORMANT_REQUEST = 0x8D,  /* Core 1 → Core 0: request to enter DORMANT */
IPC_CMD_DORMANT_WAKE    = 0x8E,  /* Core 1 → Core 0: wake-up doorbell on resume */
```

Payload empty for all three; the doorbell + the message ID is the signal.

Earlier drafts of this document used 0x90/0x91/0x92 — that breaks the
direction-encoded numbering and was never landed in the header.

Handshake:

```
Core 1                                Core 0
  │                                     │
  │── IPC_CMD_DORMANT_REQUEST ────────► │
  │                                     │  pause LoRa Rx, enter SX1262 sleep,
  │                                     │  pause Meshtastic loop, flush USB
  │ ◄──── IPC_CMD_DORMANT_ACK ──────────│
  │                                     │
  │ snapshot peripherals                │ WFI (waiting for IPC_CMD_DORMANT_WAKE)
  │ POWMAN DORMANT (sys_clk gated)      │
  │                                     │
  │ ╔═══════════════ ASLEEP ═══════════════════╗
  │                                     │
  │ ◄── GPIO 33 falling edge ─── wake ─►│
  │ POWMAN restore sys_clk              │ doorbell ISR
  │ restore peripherals                 │ leave WFI
  │── IPC_CMD_DORMANT_WAKE ───────────► │
  │                                     │ resume Meshtastic, SX1262 cold restart
  │                                     │
  │ enter ACTIVE                        │ Rx live again
```

## 5. Risks & Open Questions

1. **Bootrom reset on Core 1 cold-boot** (memory `project_rp2350_bootrom_resets_core1.md`): RP2350 bootrom resets Core 1 on proc0 cold boot. DORMANT exit is *not* a cold boot but a wake — confirm bootrom is bypassed in this path.
2. **FreeRTOS state across DORMANT**: static state is preserved (SRAM survives), but `xTaskGetTickCount()` / scheduler timing must be re-armed on wake. Need to manually advance ticks based on a hardware wall clock (RTC) — soft RTC already implemented, can serve this purpose.
3. **Arduino-Pico FreeRTOS-SMP-disabled patch**: Core 0 uses single-core FreeRTOS; how does it cooperate with WFI on doorbell? Need to verify the Arduino-Pico main loop honours `__wfi()` in the right place.
4. **USB CDC re-enumeration**: clk_usb dies in DORMANT. Host sees disconnect. Acceptable per spec; wake re-enumerates in ~3 s.
5. **In-flight DM TX on SLEEP entry**: if user requests SLEEP while a DM is being transmitted, must complete the TX before parking (or queue and retry on wake). Sprint 3 addresses.
6. **Watchdog interaction**: `watchdog_task` kicks every 200 ms; HW watchdog 3 s timeout. Must `mokya_watchdog_pause()` for SLEEP duration; resume on wake.

## 6. Sprint 1 Detailed Spec

**Goal:** validate Core 1 DORMANT entry/exit mechanism in isolation.

**Deliverables:**
- New API `power_state_enter_dormant_test(void)` in `power_state.c` — bench-only entry point that does NOT coordinate with Core 0. Core 0 keeps running.
- Peripheral state snapshot (GPIO 33 wake re-armed, sensor PD already active in IDLE, charger/fuel-gauge polling paused).
- POWMAN configuration: stop ROSC, switch sys_clk to XOSC at 12 MHz before `__wfi()` (ARM enters deep sleep when SCB.SLEEPDEEP=1).
- Wake handler: GPIO 33 falling edge ISR → restore sys_clk PLL → resume Core 1 task scheduler.
- New `swd_request = 6` value in `power_state_swd_poll()` to trigger this from JLink.
- Bench measurement: USB meter reading during the test, compared against IDLE baseline. Report Core 1 contribution to IDLE current.

**Success criteria:**
- Core 1 enters dormant, Core 0 keeps running normally.
- USB meter shows current drop ≥ 2 mA (Core 1 + flash XIP cache + sys_clk overhead share, conservative target).
- GPIO 33 button press wakes Core 1 cleanly.
- After wake: Core 1 resumes IDLE, GNSS still works, sensor reads correct values, IPC bridge to Core 0 still works.
- Run 5 enter/exit cycles via `swd_request=6` + button press; no zombie state.
- `swd_request=4` (BQ25622 SYSRESET) escape hatch still works as last-resort recovery.

**Non-goals (deferred):**
- Core 0 cooperation (Sprint 2)
- IPC additions
- Long-press button as user-facing trigger (still SWD-only in Sprint 1)
- Activity timeouts

**Risk mitigations:**
- Default `swd_request = 6` does NOT auto-trigger; entry only via SWD.
- If wake fails, `swd_request=4` SYSRESET recovers in ~2 s.
- All changes Core-1-only; Core 0 untouched.

## 7. Test Plan

Per sprint:

| Sprint | Bench test | Pass criterion |
|---|---|---|
| 1 | SWD trigger DORMANT, button wake, IBUS measurement | IBUS drops ≥ 2 mA during DORMANT vs IDLE; clean wake; 5 cycles no zombie |
| 2 | Same as 1 but via IPC handshake | Core 0 receives ACK request, parks; Core 1 wakes Core 0 via doorbell |
| 3 | End-to-end long-press → SLEEP → button → ACTIVE | < 5 mA bench, < 5 s wake, no DM loss across cycle |
| 4 | LoRa packet wake | Peer node sends packet; MokyaLora wakes + delivers notification |
| 5 | Auto timer descent + SHIPPING | 60 s no-key from ACTIVE → IDLE; 5 min from IDLE → SLEEP; 3 s long-press from any state → SHIPPING |

---

## 8. Sprint 1 — Detailed Plan

### Files modified / added

| File | Change |
|---|---|
| `firmware/core1/src/power/power_state.h` | Declare `power_state_enter_dormant_test()`; add `swd_request=6` semantics |
| `firmware/core1/src/power/power_state.c` | Implement enter/exit logic; wire to `power_state_swd_poll()` |
| `firmware/core1/src/power/sleep_core1.{h,c}` | NEW — RP2350 sys_clk park/restore + WFI helper |
| `firmware/core1/src/power/power_button.c` | Confirm wake IRQ already arms (no change expected) |

No changes to Core 0, IPC, or Meshtastic.

### Implementation order

1. Add `sleep_core1.{h,c}` with `core1_dormant_with_wakepin(uint pin)`:
   - Save current clk_sys + clk_peri configuration
   - Switch sys_clk to XOSC (12 MHz) — peripheral clocks follow
   - Set SCB.SLEEPDEEP
   - `__wfi()`
   - On wake: clear SLEEPDEEP, restore clk_sys to PLL @ 150 MHz
2. Add `power_state_enter_dormant_test()` in power_state.c:
   - Verify currently in IDLE state (refuse if ACTIVE)
   - Disable FreeRTOS systick interrupt
   - Pause watchdog (`mokya_watchdog_pause`)
   - Call `core1_dormant_with_wakepin(33)`
   - Resume watchdog
   - Re-enable systick
3. Add `case 6:` in `power_state_swd_poll()` calling the test entry point.
4. Build + flash + bench.

### Bench protocol

```
1. Set use_lp_standby = 0 (default GPSSUSPEND IDLE — no LP zombie risk)
2. Trigger IDLE: swd_request = 1
3. Wait 5 s for steady state, read USB meter — record as IDLE_baseline
4. Trigger DORMANT: swd_request = 6
5. Wait 5 s, read USB meter — record as DORMANT_C1_only
6. Press power button → wake
7. Read USB meter — should be back at IDLE_baseline
8. Repeat steps 4-7 four more times
9. Verify no GNSS zombie via teseo s_state.online + sentence_count
```

### Open question for Sprint 1

If `core1_dormant_with_wakepin()` clobbers shared `clk_sys`, Core 0 will also slow down or hang. The simplest fix: only WFI Core 1 without touching sys_clk. That gives a smaller saving but proves the wake-source path. If sys_clk gating is required for measurable savings, Sprint 2's two-core handshake is the cleanest path.

**Sprint 1 default: don't touch sys_clk.** Just deep-WFI Core 1 (SCB.SLEEPDEEP + `__wfi()`) and rely on the FreeRTOS scheduler being suspended. Measure the resulting savings.

---

## 10. Sprint 1 Bench Results (2026-05-06)

**Implementation:** `firmware/core1/src/power/sleep_core1.{h,c}` —
`core1_dormant_until_pwr_btn()` disables HW watchdog, suspends FreeRTOS
scheduler, masks SysTick TICKINT, then loops on `wfi` until
`g_pwrbtn_irq_count` increments (i.e., GPIO 33 fell). Wired into
`power_state_swd_poll` case 6.

**Validation:** All infrastructure paths exercised end-to-end:

| Criterion | Result |
|---|---|
| Enter dormant (counter increments) | ✓ |
| WFI loop suppresses Core 0 doorbell wake | ✓ (dormant_exit stays 0 across 6 s of bench observation) |
| HW watchdog disabled before WFI / re-enabled after | ✓ (no chip reset across loop) |
| Button press wakes — `g_pwrbtn_irq_count` change breaks loop | ✓ |
| Post-wake `enter_active` runs through normal chain | ✓ (state → ACTIVE, GNSS restored, IBUS back to baseline) |
| No zombie / no system reset over a cycle | ✓ |

**Power measurement:** **No visible savings.** IBUS during dormant
loop = 0x28 / 0x2A = 40 / 42 mA; identical to IDLE baseline of 42 mA.
USB meter resolution at this load is ±1 mA, so any sub-mA savings from
Core 1 ARM clock-gating are below the noise floor.

**Interpretation:** confirms the open-question hypothesis — Core 1's
share of the 44 mA IDLE current is too small to measure. The dominant
terms (Teseo VCC residual ~22 mA, 3.3 V LDO load ~few mA, Core 0 +
shared Flash XIP ~10-15 mA) all stay live during Core-1-only WFI.

**Conclusion:** Sprint 1 succeeds as **infrastructure validation** but
fails to deliver bench-visible savings. This was anticipated in the
sprint-1 spec ("the big DORMANT-target win comes only after Sprint
2/3"). The path forward is Sprint 2: Core 0 cooperation so that
Meshtastic + Arduino-Pico main loop also enters WFI, and eventually
sys_clk can be gated.

**Side artifact:** the `core1_dormant_until_pwr_btn` infrastructure is
ready to be reused as the Core-1 half of the Sprint 2 two-core
handshake — only the trigger source (IPC handshake instead of SWD)
needs to be added.

---

## 11. Sprint 2 (lite) Bench Results (2026-05-06)

**Implementation:** single-line `__wfi()` added to Core 0's
`vApplicationIdleHook` in
`firmware/core0/meshtastic/variants/rp2350/rp2350b-mokya/variant.cpp`.
The hook still increments `c0_heartbeat` first (preserves watchdog
liveness chain), then parks the ARM core.

This is the cheapest version of "Core 0 cooperation" — no IPC
handshake, no SX1262 sleep, no Meshtastic main-loop pause.  Just
honour the `yield()` / `delay()` gaps Meshtastic already emits inside
its main loop by sleeping the CPU instead of busy-looping.

**Bench measurement (Rev A, USB meter):**

| State | Pre-Sprint 2 | Post-Sprint 2 | Δ |
|---|---|---|---|
| ACTIVE | 107 mA | 105 mA | −1.9 % |
| **IDLE** | **44.29 mA** | **42.13 mA** | **−4.9 %** |

The ACTIVE drop reflects ~2 mA of yield()/delay() time inside the
Meshtastic main loop that previously burned CPU.  No functional
regression: LoRa stays IRQ-driven, USB CDC and watchdog unaffected,
mesh latency unchanged because all wake sources interrupt-driven.

**Conclusion:** Sprint 2 (lite) succeeds, delivering the first
bench-visible saving of the Phase C rollout.  The full IPC-handshake
SLEEP state (Sprint 3) is still required to drop into the < 5 mA
target — `__wfi()` in idle hook only saves the gap-time, not the
85 % of the ACTIVE-loop budget that Meshtastic spends actively
running.

## 12. Updated IDLE Trajectory

```
ACTIVE  baseline      107.5 mA
└─ LCD/LVGL pause       54.98 mA  (-53)
   └─ GNSS suspend       50.69 mA  (-4)
      └─ skip sensor poll 45.88 mA  (-5)
         └─ sensor chip PD 44.29 mA  (-1.6)
            └─ Core 0 WFI in idle hook   42.13 mA  (-2.16)  ← Sprint 2 (lite)
```

107.5 → 42.1 mA = **−65.4 mA / −60.8 %** vs original baseline.

---

## 13. Sprint 3a — IPC handshake + Core 1 trigger (Core 1 only)

**Goal:** wire Sprint 1's `core1_dormant_until_pwr_btn()` infrastructure to
an IPC-driven entry path, validated independently from Core 0 by injecting
a fake ACK via SWD. Lands the IPC IDs (§4) and the Core 1 state machine
without touching Meshtastic.

### Files modified / added

| File | Change |
|---|---|
| `firmware/shared/ipc/ipc_protocol.h` | Add `IPC_MSG_DORMANT_ACK = 0x0A`, `IPC_CMD_DORMANT_REQUEST = 0x8D`, `IPC_CMD_DORMANT_WAKE = 0x8E`. All header-only (payload_len = 0). |
| `firmware/core1/src/power/sleep_core1.{h,c}` | New `core1_request_dormant_via_ipc()`: pushes 0x8D on the c1→c0 cmd ring, spins on `g_dormant_ack_received` (with timeout), then enters the existing `core1_dormant_until_pwr_btn()` body. On wake, pushes 0x8E. New SWD-observable counters: `g_dormant_request_sent`, `g_dormant_ack_received`, `g_dormant_wake_sent`, `g_dormant_ack_timeout`. |
| `firmware/core1/src/ipc/ipc_dispatch.c` (or wherever 0x0x messages dispatch) | Add 0x0A handler: set `g_dormant_ack_received = 1`. |
| `firmware/core1/src/power/power_state.c` | New `swd_request = 7` calls `core1_request_dormant_via_ipc()`. Keep `swd_request = 6` (Sprint 1 path, no IPC) as the SWD-only control. |

### Test protocol

Until Sprint 3b is in place, Core 0 will receive 0x8D but won't reply.
The Core 1 path is validated by SWD-injecting the ACK:

```
1. swd_request = 1                       # enter IDLE (Sprint 1 prereq)
2. swd_request = 7                       # send 0x8D, start ACK wait
3. SWD: write g_dormant_ack_received=1   # simulate Core 0 ACK
4. Verify g_core1_dormant_enter_count++  # entered the WFI loop
5. Press PWR button                      # wake
6. Verify g_core1_dormant_exit_count++ and g_dormant_wake_sent++
7. Verify state == ACTIVE, GNSS / sensors / IPC bridge all healthy
8. Repeat 1-7 four more times — no zombie state
```

ACK timeout: if Core 0 never replies (Sprint 3b not landed), the request
returns false after ~500 ms with `g_dormant_ack_timeout++`. Caller stays
in IDLE — no harm done.

### Acceptance criteria

- 5 enter/exit cycles via SWD-injected ACK, all clean
- 0x8D + 0x8E observable on Core 0 RTT (just logged, not handled in 3a)
- ACK timeout path verified by NOT injecting the ACK once
- Sprint 1's `swd_request = 6` SWD-only path still works (regression check)

### Non-goals

- Core 0 handler for 0x8D / 0x8E (Sprint 3b)
- SX1262 sleep (Sprint 3b)
- Meshtastic main-loop pause (Sprint 3b)
- Long-press PWR as user trigger (Phase C-3)
- Bench current measurement — no Core 0 cooperation, expect no Δ

---

## 14. Sprint 3b — Core 0 ACK + main loop pause + SX1262 sleep + bench

> **SUPERSEDED 2026-05-06.** Sprint 3b landed essentially as designed
> in commit `e5b9c90` (submodule `628bc3f5`), but bench testing showed
> the SX1262 sleep call dropped peer DMs sent during the SLEEP window.
> The handler was pivoted to **direction A** in commit `434872d`
> (submodule `fd5103217`): the `RadioLibInterface::sleep()` /
> `startReceive()` calls were removed; everything else (IPC handshake,
> watchdog pause, Core 1 WFI loop, ACK push) was retained.  This
> section's spec is preserved as historical context — the < 5 mA
> target it called for is no longer the active acceptance criterion.
> See §17 for the as-built trade-off table and end-to-end test data.

**Goal:** end-to-end SLEEP state. Long-press PWR (or `swd_request=7`)
parks both cores. Bench target IDLE 42 mA → < 5 mA.

### Files modified / added

| File | Change |
|---|---|
| `firmware/core0/meshtastic/src/mesh/RadioLibInterface.cpp` (or `SX126xInterface`) | Expose `enterColdSleep()` / `wakeColdRestart()`. Cold sleep = `setSleep(false /* warmStart */, 0)` since Sprint 3 doesn't need fast Rx restore. Sprint 4 (Phase C-2) will switch to warm sleep + DIO1 wake. |
| `firmware/core0/.../variants/rp2350b-mokya/ipc_dormant_handler.cpp` (NEW) | Handler for 0x8D: ① wait `RadioLibInterface::isSending()` false (≤ 200 ms timeout) ② `enterColdSleep()` ③ `mokya_watchdog_pause()` ④ flush USB CDC tx ⑤ set `s_dormant_pending = 1` ⑥ push 0x0A ACK on c0→c1 data ring. Handler for 0x8E: clear `s_dormant_pending`, `wakeColdRestart()`, `mokya_watchdog_resume()`. |
| `firmware/core0/.../variants/rp2350b-mokya/variant.cpp` | Wrap Meshtastic's `loop()` body: when `s_dormant_pending` is true, skip the loop body and go straight to `__wfi()`. Doorbell from Core 1 (carrying 0x8E) is the wake source. |
| `firmware/core0/.../ipc_dispatch_table.cpp` (or however 0x8x dispatches) | Register the 0x8D / 0x8E handlers. |
| `firmware/core1/src/power/sleep_core1.c` | Drop the SWD-injected-ACK fallback once Core 0 path is real; keep the timeout for safety. |

### End-to-end flow

```
Core 1                                Core 0
  │ swd_request=7 (or long-press PWR)   │
  │── 0x8D DORMANT_REQUEST ───────────► │ ipc_dormant_handler
  │                                     │   ① wait isSending() false (≤ 200 ms)
  │                                     │   ② SX1262 enterColdSleep()
  │                                     │   ③ mokya_watchdog_pause()
  │                                     │   ④ flush USB CDC
  │                                     │   ⑤ s_dormant_pending = 1
  │ ◄──── 0x0A DORMANT_ACK ─────────────│   ⑥ push ACK
  │                                     │
  │ wait g_dormant_ack_received         │ next loop() top → skip body
  │ mokya_watchdog_pause()              │ idle hook WFI (Sprint 2 lite)
  │ vTaskSuspendAll() + WFI loop        │
  │                                     │
  │ ╔═══════════════ ASLEEP ═══════════════════╗
  │   only ARM core IRQs running              │
  │                                     │
  │ ◄── GPIO 33 falling edge ────       │ (no effect on Core 0)
  │ exit WFI loop, restore SysTick      │
  │ xTaskResumeAll()                    │
  │ mokya_watchdog_resume()             │
  │── 0x8E DORMANT_WAKE ──────────────► │ doorbell ISR wakes Core 0 from WFI
  │                                     │   clear s_dormant_pending
  │                                     │   SX1262 wakeColdRestart()
  │                                     │   mokya_watchdog_resume()
  │ enter_active                        │ Meshtastic loop() runs again
  │ → ACTIVE state                      │ → Rx live, USB re-enumerates
```

### Bench validation (peer ebe7 on COM7)

| Test | Pass criterion |
|---|---|
| IBUS during SLEEP | < 5 mA (from 42 mA IDLE baseline) |
| Wake latency: PWR press → USB CDC re-enumerated | < 5 s |
| DM continuity: peer sends DM during SLEEP → wake | inbox shows DM after wake |
| 5 sleep/wake cycles | no zombie, no chip reset, GNSS sentence_count keeps advancing across cycles |
| Sleep entered while a TX is in flight | TX completes before sleep, peer ACK observed |
| `swd_request=4` SYSRESET emergency exit | still recoverable |
| Watchdog | no spurious reset across the SLEEP duration |

### Risks (ordered by severity)

1. **In-flight LoRa TX:** SX1262 `setSleep` mid-TX corrupts the air frame. Mitigation: spin-wait `isSending()` in the 0x8D handler, with a 200 ms cap. If still TX-busy at cap, NAK the request (return 0x0A with payload byte = 1 = BUSY) and Core 1 retries later.
2. **Watchdog:** both cores' heartbeat increments stop during SLEEP. `mokya_watchdog_pause()` must cover the full window on both sides; `g_c0_heartbeat` / `g_c1_heartbeat` deltas across SLEEP must not look like a hang. Confirm `mokya_watchdog_pause` is exported (Core 0 may not currently have a public API).
3. **USB CDC re-enumeration:** host sees disconnect; the cascade PhoneAPI client on Core 1 must not panic. Reuse the reboot path's USB-down handling if it already exists (check `tud_disconnect()` callers).
4. **Doorbell shared IRQ (memory `project_sio_irq_bell_shared.md`):** SIO_IRQ_BELL is shared across all 32 doorbell bits. Both Core 0's wake-from-WFI ISR and Core 1's IPC ISR must explicitly clear their own bit and re-arm without consuming the other's notification.
5. **Bootrom Core 1 reset (memory `project_rp2350_bootrom_resets_core1.md`):** Sprint 3 wakes via interrupt — *not* a cold boot, so bootrom should not run. Sprint 4+ (true POWMAN DORMANT with sys_clk gating) will need to revalidate.
6. **Stale FreeRTOS ticks:** `xTaskGetTickCount()` doesn't advance during the WFI loop. Tasks with absolute timeouts (TX retry, `vTaskDelayUntil`) may misbehave on wake. Mitigation: walk `xTaskGetTickCount()` forward by the elapsed wall-clock delta from soft RTC after `xTaskResumeAll()`.

### Acceptance criteria

All bench tests pass + the IDLE trajectory ladder gets a new bottom rung:

```
            └─ Core 0 WFI in idle hook   42.13 mA  ← Sprint 2 (lite)
               └─ SLEEP (full handshake)   < 5 mA  ← Sprint 3b target
```

### Non-goals (deferred to Phase C-2 / C-3)

- POWMAN DORMANT entry (sys_clk gating) — current Sprint 3 leaves clk_sys live
- DIO1 LoRa wake — Sprint 4
- 5-min IDLE → SLEEP timer — Sprint 5
- IMU WoM wake — Sprint 5
- SHIPPING state via BQ25622 BATFET — Sprint 5

### Direction-A pivot (2026-05-06)

§14 originally called for `RadioLibInterface::instance->sleep()` in the
0x8D handler, saving radio current at the cost of dropping any peer
DMs sent during the SLEEP window.  Direct test on Rev A confirmed the
trade-off cost: with warm sleep, MokyaLora's app layer never saw peer
DMs (the chip can't decode RF or fire DIO1 while in warm sleep).

Investigation of upstream Meshtastic on nRF52 / RP2040 / ESP32 found
they take the opposite trade-off: keep SX1262 in continuous RX, save
power on the MCU side via `mainDelay.delay()` + idle-hook WFI.  DMs
naturally wake the MCU through the existing chain (DIO1 IRQ → RadioLib
ISR → queue push → mainDelay.interruptFromISR → main task unblock).

Sprint 3b was pivoted to "direction A": drop the radio sleep call,
keep the IPC handshake + Core 1 WFI loop infrastructure.  See §17
for the test data and final trade-off table.

---

## 15. Sprint 3 Implementation Status (2026-05-06)

The Sprint 3 code is fully landed; only the live-bench USB current
measurement remains, which can only be done at the bench with the
Rev A board + USB meter + peer node ebe7 (COM7).

### Code commits

| Commit | Scope |
|---|---|
| `f912438` | Sprint 3a: IPC IDs 0x0A / 0x8D / 0x8E; Core 1 `core1_request_dormant_via_ipc()`; bridge_task ACK dispatch arm; SWD `swd_request=7` |
| `e5b9c90` (sub `628bc3f5`) | Sprint 3b Core 0: `ipc_dormant_handler.cpp` with TX-wait + SX1262 warm sleep + watchdog pause + ACK push (0x8D handler) and clear-pending + startReceive + watchdog resume (0x8E handler) |
| `9b33c01` | User-facing trigger: `POWER_BUTTON_EVENT_LONG_PRESS_START` from ACTIVE sets `swd_request=8`; new case 8 in `power_state_swd_poll` does `enter_idle()` + `core1_request_dormant_via_ipc()` |
| `70ce264` | Wake-on-release guard in `core1_dormant_until_pwr_btn`: tracks `was_held_at_entry` via new `power_button_is_pressed_now()`; swallows the release IRQ then waits for the next press edge |
| `42f7fa5` | Wake-to-ACTIVE post-SLEEP: `LONG_PRESS_END` from IDLE state runs `enter_active()` (the wake press traverses LONG_HELD → LONG_PRESS_END, not the CLICK path, because the FreeRTOS scheduler was suspended throughout the WFI loop) |
| `87eed84` | Sprint 3 implementation summary doc (this §15) and bench operator runbook |
| `256fb8f` | SX1262 BUSY-pin sleep proof via SWD (no bench equipment needed) |
| `57be4df` | SWD case 9/10 instrumentation + IBUS measurement notes (later removed in `380e3b2`) |
| `d0add30` | (RETRACTED in `e4ca744`) tightening pass on §16 SPSC race claim that was later disproved |
| `e4ca744` | Retract §16 "SPSC race" claim — root cause was JLink Commander hex-parse default; not a real race |
| `434872d` (sub `fd5103217`) | **Direction A pivot**: drop `RadioLibInterface::sleep()` from 0x8D handler; radio stays in continuous RX; DMs queue in c0→c1 ring during WFI and drain on wake.  Bench-verified end-to-end with peer ebe7. |
| `380e3b2` | Cleanup: remove case 9 / 10 SWD instrumentation (dead-weight after dir-A) |

### SWD validation summary

End-to-end one-shot J-Link harness, both case 7 (precondition-strict, IDLE → SLEEP)
and case 8 (auto-IDLE, ACTIVE → IDLE → SLEEP):

```
Pre-state   : state = ACTIVE/IDLE, all dormant counters = 0
Trigger     : w1 g_power_state_swd_request = 7 (or 8)
After 0.7-1.5 s :
  Core 0  request_count=1, ack_pushed=1, pending=1, busy_count=0
  Core 1  request_sent=1, ack_received=1, enter_count=1, exit_count=0
SWD wake    : w4 g_pwrbtn_irq_count = 1
After 0.5 s :
  Core 1  exit_count=1, wake_sent=1
  Core 0  wake_count=1, pending=0
```

Negative path (no ACK injected): `g_dormant_ack_timeout` increments,
`g_dormant_request_sent` increments, no chip-level wedge, state stays
in IDLE.

### SX1262 BUSY-pin sleep proof (no bench equipment)

The Sprint 3b 0x8D handler ends with `RadioLibInterface::instance->sleep()`
which calls `SX126xInterface::sleep()` → `lora.sleep(true)` (warm sleep).
Whether the chip *actually* transitions can be verified directly via SWD
without an oscilloscope or current meter: SX1262 datasheet says the BUSY
pin goes HIGH while the chip is in sleep mode.  BUSY is wired to RP2350
GPIO 28 (`SX126X_BUSY` in `variant.h`); SWD reads bit 28 of `SIO_GPIO_IN`
at `0xD0000004`.

Measured across one SLEEP cycle (commit `87eed84`'s same harness, with
GPIO_IN samples added):

| Stage | `SIO_GPIO_IN @ 0xD0000004` | bit 28 (BUSY) | Chip state |
|---|---|---|---|
| Pre-sleep (RX/standby) | `0x02AC48C1` | `0` | awake |
| Mid-sleep (`c0_pending=1`) | `0x12A208C1` | `1` | **SLEEP** ✓ |
| Post-wake (`c0_pending=0`) | `0x02A208C1` | `0` | awake (RX restored by `startReceive()`) |

Sleep ↔ wake `XOR = 0x10000000` — only bit 28 toggles between the
SLEEP and post-wake samples; the other bit changes between pre-sleep
and post-wake are keypad scan PIO outputs and sensor lines fluctuating
across time, unrelated to the radio.  This proves both legs of the
SPI handshake (`lora.sleep(true)` actually ran on the chip; the wake
`startReceive()` actually woke it again).

Caveat: this only proves chip mode transitioned correctly.  Actual
current draw — the `< 5 mA` Phase C-1 target — still needs a USB
meter at the bench.  But it removes the "did sleep() even reach the
chip?" uncertainty entirely.

### Bench operator runbook (next session at the bench)

**Live current measurement:**

1. USB-meter on the upstream USB-C input.  Record IBUS in ACTIVE
   (~107 mA pre-Sprint 2 / ~105 mA post), IDLE (~42 mA post Sprint
   2 lite), and SLEEP (target < 5 mA).
2. Drive transitions via SWD initially: `swd_request=8` from ACTIVE
   should land us in SLEEP; SWD-bump `g_pwrbtn_irq_count` to wake
   without touching hardware.
3. Then validate the real button path: hold PWR > 1.5 s from ACTIVE,
   release, observe IBUS holds at SLEEP level (verifies wake-on-
   release guard 70ce264).  Tap PWR — IBUS should jump back to
   ACTIVE level (verifies LONG_PRESS_END wake 42f7fa5).
4. Repeat the press/release cycle 5 times to look for any zombie
   GNSS / sensor / IPC state.  GNSS `sentence_count` (SWD-readable
   via teseo state) should keep advancing across cycles.

**DM continuity (peer ebe7 on COM7):**

1. Establish PKI (`scripts/nodeinfo_request.py` both directions —
   see CLAUDE.md "DM testing — PKI sync after every flash").
2. Enter SLEEP via long-press.
3. From peer: `python -m meshtastic --port COM7 --sendtext "post-sleep test" --dest '!538eebe7'`
4. Wait ≥ 30 s, wake the device.
5. Verify the DM lands in the inbox after wake.
   - If MISSED: SX1262 sleep dropped the in-air frame; need to add a
     buffer / queue.  Document for Sprint 4 (Phase C-2 warm sleep
     + DIO1 wake).
   - If DELIVERED: Sprint 3b acceptance closed.

**Watchdog liveness across SLEEP:**

Both `c0_heartbeat` and `c1_heartbeat` stop advancing during SLEEP.
`mokya_watchdog_pause()` is called by the 0x8D handler on Core 0;
Sprint 1's `core1_dormant_until_pwr_btn` directly disables the HW
watchdog before WFI.  Verify by SWD-reading both heartbeat counters
before and after a SLEEP/wake cycle: pre-sleep they should be
ticking; mid-sleep they're paused; post-wake they resume.  No
HW watchdog reset should fire across the cycle.

**If bench shows IBUS still well above 5 mA:**

The two most likely contributors:

- Meshtastic main loop continues to run on Core 0, doing periodic
  TX/RX/NodeDB tick work even with SX1262 asleep.  Mitigation: add
  a top-of-loop check that early-returns when `g_c0_dormant_pending`
  is set, putting Core 0 into pure WFI for the SLEEP duration.
- Teseo VCC residual (~22 mA in IDLE per H-14 measurements).  Sprint
  3 inherits the IDLE-state Teseo handling (GPSSUSPEND on Rev A).
  Going lower requires the Rev B WAKEUP routing (see
  `project_teseo_lp_first_entry_quirk.md`).

Either of these can be addressed in a follow-up commit without
touching the IPC handshake.

---

## 16. IBUS measurements via BQ25622 ADC (no USB meter)

> **PARTIALLY SUPERSEDED 2026-05-06.** The "IDLE radio in sleep" and
> "ACTIVE radio in sleep" rows in the ladder table below were measured
> while the Sprint 3b 0x8D handler still called `lora.sleep(true)`
> (commits `e5b9c90` / `628bc3f5`).  After the dir-A pivot
> (`434872d` / `fd5103217`) the radio sleep call was removed, so those
> states no longer occur in the as-built firmware.  The "ACTIVE radio
> on" (100 mA) and "IDLE radio on" (38 mA) rows remain valid baselines.
> The 6 mA radio-sleep delta is preserved here as historical context
> for the trade-off recorded in §17, not as a current measurement.

`docs/design-notes/dormant-entry-design.md` §15's Sprint 3b acceptance
listed "USB-meter IBUS in ACTIVE / IDLE / SLEEP" as bench-only work.
Without a USB meter we can still get a coarse, in-system reading: the
BQ25622 charger's built-in 12-bit ADC samples VBUS input current
(`ibus_ma`) once per second, and Core 1's `bq25622_state` snapshot is
SWD-readable.  This is **not** a substitute for a real USB meter
(see "Caveats" below) but is enough to establish whether the SX1262
sleep code path moves the needle at all.

### Instrumentation

`power_state.c` cases 9 and 10 (commit `<this commit>`) push
`IPC_CMD_DORMANT_REQUEST` and `IPC_CMD_DORMANT_WAKE` directly onto
the c1→c0 ring without entering Core 1's WFI loop.  This keeps
`charger_task` running (its 1 Hz I2C poll otherwise stalls when the
scheduler is suspended for the WFI loop), so SWD reads of
`bq25622_state.ibus_ma` reflect the chip's most recent ADC sample.

`ibus_ma` is at `0x200540DA` (offset `0x0A` of `bq25622_state` static
in `bq25622.c`); resolution is 2 mA/LSB per the driver comment at
`bq25622.c:171`.

### Raw observations (single-sample per stage, BQ25622 ADC)

Each row is one mem16 read at the listed address after a 3 s settle
(longer than one ADC cycle).  GPIO 28 = SX1262 BUSY; HIGH = chip in
sleep mode per SX1262 datasheet.

| Stage | `state` | BUSY (GPIO 28) | `ibus_ma` raw | `ibus_ma` decoded |
|---|---|---|---|---|
| ACTIVE, radio on | 0 | `0` | `0x0064` | 100 mA |
| IDLE,   radio on | 1 | `0` | `0x0026` |  38 mA |
| IDLE,   radio in sleep | 1 | `1` | `0x0020`–`0x0022` | 32–34 mA |
| ACTIVE, radio in sleep | 0 | `1` | `0x005E` |  94 mA |

Stage transitions:

```
ACTIVE radio-on        100 mA  (baseline)
   │── enter_idle()                       (delta -62)
   ▼
IDLE radio-on           38 mA
   │── 0x8D handler: SX1262 sleep()       (delta  -6)
   ▼
IDLE radio-in-sleep     32 mA
   │── enter_active()                     (delta +62)
   ▼
ACTIVE radio-in-sleep   94 mA
```

### What the 6 mA delta is, and is not

Both base states (ACTIVE and IDLE) showed the same `~6 mA` reduction
when the SX1262 was put through the Sprint 3b 0x8D code path.  The
delta envelope:

- (observed) The numeric difference between `ibus_ma` samples taken
  with `BUSY=0` (radio active in RX/standby) vs `BUSY=1` (radio in
  sleep mode) is `100 - 94 = 6 mA` and `38 - 32 = 6 mA` respectively.
- (inferred) This `6 mA` envelope is whatever the
  `SX126xInterface::sleep()` code path turns off, which on this
  variant is just `setStandby() + lora.sleep(true)` — `HAS_LORA_FEM`
  is `0` and `SX126X_POWER_EN` is undefined, so neither the FEM
  sleep path nor a discrete power-enable toggle runs.
- (NOT verified) The TCXO (DIO3-supplied 1.8 V) state during warm
  sleep — RadioLib `setSleep(retainConfig=true)` keeps the chip
  configuration in registers but the TCXO control behaviour wasn't
  traced.  Could be on or off during sleep.
- (NOT verified) PE4259 RF switch state — controlled by SX1262 DIO2,
  no MCU GPIO route.  When the chip sleeps, DIO2 may float; PE4259
  Iq behaviour in that state isn't characterised.
- (inferred) Reduced Core 0 ISR activity (no DIO1 RX-done IRQs once
  the chip stops listening) is included in the envelope.  Magnitude
  of this contribution wasn't isolated.

So `6 mA` is what the code change moves on this Rev A board, not a
"SX1262 chip sleep current" number.

### Comparison to the Phase C-1 < 5 mA target — caveat

The < 5 mA target was originally written against an external USB
meter (see §11 Sprint 2 lite: "44.29 → 42.13 mA bench").  BQ25622
IBUS reads `38 mA` for the same IDLE state where the USB meter read
`42 mA` — a `4 mA` measurement-point discrepancy.  Plausible
sources (not yet broken down):

- BQ25622's own VBUS-side quiescent current is consumed *before* the
  IBUS sense point, so it's invisible to `ibus_ma` but visible to a
  USB meter.
- USB cable / connector I·R drop.
- ADC offset / gain calibration.

So the "BQ25622 IBUS would need to read `~1 mA` to hit the USB-meter
`< 5 mA` target" inference assumes the `4 mA` discrepancy stays
constant across IDLE and SLEEP — that hasn't been verified at the
SLEEP end of the range.

### Statistical limitations

- Each row above is a **single sample** at one moment.  No averaging,
  no min/max, no variance estimate.
- ADC quantum is `2 mA/LSB`, so two readings differing by 2 mA may
  be the same true current rounded into adjacent buckets.
- Other GPIO / sensor activity (keypad PIO, LM27965 PWM, USB CDC
  keepalive) is happening concurrently and could shift the load by
  a few mA between samples.
- No statistical test of "are these means significantly different"
  — `6 mA > 2×LSB` is the only sanity gate.

### Reproducible test harness

Single J-Link script that drives the ladder:

1. `w1 g_power_state_swd_request = 2` → settle 3 s → read `GPIO_IN`
   bit 28 + `ibus_ma` (ACTIVE radio-on baseline)
2. `w1 g_power_state_swd_request = 1` → settle 3 s → read (IDLE radio-on)
3. `w1 g_power_state_swd_request = 9` → repeat 2-3 times to win the
   ring race (see "Side observation" below) → settle 2 s → read
4. Repeat 9 if BUSY didn't go HIGH, or fall through to wake
5. `w1 g_power_state_swd_request = 10` → settle 2 s → read
6. `w1 g_power_state_swd_request = 2` → settle 3 s → read

### Side observation: c1→c0 ring multi-producer (structural review only)

**Original claim retracted (2026-05-06):** an earlier draft of this
section asserted that the case 10 (`0x8E`) wake pushes were being
silently dropped by an SPSC race — pointing at the c1→c0 ring's
multi-producer pattern as the cause.  Direct SWD investigation
(slot-by-slot dump of all written slots, ring head deltas before /
after each push, `s_seq10` static counter readback) found no `0x8E`
in any slot AND no increment of the case 10 sequence counter.  Root
cause was a **JLink Commander hex-parsing artifact in the test
script**: `w1 0x20079720 10` writes the byte `0x10` (= 16), not
decimal 10, because JLink Commander parses the value argument as
hex by default.  `swd_request = 16` is out of the 1..10 dispatch
range, so the case 10 body was simply never reached and `0x8E` was
never pushed.

After fixing the script to write `0x0A` explicitly (decimal 10):

| Counter | Before case-10 (`0x0A`) | After |
|---|---|---|
| `c1_to_c0_ctrl.head` | 13 | 14 (+1, push happened) |
| `s_seq10` (case 10 push counter) | 0 | 1 |
| `g_c0_dormant_wake_count` (Core 0) | 0 | 1 |
| `g_c0_dormant_pending` | 1 | 0 |
| GPIO 28 (SX1262 BUSY) | 1 (asleep) | 0 (awake) |

Every counter advances exactly as designed.  No drops.

**What is still true (structural, source-verified, not a bug
report):**

The c1→c0 control ring has 4 distinct task-context producers in
the codebase:

| Producer | TU | Task context |
|---|---|---|
| CDC OUT pass-through | `m1_bridge/src/main_core1_bridge.c:664` | `bridge_task` |
| Cascade PhoneAPI ToRadio | `src/phoneapi/phoneapi_tx.c:47` | varies (UI / cascade encode caller); `phoneapi_tx` wraps its own pushes in `s_tx_lock` |
| Settings UI client | `src/settings/settings_client.c:36/59/71` | UI / ime_task |
| Power state SWD poll | `src/power/power_state.c` (cases 8, 9, 10) and `src/power/sleep_core1.c` (case 7/8 wake push) | `wd_task` |

`ipc_ring_push` (`firmware/shared/ipc/ipc_ringbuf.c`) is documented
SPSC and does no internal locking.  `phoneapi_tx`'s `s_tx_lock`
serialises only its own re-entrants, not against the other three
producers.  Two truly-concurrent producers loading the same `head`
would both write to `slots[head % N]` (last writer wins; the other
push silently lost).

There is **no observed instance** of this happening in the code I
have run.  It is a structural / code-review concern only.  If the
production traffic ever bursts hard enough that two task-context
producers preempt mid-push, drops could occur silently.  Possible
remediations (any one suffices):

- Producer-side mutex for c1→c0 pushes (a 4-byte FreeRTOS mutex
  wrapping ipc_ring_push for this ring; cheap; safe because all
  producers are tasks not ISRs).
- Per-producer ring (one ring per concern: cascade, settings,
  CDC, power).
- Document the SPSC contract more loudly in the header and adopt
  a single-funnel pattern (all producers post to a per-producer
  queue drained by one dedicated pusher task).

None of these are required by Sprint 3 and the case 10 incident
that motivated this section was an invalid measurement.  The note
is kept in the design doc so a future contributor sees the producer
set documented and won't be surprised if a stress workload later
exposes a real race.

### What this measurement does and does not establish

Establishes:
- The Sprint 3b `0x8D` / `0x8E` code path *does* move the SX1262 chip
  in and out of sleep mode (BUSY pin toggles correlate exactly).
- The current draw delta from that path is `> 0` and roughly
  `6 mA` on Rev A.

Does not establish:
- Absolute IBUS in SLEEP state vs the USB-meter target.
- That `6 mA` is repeatable across boards / temperatures / RF env.
- Whether further savings (Meshtastic loop pause, CPU clock gating,
  Teseo VCC) close the gap to `< 5 mA`.

These remain bench session work.

---

## 17. Direction-A end-to-end test (2026-05-06)

After the radio-sleep call was removed from `ipc_dormant_handler.cpp`'s
0x8D handler (commit `fd5103217` in the submodule), end-to-end DM-during-
WFI delivery was bench-verified on Rev A with peer ebe7 on COM7.

### Test sequence

1. Force ACTIVE state via `swd_request = 0x02`.  Verify state, BUSY=0.
2. Trigger case 8 (`swd_request = 0x08`): `enter_idle()` →
   `core1_request_dormant_via_ipc()` → 0x8D push → 0x0A ACK → Core 1
   enters `core1_dormant_until_pwr_btn()` WFI loop.  Wait 3 s.
3. Pre-DM SWD snapshot — confirm:
   - `GPIO_IN bit 28 = 0` (radio still in RX, NOT slept)
   - `g_c0_dormant_pending = 1`
   - `c0_dormant_request_count`, `ack_pushed` both incremented
   - `c1_dormant_enter_count` incremented; `exit_count = 0`
   - c0→c1 ring `head == tail` (drained)
4. Send DM from peer with `--ack`:
   `python -m meshtastic --port COM7 --sendtext "queued during WFI ..." --dest '!b15db862' --ack`
5. Post-DM SWD snapshot — observe:
   - Peer reports `Received an ACK` within 5 s (vs ~10 s implicit-relay
     ACK previously seen during radio sleep).
   - c0→c1 ring head advanced by 3 (DM frame + routing ACK + telemetry).
   - Tail unchanged (`bridge_task` is frozen because Core 1 scheduler is
     suspended in the WFI loop).
   - Ring `overflow` counter unchanged — no drops.
6. SWD-bump `g_pwrbtn_irq_count` to break the WFI loop.  Wait 4 s.
7. Post-wake SWD snapshot — observe:
   - `c1_exit_count = 1`, `wake_sent = 1`
   - `c0_dormant_wake_count = 1`, `c0_pending = 0`
   - c0→c1 ring `head == tail` (Core 1's `bridge_task` drained the
     queued frames out via USB CDC after wake).
8. MokyaLora's USB CDC listener captured the queued DM on the host side:

```
_onTextReceive payload: "queued during WFI 1778055756"
  fromId: '!538eebe7'  →  toId: '!b15db862'
  pkiEncrypted: True   rxSnr: 10.75 dB   rxRssi: -34 dBm
  hopStart: 3, hopLimit: 3   (direct, no relay)
```

App-layer reception confirmed across the SLEEP window — DM payload
decrypted, PKI verified, no loss.

### Final trade-off table (Rev A, BQ25622 IBUS)

| Behaviour | Sprint 3b warm sleep (reverted) | Direction A (current) |
|---|---|---|
| Radio current saved when SLEEP entered | ~6 mA (single sample, ±2 mA quantum) | 0 mA |
| Peer DM during SLEEP — application-layer reception | LOST (chip not listening) | DELIVERED (queued in c0→c1, drained on wake) |
| Peer-side ACK | implicit relay ACK only | end-to-end mesh-layer ACK from MokyaLora |
| Watchdog liveness across SLEEP | paused via `mokya_watchdog_pause()` | unchanged (still paused) |
| Core 1 scheduler-suspend WFI loop | entered | entered (unchanged) |
| Core 0 idle-hook WFI (Sprint 2 lite) | active | active (unchanged) |

The Sprint 3 IPC handshake (DORMANT_REQUEST / ACK / WAKE) and the
`core1_dormant_until_pwr_btn()` WFI loop are kept intact — they remain
the coordination mechanism for "Core 1 is about to suspend its
scheduler, please pause the watchdog liveness chain" even without the
radio sleep.

### Open follow-up (not Sprint 3 scope)

- DM-wake-screen UX: queued DM sits in the ring until user manually
  wakes via PWR button.  For phone-style UX (vibrate/notify on
  incoming DM even while screen off), the WFI loop's exit condition
  would need to also accept a doorbell-driven flag set by Core 0's
  cascade RX path.  Not implemented; design choice deferred.
- Phase C-2 (Sprint 4) RX_DUTY_CYCLE: `SX126x::startReceiveDutyCycle`
  exists in RadioLib (chip-level periodic sniff/sleep, fires DIO1 on
  packet detection).  Could partially restore radio savings while
  preserving DM wake.  Bench numbers TBD.

---

## 9. References

- RP2350 datasheet RP-008373-DS-2 §6 POWMAN
- Pico SDK `pico/sleep.h` — sleep helpers
- ARM Cortex-M33 TRM — SCB.SCR.SLEEPDEEP semantics
- Meshtastic main loop sleep mechanism: `src/main.cpp:1210` (`loopCanSleep` weak default returns true; `mainDelay.delay()` blocks main task until interrupted by ISR via `mainDelay.interruptFromISR()`)
- nRF52 reference impl for "MCU sleeps, radio in continuous RX" pattern: `src/platform/nrf52/main-nrf52.cpp:146` (`loopCanSleep`)
- SX1262 RX duty cycle (RadioLib): `startReceiveDutyCycle(rxPeriod, sleepPeriod)` — datasheet §13.1.7
