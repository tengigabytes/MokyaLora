/* sleep_core1.h — Core 1 deep WFI with GPIO wake source.
 *
 * Sprint 1 of the DORMANT entry rollout (see
 * docs/design-notes/dormant-entry-design.md).  Core-1-only — Core 0 is
 * NOT coordinated and keeps running.  The bench measurement isolates the
 * Core 1 + Core 1's peripheral-clock contribution to IDLE current.
 *
 * Implementation choice for Sprint 1: plain WFI with FreeRTOS scheduler
 * suspended and the systick interrupt masked.  We deliberately do NOT
 * set SCB.SLEEPDEEP or touch POWMAN — those need the full Sprint 2/3
 * handshake (Core 0 must park first or sys_clk gating breaks Meshtastic).
 *
 * The wake source is the GPIO 33 falling-edge IRQ that
 * power_button_init() already arms.  The button's debounce_cb soft timer
 * fires after WFI returns; the calling context catches that timer event
 * via xTaskResumeAll() and returns to the caller in IDLE state.
 *
 * Bench expectation: a few mA drop from the IDLE baseline (Core 1 ARM
 * core clock-gated; Core 0 still drawing its share of the ~44 mA total).
 * The big DORMANT-target win (~150 µA) comes only after Sprint 2/3.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* SWD-observable counters — bench harness reads these to confirm the
 * dormant entry/exit path actually fired and counts cycles. */
extern volatile uint32_t g_core1_dormant_enter_count;
extern volatile uint32_t g_core1_dormant_exit_count;

/* Sprint 3a IPC handshake counters.  All are SWD-pokeable so a bench
 * harness can both observe Core 1's view of the handshake and inject a
 * fake ACK while Sprint 3b's Core 0 handler is not yet landed.
 *
 *   g_dormant_request_sent   incremented after IPC_CMD_DORMANT_REQUEST
 *                            (0x8D) was successfully pushed onto the
 *                            c1→c0 ring.
 *   g_dormant_ack_received   incremented by the bridge_task dispatch
 *                            arm when an IPC_MSG_DORMANT_ACK (0x0A)
 *                            arrives.  Until Sprint 3b lands, a SWD
 *                            harness can `mem32` it directly to unblock
 *                            core1_request_dormant_via_ipc().
 *   g_dormant_wake_sent      incremented after IPC_CMD_DORMANT_WAKE
 *                            (0x8E) was successfully pushed on resume.
 *   g_dormant_ack_timeout    incremented if no ACK arrived within
 *                            DORMANT_ACK_TIMEOUT_MS.  Caller stays in
 *                            IDLE — no WFI loop entered. */
extern volatile uint32_t g_dormant_request_sent;
extern volatile uint32_t g_dormant_ack_received;
extern volatile uint32_t g_dormant_wake_sent;
extern volatile uint32_t g_dormant_ack_timeout;

/* Park Core 1 in WFI until GPIO 33 (power button) IRQ fires.  Caller
 * MUST be in a FreeRTOS task context (uses vTaskSuspendAll); MUST be
 * holding no mutexes; SHOULD be in IPC_POWER_IDLE state already so the
 * downstream peripheral state is what we expect on wake.
 *
 * Returns when the GPIO 33 IRQ has fired and the scheduler has been
 * resumed.  Caller is responsible for any post-wake state transition
 * (e.g. enter_active()).
 *
 * Sprint 1 limitation: returns true on a "wake happened" path; false
 * on a refusal to enter (e.g. not in IDLE).  Does NOT distinguish a
 * spurious IRQ from a real button press — the caller's normal
 * power_button event chain handles the press semantics. */
bool core1_dormant_until_pwr_btn(void);

/* Sprint 3a: full IPC handshake entry path.  Sequence:
 *
 *   1. Push IPC_CMD_DORMANT_REQUEST (0x8D) on the c1→c0 ring.
 *   2. Wait (vTaskDelay loop) for g_dormant_ack_received to increment.
 *   3. On ACK: call core1_dormant_until_pwr_btn() — same WFI loop as
 *      Sprint 1, just triggered through IPC.
 *   4. After wake: push IPC_CMD_DORMANT_WAKE (0x8E).
 *
 * Returns:
 *   true   request sent, ACK received, dormant entered + exited cleanly,
 *          wake notification pushed.
 *   false  push failed (ring full), ACK timed out, or
 *          core1_dormant_until_pwr_btn() refused (not in IDLE).
 *
 * Until Sprint 3b lands the Core 0 handler, the only way to unblock
 * this function past step 2 is for SWD to write to g_dormant_ack_received
 * directly.  The function exits with g_dormant_ack_timeout++ if neither
 * Core 0 nor SWD provides an ACK within DORMANT_ACK_TIMEOUT_MS. */
bool core1_request_dormant_via_ipc(void);

/* ACK timeout used by core1_request_dormant_via_ipc().  500 ms is well
 * above any plausible Core 0 ACK latency (single ring push + dispatch)
 * but short enough that a bench operator forgetting the SWD inject
 * doesn't lock the test for minutes. */
#ifndef DORMANT_ACK_TIMEOUT_MS
#define DORMANT_ACK_TIMEOUT_MS  500u
#endif

#ifdef __cplusplus
} /* extern "C" */
#endif
