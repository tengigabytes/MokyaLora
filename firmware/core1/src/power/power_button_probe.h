/* power_button_probe.h — Step 1+3 wake-source validator for the GPIO 33
 * power button.
 *
 * Step 1 (existence): GPIO 33 is configured as input + internal pull-up.
 * Host reads SIO GPIO_HI_IN[1] @ 0xD0000008 via SWD to observe pin level
 * while pressing SW38.  Verified pulls LOW through D46 + R45.
 *
 * Step 3 (wake source): A Core 1 falling-edge IRQ counts presses, AND
 * gpio_set_dormant_wake_enabled() arms the IO_BANK0 DORMANT_WAKE_INTE
 * latch on the same edge.  These two paths share the IO_BANK0 edge
 * detect circuit, so an IRQ tick proves that DORMANT-mode wake on
 * GPIO 33 will fire too.  Full DORMANT entry is intentionally NOT
 * exercised — it would gate system clocks and crash Core 0 (Meshtastic
 * still running) without two-core handshake plumbing that is out of
 * scope for the H-1 sanity check.
 *
 * SWD-readable state:
 *   g_pwrbtn_boot_state         — gpio_get(33) right after pull-up init
 *   g_pwrbtn_init_done          — 1 once power_button_probe_init() returned
 *   g_pwrbtn_irq_count          — Core 1 falling-edge IRQs since boot
 *   g_pwrbtn_irq_last_events    — events mask passed to handler last call
 *   g_pwrbtn_dormant_wake_armed — 1 once DORMANT_WAKE_INTE was set
 *
 * Heap-reserve discipline: this probe deliberately avoids xTaskCreate so
 * it does not contribute to the bridge_task heap budget (see
 * docs/design-notes/core1-memory-budget.md §5).
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

extern volatile uint8_t  g_pwrbtn_boot_state;
extern volatile uint8_t  g_pwrbtn_init_done;
extern volatile uint32_t g_pwrbtn_irq_count;
extern volatile uint32_t g_pwrbtn_irq_last_events;
extern volatile uint8_t  g_pwrbtn_dormant_wake_armed;

/* Configures GPIO 33 as input with internal pull-up, registers a
 * falling-edge IRQ counter, and arms the DORMANT_WAKE_INTE latch on
 * the same edge.  Idempotent. */
void power_button_probe_init(void);

#ifdef __cplusplus
} /* extern "C" */
#endif
