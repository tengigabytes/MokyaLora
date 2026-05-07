# FPS bottleneck analysis (2026-05-07)

Investigation of where time goes in the Core 1 LVGL render path.
Initial observation: user reported "static FPS ~45, drops to ~10 fps
under heavy load" while RTT trace seemed to show only 9 fps.

The discrepancy was the SEGGER RTT 1 KB up-buffer dropping events
when the trace stream burst above ~30 events/s. Replaced trace-based
sampling with SWD-readable monotonic counters in `lvgl_glue.c`:

```
g_lvgl_iter_count, g_lvgl_render_us_total, g_lvgl_flush_us_total,
g_lvgl_tick_us_total, g_lvgl_dirty_px_total, g_lvgl_max_render_us,
g_lvgl_max_flush_us, g_lvgl_max_period_us, g_lvgl_max_iter_total_us
```

Reading the deltas across a 5–10 s window via `scripts/probe_fps.py`
gives exact iter counts, mean stage times, and worst-case extremes.

## Headline data

Same firmware, same view (boot home), three values of the wake-up cap:

| Cap | Effective fps idle | fps active scroll | CPU busy idle | CPU busy active | Worst-period fps |
|-----|---|---|---|---|---|
| 100 ms | 9.0 | 11.4 | 12.5 % | 13 %  | 6.4 |
| 33 ms  | 24.2 | 24.4 | 22.5 % | 22 % | 11.5 |
| **16 ms** | **30.9** | **43.9** | **23.2 %** | **32.6 %** | **13.5** |

The "static ~45" the user saw matches the **16 ms cap × active
workload** point; "drops to 10" matches the **worst-period fps**
column under any cap (it's a render-path spike, not a cap problem).

## Why the cap dominated

In the loop body:

```c
uint32_t next = lv_timer_handler();
view_router_tick();
... mem monitor ...
if (next == LV_NO_TIMER_READY || next > 100u) next = 100u;  // OLD
if (next < (uint32_t)LV_DEF_REFR_PERIOD)      next = LV_DEF_REFR_PERIOD;
vTaskDelay(pdMS_TO_TICKS(next));
```

LVGL's refresh timer auto-pauses when no widget area is invalidated
and `lv_timer_handler` returns `LV_NO_TIMER_READY`. The upper clamp
then forced a full 100 ms sleep. With render + flush + tick averaging
8–14 ms, every iteration spent ~85 % of its time idle.

When a widget did get invalidated (status bar tick, key press, IPC
update), the next iter still had to wait the full 100 ms — making
worst-case input-to-screen latency ≈ 100 ms.

Lowering the cap to `LV_DEF_REFR_PERIOD` (16 ms) lets the task wake
up at the LVGL refresh floor and re-poll. CPU busy rises from 12 %
to 23 %, but mean fps jumps from 9 → 31 (idle) and 11 → 44 (active).

## Why heavy load drops to ~10 fps

Worst-frame breakdown (DM rx storm, 16 ms cap):

```
 mean period : 25.1 ms
 worst period: 89 ms  (= 11.2 fps)
 mean render : 8.6 ms
 worst render: 54.8 ms  ← the spike
 mean flush  : 0.65 ms
 worst flush : 9.6 ms
 mean iter   : 9.8 ms
 worst iter  : 73.6 ms
```

The 55 ms render spike accounts for most of the 89 ms worst period.
That single iteration likely re-rendered a large dirty area —
candidates: full-screen view transition, big chat-list scroll, or
multiple widgets invalidating at once on DM ingest (status bar +
notification toast + messages list, all in one tick).

The cap doesn't help here because the iteration is genuinely busy
with rendering. Real fixes for the spike:

1. **Reduce render scope** (architectural) — make heavy views
   incrementally invalidate just the changed widget instead of the
   full panel. Worth profiling the highest contributors via
   `lv_obj_invalidate` call sites.
2. **DMA double-buffering in flush_cb** (~2 ms saving per full-screen
   flush) — current strided code blocks per row on
   `dma_channel_wait_for_finish_blocking`. Marginal.
3. **Reduce widget count in heavy views** — fewer LVGL objects in the
   dirty-rect render walk.

None of these are blocked by the cap; they're all separate.

## Bandwidth reality check

ST7789 8-bit parallel via RP2350 PIO + DMA, measured:
~7 ns / pixel including byte-swap + per-row blocking DMA wait.

- Full-screen flush (240×320 = 76 800 px): ≈ 540 µs
- Theoretical max from panel side: > 1500 fps for full-screen
- Practical max with LVGL render: ≈ 50 fps full-screen with the
  current per-row blocking DMA; 60+ with partial dirty rects

The panel + DMA pipeline is not the bottleneck. The cap was; with
the cap fixed, the new bottleneck is LVGL render time on big dirty
rects.

## What's now committed

`firmware/core1/src/display/lvgl_glue.c` cap reduced to
`LV_DEF_REFR_PERIOD` (16 ms). FPS instrumentation kept in place
(monotonic counters, ~60 B in .bss). `g_lvgl_init_stage` retained
for future boot-hang triage.

`scripts/probe_fps.py` and `scripts/stress_keys.py` added for
ongoing measurement. `scripts/analyze_fps.py` for RTT-based
post-hoc analysis (still useful for chronological event-ordering
questions).

L1 master suite still 7/7 + 56/56 PASS.

## What's left (improvement opportunities)

**Big remaining win — input-driven wake (TODO F-1, 1–2 h):**

Replace `vTaskDelay(pdMS_TO_TICKS(next))` with
`ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(next))`. Producers
(keypad task, IME-commit, IPC-RX → UI update) call
`xTaskNotifyGive(s_lvgl_task_handle)` on dirty events.

- Idle CPU drops back from 23 % → ≈ 8 % (notify-driven, no busy
  wakeup polls)
- Input-to-screen latency stays ≤ 16 ms (one refresh period)
- Best of both worlds vs the 100 / 16 ms cap trade-off

**Spike reduction (heavy load):**

Profile the top three sources of >20 ms render iterations:

```
g_lvgl_max_render_us    // already exposed
g_lvgl_max_flush_us     // already exposed
```

For a deeper look, add a counter `g_lvgl_iter_render_gt30ms` that
increments when any single iter render exceeds 30 ms. Pair with the
RTT trace for the chronologically-ordered first such event.

Most likely cause is full-screen invalidate on view transition or
DM-ingest-triggered multi-widget invalidate. Fix is per-widget:
make the dirty rect smaller.

**DMA double-buffering** can be revisited if a measurable workload
shows flush time as the actual bottleneck — currently flush is
2–10 ms even for full-screen and is dwarfed by render. Skip until
needed.
