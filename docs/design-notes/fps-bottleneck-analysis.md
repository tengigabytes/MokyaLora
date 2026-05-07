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

**Spike reduction (heavy load) — F-2 investigation 2026-05-07:**

Added spike counters (`g_lvgl_spike_count`, `g_lvgl_spike_max_render_us`,
`g_lvgl_spike_max_flushes`, `g_lvgl_spike_max_px`) that snapshot any
iteration whose render time exceeds 30 ms.

Workload isolation (`scripts/probe_spikes.py`):

| Scenario | iters | mean fps | spikes | spike % | worst spike | worst period |
|----------|-------|----------|--------|---------|-------------|--------------|
| boot home idle | 358 | 44.8 | 0 | 0 % | — | 38 ms (26 fps) |
| **FUNC×30 @ 5/s (rapid view switch)** | 291 | 41.6 | **12** | **4.1 %** | **47.5 ms / 99 % screen / 3 flushes** | 67 ms (15 fps) |
| Launcher scroll DOWN×60 @ 30/s | 135 | 45.0 | 0 | 0 % | — | 36 ms (28 fps) |
| DM rx 10 msgs @ 0.5 s | 334 | 41.8 | 1 | 0.3 % | 39 ms / 89 % screen / 2 flushes | 75 ms (13 fps) |

**Verdict:** the spike is exclusively driven by **view transitions
that re-render ~99 % of the screen**. Steady-state interactive use
(scroll, IME, idle) is spike-free.

Per-spike anatomy (FUNC×30 worst case):
- 47.5 ms CPU render time — pure LVGL software-draw walk of the
  panel widget tree + status bar + hint bar
- 3 separate flushes covering 75 998 px (status bar + body + hint bar)
- ~9 ms DMA / byte-swap (inside the flushes)

**Why it's not easy to fix.**

Tried `set_parent`-bypass optimisation (skip moving the cached panel
out of `s_screen` tree on demote, just rely on LV_OBJ_FLAG_HIDDEN):
result was *worse*. IDLE fps dropped 44 → 26 because LVGL's refresh
walk traversed the cached widget trees even when hidden, paying the
walk cost on every frame. Reverted.

The current `s_stash` re-parent approach is correct: it removes
cached panels from the active screen tree so LVGL's refresh walk
fast-paths over them. The cost paid at transition (~47 ms one-shot)
is the price of clean caching.

**Acceptable as-is.** View transitions are user-initiated and
infrequent (clicking FUNC, OK, BACK). 47 ms render → one frame at
15 fps for one frame is not perceptually objectionable. Steady-state
fps remains at the 31–44 range.

**If further reduction needed** (deeper work, not blocking):
1. Reduce widget count in `boot_home_view` (10+ telemetry labels) +
   `launcher_view` (12 cells × label) — would cut LVGL render walk
   time linearly.
2. Pre-rendered framebuffer cache — keep a 153 KB FB-snapshot per
   cached view; transition becomes a DMA copy (~540 µs) instead of
   a 47 ms re-render walk. Memory: 4 cached views × 150 KB = 600 KB,
   far over the SRAM budget — would need PSRAM, with the cache-
   coherence caveats from `project_psram_swd_cache_coherence`.
3. LVGL's internal partial-render mode with retained dirty list —
   not an LVGL feature today; would require upstream work.

**DMA double-buffering** can be revisited if a measurable workload
shows flush time as the actual bottleneck — currently flush is
2–10 ms even for full-screen and is dwarfed by render. Skip until
needed.
