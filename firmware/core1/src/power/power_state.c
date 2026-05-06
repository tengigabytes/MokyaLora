/* power_state.c — see power_state.h. */

#include "power_state.h"

#include <stdbool.h>
#include <stddef.h>

#include "bq25622.h"
#include "ipc_protocol.h"
#include "ipc_ringbuf.h"
#include "ipc_shared_layout.h"
#include "lis2mdl.h"
#include "lm27965.h"
#include "lps22hh.h"
#include "lsm6dsv16x.h"
#include "power_button.h"
#include "sleep_core1.h"
#include "teseo_liv3fl.h"

#define ACTIVE_TFT_DUTY 0x16u   /* matches lvgl_glue.c boot value */

volatile uint8_t g_power_state_current __attribute__((used)) = IPC_POWER_ACTIVE;

/* GNSS sleep mode in IDLE.  Multi-value SWD-writable selector:
 *   0 = $PSTMGPSSUSPEND (default; engine park; ~44 mA IDLE) — only
 *       value safe for production on Rev A.
 *   1 = Active Periodic Mode 1 fp=300 s — IDLE 33 mA but GNSS engine
 *       progressively dies after 3-4 IDLE/ACTIVE cycles (sentence_count
 *       stops, teseo.online flips false; recovery needs VCC cycle).
 *       Bench-only.  See known-issues H-14.
 *   2 = Cyclic Mode dutyPeriod=3 s — IDLE 48 mA (worse than GPSSUSPEND
 *       indoors due to EHPE-suspended duty-cycling).  Bench-only.
 *
 * Mode 3 Standby Periodic was attempted and proven unrecoverable
 * single-cycle on Rev A (UM2229 §9.2.1 power-gates I2C slave; WAKEUP
 * pin not routed).  Rev B must route Teseo pin 5 or 9 to a host GPIO
 * before any of the deep modes are usable. */
volatile uint8_t g_power_state_use_lp_standby __attribute__((used)) = 0u;

/* SWD-readable result codes from the most recent enter/exit so a
 * post-mortem reads which step failed if the chip didn't wake. */
volatile uint8_t g_power_state_last_lp_enter_ok __attribute__((used)) = 0u;
volatile uint8_t g_power_state_last_lp_exit_ok  __attribute__((used)) = 0u;

/* SWD-pokeable transition request — see power_state.h. wd_task drives
 * this through power_state_swd_poll() on its 200 ms tick. */
volatile uint8_t g_power_state_swd_request __attribute__((used)) = 0u;

/* GNSS rate before IDLE entry, restored on wake. Defaults to 1 Hz —
 * matches the boot rate set by gps_task. */
static gnss_rate_t s_saved_gnss_rate = GNSS_RATE_1HZ;
/* Tracks which LP family was used so wake calls the right exit:
 * 0 = none (GPSSUSPEND fallback), 1 = Mode 1, 2 = Cyclic. */
static uint8_t     s_lp_mode_in_idle;

static void enter_idle(void)
{
    /* Snapshot whatever rate the engine is currently running so wake
     * restores the same cadence (HW Diag may have re-tuned it). */
    gnss_rate_t cur = teseo_get_fix_rate();
    if (cur != GNSS_RATE_OFF) {
        s_saved_gnss_rate = cur;
        bool ok = false;
        switch (g_power_state_use_lp_standby) {
        case 1:
            /* Active Periodic Mode 1 — ARM WFI between fixes. */
            ok = teseo_set_full_lowpower(true);
            s_lp_mode_in_idle = ok ? 1u : 0u;
            break;
        case 2:
            /* Cyclic LP — duty-cycle tracking channels. */
            ok = teseo_set_cyclic_lowpower(true);
            s_lp_mode_in_idle = ok ? 2u : 0u;
            break;
        default:
            /* $PSTMGPSSUSPEND parks the engine but leaves RF / LNA
             * powered. NMEA write blocks ~50-100 ms via I2C mutex. */
            (void)teseo_set_fix_rate(GNSS_RATE_OFF);
            s_lp_mode_in_idle = 0u;
            ok = true;
            break;
        }
        g_power_state_last_lp_enter_ok = ok ? 1u : 0u;
        if (!ok) {
            /* Fall back to the safe SUSPEND so IDLE still drops the
             * engine even when LP rejected the parameters. */
            (void)teseo_set_fix_rate(GNSS_RATE_OFF);
            s_lp_mode_in_idle = 0u;
        }
    }
    /* lm27965_all_off() preserves bank duty registers, so wake-up just
     * re-asserts the enable bit without rewriting brightness. */
    (void)lm27965_all_off();
    /* Park the three sensor-bus chips. sensor_task already skips polls in
     * IDLE so this is a one-shot register write per chip; bus mutex makes
     * it safe even if a poll burst was mid-flight. Configuration is
     * preserved across PD on all three so wake just re-asserts ODR. */
    (void)lsm6dsv16x_set_active(false);
    (void)lis2mdl_set_active(false);
    (void)lps22hh_set_active(false);
    g_power_state_current = IPC_POWER_IDLE;
}

