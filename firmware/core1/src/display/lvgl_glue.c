/* lvgl_glue.c — LVGL v9.2.2 wired to the ST7789VI display driver in
 * DIRECT mode with a full 240x320 RGB565 framebuffer.
 *
 * Per firmware-architecture.md §2.2 / §4.3 the architecture calls for a
 * single 150 KB framebuffer in SRAM and LVGL configured in
 * LV_DISPLAY_RENDER_MODE_DIRECT: LVGL keeps the buffer between frames,
 * redraws only dirty rectangles, and each dirty rect is pushed to the
 * panel via DMA. No partial-buffer re-renders, no per-flush full-frame
 * swaps.
 *
 * Framebuffer placement. 240x320x2 = 153 600 B = 150 KB, placed in the
 * `.framebuffer` NOLOAD section at the start of Core 1's 312 KB SRAM
 * carve-out (memmap_core1_bridge.ld). Native little-endian RGB565 — this
 * is what LVGL writes and what `lv_obj_*` / compositor code expects to
 * read back for alpha blending etc.
 *
 * flush_cb. In DIRECT mode `px_map` always points to the START of the
 * framebuffer and `area` is the dirty rect. We call
 * display_flush_rect_strided() which row-by-row byte-swaps each row into
 * an internal scratch buffer and DMA's it to the panel — the framebuffer
 * itself is never mutated. display_flush_rect_strided blocks until DMA +
 * PIO FIFO drain so we can signal lv_display_flush_ready() synchronously;
 * async DMA + TE-IRQ tearing avoidance is M3.3 scope.
 *
 * Tick source: xTaskGetTickCount(). configTICK_RATE_HZ is 1000 so the
 * value is already in ms.
 *
 * Smoke test: the task body cycles the active screen background colour
 * red -> green -> blue at 1 Hz; M3.3 replaces it with real widgets.
 *
 * SPDX-License-Identifier: Apache-2.0
 */

#include "lvgl_glue.h"
#include "display.h"
#include "view_router.h"
#include "lm27965.h"
#include "ipc_protocol.h"
#include "power_state.h"
#include "watchdog_task.h"

#include "lvgl.h"

#include "FreeRTOS.h"
#include "task.h"

#include "mokya_trace.h"
#include "pico/time.h"

/* ── Framebuffer ─────────────────────────────────────────────────────────── *
 * 240 x 320 x 2 B/px = 153 600 B = exactly 150 KB. Lives in the dedicated
 * `.framebuffer` NOLOAD section so it does NOT consume the 48 KB lv_mem
 * heap, the 32 KB FreeRTOS Heap4, or BSS. 4-byte alignment matches the
 * DMA + PIO transfer width.                                                  */
#define FB_PIXELS           ((uint32_t)DISPLAY_W * (uint32_t)DISPLAY_H)
#define FB_BYTES            (FB_PIXELS * 2u)

static uint16_t __attribute__((section(".framebuffer"), aligned(4)))
    s_framebuffer[FB_PIXELS];

/* P0-4 boot-regression breadcrumb. */
volatile uint32_t g_lvgl_init_stage __attribute__((used)) = 0;

/* FPS/perf accumulators — RTT can drop events under burst, so we
 * keep monotonic SWD-readable counters in .bss for precise sampling.
 * Read at start, wait N seconds, read at end → delta gives exact fps,
 * mean stage timings, and worst-case extremes. */
volatile uint32_t g_lvgl_iter_count           __attribute__((used)) = 0u;
volatile uint32_t g_lvgl_render_us_total      __attribute__((used)) = 0u;
volatile uint32_t g_lvgl_flush_us_total       __attribute__((used)) = 0u;
volatile uint32_t g_lvgl_tick_us_total        __attribute__((used)) = 0u;
volatile uint32_t g_lvgl_dirty_px_total       __attribute__((used)) = 0u;
volatile uint32_t g_lvgl_flush_count_total    __attribute__((used)) = 0u;
volatile uint32_t g_lvgl_max_render_us        __attribute__((used)) = 0u;
volatile uint32_t g_lvgl_max_flush_us         __attribute__((used)) = 0u;
volatile uint32_t g_lvgl_max_period_us        __attribute__((used)) = 0u;
volatile uint32_t g_lvgl_max_iter_total_us    __attribute__((used)) = 0u;
volatile uint32_t g_lvgl_last_iter_start_us   __attribute__((used)) = 0u;
/* Per-flush accumulator updated from the flush_cb path. */
volatile uint32_t g_lvgl_flush_us_accum       __attribute__((used)) = 0u;
volatile uint32_t g_lvgl_flush_px_accum       __attribute__((used)) = 0u;
volatile uint32_t g_lvgl_flush_count_accum    __attribute__((used)) = 0u;

