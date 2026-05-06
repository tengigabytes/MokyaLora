/* sleep_core1.c — see sleep_core1.h. */

#include "sleep_core1.h"

#include "FreeRTOS.h"
#include "task.h"

#include "hardware/watchdog.h"

#include "ipc_protocol.h"
#include "ipc_ringbuf.h"
#include "ipc_shared_layout.h"
#include "power_button.h"
#include "power_state.h"

/* Cortex-M33 SysTick control register (matches the raw access pattern
 * used by main_core1_bridge.c so this module doesn't pull in a CMSIS
 * header that the project doesn't currently use). */
#define MOKYA_SYSTICK_CTRL  ( *( ( volatile uint32_t * ) 0xE000E010 ) )
#define SYSTICK_CTRL_TICKINT_BIT  (1u << 1)

volatile uint32_t g_core1_dormant_enter_count __attribute__((used)) = 0u;
volatile uint32_t g_core1_dormant_exit_count  __attribute__((used)) = 0u;

volatile uint32_t g_dormant_request_sent __attribute__((used)) = 0u;
volatile uint32_t g_dormant_ack_received __attribute__((used)) = 0u;
volatile uint32_t g_dormant_wake_sent    __attribute__((used)) = 0u;
volatile uint32_t g_dormant_ack_timeout  __attribute__((used)) = 0u;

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
     * defeating the bench measurement.  Loop until the power button
     * generates a wake-worthy edge (i.e. g_pwrbtn_irq_count advances).
     * ARM stays in WFI > 99 % of the time between IRQ service routines.
     *
     * IMPORTANT: the on_power_button callback runs from the timer
     * service task, NOT from the GPIO ISR.  That task can only run
     * after we xTaskResumeAll() below, so within this loop we cannot
     * see g_power_state_current change to ACTIVE.  We rely on the raw
     * IRQ counter increment instead — the post-resume debounce path
     * handles the press semantics.
     *
     * Wake-on-release guard (Sprint 3b): if this function was entered
     * while the button is still held (typical case for a long-press-
     * to-sleep trigger, where on_power_button(LONG_PRESS_START) sets
     * swd_request=8 200 ms before the user releases), the user's
     * release will fire a rising edge IRQ and increment irq_count
     * within milliseconds of WFI start — wake-instant SLEEP, useless
     * for both UX and bench measurement.  Track the entry pin level;
     * if held, swallow edges until the pin reads released (button up),
     * THEN reset the baseline and accept the next press as the wake.
     *
     * gpio_get is safe to call from a scheduler-suspended context —
     * it's a single MMIO read with no locking, and IRQs (including
     * the GPIO 33 IRQ that increments irq_count) keep firing
     * normally. */
    extern volatile uint32_t g_pwrbtn_irq_count;
    bool was_held_at_entry = power_button_is_pressed_now();
    uint32_t irq_baseline = g_pwrbtn_irq_count;
    do {
        __asm volatile ("wfi" ::: "memory");
        if (was_held_at_entry && !power_button_is_pressed_now()) {
            /* Release detected.  Re-baseline so a subsequent press is
             * what wakes us; ignore this rising-edge IRQ. */
            was_held_at_entry = false;
            irq_baseline = g_pwrbtn_irq_count;
        }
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

bool core1_request_dormant_via_ipc(void)
{
    /* Refuse early — same precondition as the WFI loop, but checking
     * here gives a cleaner failure (no IPC traffic) when the harness
     * forgets to enter IDLE first. */
    if (g_power_state_current != IPC_POWER_IDLE) return false;

    static uint8_t s_seq;

    /* Snapshot the ack counter BEFORE pushing the request so we don't
     * miss an ACK that arrives between push and the wait loop. */
    uint32_t ack_baseline = g_dormant_ack_received;

    bool pushed = ipc_ring_push(&g_ipc_shared.c1_to_c0_ctrl,
                                g_ipc_shared.c1_to_c0_slots,
                                IPC_RING_SLOT_COUNT,
                                IPC_CMD_DORMANT_REQUEST,
                                s_seq++,
                                NULL,
                                0u);
    if (!pushed) return false;
    g_dormant_request_sent++;

    /* Poll-with-yield wait so the bridge_task gets a chance to run and
     * dispatch the inbound IPC_MSG_DORMANT_ACK.  10 ms tick * 50 = the
     * 500 ms cap defined in the header. */
    const TickType_t step = pdMS_TO_TICKS(10);
    TickType_t waited = 0u;
    const TickType_t cap  = pdMS_TO_TICKS(DORMANT_ACK_TIMEOUT_MS);
    while (g_dormant_ack_received == ack_baseline && waited < cap) {
        vTaskDelay(step);
        waited += step;
    }
    if (g_dormant_ack_received == ack_baseline) {
        g_dormant_ack_timeout++;
        return false;
    }

    /* ACK received — enter the WFI loop.  Returns when GPIO 33 fired. */
    bool dormant_ok = core1_dormant_until_pwr_btn();
    if (!dormant_ok) {
        /* core1_dormant_until_pwr_btn refused (e.g. left IDLE between
         * our pre-check and its own).  Don't push WAKE — Core 0 never
         * actually parked, so a stray WAKE could re-arm Meshtastic in
         * an unexpected order on Sprint 3b. */
        return false;
    }

    /* Notify Core 0 we're back.  Best-effort: if the ring is full we
     * still return true (Core 1 is awake and back in IDLE) — Sprint 3b
     * will harden this when it cares about the wake handshake. */
    if (ipc_ring_push(&g_ipc_shared.c1_to_c0_ctrl,
                      g_ipc_shared.c1_to_c0_slots,
                      IPC_RING_SLOT_COUNT,
                      IPC_CMD_DORMANT_WAKE,
                      s_seq++,
                      NULL,
                      0u)) {
        g_dormant_wake_sent++;
    }
    return true;
}
