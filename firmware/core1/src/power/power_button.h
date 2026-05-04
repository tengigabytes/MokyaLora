/* power_button.h — Rev A power button (SW38 → GPIO 33) driver.
 *
 * Hardware (validated 2026-05-04, commit ed2ccb5):
 *   GPIO 33 ←── D46 (SDM03U40, A on GPIO side) ──── SW38 ──── R45(4.7kΩ) ──── GND
 *   Same node also drives BQ25622 nQON via D47 — long PWR press > ~10 s
 *   triggers BATFET reset on the PMIC unless the QON timer is reprogrammed.
 *   Internal pull-up is mandatory; there is no external one.
 *
 * Event model:
 *   - CLICK            press released within long_press_ms (default 1500 ms).
 *   - LONG_PRESS_START long_press_ms elapsed while still held.
 *   - LONG_PRESS_END   release after a LONG_PRESS_START fired.
 *
 * Callback runs in the FreeRTOS timer-service task context — keep it
 * non-blocking; post to a queue if you need to do real work.  Callback
 * is optional: leaving it NULL keeps the driver running purely as a
 * SWD-observable counter, with no system-level side effects.  This is
 * the default state at boot and the safe fallback while higher-level
 * sleep/SOS state machines are still being plumbed.
 *
 * SWD-readable counters:
 *   g_pwrbtn_irq_count        raw falling-edge IRQs
 *   g_pwrbtn_click_count      debounced short-press events
 *   g_pwrbtn_long_press_count debounced long-press events
 *   g_pwrbtn_state            0 = idle, 1 = debouncing, 2 = pressed,
 *                              3 = long-pressed
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    POWER_BUTTON_EVENT_CLICK            = 0,
    POWER_BUTTON_EVENT_LONG_PRESS_START = 1,
    POWER_BUTTON_EVENT_LONG_PRESS_END   = 2,
} power_button_event_t;

typedef void (*power_button_callback_t)(power_button_event_t ev, void *ctx);

extern volatile uint32_t g_pwrbtn_irq_count;
extern volatile uint32_t g_pwrbtn_click_count;
extern volatile uint32_t g_pwrbtn_long_press_count;
extern volatile uint8_t  g_pwrbtn_state;

/* Configures GPIO 33 as input + pull-up, registers the IO_BANK0
 * falling-edge IRQ, arms DORMANT_WAKE_INTE, and creates the two
 * FreeRTOS soft timers used for debounce and long-press detection.
 * Must be called pre-scheduler (timers are armed lazily on first
 * IRQ).  Idempotent. */
void power_button_init(void);

/* Sets (or clears, with NULL) the user callback.  Safe to call from
 * any task context. */
void power_button_set_callback(power_button_callback_t cb, void *ctx);

#ifdef __cplusplus
} /* extern "C" */
#endif
