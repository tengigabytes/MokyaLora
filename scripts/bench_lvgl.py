"""LVGL per-view benchmark.

Walks the UI to each major view via KEYJ V2 inject, then samples the
SWD perf counters across a 4-second idle window plus a 2-second active
"poke" window (tap a no-op key to force occasional invalidations).
Outputs a markdown table with per-view fps, render p50/p99, dirty
pixels, widget count.

Usage:
    python scripts/bench_lvgl.py [--idle-seconds 4] [--out report.md]
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from mokya_swd import MokyaSwd  # type: ignore


KEY_FUNC, KEY_BACK, KEY_UP, KEY_DOWN, KEY_LEFT, KEY_RIGHT, KEY_OK = (
    0x06, 0x12, 0x1F, 0x20, 0x21, 0x22, 0x23)


# View IDs (from view_router.h)
VIEW_BOOT_HOME, VIEW_LAUNCHER = 0, 1
VIEW_MESSAGES, VIEW_NODES, VIEW_MY_NODE = 2, 6, 10
VIEW_SETTINGS, VIEW_TELEMETRY, VIEW_MAP = 11, 13, 14
VIEW_CHANNELS, VIEW_TOOLS = 16, 18
VIEW_HW_DIAG, VIEW_SYS_DIAG = 36, 37


# Launcher 4×3 grid (row, col) → view_id
LAUNCHER_GRID = [
    [(0, 0, VIEW_MESSAGES, "Messages"),
     (0, 1, VIEW_CHANNELS, "Channels"),
     (0, 2, VIEW_NODES,    "Nodes")],
    [(1, 0, VIEW_MAP,       "Map"),
     (1, 1, VIEW_TELEMETRY, "Telemetry"),
     (1, 2, VIEW_TOOLS,     "Tools")],
    [(2, 0, VIEW_SETTINGS,  "Settings"),
     (2, 1, VIEW_MY_NODE,   "MyNode")],
    [(3, 0, VIEW_HW_DIAG,   "HW Diag (menu)"),
     (3, 1, VIEW_SYS_DIAG,  "Sys Diag")],
]


def press(swd, buf_addr, key, settle=0.18):
    p = swd.read_u32(buf_addr + 4)
    s1, s2 = p % 32, (p + 1) % 32
    a1, a2 = buf_addr + 20 + s1 * 2, buf_addr + 20 + s2 * 2
    swd.write_u8_many([(a1, 0x80 | (key & 0x7F)), (a1 + 1, 0)])
    swd.write_u32(buf_addr + 4, p + 1)
    time.sleep(0.04)
    swd.write_u8_many([(a2, key & 0x7F), (a2 + 1, 0)])
    swd.write_u32(buf_addr + 4, p + 2)
    time.sleep(settle)


def open_launcher(swd, buf):
    """FUNC + UP×4 + LEFT×4 → cursor at (0,0)."""
    press(swd, buf, KEY_FUNC, settle=0.4)
    for _ in range(4): press(swd, buf, KEY_UP, settle=0.05)
    for _ in range(4): press(swd, buf, KEY_LEFT, settle=0.05)


def navigate_to(swd, buf, target_id, view_addr):
    """Get to BOOT_HOME via BACK, then FUNC + grid step + OK if not BOOT."""
    # Unwind to a known place
    for _ in range(3): press(swd, buf, KEY_BACK, settle=0.15)
    if target_id == VIEW_BOOT_HOME:
        if swd.read_u32(view_addr) != VIEW_BOOT_HOME:
            for _ in range(3): press(swd, buf, KEY_BACK, settle=0.2)
        return swd.read_u32(view_addr) == VIEW_BOOT_HOME
    if target_id == VIEW_LAUNCHER:
        press(swd, buf, KEY_FUNC, settle=0.4)
        return swd.read_u32(view_addr) == VIEW_LAUNCHER
    # Find the grid cell for this target
    cell = None
    for row in LAUNCHER_GRID:
        for r, c, vid, _name in row:
            if vid == target_id:
                cell = (r, c)
                break
        if cell: break
    if cell is None:
        return False
    open_launcher(swd, buf)
    for _ in range(cell[0]): press(swd, buf, KEY_DOWN, settle=0.06)
    for _ in range(cell[1]): press(swd, buf, KEY_RIGHT, settle=0.06)
    press(swd, buf, KEY_OK, settle=0.4)
    return swd.read_u32(view_addr) == target_id


def reset_perf(swd):
    for n in ("g_lvgl_iter_count", "g_lvgl_render_us_total",
              "g_lvgl_flush_us_total", "g_lvgl_tick_us_total",
              "g_lvgl_dirty_px_total", "g_lvgl_flush_count_total",
              "g_lvgl_max_render_us", "g_lvgl_max_flush_us",
              "g_lvgl_max_period_us", "g_lvgl_max_iter_total_us",
              "g_lvgl_spike_count", "g_lvgl_spike_max_render_us",
              "g_lvgl_spike_max_flushes", "g_lvgl_spike_max_px"):
        swd.write_u32(swd.symbol(n), 0)


def snap_perf(swd):
    return {n: swd.read_u32(swd.symbol(n))
            for n in ("g_lvgl_iter_count", "g_lvgl_render_us_total",
                      "g_lvgl_flush_us_total", "g_lvgl_tick_us_total",
                      "g_lvgl_dirty_px_total", "g_lvgl_flush_count_total",
                      "g_lvgl_max_render_us", "g_lvgl_max_flush_us",
                      "g_lvgl_max_period_us", "g_lvgl_max_iter_total_us",
                      "g_lvgl_spike_count", "g_lvgl_spike_max_render_us")}


def widget_count(swd):
    a_req = swd.symbol("g_lvgl_widget_count_request")
    a_done = swd.symbol("g_lvgl_widget_count_done")
    a_res = swd.symbol("g_lvgl_widget_count_result")
    cur = swd.read_u32(a_done)
    nxt = (cur + 1) & 0xFFFFFFFF
    swd.write_u32(a_req, nxt)
    deadline = time.time() + 1.0
    while time.time() < deadline:
        if swd.read_u32(a_done) == nxt:
            return swd.read_u32(a_res)
        time.sleep(0.02)
    return 0


def measure_view(swd, buf_addr, view_addr, target_id, name, idle_s, active_s):
    ok_nav = navigate_to(swd, buf_addr, target_id, view_addr)
    actual = swd.read_u32(view_addr)
    if not ok_nav:
        return {"name": name, "target": target_id, "actual": actual,
                "nav_ok": False}

    # Settle then measure idle
    time.sleep(0.5)
    wc = widget_count(swd)
    reset_perf(swd)
    time.sleep(idle_s)
    idle = snap_perf(swd)

    # Active: send a few harmless DOWN keys (most views consume DOWN as
    # cursor move; if not, harmless).
    reset_perf(swd)
    t_end = time.time() + active_s
    while time.time() < t_end:
        press(swd, buf_addr, KEY_DOWN, settle=0.03)
    active = snap_perf(swd)

    return {"name": name, "target": target_id, "actual": actual,
            "nav_ok": True, "widgets": wc,
            "idle": idle, "active": active,
            "idle_s": idle_s, "active_s": active_s}


def render_per_iter_ms(snap, secs):
    iters = snap["g_lvgl_iter_count"]
    if iters == 0: return ("n/a", "n/a", "n/a", "n/a")
    fps = iters / secs
    rmean = (snap["g_lvgl_render_us_total"] / iters) / 1000.0
    fmean = (snap["g_lvgl_flush_us_total"] / iters) / 1000.0
    rmax = snap["g_lvgl_max_render_us"] / 1000.0
    return (f"{fps:.1f}", f"{rmean:.1f}", f"{fmean:.1f}", f"{rmax:.1f}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--idle-seconds", type=float, default=4.0)
    ap.add_argument("--active-seconds", type=float, default=2.0)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    targets = [
        (VIEW_BOOT_HOME, "Boot Home"),
        (VIEW_LAUNCHER,  "Launcher (modal)"),
        (VIEW_MESSAGES,  "Messages list"),
        (VIEW_NODES,     "Nodes list"),
        (VIEW_MY_NODE,   "My Node"),
        (VIEW_SETTINGS,  "Settings tree"),
        (VIEW_CHANNELS,  "Channels"),
        (VIEW_TELEMETRY, "Telemetry"),
        (VIEW_TOOLS,     "Tools"),
        (VIEW_MAP,       "Map (D-1)"),
        (VIEW_HW_DIAG,   "HW Diag menu"),
        (VIEW_SYS_DIAG,  "Sys Diag"),
    ]

    print(f"=== LVGL benchmark (idle {args.idle_seconds}s + "
          f"active {args.active_seconds}s per view) ===\n")

    rows = []
    with MokyaSwd() as swd:
        buf  = swd.symbol("g_key_inject_buf")
        view = swd.symbol("s_view_router_active")
        if swd.read_u32(buf) != 0x4B45494A:
            print("KEYJ magic missing, abort")
            return 2
        for target, name in targets:
            print(f"  → {name} (id={target})...")
            r = measure_view(swd, buf, view, target, name,
                             args.idle_seconds, args.active_seconds)
            rows.append(r)
            if not r["nav_ok"]:
                print(f"    SKIP: nav landed on view {r['actual']}")
                continue
            i_fps, i_rm, i_fm, i_rmax = render_per_iter_ms(r["idle"], args.idle_seconds)
            a_fps, a_rm, a_fm, a_rmax = render_per_iter_ms(r["active"], args.active_seconds)
            print(f"    widgets={r['widgets']}")
            print(f"    idle:   {i_fps} fps  render mean {i_rm} ms / max {i_rmax} ms  flush {i_fm} ms")
            print(f"    active: {a_fps} fps  render mean {a_rm} ms / max {a_rmax} ms  flush {a_fm} ms")

    # ── Markdown report ────────────────────────────────────────────
    out_lines = []
    out_lines.append(f"# LVGL per-view benchmark (2026-05-07)\n")
    out_lines.append(f"Idle window: {args.idle_seconds}s. Active window: "
                     f"{args.active_seconds}s of continuous DOWN key inject.\n")
    out_lines.append("## Idle (no input — only built-in periodic refresh)\n")
    out_lines.append("| View | id | widgets | fps | render mean | render max | flush mean | dirty px/iter |")
    out_lines.append("|---|---:|---:|---:|---:|---:|---:|---:|")
    for r in rows:
        if not r["nav_ok"]: continue
        s = r["idle"]; iters = max(1, s["g_lvgl_iter_count"])
        fps = iters / args.idle_seconds
        rm  = (s["g_lvgl_render_us_total"] / iters) / 1000.0
        rmax = s["g_lvgl_max_render_us"] / 1000.0
        fm  = (s["g_lvgl_flush_us_total"] / iters) / 1000.0
        px  = s["g_lvgl_dirty_px_total"] / iters
        out_lines.append(f"| {r['name']} | {r['target']} | {r['widgets']} | "
                         f"{fps:.1f} | {rm:.1f} ms | {rmax:.1f} ms | "
                         f"{fm:.1f} ms | {px:.0f} |")
    out_lines.append("")
    out_lines.append("## Active (2s of continuous DOWN key inject)\n")
    out_lines.append("| View | id | fps | render mean | render max | spikes | spike max render |")
    out_lines.append("|---|---:|---:|---:|---:|---:|---:|")
    for r in rows:
        if not r["nav_ok"]: continue
        s = r["active"]; iters = max(1, s["g_lvgl_iter_count"])
        fps = iters / args.active_seconds
        rm  = (s["g_lvgl_render_us_total"] / iters) / 1000.0
        rmax = s["g_lvgl_max_render_us"] / 1000.0
        spk  = s["g_lvgl_spike_count"]
        smax = s["g_lvgl_spike_max_render_us"] / 1000.0
        out_lines.append(f"| {r['name']} | {r['target']} | {fps:.1f} | "
                         f"{rm:.1f} ms | {rmax:.1f} ms | {spk} | "
                         f"{smax:.1f} ms |")
    md = "\n".join(out_lines) + "\n"
    if args.out:
        Path(args.out).write_text(md, encoding="utf-8")
        print(f"\nReport written to {args.out}")
    else:
        print("\n" + md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
