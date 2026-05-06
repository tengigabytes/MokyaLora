/* power_state.h — minimal seed of the ACTIVE / IDLE / SLEEP state
 * machine envisioned in software-requirements.md §3.5.
 *
 * Today the module wires itself up as the power_button consumer and
 * implements just two transitions:
 *
 *   ACTIVE ── short-click ── IDLE  (backlight off via lm27965_all_off)
 *   IDLE   ── short-click ── ACTIVE (backlight restored)
 *
 * Long-press is parked at a placeholder — real handling belongs to
 * the future power menu / SOS view.  Activity-timeout entry into IDLE
 * (60 s spec), full SLEEP, and the two-core DORMANT handshake are
 * deliberately deferred so each piece can be reviewed in isolation.
 *
 * IPC_CMD_POWER_STATE is NOT emitted yet — Core 0 has no handler for
 * it on the receive side.  Adding the wire is a follow-on commit.
 *
 * SWD-readable:
 *   g_power_state_current — value matches IpcPowerState enum
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

extern volatile uint8_t g_power_state_current;

/* SWD-pokeable injection point. Set non-zero from JLink to drive a
 * state transition without a physical button press.  wd_task polls
 * this every 200 ms and clears it once handled.
 *   1 = enter IDLE  (no-op if already in IDLE)
 *   2 = enter ACTIVE (no-op if already in ACTIVE)
 *   3 = toggle (same as a short button click)
 *   4 = BQ25622 SYSRESET — fast system power-cycle (~455 ms).  Wakes
 *       any LDO-downstream load (e.g. Teseo VCC on 3.3 V rail) from
 *       a stuck state.  See bq25622_force_sysreset.
 *   5 = BQ25622 HIZ — slow fallback path (~40 s recovery via WDT).
 *   6 = Core 1 dormant test (Sprint 1 of Phase C).  Calls
 *       core1_dormant_until_pwr_btn() which suspends the FreeRTOS
 *       scheduler + masks SysTick + WFI until GPIO 33 falling edge.
 *       Refuses if not currently in IDLE.  See
 *       docs/design-notes/dormant-entry-design.md.
 *   7 = Sprint 3a IPC dormant test.  Calls
 *       core1_request_dormant_via_ipc(): pushes DORMANT_REQUEST,
 *       waits up to DORMANT_ACK_TIMEOUT_MS for the ACK (set by the
 *       bridge_task dispatch arm or, until Sprint 3b lands, by
 *       SWD-writing g_dormant_ack_received), then enters the WFI
 *       loop and pushes DORMANT_WAKE on resume.  Refuses if not
 *       currently in IDLE.
 *   8 = Sprint 3b user-triggered SLEEP.  Auto enter_idle() if
 *       currently ACTIVE, then runs the case 7 IPC handshake.
 *       This is the path POWER_BUTTON_EVENT_LONG_PRESS_START sets
 *       — see on_power_button() — so a real long-press on the
 *       PWR button from the ACTIVE screen reaches SLEEP without
 *       the user having to short-click to IDLE first.
 * Bench / debug only (cases 4-7) — case 8 is the user-facing path
 * but also useful for end-to-end SWD harness tests that don't want
 * to drive the state precondition by hand. */
extern volatile uint8_t g_power_state_swd_request;

/* Registers itself as the power_button click/long-press consumer.
 * Must be called AFTER power_button_init().  Safe to call before the
 * scheduler starts: it only stores a callback pointer.  The callback
 * itself only fires on a user press, by which time lvgl_task has long
 * since brought up the LM27965 backlight. */
void power_state_init(void);

/* Polls g_power_state_swd_request and dispatches the requested
 * transition through the same code path as a physical click.  Called
 * from wd_task on its 200 ms tick.  Cheap when the request flag is 0. */
void power_state_swd_poll(void);

#ifdef __cplusplus
} /* extern "C" */
#endif
