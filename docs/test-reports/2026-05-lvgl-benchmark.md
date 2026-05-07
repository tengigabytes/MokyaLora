# LVGL per-view benchmark (2026-05-07)

Build: `4b2ca69` (post F-1a vTaskDelay 16 ms cap, post F-2 spike triage).
Capture: `scripts/bench_lvgl.py` walks each view via KEYJ V2 SWD inject;
4 s IDLE window (no input, only the periodic refresh + status_bar tick)
+ 2 s ACTIVE window (continuous DOWN key inject @ ~30 Hz). Counters
read from the perf accumulators in `lvgl_glue.c`.

Widget count = recursive walk of `lv_screen_active()` subtree at the
moment of measurement (status bar + hint bar + active panel + cached
panel siblings parented under `s_screen`).

Render mean / max excludes flush time (already separated). Flush is
DMA + per-row blocking wait inside `display_flush_rect_strided`.

Idle window: 4.0s. Active window: 2.0s of continuous DOWN key inject.

## Idle (no input — only built-in periodic refresh)

| View | id | widgets | fps | render mean | render max | flush mean | dirty px/iter |
|---|---:|---:|---:|---:|---:|---:|---:|
| Boot Home | 0 | 28 | 40.8 | 9.0 ms | 38.2 ms | 0.7 ms | 2510 |
| Launcher (modal) | 1 | 36 | 42.8 | 6.5 ms | 16.0 ms | 0.5 ms | 858 |
| Messages list | 2 | 26 | 38.8 | 8.9 ms | 21.3 ms | 0.4 ms | 902 |
| Nodes list | 6 | 26 | 39.2 | 8.3 ms | 20.1 ms | 0.3 ms | 924 |
| My Node | 10 | 19 | 39.5 | 8.2 ms | 19.4 ms | 0.3 ms | 920 |
| Settings tree | 11 | 30 | 41.0 | 7.9 ms | 20.4 ms | 0.2 ms | 876 |
| Channels | 16 | 26 | 39.0 | 8.7 ms | 20.3 ms | 0.4 ms | 924 |
| Telemetry | 13 | 32 | 36.8 | 9.4 ms | 37.0 ms | 0.9 ms | 2809 |
| Tools | 18 | 29 | 39.2 | 8.3 ms | 20.0 ms | 0.3 ms | 921 |
| Map (D-1) | 14 | 56 | 38.2 | 8.9 ms | 26.7 ms | 0.4 ms | 1335 |
| HW Diag menu | 36 | 49 | 42.8 | 6.6 ms | 16.4 ms | 0.5 ms | 858 |
| Sys Diag | 37 | 31 | 43.0 | 6.7 ms | 16.4 ms | 0.5 ms | 853 |

## Active (2s of continuous DOWN key inject)

| View | id | fps | render mean | render max | spikes | spike max render |
|---|---:|---:|---:|---:|---:|---:|
| Boot Home | 0 | 38.5 | 9.2 ms | 41.4 ms | 2 | 41.4 ms |
| Launcher (modal) | 1 | 41.0 | 7.9 ms | 84.5 ms | 1 | 84.5 ms |
| Messages list | 2 | 32.0 | 12.8 ms | 56.1 ms | 6 | 56.1 ms |
| Nodes list | 6 | 11.5 | 43.0 ms | 56.0 ms | 22 | 56.0 ms |
| My Node | 10 | 39.5 | 8.2 ms | 20.7 ms | 0 | 0.0 ms |
| Settings tree | 11 | 22.0 | 20.5 ms | 51.7 ms | 16 | 51.7 ms |
| Channels | 16 | 31.5 | 12.6 ms | 50.8 ms | 7 | 50.8 ms |
| Telemetry | 13 | 37.5 | 9.4 ms | 46.9 ms | 2 | 46.9 ms |
| Tools | 18 | 28.5 | 14.4 ms | 55.0 ms | 9 | 55.0 ms |
| Map (D-1) | 14 | 38.5 | 9.1 ms | 25.0 ms | 0 | 0.0 ms |
| HW Diag menu | 36 | 43.0 | 7.5 ms | 30.7 ms | 1 | 30.7 ms |
| Sys Diag | 37 | 43.0 | 7.1 ms | 31.4 ms | 1 | 31.4 ms |

## Analysis

### Idle is uniformly fast

