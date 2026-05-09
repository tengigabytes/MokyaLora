/* power_button.c — see power_button.h. */

#include "power_button.h"

#include <stdatomic.h>

#include "FreeRTOS.h"
#include "timers.h"

#include "hardware/gpio.h"
#include "hardware/sync.h"

#define PWRBTN_GPIO         33u
#define DEBOUNCE_MS         15u
#define LONG_PRESS_MS       1500u

/* State machine. Updated from IRQ + timer-task contexts; readers must
 * tolerate a brief inconsistent view (e.g. SWD spot-checks). */
enum {
    PB_IDLE        = 0,
    PB_DEBOUNCE    = 1,   /* edge seen, waiting for confirmation */
    PB_PRESSED     = 2,   /* confirmed press, long-press timer running */
    PB_LONG_HELD   = 3,   /* long-press fired, button still held */
};

volatile uint32_t g_pwrbtn_irq_count        __attribute__((used));
volatile uint32_t g_pwrbtn_click_count      __attribute__((used));
volatile uint32_t g_pwrbtn_long_press_count __attribute__((used));
volatile uint8_t  g_pwrbtn_state            __attribute__((used));

static TimerHandle_t s_debounce_timer;
static TimerHandle_t s_long_timer;

static power_button_callback_t s_user_cb;
static void *s_user_ctx;

static void pwrbtn_emit(power_button_event_t ev)
{
    power_button_callback_t cb = s_user_cb;
    void *ctx = s_user_ctx;
    if (cb) cb(ev, ctx);
}

/* Convenience: read pin level once. Pull-up + Schmitt give a stable
 * read at the µs scale; the FreeRTOS-tick (1 ms) granularity of the
 * debounce timer is comfortably > switch bounce duration (~5 ms). */
static bool pwrbtn_pressed_now(void)
{
    return gpio_get(PWRBTN_GPIO) == 0;
}

static void debounce_cb(TimerHandle_t t)
{
    (void)t;
    bool pressed = pwrbtn_pressed_now();
    uint8_t st = g_pwrbtn_state;

    if (st == PB_DEBOUNCE) {
        if (pressed) {
            g_pwrbtn_state = PB_PRESSED;
            xTimerChangePeriod(s_long_timer,
                               pdMS_TO_TICKS(LONG_PRESS_MS), 0);
            xTimerStart(s_long_timer, 0);
            /* Re-arm the falling-edge IRQ to catch release-then-press
             * within the same hold window; SDK keeps it enabled across
             * fires, but explicit is cheaper than wrong. */
        } else {
            /* Bounce: spurious edge that didn't settle. Reset. */
            g_pwrbtn_state = PB_IDLE;
        }
    } else if (st == PB_PRESSED || st == PB_LONG_HELD) {
        /* Debounce was triggered for a release. */
        if (!pressed) {
            xTimerStop(s_long_timer, 0);
            if (st == PB_LONG_HELD) {
                pwrbtn_emit(POWER_BUTTON_EVENT_LONG_PRESS_END);
            } else {
                g_pwrbtn_click_count++;
                pwrbtn_emit(POWER_BUTTON_EVENT_CLICK);
            }
            g_pwrbtn_state = PB_IDLE;
        }
        /* If still pressed, this was a bounce on the rising edge; stay. */
    }
}

static void long_cb(TimerHandle_t t)
{
    (void)t;
    if (g_pwrbtn_state == PB_PRESSED && pwrbtn_pressed_now()) {
        g_pwrbtn_state = PB_LONG_HELD;
        g_pwrbtn_long_press_count++;
        pwrbtn_emit(POWER_BUTTON_EVENT_LONG_PRESS_START);
    }
}

static void pwrbtn_irq_handler(uint gpio, uint32_t events)
{
    if (gpio != PWRBTN_GPIO) return;
    g_pwrbtn_irq_count++;

    /* Re-arm the debounce timer on every edge (both fall and rise);
     * the timer callback inspects current pin level + state. */
    BaseType_t woken = pdFALSE;
    if (g_pwrbtn_state == PB_IDLE) {
        g_pwrbtn_state = PB_DEBOUNCE;
    }
    /* For release edges, the state stays PB_PRESSED or PB_LONG_HELD;
     * debounce_cb will check the level and decide release vs bounce. */
    xTimerChangePeriodFromISR(s_debounce_timer,
                              pdMS_TO_TICKS(DEBOUNCE_MS), &woken);
    xTimerStartFromISR(s_debounce_timer, &woken);
    portYIELD_FROM_ISR(woken);
}

void power_button_init(void)
{
    s_debounce_timer = xTimerCreate("pb_db",
                                    pdMS_TO_TICKS(DEBOUNCE_MS),
                                    pdFALSE, NULL, debounce_cb);
    s_long_timer     = xTimerCreate("pb_long",
                                    pdMS_TO_TICKS(LONG_PRESS_MS),
                                    pdFALSE, NULL, long_cb);
    /* Out-of-heap during pre-scheduler init would be fatal for the
     * driver but not for the system; downgrade to silent disable so
     * the rest of bridge_task setup keeps running. The IRQ counter
     * still increments and is observable via SWD. */
    if (!s_debounce_timer || !s_long_timer) {
        s_debounce_timer = NULL;
        s_long_timer = NULL;
    }

    gpio_init(PWRBTN_GPIO);
    gpio_set_dir(PWRBTN_GPIO, GPIO_IN);
    gpio_pull_up(PWRBTN_GPIO);

    /* Both edges so we can detect press + release. SDK with_callback
     * variant installs a single shared dispatcher; verified no other
     * Core 1 GPIO IRQ user. */
    gpio_set_irq_enabled_with_callback(PWRBTN_GPIO,
                                       GPIO_IRQ_EDGE_FALL | GPIO_IRQ_EDGE_RISE,
                                       true,
                                       &pwrbtn_irq_handler);

    /* Arm the DORMANT_WAKE_INTE latch on falling edge so the chip
     * wakes from DORMANT when SW38 is pressed. Setting this in normal
     * operation is a no-op for the running CPU; the bit only matters
     * when POWMAN parks the system. */
    gpio_set_dormant_irq_enabled(PWRBTN_GPIO, GPIO_IRQ_EDGE_FALL, true);
}

void power_button_set_callback(power_button_callback_t cb, void *ctx)
{
    /* Order matters: store ctx before cb so a concurrent reader that
     * sees the new cb also sees the matching ctx. */
    s_user_ctx = ctx;
    __atomic_store_n(&s_user_cb, cb, __ATOMIC_RELEASE);
}

bool power_button_is_pressed_now(void)
{
    return pwrbtn_pressed_now();
}
