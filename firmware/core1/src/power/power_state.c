/* power_state.c — see power_state.h. */

#include "power_state.h"

#include <stdbool.h>
#include <stddef.h>

#include "ipc_protocol.h"
#include "lm27965.h"
#include "power_button.h"

#define ACTIVE_TFT_DUTY 0x16u   /* matches lvgl_glue.c boot value */

volatile uint8_t g_power_state_current __attribute__((used)) = IPC_POWER_ACTIVE;

static void enter_idle(void)
{
    /* lm27965_all_off() preserves bank duty registers, so wake-up just
     * re-asserts the enable bit without rewriting brightness. */
    (void)lm27965_all_off();
    g_power_state_current = IPC_POWER_IDLE;
}

static void enter_active(void)
{
    (void)lm27965_set_tft_backlight(ACTIVE_TFT_DUTY);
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
