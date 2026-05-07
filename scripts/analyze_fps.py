"""Parse RTT trace from lvgl_glue.c iteration markers and compute fps
+ per-stage timing breakdown.

Each LVGL iteration emits:
    iter_start
    flush_start,w=W,h=H    (zero or more dirty rects)
    flush_done
    timer_done             (lv_timer_handler returned)
    tick_done              (view_router_tick returned)

Frame = one iter_start → tick_done window. Frame period = next
iter_start − this iter_start.

Usage:
    python scripts/analyze_fps.py /tmp/rtt_typing.log
"""
import sys
from statistics import mean, median


def parse(path):
    """Returns list of dicts: {iter_us, render_us, flush_us, tick_us, total_us, dirty_px, n_flushes}."""
    frames = []
    cur = None
    flush_start = None
    flush_total_us = 0
    flush_pixels = 0
    n_flushes = 0
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            parts = line.strip().split(",")
            if len(parts) < 3: continue
            try:
                ts = int(parts[0])
            except ValueError:
                continue
            tag = parts[1] + "," + parts[2]
            if tag == "lvgl,iter_start":
                if cur is not None and "tick_done_us" in cur:
                    cur["next_iter_us"] = ts
                    frames.append(cur)
                cur = {"iter_us": ts, "render_us": 0, "flush_us": 0,
                       "tick_us": 0, "dirty_px": 0, "n_flushes": 0}
                flush_total_us = 0
                flush_pixels = 0
                n_flushes = 0
                flush_start = None
            elif tag == "lvgl,flush_start" and cur is not None:
                flush_start = ts
                # parse w,h
                w = h = 0
                for token in parts[3:]:
                    kv = token.split("=")
                    if len(kv) == 2:
                        if kv[0] == "w": w = int(kv[1])
                        elif kv[0] == "h": h = int(kv[1])
                flush_pixels += w * h
                n_flushes += 1
            elif tag == "lvgl,flush_done" and cur is not None and flush_start is not None:
                flush_total_us += ts - flush_start
                flush_start = None
            elif tag == "lvgl,timer_done" and cur is not None:
                cur["timer_done_us"] = ts
                cur["flush_us"] = flush_total_us
                cur["dirty_px"] = flush_pixels
                cur["n_flushes"] = n_flushes
                cur["render_us"] = (ts - cur["iter_us"]) - flush_total_us
            elif tag == "lvgl,tick_done" and cur is not None:
                cur["tick_done_us"] = ts
                if "timer_done_us" in cur:
                    cur["tick_us"] = ts - cur["timer_done_us"]
    return frames


def pct(xs, p):
    if not xs: return 0
    xs2 = sorted(xs)
    k = int(len(xs2) * p / 100)
    return xs2[min(k, len(xs2)-1)]


def main():
    if len(sys.argv) != 2:
        print(__doc__); sys.exit(2)
    frames = parse(sys.argv[1])
    if len(frames) < 2:
        print(f"only {len(frames)} frames parsed"); sys.exit(1)

    # Frame periods (only between consecutive iter_starts)
    periods = []
    for i in range(len(frames) - 1):
        periods.append(frames[i+1]["iter_us"] - frames[i]["iter_us"])
    render_us = [f["render_us"] for f in frames]
    flush_us  = [f["flush_us"] for f in frames]
    tick_us   = [f["tick_us"] for f in frames]
    dirty_px  = [f["dirty_px"] for f in frames]
    n_flush   = [f["n_flushes"] for f in frames]

    cpu_busy_us = [r + fl + t for r, fl, t in zip(render_us, flush_us, tick_us)]
    busy_pct    = [100 * b / p if p else 0 for b, p in zip(cpu_busy_us, periods)]

    def row(label, xs):
        if not xs: return
        print(f"  {label:<20} mean={mean(xs):>8.1f}  p50={median(xs):>8.0f}  "
              f"p90={pct(xs,90):>8.0f}  max={max(xs):>8.0f}")

    print(f"=== Parsed {len(frames)} frames ({len(periods)} intervals) ===")
    print(f"  effective fps  = {1e6/mean(periods):.1f} (mean period {mean(periods)/1000:.2f} ms)")
    print(f"  worst frame    = {max(periods)/1000:.1f} ms ({1e6/max(periods):.2f} fps)")
    print()
    print("  metric               mean      p50       p90       max")
    row("frame period (us)",  periods)
    row("render (us)",        render_us)
    row("flush (us)",         flush_us)
    row("view_tick (us)",     tick_us)
    row("CPU busy (us)",      cpu_busy_us)
    row("CPU busy %",         busy_pct)
    row("flushes/frame",      n_flush)
    row("dirty px/frame",     dirty_px)

    # Top-10 worst frames
    print("\n  Worst 10 frames by period:")
    pairs = sorted(zip(periods, frames[:-1]), key=lambda x: -x[0])
    print(f"  {'period_ms':>10} {'render_ms':>10} {'flush_ms':>10} "
          f"{'n_flush':>8} {'dirty_px':>10}")
    for p, f in pairs[:10]:
        print(f"  {p/1000:>10.1f} {f['render_us']/1000:>10.1f} "
              f"{f['flush_us']/1000:>10.1f} {f['n_flushes']:>8} "
              f"{f['dirty_px']:>10}")


if __name__ == "__main__":
    main()
