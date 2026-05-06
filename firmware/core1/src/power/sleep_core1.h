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

#ifdef __cplusplus
} /* extern "C" */
#endif
