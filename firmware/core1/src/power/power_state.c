/* power_state.c — see power_state.h. */

#include "power_state.h"

#include <stdbool.h>
#include <stddef.h>

#include "ipc_protocol.h"
#include "lm27965.h"
#include "power_button.h"
#include "teseo_liv3fl.h"

#define ACTIVE_TFT_DUTY 0x16u   /* matches lvgl_glue.c boot value */

volatile uint8_t g_power_state_current __attribute__((used)) = IPC_POWER_ACTIVE;

/* GNSS sleep mode in IDLE.  Default 0 = $PSTMGPSSUSPEND (engine park
 * only, validated to save ~4 mA on Rev A).  SWD-write 1 to switch to
 * $PSTMLOWPOWERONOFF Standby Periodic mode (gates RF + LNA, expected
 * extra ~25 mA savings — wake-up procedure validation pending).
 * Stays SWD-writable so a stuck-in-LP scenario can be skipped on the
 * next boot without reflashing. */
volatile uint8_t g_power_state_use_lp_standby __attribute__((used)) = 0u;

/* SWD-readable result codes from the most recent enter/exit so a
 * post-mortem reads which step failed if the chip didn't wake. */
volatile uint8_t g_power_state_last_lp_enter_ok __attribute__((used)) = 0u;
volatile uint8_t g_power_state_last_lp_exit_ok  __attribute__((used)) = 0u;

/* GNSS rate before IDLE entry, restored on wake. Defaults to 1 Hz —
 * matches the boot rate set by gps_task. */
static gnss_rate_t s_saved_gnss_rate = GNSS_RATE_1HZ;
static bool        s_used_lp_standby_in_idle;

static void enter_idle(void)
{
    /* Snapshot whatever rate the engine is currently running so wake
     * restores the same cadence (HW Diag may have re-tuned it). */
    gnss_rate_t cur = teseo_get_fix_rate();
    if (cur != GNSS_RATE_OFF) {
        s_saved_gnss_rate = cur;
        if (g_power_state_use_lp_standby) {
            /* $PSTMLOWPOWERONOFF Standby Periodic: gates RF + LNA.
             * Per UM2229 audit estimate ~31 mA additional savings. */
            bool ok = teseo_set_full_lowpower(true);
            g_power_state_last_lp_enter_ok = ok ? 1u : 0u;
            s_used_lp_standby_in_idle = ok;
            if (!ok) {
                /* Fall back to the safe SUSPEND so IDLE still drops
                 * the engine even when LP rejected the parameters. */
                (void)teseo_set_fix_rate(GNSS_RATE_OFF);
            }
        } else {
            /* $PSTMGPSSUSPEND parks the engine but leaves RF / LNA
             * powered. NMEA write blocks ~50-100 ms via I2C mutex. */
            (void)teseo_set_fix_rate(GNSS_RATE_OFF);
            s_used_lp_standby_in_idle = false;
        }
    }
    /* lm27965_all_off() preserves bank duty registers, so wake-up just
     * re-asserts the enable bit without rewriting brightness. */
    (void)lm27965_all_off();
    g_power_state_current = IPC_POWER_IDLE;
}

static void enter_active(void)
{
    (void)lm27965_set_tft_backlight(ACTIVE_TFT_DUTY);
    if (s_saved_gnss_rate != GNSS_RATE_OFF) {
        if (s_used_lp_standby_in_idle) {
            /* Disable LP first; engine resumes with prior constellation
             * config. teseo_set_fix_rate then re-applies the period. */
            bool ok = teseo_set_full_lowpower(false);
            g_power_state_last_lp_exit_ok = ok ? 1u : 0u;
            s_used_lp_standby_in_idle = false;
        }
        /* Auto-issues $PSTMGPSRESTART before setting period.  GNSS
         * re-acquisition time after a brief IDLE is short (RAM-backed
         * ephemeris is preserved across SUSPEND / Standby). */
        (void)teseo_set_fix_rate(s_saved_gnss_rate);
    }
    g_power_state_current = IPC_POWER_ACTIVE;
}

static void on_power_button(power_button_event_t ev, void *ctx)
{
    (void)ctx;
    switch (ev) {
    case POWER_BUTTON_EVENT_CLICK:
        if (g_power_state_current == IPC_POWER_ACTIVE) {
            enter_idle();
        } else {
            enter_active();
        }
        break;
    case POWER_BUTTON_EVENT_LONG_PRESS_START:
        /* Reserved for power menu / SOS — no behaviour yet so the
         * driver can land without the UI side being ready. */
        break;
    case POWER_BUTTON_EVENT_LONG_PRESS_END:
        break;
    }
}

void power_state_init(void)
{
    power_button_set_callback(&on_power_button, NULL);
}
