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

/* GNSS rate before IDLE entry, restored on wake. Defaults to 1 Hz —
 * matches the boot rate set by gps_task. */
static gnss_rate_t s_saved_gnss_rate = GNSS_RATE_1HZ;

static void enter_idle(void)
{
    /* Snapshot whatever rate the engine is currently running so wake
     * restores the same cadence (HW Diag may have re-tuned it). */
    gnss_rate_t cur = teseo_get_fix_rate();
    if (cur != GNSS_RATE_OFF) {
        s_saved_gnss_rate = cur;
        /* $PSTMGPSSUSPEND parks the engine + LNA; biggest single
         * power saving in IDLE on Rev A (~26 mA Teseo + 5 mA LNA per
         * bringup audit table). NMEA write blocks ~50-100 ms via I2C
         * mutex — acceptable from the timer task. */
        (void)teseo_set_fix_rate(GNSS_RATE_OFF);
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
        /* Auto-issues $PSTMGPSRESTART before setting period.  GNSS
         * re-acquisition time after a brief IDLE is short (RAM-backed
         * ephemeris is preserved across SUSPEND). */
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
