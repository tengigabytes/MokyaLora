/* power_button_probe.c — see power_button_probe.h. */

#include "power_button_probe.h"

#include "hardware/gpio.h"
#include "hardware/sync.h"

#define PWRBTN_GPIO 33u

volatile uint8_t  g_pwrbtn_boot_state         __attribute__((used));
volatile uint8_t  g_pwrbtn_init_done          __attribute__((used));
volatile uint32_t g_pwrbtn_irq_count          __attribute__((used));
volatile uint32_t g_pwrbtn_irq_last_events    __attribute__((used));
volatile uint8_t  g_pwrbtn_dormant_wake_armed __attribute__((used));

static void pwrbtn_irq_handler(uint gpio, uint32_t events)
{
    if (gpio != PWRBTN_GPIO) return;
    g_pwrbtn_irq_last_events = events;
    g_pwrbtn_irq_count++;
}

void power_button_probe_init(void)
{
    gpio_init(PWRBTN_GPIO);
    gpio_set_dir(PWRBTN_GPIO, GPIO_IN);
    /* SW38 + R45 (4.7 kΩ) is open when the button is released, so the
     * line must be pulled HIGH from the MCU. gpio_pull_up() flips both
     * PDE and PUE atomically. */
    gpio_pull_up(PWRBTN_GPIO);

    g_pwrbtn_boot_state = (uint8_t)gpio_get(PWRBTN_GPIO);

    /* Falling-edge IRQ on Core 1.  Press = HIGH→LOW. The SDK
     * with_callback variant installs a single shared dispatcher — no
     * other code on Core 1 uses GPIO IRQs (verified by grep), so this
     * is non-conflicting. */
    gpio_set_irq_enabled_with_callback(PWRBTN_GPIO,
                                       GPIO_IRQ_EDGE_FALL,
                                       true,
                                       &pwrbtn_irq_handler);

    /* Arm the DORMANT_WAKE_INTE latch for the same edge.  This is the
     * register POWMAN consults when the chip is in DORMANT state to
     * decide whether a pad event should restore clocks.  In normal
     * (non-DORMANT) operation the bit just sits armed; the matching
     * DORMANT_WAKE_INTS status bit is set by the same edge-detect
     * circuit that drives the regular IRQ, so reading INTS via SWD
     * after a press confirms the wake-source path is live. */
    gpio_set_dormant_irq_enabled(PWRBTN_GPIO, GPIO_IRQ_EDGE_FALL, true);
    g_pwrbtn_dormant_wake_armed = 1u;

    g_pwrbtn_init_done = 1u;
}
