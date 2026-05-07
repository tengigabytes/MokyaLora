"""Reset + sample lvgl spike counters across a discrete workload.

Usage:
    python scripts/probe_spikes.py --label "DM storm"
    # then run the workload externally; press Enter when done
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from mokya_swd import MokyaSwd  # type: ignore


COUNTERS = [
    "g_lvgl_spike_count",
    "g_lvgl_spike_max_render_us",
    "g_lvgl_spike_max_flushes",
    "g_lvgl_spike_max_px",
    "g_lvgl_iter_count",
    "g_lvgl_render_us_total",
    "g_lvgl_max_render_us",
    "g_lvgl_max_period_us",
]


def snap(swd):
    return {n: swd.read_u32(swd.symbol(n)) for n in COUNTERS}


def reset_spikes(swd):
    for n in ("g_lvgl_spike_count", "g_lvgl_spike_max_render_us",
              "g_lvgl_spike_max_flushes", "g_lvgl_spike_max_px",
              "g_lvgl_max_render_us", "g_lvgl_max_period_us"):
        swd.write_u32(swd.symbol(n), 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="window")
    ap.add_argument("--seconds", type=float, default=0,
                    help="if >0, snap; sleep; report. else snap-only.")
    args = ap.parse_args()

    print(f"=== spike probe: {args.label} ===")
    with MokyaSwd() as swd:
        if args.seconds > 0:
            import time
            reset_spikes(swd)
            a = snap(swd)
            time.sleep(args.seconds)
            b = snap(swd)
            iters = b["g_lvgl_iter_count"] - a["g_lvgl_iter_count"]
            print(f"  iterations    : {iters}  ({iters/args.seconds:.1f} fps)")
            print(f"  spikes        : {b['g_lvgl_spike_count']} "
                  f"({100*b['g_lvgl_spike_count']/iters if iters else 0:.1f} % of iters)")
            if b["g_lvgl_spike_count"] > 0:
                px = b["g_lvgl_spike_max_px"]
                print(f"  worst spike   : {b['g_lvgl_spike_max_render_us']/1000:.1f} ms render, "
                      f"{b['g_lvgl_spike_max_flushes']} flushes, "
                      f"{px} px ({100*px/(240*320):.1f} % of screen)")
            print(f"  worst period  : {b['g_lvgl_max_period_us']/1000:.1f} ms "
                  f"({1000.0/(b['g_lvgl_max_period_us']/1000.0+0.001):.1f} fps min)")
        else:
            b = snap(swd)
            for n in COUNTERS:
                print(f"  {n} = {b[n]}")


if __name__ == "__main__":
    sys.exit(main())