static void enter_active(void)
{
    (void)lm27965_set_tft_backlight(ACTIVE_TFT_DUTY);
    /* Resume sensors before lifting the IDLE flag so the first sensor_task
     * tick after wake reads valid samples. Each chip needs ~10-30 ms turn-on
     * (DS13510 Table 4 gyro Ton 30 ms, DS12144 Table 11 mag 9.4 ms); poll
     * cadence is 100 ms so the first read may return stale data on the
     * fastest path but won't error. */
    (void)lsm6dsv16x_set_active(true);
    (void)lis2mdl_set_active(true);
    (void)lps22hh_set_active(true);
    if (s_saved_gnss_rate != GNSS_RATE_OFF) {
        bool ok = true;
        switch (s_lp_mode_in_idle) {
        case 1:
            /* Mode 1 exit: PSTMLOWPOWERONOFF,0,1 disables LP, engine
             * resumes continuous tracking.  Engine wasn't parked so
             * no GPSRESTART; subsequent set_fix_rate re-issues
             * PSTMSETPAR to restore user-visible cadence. */
            ok = teseo_set_full_lowpower(false);
            break;
        case 2:
            /* Cyclic exit: same disable form. */
            ok = teseo_set_cyclic_lowpower(false);
            break;
        default:
            /* SUSPEND fallback — no LP exit needed; set_fix_rate
             * below will issue PSTMGPSRESTART because s_fix_rate is
             * cached as GNSS_RATE_OFF. */
            break;
        }
        g_power_state_last_lp_exit_ok = ok ? 1u : 0u;
        s_lp_mode_in_idle = 0u;
        /* Re-apply the saved fix rate. */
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
        /* Phase C Sprint 3b user-facing SLEEP trigger.  Only meaningful
         * from ACTIVE — long-press from IDLE is treated as no-op so a
         * user that just woke from SLEEP and accidentally over-holds
         * doesn't get re-slept.  Defer the heavy work (state transition
         * + IPC handshake + WFI loop) to wd_task by setting the same
         * flag the SWD-poke path uses; running it here would block the
         * FreeRTOS timer-service task. */
        if (g_power_state_current == IPC_POWER_ACTIVE) {
            g_power_state_swd_request = 8u;
        }
        break;
    case POWER_BUTTON_EVENT_LONG_PRESS_END:
        /* Post-SLEEP wake path.  When the device wakes from a SLEEP
         * cycle that was entered via long-press (case 8), g_pwrbtn_state
         * is left at PB_LONG_HELD throughout the WFI loop because the
         * scheduler was suspended and debounce_cb couldn't run.  After
         * resume, the next release/press cycle fires LONG_PRESS_END
         * instead of CLICK.  Without this branch, the user taps to
         * wake but the screen stays off — bad UX.
         *
         * Treat LONG_PRESS_END from IDLE as "wake to ACTIVE", same as
         * a CLICK from IDLE.  Long-press-end from ACTIVE is left as a
         * no-op — the LONG_PRESS_START handler above already triggered
         * the SLEEP transition; the matching END is just the user
         * letting go of the button after the sleep was queued. */
        if (g_power_state_current == IPC_POWER_IDLE) {
            enter_active();
        }
        break;
    }
}

void power_state_init(void)
{
    power_button_set_callback(&on_power_button, NULL);
}