All 12 views run **36–43 fps idle**, render mean **6.5–9.4 ms**.
The floor is ~7 ms = status bar refresh (clock label + battery icon
+ time decoration) on top of the per-iter ~1 ms LVGL+ FreeRTOS
overhead.  No view has chronic idle slowdown.

The "best idle" views (Sys Diag 43.0 / HW Diag 42.8 / Launcher 42.8)
share two traits: small dirty rect per refresh (~860 px) and
modal-style layouts where most widgets are static once mounted.

The "worst idle" view (Telemetry 36.8 fps) carries the largest dirty
area per iter (2 809 px = ~17 rows of status-bar updates). Boot Home
is similar (2 510 px). These views have multiple time-varying labels
(GPS, battery voltage, network metrics, channel-utilization) that
all invalidate together each refresh tick.

### Active workload exposes list-scroll cost

Continuous DOWN key inject @ ~30 Hz divides the views sharply:

| Behaviour class | Views | Active fps |
|---|---|---|
| **No DOWN reaction** | Map, My Node | 38–40 fps (= idle baseline) |
| Modal grid (cell focus repaint, ~2 cells × small label) | Launcher, HW Diag, Sys Diag | 41–43 fps |
| Light list (couple of rows) | Boot Home, Telemetry | 37–39 fps |
| **Mid list scroll** | Messages, Channels | 31–32 fps |
| **Heavy list scroll** | Tools, Settings | 22–29 fps |
| **🔥 Worst** | **Nodes** | **11.5 fps** |

**Nodes list is the standout outlier**: render mean **43 ms** (the
*active* render time — every cursor move triggers a near-full-area
re-render), 22 spikes in 2 s. The DUT has 59 nodes in nodedb; the
Nodes view's list widget likely re-paints the whole list area on
each cursor move instead of just the focus indicator.

### Spikes are concentrated in list-scroll views

Total 67 spikes across 2 s × 12 views = ~24 s of activity:

| View | Spikes / 2 s | Spike max |
|---|---:|---:|
| Nodes | **22** | 56 ms |
| Settings | 16 | 52 ms |
| Tools | 9 | 55 ms |
| Channels | 7 | 51 ms |
| Messages | 6 | 56 ms |
| Launcher | 1 | **84 ms** (one-shot view-transition cost) |
| Telemetry | 2 | 47 ms |
| Boot Home | 2 | 41 ms |
| HW Diag | 1 | 31 ms |
| Sys Diag | 1 | 31 ms |
| Map / My Node | 0 | — |

Excluding Launcher (which is the F-2 view-transition spike), spikes
correlate strongly with **list-style views with >25 widgets**.

### Widget count vs render — weak correlation

| Widgets | Idle render mean | Active render mean |
|---|---|---|
| 19 (My Node) | 8.2 ms | 8.2 ms |
| 26 (Messages, Nodes, Channels) | 8.3–8.9 ms | 12.8 / **43** / 12.6 ms |
| 30 (Settings) | 7.9 ms | 20.5 ms |
| 36 (Launcher) | 6.5 ms | 7.9 ms |
| 49 (HW Diag) | 6.6 ms | 7.5 ms |
| 56 (Map) | 8.9 ms | 9.1 ms |

**Widget count is not the dominant factor.** Map has 2× the widgets
of Nodes but renders 5× faster on the active workload. The variance
is driven by **how much area a single key event invalidates**:
- Map / Sys Diag / HW Diag: focus-cell paint only (~860 px)
- Nodes / Settings: full visible list area on each scroll (estimate
  ~30 000 px = 320×~100, the whole list region)

### Implications for optimisation

The fps benchmark cleanly identifies the next-best-ROI work:

1. **Nodes list scroll**: 11.5 → ~30 fps achievable if scroll only
   invalidates two rows (old focus + new focus) instead of the
   whole visible list area. Estimated 1–2 h investigation in
   `nodes_view.c`.
2. **Settings tree scroll**: same fix pattern, 22 → 35+ fps.
3. **Tools / Channels / Messages**: same pattern, all sit at
   28–32 fps, would jump to ~38 fps with row-only invalidate.

These three changes share a common root cause and likely have a
common fix (per-row invalidate in the list widget). Combined ROI:
turn the worst active fps from 11 → 30+ across all heavy lists.

