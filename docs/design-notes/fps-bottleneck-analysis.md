# FPS bottleneck analysis (2026-05-07)

Investigation of where time goes in the Core 1 LVGL render path,
captured via the SEGGER RTT trace points around `lvgl_task` (commit
adding `iter_start` / `timer_done` / `tick_done` markers + the
existing `flush_start` / `flush_done` pair in `lvgl_flush_cb`).

## Method

`firmware/core1/src/display/lvgl_glue.c` emits 4 trace events per
LVGL iteration:

```
TRACE_BARE("lvgl", "iter_start");         // top of for(;;)
   uint32_t next = lv_timer_handler();
TRACE_BARE("lvgl", "timer_done");         // post lv_timer_handler
   view_router_tick();
TRACE_BARE("lvgl", "tick_done");          // post view_router_tick
   ... mem_monitor every 5 s ...
   vTaskDelay(pdMS_TO_TICKS(next));       // next clamped to [16, 100] ms
```

Existing `flush_cb` traces:
```
TRACE("lvgl", "flush_start", "w=W,h=H");
   display_flush_rect_strided(...);
TRACE_BARE("lvgl", "flush_done");
```

`scripts/analyze_fps.py` pairs the markers into per-frame records
(iter→tick), computes `frame_period`, `render_us` (= timer_done −
iter − flush_total), `flush_us`, `view_tick_us`, and CPU busy
percentage.

## Workloads

| Scenario | Description |
|---|---|
| IDLE | boot home idle 5 s, only the clock tick triggers redraws |
| Typing | KEYJ V2 inject of 10 alpha keys (each landed in launcher cell-cursor move because IME view-cycle pre-step never reached IME) |
| Scroll | 30 DOWN-key injects via JLink commander at ~50 ms intervals (limited by JLink CLI overhead, not by Core 1) |

## Headline numbers

| Workload | mean fps | mean period | render | flush | CPU busy |
|---|---|---|---|---|---|
| IDLE     | **9.0**  | 111.5 ms | 11.9 ms | 1.1 ms | **10 %** |
| Typing   | **7.6**  | 131.6 ms | 6.5 ms  | 0.8 ms | **8 %**  |
| Scroll   | (JLink-paced, not Core 1-limited; see below) |

CPU is idle ≥ 90 % of every frame in both interactive workloads.

## What the bottleneck is

**Not** the render path:

- Per-frame render time (LVGL widget tree walk + dirty rect
  rasterisation): **6–18 ms** for typical partial dirty rects.
- Per-frame flush time (byte-swap + PIO+DMA to ST7789): **0.6–10 ms**
  scaling linearly with dirty pixels; full-screen 240×320 measured at
  ≤ 7 ms in the worst frames.

**The bottleneck is `vTaskDelay(pdMS_TO_TICKS(next))` clamped to
100 ms when LVGL has no timer due.**

In the loop body:

```c
uint32_t next = lv_timer_handler();
...
if (next == LV_NO_TIMER_READY || next > 100u) next = 100u;
if (next < (uint32_t)LV_DEF_REFR_PERIOD)      next = LV_DEF_REFR_PERIOD;
vTaskDelay(pdMS_TO_TICKS(next));
```

LVGL's refresh timer auto-pauses when no widget area is invalidated.
With nothing animating, `lv_timer_handler` returns
`LV_NO_TIMER_READY`, the upper clamp kicks in, and the task sleeps a
full 100 ms before checking again. **Effective ceiling = 10 fps.**

When a key event arrives mid-sleep, the keypad / IME / view-router
chain marks a widget dirty, but `lvgl_task` won't re-enter
`lv_timer_handler` until its `vTaskDelay` expires. **Worst-case
input-to-screen latency under "no animation" workloads is ≈ 100 ms.**

LVGL's own refresh-period floor (16 ms) gives the *upper* bound of
62.5 fps, which is achievable only when something is actively
animating (so `lv_timer_handler` keeps returning `LV_DEF_REFR_PERIOD`).

## Why IDLE shows 9 fps even though nothing changed

