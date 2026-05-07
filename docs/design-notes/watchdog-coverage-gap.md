# Watchdog coverage gap — Core 1 task-level hangs unprotected

> **STATUS 2026-05-07: CLOSED.** W-1 implementation landed — `wd_task`
> now watches per-task heartbeats for `bridge`, `lvgl`, `ime`, `kpscan`
> in addition to `c0_heartbeat`. Each freeze path is regression-tested
> by `scripts/test_l1_watchdog_chain_per_task.py` (28/28 PASS on real
> hardware). The gap described below is preserved for archaeology.

Surfaced 2026-05-07 while completing the production safety-net test
matrix. The current `wd_task` design covers only two of the four
realistic hang scenarios.

## Current wd_task design

`firmware/core1/src/power/watchdog_task.c` runs on Core 1 every
`WD_TICK_MS` (200 ms). On each tick it:

1. Reads `g_ipc_shared.c0_heartbeat`.
2. If unchanged for `WD_SILENT_LIMIT_TICKS` (20 = 4 s) AND
   `g_ipc_shared.wd_pause` is zero, snapshot `cause=WD_SILENT` into
   the postmortem c1 slot, then STOP kicking the HW watchdog.
3. Otherwise call `watchdog_update()` to kick HW WD (3 s timeout).

## Coverage matrix

| Failure scenario | wd_task detects? | HW WD fires? | Auto-recovery? |
|------------------|:---:|:---:|:---:|
| Core 0 task hang / scheduler dead-end / fault during long op | ✅ via c0_heartbeat stall | ✅ | ✅ within 7 s |
| Core 0 fault (handler runs) | ✅ via fault path → SYSRESETREQ | (skipped — direct reset) | ✅ within ~ms |
| Core 1 `wd_task` itself hangs | (implicit — no kicks) | ✅ | ✅ within 3 s |
| **Core 1 sub-task hangs (bridge / lvgl / ime / charger / gps / sensor)** | **❌** | **❌** | **❌** |

## Why the gap matters

If any single Core 1 task other than `wd_task` deadlocks (mutex
inversion, infinite loop, indefinite blocking I/O), the device
appears alive to the HW watchdog because `wd_task` keeps polling
Core 0 and kicking — but from a user's perspective the system is
non-functional:

- `bridge_task` hang → USB CDC / Meshtastic CLI dead, IPC to Core 0
  stops draining
- `lvgl_task` hang → UI frozen
- `ime_task` hang → keyboard input no-op
- `gps_task` hang → GPS state stale
- `charger_task` hang → battery / charging monitoring stale
- `sensor_task` hang → IMU / mag / baro stale

The user has to physically pull the battery / unplug USB to recover.

## Empirical confirmation

Halt Core 1 only via JLink (`-device RP2350_M33_1 ... h`) and observe:
- HW WD does NOT fire (`pause_on_debug=true` masks the test).
- Core 0 USB CDC stays alive, `meshtastic --info` succeeds.
- After resume Core 1, no reset occurred.

The `pause_on_debug` masking is a debug-only behaviour, but the
underlying logic is the same: when `wd_task` keeps running and
kicking, the HW WD never fires regardless of which task is
actually wedged.

The gap is therefore real for production-level "real" task hangs
that are NOT debug-pauses (deadlock, infinite loop, semaphore
inversion).

## Existing per-task liveness counters

These are SWD-readable monotonic counters that already track
per-task liveness, but `wd_task` does not consume them:

| Counter | Task | Cadence |
|---------|------|---------|
| `g_kp_scan_tick` | `keypad_scan_task` | ~210 Hz |
| `g_lvgl_iter_count` | `lvgl_task` | 30–60 Hz (cap = 16 ms) |
| `g_dm_persist_saves` | (proxy via flush timer) | ~ on demand |

Repurposing these or adding new ones is the natural fix.

## Proposed fix path (TODO **W-1**)

Wire each critical Core 1 task to a per-task heartbeat counter, then
have `wd_task` check ALL of them in addition to `c0_heartbeat`. If
ANY counter has not advanced for `WD_SILENT_LIMIT_TICKS`, capture +
stop kicking.

Sketch:

```c
// In each critical task's main loop:
static volatile uint32_t g_bridge_heartbeat;
static volatile uint32_t g_lvgl_heartbeat;
static volatile uint32_t g_ime_heartbeat;
static volatile uint32_t g_kpscan_heartbeat;  // alias for g_kp_scan_tick
// ...

// In wd_task:
struct {
    const char *name;
    volatile uint32_t *hb;
    uint32_t last_seen;
    uint32_t silent_ticks;
} watched[] = {
    { "c0",     &g_ipc_shared.c0_heartbeat, 0, 0 },
    { "bridge", &g_bridge_heartbeat,        0, 0 },
    { "lvgl",   &g_lvgl_heartbeat,          0, 0 },
    { "ime",    &g_ime_heartbeat,           0, 0 },
    { "kpscan", &g_kp_scan_tick,            0, 0 },
};

for (size_t i = 0; i < ARRAY_SIZE(watched); i++) {
    uint32_t cur = __atomic_load_n(watched[i].hb, __ATOMIC_RELAXED);
    if (cur != watched[i].last_seen) {
        watched[i].last_seen = cur;
        watched[i].silent_ticks = 0;
    } else if (++watched[i].silent_ticks >= WD_SILENT_LIMIT_TICKS) {
        // Capture cause=WD_SILENT, name = watched[i].name
        // Stop kicking → HW WD reset
    }
}
```

Adds ~80 B BSS (5 watched entries × ~16 B), one extra atomic load
per task per tick. Cost: negligible. Detection time: same 4 s.

The `mokya_postmortem_t.task_name` field already exists for
exactly this purpose — fill it with `watched[i].name` so the
post-reboot RTT log identifies WHICH task stalled.

## Next-session priority

This is **HIGH** for production but **MEDIUM** for current bench
testing. Proposed sequencing:

1. Decide which tasks are "critical" (probably bridge / lvgl / ime).
2. Add a `xxx_heartbeat()` macro / inline that each task calls once
   per loop iter.
3. Extend `wd_task` to watch the array.
4. Add a SWD-pokeable freeze hook per task (mirroring
   `g_mokya_wd_test_freeze_heartbeat` for Core 0 idle hook) so each
   path can be regression-tested.

Estimated 3–4 hours total including tests.