The view-transition spike (Launcher 84 ms one-shot) was already
investigated in F-2 — accepted as the cost of widget caching.

The idle floor (~7 ms render) is dominated by status bar refresh.
Removing the time label re-render when the minute hasn't changed
would shave ~2 ms idle. Marginal.

### Recommended next work (added to TODO)

| ID | Action | View | ROI |
|---|---|---|---|
| F-3 | Per-row invalidate on list scroll | nodes_view.c | 11 → 30+ fps active |
| F-4 | Same pattern: settings_tree | settings_app_view | 22 → 35+ fps |
| F-5 | Same pattern: tools/channels/messages | tools_view, channels_view, messages_view | 28–32 → 38 fps |
| F-6 | Status bar minute-change short-circuit | status_bar.c | -2 ms idle |

---

## 2026-05-07 update — Phase 1 + 2 results

After implementing F-3 through F-7 (commits `0dfe39a` / `e6ee733` /
`8d65764`):

### Active fps comparison — all list views meet ≥ 30 fps target except Nodes

| View | Before | After F-3..F-7 | Δ |
|------|---:|---:|---:|
| Boot Home | 38.5 | 38.0 | -0.5 (noise) |
| Launcher | 41.0 | 41.0 | flat |
| **Messages** | **32.0** | **37.0** | **+5.0** |
| **Nodes** | **11.5** | **16.0** | **+4.5** (still scroll-bound, see below) |
| My Node | 40.0 | 40.0 | flat |
| **Settings** | **22.0** | **29.0** | **+7.0** |
| **Channels** | **31.5** | **36.5** | **+5.0** |
| Telemetry | 37.5 | 37.5 | flat |
| **Tools** | **28.5** | **37.5** | **+9.0** |
| Map | 39.0 | 39.0 | flat |
| HW Diag | 43.0 | 42.0 | -1.0 (noise) |
| Sys Diag | 43.5 | 44.0 | +0.5 |

### Spike-count reduction

| View | Spikes/2s before | Spikes/2s after |
|------|---:|---:|
| Tools | 9 | **0** |
| Channels | 7 | **0** |
| Messages | 6 | **0** |
| Settings | 16 | 5 |
| Nodes | 22 | 18 |

Tools / Channels / Messages: spikes eliminated entirely because their
list fits on a single screen — focus-only repaint is the only path
on cursor move. Settings cuts 70 % of spikes via the fast path.

Nodes still has 18 spikes per 2 s under stress because the 59-node
list crosses the scroll boundary on ~88 % of keypresses at 30 Hz —
that triggers full re-render (every visible row shows a different
node, fundamental scroll cost). Real human input rate (≤ 10 Hz)
would never hit this stress profile; per-keystroke fps follows the
input rate.

### Why the unchanged views are unchanged

Boot Home, My Node, Telemetry, Map don't bind DOWN to a list cursor —
DOWN does nothing observable. So F-3..F-5 don't apply. F-6 / F-7
status_bar / hint_bar guards apply but the savings sit at the noise
floor (0.2–0.5 fps).

### Bottom line

- **5 of 12 views improved (5–9 fps each)**, all the list-style ones
- **0 spikes** in 3 of those 5 (Tools / Channels / Messages)
- **Settings spikes -70 %**
- **No view regressed** beyond noise floor (≤ 1 fps)
- Visual style **completely unchanged**
- Total firmware delta: 7 files, ~200 lines

### Remaining bottlenecks (if pushing further)

| What | Why slow | Fix complexity | Side-effect |
|------|---|---|---|
| Nodes scroll @ 30 Hz | List > visible window; every keypress repaints all 8 rows because all show different nodes. Fundamental scroll cost. | Hard: page-jump UX or pre-rendered FB cache | UX change or memory cost |
| All views' idle render ~7–9 ms | Status bar + hint bar refresh fixed cost; rest is LVGL refresh tick walking the cached widget tree | Medium: refresh-skip on clean tree | Functional risk |
| View-transition spike (~47 ms one-shot) | Full screen redraws on view swap (panel set_parent + chrome reset). One-shot only, per user-initiated nav | Hard: PSRAM FB-snapshot cache (~6 h, 600 KB PSRAM) | Memory + complex invalidation tracking |

These are diminishing-return items. Phase 1 + 2 captured the high-ROI
wins under the no-style constraint; further work needs measurement-
driven targeting.
