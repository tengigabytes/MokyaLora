/* watchdog_task.c — see watchdog_task.h. */

#include "watchdog_task.h"

#include "hardware/watchdog.h"

#include "ipc_shared_layout.h"
#include "postmortem.h"
#include "msp_canary.h"
#include "power_state.h"

volatile uint32_t g_wd_state;

/* W-1 per-task heartbeats. Each critical task bumps its own counter
 * once per loop iteration. wd_task watches all of them. */
volatile uint32_t g_bridge_heartbeat __attribute__((used));
volatile uint32_t g_ime_heartbeat    __attribute__((used));

/* SWD-pokeable freeze flags for regression testing each task's wd path. */
volatile uint32_t g_mokya_wd_test_freeze_bridge __attribute__((used));
volatile uint32_t g_mokya_wd_test_freeze_lvgl   __attribute__((used));
volatile uint32_t g_mokya_wd_test_freeze_ime    __attribute__((used));
volatile uint32_t g_mokya_wd_test_freeze_kpscan __attribute__((used));

/* Borrow existing counters (defined in their own TUs). */
extern volatile uint32_t g_lvgl_iter_count;
extern volatile uint32_t g_kp_scan_tick;

#define WD_STATE_KICK         (1u << 24)
#define WD_STATE_PAUSED_KICK  (2u << 24)
#define WD_STATE_SILENT       (3u << 24)
#define WD_STATE_COUNT_MASK   0x00FFFFFFu

/* Per-task watch state. Last-seen counter values + how many ticks
 * since they last advanced. Order matters only for postmortem
 * task_name resolution: first-stalled wins. */
typedef struct {
    const char       *name;
    volatile uint32_t *hb;
    uint32_t          last_seen;
    uint16_t          silent_ticks;
} wd_watch_t;

static wd_watch_t s_watched[] = {
    /* Core 0 first — the existing 7-second total budget assumes this
     * is the dominant failure mode in production. */
    { "c0",     &g_ipc_shared.c0_heartbeat, 0u, 0u },
    { "bridge", &g_bridge_heartbeat,        0u, 0u },
    { "lvgl",   &g_lvgl_iter_count,         0u, 0u },
    { "ime",    &g_ime_heartbeat,           0u, 0u },
    { "kpscan", &g_kp_scan_tick,            0u, 0u },
};
#define WD_WATCH_N  (sizeof(s_watched) / sizeof(s_watched[0]))

static TaskHandle_t s_handle;

static void wd_task(void *pv)
{
    (void)pv;

    /* Enable the HW watchdog from inside the task so the timer only
     * starts after the scheduler is up and we have just successfully
     * scheduled at least once. pause_on_debug=true keeps the chip alive
     * while a J-Link halts the CPU for SWD inspection. */
    watchdog_enable(WD_HW_TIMEOUT_MS, /*pause_on_debug=*/true);

    /* Prime last_seen for every watched counter. */
    for (uint32_t i = 0; i < WD_WATCH_N; i++) {
        s_watched[i].last_seen =
            __atomic_load_n(s_watched[i].hb, __ATOMIC_RELAXED);
        s_watched[i].silent_ticks = 0u;
    }

    for (;;) {
        uint32_t paused = __atomic_load_n(&g_ipc_shared.wd_pause,
                                          __ATOMIC_RELAXED);

        /* Walk every watched counter. Find the worst silent_ticks (= the
         * task that's been stalled longest) for postmortem reporting. */
        const wd_watch_t *worst = &s_watched[0];
        for (uint32_t i = 0; i < WD_WATCH_N; i++) {
            uint32_t cur = __atomic_load_n(s_watched[i].hb, __ATOMIC_RELAXED);
            if (cur != s_watched[i].last_seen) {
                s_watched[i].last_seen    = cur;
                s_watched[i].silent_ticks = 0u;
            } else {
                s_watched[i].silent_ticks++;
            }
            if (s_watched[i].silent_ticks > worst->silent_ticks) {
                worst = &s_watched[i];
            }
        }

        uint32_t cnt = (g_wd_state & WD_STATE_COUNT_MASK);
        if (paused != 0u) {
            /* While caller is in a known-long blocking op, keep kicking
             * unconditionally — silence is expected, not a fault. */
            watchdog_update();
            cnt = (cnt + 1) & WD_STATE_COUNT_MASK;
            g_wd_state = WD_STATE_PAUSED_KICK | cnt;
        } else if (worst->silent_ticks >= WD_SILENT_LIMIT_TICKS) {
            /* A real hang. Snapshot the worst-stalled task's name into
             * the postmortem slot, stop kicking, let HW watchdog reset
             * the chip. First-event-wins inside snapshot_silent. */
            if ((g_wd_state >> 24) != (WD_STATE_SILENT >> 24)) {
                mokya_pm_snapshot_silent_named(
                    worst->last_seen, g_wd_state,
                    worst->silent_ticks, paused, worst->name);
            }
            g_wd_state = WD_STATE_SILENT | cnt;
        } else {
            watchdog_update();
            cnt = (cnt + 1) & WD_STATE_COUNT_MASK;
            g_wd_state = WD_STATE_KICK | cnt;
        }

        /* Refresh MSP canary high-water every tick. Scan is bounded by
         * 512 word loads, terminates at the first non-canary, no allocs,
         * no printf — safe on this 192-word stack. Result lands in
         * g_msp_peak_used / g_msp_low_water_addr for SWD readback. */
        msp_canary_refresh();

        /* SWD-pokeable power-state transition.  Cheap when no request
         * pending; otherwise calls into the same enter_idle/active path
         * as a physical button click.  Bench / debug only. */
        power_state_swd_poll();

        vTaskDelay(pdMS_TO_TICKS(WD_TICK_MS));
    }
}

BaseType_t watchdog_task_start(UBaseType_t priority)
{
    if (s_handle != NULL) return pdPASS;
    /* 256 words: 192 was enough for the wd-only workload, but
     * power_state_swd_poll() calls enter_idle/enter_active which in
     * turn call teseo_set_full_lowpower (send_await with 80-byte NMEA
     * scratch on stack) + lm27965_all_off + sensor_set_active * 3.
     * Adds ~200 bytes peak; bumped headroom keeps a future drift safe. */
    BaseType_t rc = xTaskCreate(wd_task, "wd", 256, NULL, priority, &s_handle);
    return rc;
}