The status bar updates every second (clock label) and the boot home
view periodically refreshes battery / network indicators. Each
update marks a small rect dirty (mean 3 KB pixels = ~85×85 area) and
triggers one or two flush calls per iteration. After rendering,
LVGL has nothing else due → next = NO_TIMER_READY → 100 ms clamp.

## Frame breakdown of one IDLE iteration (typical)

```
iter_start   t=0
flush_start  t=5.9 ms     (after render of dirty rect)
flush_done   t=6.5 ms     (606 µs flush — 69×17 status bar text)
flush_start  t=11.2 ms    (second dirty rect, render between)
flush_done   t=11.8 ms    (548 µs flush — 185×17 sample)
timer_done   t=11.9 ms    (lv_timer_handler returned)
tick_done    t=13.1 ms    (view_router_tick)
                          ... vTaskDelay 100 ms ...
next iter_start t≈113 ms
```

CPU busy 13 ms / 113 ms = 11.5 %. Idle 87 %.

## Why "typing" looked similar

The 10 inject keys in the typing workload arrive ~250 ms apart
(JLink subprocess overhead per inject_keys.py call). Between keys,
nothing animates → 100 ms clamp dominates. Even *during* a burst of
key events, each key just causes one render→sleep cycle bounded by
the same clamp. Mean fps 7.6 reflects mostly inter-key idle, not
bottlenecks in the render itself.

## Bandwidth reality check

ST7789 8-bit parallel via RP2350 PIO + DMA, measured:
~7 ns / pixel, including byte-swap + per-row blocking DMA wait.

- Full-screen flush (240×320 = 76 800 px): ≈ 540 µs
- Theoretical max from panel side: > 1500 fps for full-screen flush
- Practical max with LVGL render: limited by render cost
  (≈ 18 ms full-screen typical) ⇒ ≈ 50 fps full-screen, **easily 60+
  fps with partial dirty rects**

The panel + DMA + render pipeline can sustain 60 fps. The scheduler
delay is what holds us at 10.

## Where to spend optimisation effort

In rank order:

1. **Notify-driven wake (best fix; ~1–2 h work)** — replace the
   final `vTaskDelay` with `xTaskNotifyWait(timeout=next)`. The
   keypad task, USB CDC bridge, and any IPC-RX path that mutates UI
   state then `xTaskNotifyGive()`s the lvgl handle. Idle CPU stays
   ≈ 90 %, but a key press wakes lvgl_task within microseconds —
   input-to-screen drops from ≤ 100 ms to ≤ 16 ms (one render
   period).

2. **Lower the 100 ms cap** — quick win if (1) is too invasive.
   Drop the clamp from 100 ms to e.g. 33 ms (30 fps idle wake-up).
   Cost: ~3× more wake-ups during true idle, ~30 mA-h/year extra
   from Core 1's idle-hook WFI loss; trivial vs typing-time CPU.

3. **Don't touch the flush path** — already fast (< 10 ms for
   partial rects, < 7 ms for full screen). The strided per-row DMA
   wait is the only inefficiency; double-buffering the byte-swap
   would shave maybe 2 ms off a full-screen flush, irrelevant to
   the user-visible bottleneck.

4. **Don't touch render** — LVGL is doing what it's supposed to.
   Big dirty rects (e.g. 320×105 for the messages list) cost ~18 ms
   render which is fine for 30 fps.

## Recommended change

Adopt **notify-driven wake** in `lvgl_task`. Skeleton:

```c
TaskHandle_t s_lvgl_task_handle;

// In each event source (keypad, IME-commit, IPC-RX → UI update):
void lvgl_request_redraw(void) {
    if (s_lvgl_task_handle) xTaskNotifyGive(s_lvgl_task_handle);
}

// In lvgl_task body:
uint32_t next = lv_timer_handler();
... view_router_tick + mem monitor ...
if (next == LV_NO_TIMER_READY || next > 100u) next = 100u;
if (next < (uint32_t)LV_DEF_REFR_PERIOD)      next = LV_DEF_REFR_PERIOD;
ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(next));   // wakes early on notify
```

Keeps the upper clamp as a safety net (so we still wake up
periodically for animations + status bar tick), but cuts
input-to-screen latency by 6–10× during interactive use.

Tracked as a follow-up TODO; not blocking any current functionality.
