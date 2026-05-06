/* sleep_core1.c — see sleep_core1.h. */

#include "sleep_core1.h"

#include "FreeRTOS.h"
#include "task.h"

#include "hardware/watchdog.h"

#include "ipc_protocol.h"
#include "power_state.h"

/* Cortex-M33 SysTick control register (matches the raw access pattern
 * used by main_core1_bridge.c so this module doesn't pull in a CMSIS
 * header that the project doesn't currently use). */
#define MOKYA_SYSTICK_CTRL  ( *( ( volatile uint32_t * ) 0xE000E010 ) )
#define SYSTICK_CTRL_TICKINT_BIT  (1u << 1)

volatile uint32_t g_core1_dormant_enter_count __attribute__((used)) = 0u;
volatile uint32_t g_core1_dormant_exit_count  __attribute__((used)) = 0u;

bool core1_dormant_until_pwr_btn(void)
{
    /* Refuse if not in IDLE — entering DORMANT from ACTIVE means the
     * UI / sensors are still on and we'd waste an enter/exit cycle on
     * a state that is supposed to have been pre-conditioned. */
    if (g_power_state_current != IPC_POWER_IDLE) return false;

    g_core1_dormant_enter_count++;

    /* Disable the HW watchdog before suspending FreeRTOS — wd_task
     * (which is calling us via power_state_swd_poll) will be unable to
     * kick once we WFI, and the 3 s HW watchdog would otherwise reset
     * the chip.  Re-enabled at the bottom after wake. */
    hw_clear_bits(&watchdog_hw->ctrl, WATCHDOG_CTRL_ENABLE_BITS);

    /* Suspend the FreeRTOS scheduler to prevent task ticks from running
     * the SysTick handler while we're trying to sleep.  ISRs still
     * fire — that's how GPIO 33 will wake us.  ISR-safe FreeRTOS APIs
     * (xTimerStartFromISR etc) work during scheduler suspend. */
    vTaskSuspendAll();

    /* Mask the SysTick interrupt so the 1 kHz tick can't wake the core
     * from WFI.  TICKINT bit only — leave ENABLE + CLKSOURCE so the
     * counter keeps free-running. */
    uint32_t saved_systick = MOKYA_SYSTICK_CTRL;
    MOKYA_SYSTICK_CTRL = saved_systick & ~SYSTICK_CTRL_TICKINT_BIT;

    /* WFI loop — Core 0's doorbell IRQ fires every few ms with IPC
     * traffic and would wake us out of a single WFI almost immediately,
     * defeating the bench measurement.  Loop until the power FSM
     * transitions to ACTIVE (which only on_power_button → enter_active
     * does, in response to GPIO 33 falling edge → debounced click).
     *
     * Each iteration: WFI → IRQ wakes us → check state → if still
     * IDLE, re-WFI.  ARM stays in WFI > 99 % of the time between IRQ
     * service routines.
     *
     * IMPORTANT: the on_power_button callback runs from the timer
     * service task, NOT from the GPIO ISR.  That task can only run
     * after we xTaskResumeAll() below, so within this loop we cannot
     * see g_power_state_current change to ACTIVE.  We need a path
     * that lets the wake propagate.  The simplest is to break out of
     * the WFI loop on a transition counter — pwrbtn click_count from
     * the debounce timer's xTimerStartFromISR — but that timer also
     * needs the scheduler.
     *
     * Compromise for Sprint 1: read g_pwrbtn_irq_count BEFORE the
     * loop, exit the loop when it has incremented (i.e., a falling
     * edge actually happened, regardless of debounce).  This lets the
     * test harness validate "WFI woke on button press" without
     * needing the scheduler to run mid-loop. */
    extern volatile uint32_t g_pwrbtn_irq_count;
    uint32_t irq_baseline = g_pwrbtn_irq_count;
    do {
        __asm volatile ("wfi" ::: "memory");
    } while (g_pwrbtn_irq_count == irq_baseline);

    /* Wake path.  Restore SysTick CTRL exactly as we found it. */
    MOKYA_SYSTICK_CTRL = saved_systick;

    /* xTaskResumeAll lets the timer service task run, which will
     * dispatch the debounce_cb that the GPIO ISR queued; on_power_button
     * fires from there, normal CLICK semantics apply. */
    (void)xTaskResumeAll();

    /* Re-enable the HW watchdog with the same 3 s timeout the wd_task
     * originally set.  pause_on_debug=true keeps the chip alive while
     * a J-Link halts the CPU. */
    watchdog_enable(3000u, true);

    g_core1_dormant_exit_count++;
    return true;
}