/* F-2 spike capture — count iters whose render time exceeded the
 * "smooth" budget (30 ms ⇒ < 33 fps). Snapshot of the worst spike's
 * dirty-rect characteristics is in the next four counters. */
volatile uint32_t g_lvgl_spike_count          __attribute__((used)) = 0u;
volatile uint32_t g_lvgl_spike_max_render_us  __attribute__((used)) = 0u;
volatile uint32_t g_lvgl_spike_max_flushes    __attribute__((used)) = 0u;
volatile uint32_t g_lvgl_spike_max_px         __attribute__((used)) = 0u;

/* Widget-count probe for the LVGL benchmark. SWD writes nonzero into
 * g_lvgl_widget_count_request; lvgl_task drains the request inside its
 * iter loop, walks lv_screen_active() recursively, stores the count in
 * g_lvgl_widget_count_result + bumps _done. */
volatile uint32_t g_lvgl_widget_count_request __attribute__((used)) = 0u;
volatile uint32_t g_lvgl_widget_count_done    __attribute__((used)) = 0u;
volatile uint32_t g_lvgl_widget_count_result  __attribute__((used)) = 0u;

static uint32_t walk_count(lv_obj_t *obj)
{
    if (obj == NULL) return 0;
    uint32_t n = 1;
    uint32_t kids = lv_obj_get_child_count(obj);
    for (uint32_t i = 0; i < kids; i++) {
        n += walk_count(lv_obj_get_child(obj, i));
    }
    return n;
}

/* ── Tick source ─────────────────────────────────────────────────────────── */
static uint32_t lvgl_tick_get_ms(void)
{
    /* configTICK_RATE_HZ == 1000 — TickType_t is already milliseconds. */
    return (uint32_t)xTaskGetTickCount();
}

/* ── flush callback ──────────────────────────────────────────────────────── */
static void lvgl_flush_cb(lv_display_t *disp,
                          const lv_area_t *area,
                          uint8_t *px_map)
{
    /* DIRECT mode: px_map always equals the framebuffer base; `area` is
     * the dirty rect inside it. The strided helper handles byte-swap
     * + row-by-row DMA without touching the framebuffer. */
    int rect_w = (int)area->x2 - (int)area->x1 + 1;
    int rect_h = (int)area->y2 - (int)area->y1 + 1;
    TRACE("lvgl", "flush_start", "w=%d,h=%d", rect_w, rect_h);

    uint32_t t0 = time_us_32();
    display_flush_rect_strided((uint16_t)area->x1, (uint16_t)area->y1,
                               (uint16_t)area->x2, (uint16_t)area->y2,
                               (const uint16_t *)px_map,
                               (uint16_t)DISPLAY_W);
    uint32_t dt = time_us_32() - t0;
    g_lvgl_flush_us_accum += dt;
    g_lvgl_flush_px_accum += (uint32_t)(rect_w * rect_h);
    g_lvgl_flush_count_accum++;
    if (dt > g_lvgl_max_flush_us) g_lvgl_max_flush_us = dt;

    TRACE_BARE("lvgl", "flush_done");
    lv_display_flush_ready(disp);
}

