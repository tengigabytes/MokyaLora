"""Sample lvgl_task SWD counters before / after a fixed window and
print exact fps + per-stage breakdown.

Avoids the RTT 1 KB up-buffer drop hazard that makes 45+ fps look
like 9 fps in event-stream traces.

Usage:
    python scripts/probe_fps.py [--seconds N] [--label TAG]
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from mokya_swd import MokyaSwd  # type: ignore


COUNTERS = [
    "g_lvgl_iter_count",
    "g_lvgl_render_us_total",
    "g_lvgl_flush_us_total",
    "g_lvgl_tick_us_total",
    "g_lvgl_dirty_px_total",
    "g_lvgl_flush_count_total",
    "g_lvgl_max_render_us",
    "g_lvgl_max_flush_us",
    "g_lvgl_max_period_us",
    "g_lvgl_max_iter_total_us",
]


def snap(swd):
    return {n: swd.read_u32(swd.symbol(n)) for n in COUNTERS}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=5.0)
    ap.add_argument("--label", default="window")
    args = ap.parse_args()

    print(f"=== fps probe ({args.label}, {args.seconds}s window) ===")
    with MokyaSwd() as swd:
        # Reset max counters by writing 0 (so each window is independent).
        for n in ("g_lvgl_max_render_us", "g_lvgl_max_flush_us",
                  "g_lvgl_max_period_us", "g_lvgl_max_iter_total_us"):
            swd.write_u32(swd.symbol(n), 0)

        a = snap(swd)
        time.sleep(args.seconds)
        b = snap(swd)

    iters       = b["g_lvgl_iter_count"] - a["g_lvgl_iter_count"]
    render_us   = b["g_lvgl_render_us_total"] - a["g_lvgl_render_us_total"]
    flush_us    = b["g_lvgl_flush_us_total"] - a["g_lvgl_flush_us_total"]
    tick_us     = b["g_lvgl_tick_us_total"] - a["g_lvgl_tick_us_total"]
    dirty_px    = b["g_lvgl_dirty_px_total"] - a["g_lvgl_dirty_px_total"]
    flush_count = b["g_lvgl_flush_count_total"] - a["g_lvgl_flush_count_total"]

    if iters == 0:
        print("  no iterations observed — Core 1 wedged?")
        return 1

    fps        = iters / args.seconds
    period_ms  = 1000.0 * args.seconds / iters
    busy_us    = render_us + flush_us + tick_us
    busy_pct   = 100.0 * busy_us / (args.seconds * 1e6)
    px_per_iter = dirty_px / iters
    flush_per_iter = flush_count / iters
    render_per_iter_ms = (render_us / iters) / 1000.0
    flush_per_iter_ms  = (flush_us  / iters) / 1000.0
    tick_per_iter_ms   = (tick_us   / iters) / 1000.0

    print(f"  iterations    : {iters}")
    print(f"  effective fps : {fps:.1f}  (mean period {period_ms:.2f} ms)")
    print(f"  CPU busy      : {busy_pct:.1f} %")
    print(f"  per iter      : render {render_per_iter_ms:.2f} ms / "
          f"flush {flush_per_iter_ms:.2f} ms / tick {tick_per_iter_ms:.2f} ms")
    print(f"  flushes/iter  : {flush_per_iter:.2f}  "
          f"(mean dirty {px_per_iter:.0f} px = {px_per_iter*2:.0f} B)")
    print(f"  worst single  : render {b['g_lvgl_max_render_us']/1000:.1f} ms / "
          f"flush {b['g_lvgl_max_flush_us']/1000:.1f} ms / "
          f"iter {b['g_lvgl_max_iter_total_us']/1000:.1f} ms / "
          f"period {b['g_lvgl_max_period_us']/1000:.1f} ms")
    print(f"  worst fps     : {1000.0 / (b['g_lvgl_max_period_us']/1000.0 + 0.001):.1f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
