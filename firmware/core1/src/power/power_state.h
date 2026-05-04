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

/* Registers itself as the power_button click/long-press consumer.
 * Must be called AFTER power_button_init().  Safe to call before the
 * scheduler starts: it only stores a callback pointer.  The callback
 * itself only fires on a user press, by which time lvgl_task has long
 * since brought up the LM27965 backlight. */
void power_state_init(void);

#ifdef __cplusplus
} /* extern "C" */
#endif