void power_state_swd_poll(void)
{
    uint8_t req = g_power_state_swd_request;
    if (req == 0u) return;
    g_power_state_swd_request = 0u;  /* atomically claim before dispatch */

    uint8_t cur = g_power_state_current;
    switch (req) {
    case 1: /* enter IDLE */
        if (cur == IPC_POWER_ACTIVE) enter_idle();
        break;
    case 2: /* enter ACTIVE */
        if (cur != IPC_POWER_ACTIVE) enter_active();
        break;
    case 3: /* toggle (same as click) */
        if (cur == IPC_POWER_ACTIVE) enter_idle();
        else                          enter_active();
        break;
    case 4: /* BQ25622 SYSRESET — fast system power-cycle (~455 ms).
             * Sets BATFET_CTRL_WVBUS+BATFET_DLY=0+SYSRESET in one
             * register write; converter enters HIZ for tBATFET_RST
             * (430 ms typ) then auto-recovers — no WDT wait.  See
             * bq25622_force_sysreset for the SLUSEG2D Table 8-6
             * gotcha. */
        (void)bq25622_force_sysreset();
        break;
    case 5: /* BQ25622 HIZ — slow fallback (~40 s recovery via WDT).
             * Kept as backup in case SYSRESET path is rejected by a
             * particular chip / silicon revision. */
        (void)bq25622_set_hiz(true);
        break;
    case 6: /* Sprint 1 dormant test — Core 1 only, no Core 0 handshake.
             * Returns when GPIO 33 falling edge wakes the core; we
             * stay in IPC_POWER_IDLE so the user can re-trigger or
             * issue swd_request=2 to fully wake to ACTIVE. */
        (void)core1_dormant_until_pwr_btn();
        break;
    case 7: /* Sprint 3a dormant test — same WFI loop as case 6 but
             * gated on the IPC handshake (DORMANT_REQUEST → ACK →
             * dormant → WAKE).  Until Sprint 3b lands the Core 0
             * handler, the harness must SWD-write
             * g_dormant_ack_received++ to unblock the wait loop, or
             * the call returns false after DORMANT_ACK_TIMEOUT_MS
             * with g_dormant_ack_timeout++. */
        (void)core1_request_dormant_via_ipc();
        break;
    case 8: /* Sprint 3b user-triggered SLEEP.  Auto-handles the
             * ACTIVE → IDLE precondition before the IPC handshake.
             * Wired up by on_power_button(LONG_PRESS_START) below
             * and equally usable from a SWD harness for end-to-end
             * tests that don't want to manage the state precondition
             * by hand. */
        if (cur == IPC_POWER_ACTIVE) enter_idle();
        (void)core1_request_dormant_via_ipc();
        break;
    case 9: /* Sprint 3b instrumentation — push DORMANT_REQUEST without
             * entering the WFI loop.  Core 0 receives 0x8D and runs
             * its full handler (SX1262 sleep + watchdog pause + ACK
             * push), but Core 1 stays alive so charger_task continues
             * polling BQ25622 IBUS at 1 Hz.  Use to bench-measure the
             * radio-sleep current contribution in isolation, by
             * SWD-reading bq25622 s_state.ibus_ma over time.
             * Pair with case 10 to wake the radio. */
        {
            static uint8_t s_seq9 = 0u;
            (void)ipc_ring_push(&g_ipc_shared.c1_to_c0_ctrl,
                                g_ipc_shared.c1_to_c0_slots,
                                IPC_RING_SLOT_COUNT,
                                IPC_CMD_DORMANT_REQUEST,
                                s_seq9++,
                                NULL,
                                0u);
        }
        break;
    case 10: /* Sprint 3b instrumentation — push DORMANT_WAKE.  Wakes
              * the SX1262 from a case-9 isolated sleep without going
              * through the WFI / pwrbtn path. */
        {
            static uint8_t s_seq10 = 0u;
            (void)ipc_ring_push(&g_ipc_shared.c1_to_c0_ctrl,
                                g_ipc_shared.c1_to_c0_slots,
                                IPC_RING_SLOT_COUNT,
                                IPC_CMD_DORMANT_WAKE,
                                s_seq10++,
                                NULL,
                                0u);
        }
        break;
    default:
        break;
    }
}