/* ── LVGL service task ──────────────────────────────────────────────────── */
static void lvgl_task(void *arg)
{
    (void)arg;
    g_lvgl_init_stage = 1;

    if (!display_init()) {
        vTaskDelete(NULL);
        return;
    }
    g_lvgl_init_stage = 2;

    /* Panel is up; bring backlight on. Duty code 0x16 ≈ 40 % — the boot
     * default inherited from Rev A bringup. UI can change later via
     * lm27965_set_tft_backlight(). */
    (void)lm27965_init(0x16);
    g_lvgl_init_stage = 3;

    lv_init();
    lv_tick_set_cb(lvgl_tick_get_ms);
    g_lvgl_init_stage = 4;

    lv_display_t *disp = lv_display_create(DISPLAY_W, DISPLAY_H);
    if (disp == NULL) {
        vTaskDelete(NULL);
        return;
    }
    g_lvgl_init_stage = 5;
    lv_display_set_color_format(disp, LV_COLOR_FORMAT_RGB565);
    lv_display_set_buffers(disp,
                           s_framebuffer, NULL,
                           FB_BYTES,
                           LV_DISPLAY_RENDER_MODE_DIRECT);
    lv_display_set_flush_cb(disp, lvgl_flush_cb);
    g_lvgl_init_stage = 6;

    /* View router owns all UI panels; FUNC-press cycles between them
     * (keypad_view ↔ rf_debug_view today). Adding a new diagnostic /
     * screen means adding an entry in view_router.c only. */
    /* LRU capacity = 3 (active + 3 cached, max 4 widget trees alive).
     * Modal: caller pinned + ime active + 2 cached = exactly fits.
     * See docs/design-notes/core1-memory-budget.md §1 + plan
     * ui-peaceful-lighthouse.md for sizing. */
    g_lvgl_init_stage = 7;
    view_router_init(lv_screen_active(), 3);
    g_lvgl_init_stage = 8;

    /* lv_mem_monitor diagnostic, emitted via RTT TRACE every 5 s. We
     * deliberately do NOT keep the snapshot in .bss — there is < 12 B
     * of MSP-guard headroom right now and any new global trips the
     * linker assertion. RTT log lets us read peak usage without
     * paying any RAM cost. Filter with `grep lvgl_mem` on the capture. */
    uint32_t mon_last_ms = 0;
    bool panel_asleep = false;
    g_lvgl_init_stage = 9;

    for (;;) {
        /* Track the global power-state byte so this task is the one
         * driver that gates the panel SLPIN/OUT command stream — the
         * display API is single-owner and lvgl_task is that owner. */
        bool want_sleep =
            (g_power_state_current == IPC_POWER_IDLE) ||
            (g_power_state_current == IPC_POWER_SLEEP);
        if (want_sleep != panel_asleep) {
            display_panel_sleep(want_sleep);
            panel_asleep = want_sleep;
            if (!want_sleep) {
                /* Wake: force a full redraw. SLPOUT preserves frame
                 * buffer, but widget state changed silently while we
                 * were skipping lv_timer_handler — without an explicit
                 * invalidate the partial dirty-rect refresh leaves the
                 * panel showing a stale + new mosaic ("破圖"). */
                lv_obj_invalidate(lv_screen_active());
            }
        }
        if (panel_asleep) {
            /* Skip lv_timer_handler entirely — backlight is off, so
             * there is no user-visible value in burning CPU cycles
             * on widget redraws. The 250 ms wake granularity is
             * fine; the click that takes us back to ACTIVE drains
             * via the FreeRTOS timer service, which is independent. */
            vTaskDelay(pdMS_TO_TICKS(250));
            continue;
        }

        TRACE_BARE("lvgl", "iter_start");
        uint32_t iter_t0 = time_us_32();
        uint32_t flush_us_before = g_lvgl_flush_us_accum;
        uint32_t flush_count_before = g_lvgl_flush_count_accum;
        uint32_t flush_px_before = g_lvgl_flush_px_accum;

        uint32_t next = lv_timer_handler();
        uint32_t timer_us = time_us_32();
        TRACE_BARE("lvgl", "timer_done");

        view_router_tick();
        uint32_t tick_us_t = time_us_32();
        TRACE_BARE("lvgl", "tick_done");

        /* Drain widget-count probe (benchmark harness). Cheap when
         * idle (request==done short-circuits). */
        if (g_lvgl_widget_count_request != g_lvgl_widget_count_done) {
            g_lvgl_widget_count_result = walk_count(lv_screen_active());
            g_lvgl_widget_count_done = g_lvgl_widget_count_request;
        }

        /* Compute per-iteration stats. */
        uint32_t flush_us = g_lvgl_flush_us_accum - flush_us_before;
        uint32_t render_us = (timer_us - iter_t0) - flush_us;
        uint32_t tick_dt   = tick_us_t - timer_us;
        uint32_t total_us  = tick_us_t - iter_t0;

        /* W-1 per-task heartbeat (reuses g_lvgl_iter_count). Skipping
         * the increment when the SWD freeze hook is set lets
         * test_l1_watchdog_chain_per_task simulate a frozen lvgl_task
         * without actually halting it. */
        if (g_mokya_wd_test_freeze_lvgl == 0u) {
            g_lvgl_iter_count++;
        }
        g_lvgl_render_us_total += render_us;
        g_lvgl_flush_us_total += flush_us;
        g_lvgl_tick_us_total += tick_dt;
        g_lvgl_flush_count_total += (g_lvgl_flush_count_accum - flush_count_before);
        g_lvgl_dirty_px_total += (g_lvgl_flush_px_accum - flush_px_before);
        if (render_us > g_lvgl_max_render_us) g_lvgl_max_render_us = render_us;
        if (total_us > g_lvgl_max_iter_total_us) g_lvgl_max_iter_total_us = total_us;

        /* F-2: spike emit. > 30 ms render = perceptible jank; trace
         * one line per spike so the chronological cause can be
         * correlated with whatever event was published in the same
         * window (DM rx, view transition, status_bar tick, etc). */
        if (render_us > 30000u) {
            uint32_t iter_flushes = g_lvgl_flush_count_accum - flush_count_before;
            uint32_t iter_px      = g_lvgl_flush_px_accum    - flush_px_before;
            g_lvgl_spike_count++;
            if (render_us > g_lvgl_spike_max_render_us) {
                g_lvgl_spike_max_render_us = render_us;
                g_lvgl_spike_max_flushes   = iter_flushes;
                g_lvgl_spike_max_px        = iter_px;
            }
            TRACE("lvgl", "spike",
                  "render_us=%u,flush_us=%u,flushes=%u,px=%u",
                  (unsigned)render_us, (unsigned)flush_us,
                  (unsigned)iter_flushes, (unsigned)iter_px);
        }
        if (g_lvgl_last_iter_start_us != 0u) {
            uint32_t period = iter_t0 - g_lvgl_last_iter_start_us;
            if (period > g_lvgl_max_period_us) g_lvgl_max_period_us = period;
        }
        g_lvgl_last_iter_start_us = iter_t0;

        uint32_t now_ms = lvgl_tick_get_ms();
        if ((now_ms - mon_last_ms) >= 5000u) {
            mon_last_ms = now_ms;
            lv_mem_monitor_t mon;
            lv_mem_monitor(&mon);
            TRACE("lvgl_mem", "stats",
                  "total=%u,free=%u,max_used=%u,used_pct=%u,frag_pct=%u",
                  (unsigned)mon.total_size, (unsigned)mon.free_size,
                  (unsigned)mon.max_used,   (unsigned)mon.used_pct,
                  (unsigned)mon.frag_pct);
        }

        /* Wake-up cap. The original 100 ms cap was the FPS ceiling —
         * idle workloads ran at ~9 fps even though render+flush only
         * took ~13 ms per iter. Profiling 2026-05-07 (see
         * docs/design-notes/fps-bottleneck-analysis.md):
         *   100 ms cap →  9 fps idle / 11 fps active scroll  / 12 % CPU
         *    33 ms cap → 24 fps idle / 24 fps active scroll  / 22 % CPU
         *    16 ms cap → 31 fps idle / 44 fps active scroll  / 24 % CPU
         * The 16 ms cap matches LVGL's LV_DEF_REFR_PERIOD floor and
         * gives the smoothest UI; 33 ms is a balance point. The CPU
         * cost is well below ACTIVE current (105 mA) noise floor, so
         * 16 ms is the production default. Future enhancement (TODO
         * F-1): replace this vTaskDelay with ulTaskNotifyTake driven
         * by keypad / IME / IPC-RX producers — keeps idle CPU down
         * while still waking ≤16 ms after any input. */
        if (next == LV_NO_TIMER_READY || next > (uint32_t)LV_DEF_REFR_PERIOD) {
            next = (uint32_t)LV_DEF_REFR_PERIOD;
        }
        vTaskDelay(pdMS_TO_TICKS(next));
    }
}

BaseType_t lvgl_glue_start(UBaseType_t priority)
{
    /* 12 KB stack (= 3072 words). LVGL SW render recurses through widget
     * + draw layers; DIRECT mode keeps per-flush locals modest. 16 KB
     * was the Phase 3.2 default before keypad_probe_task competed for
     * the 32 KB FreeRTOS heap; benchmark + flush path is well under
     * 12 KB of actual stack use. Bump back up if HighWaterMark ever
     * drops close to the limit. */
    return xTaskCreate(lvgl_task, "lvgl", 3072, NULL, priority, NULL);
}
