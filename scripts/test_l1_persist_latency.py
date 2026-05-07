"""LFS persist-latency stats (M-6).

Triggers N saves of each persist module (dm/lru/notif) and reads the
SWD-exposed aggregate latency stats (last/min/max/sum + count) to
compute per-module mean / min / max / max-mean ratio.

Latency probes were added in firmware as plain min/max/sum-64
accumulators (no per-save ring) because the .bss budget over the MSP
guard region is < 600 B and a 64×u32 ring per module would not fit.
Aggregates are live-updated inside the save path; this script reads
them at start and end to compute the per-window mean.

Usage:
    python scripts/test_l1_persist_latency.py [--rounds N]

Pass criteria (informational, not gating):
  - dm_persist  mean < 50 ms, max < 200 ms
  - lru_persist mean < 50 ms, max < 200 ms
  - notif_persist mean < 50 ms, max < 200 ms
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from mokya_swd import MokyaSwd  # type: ignore


def read_stats(swd, prefix):
    """Returns (count, last_us, min_us, max_us, sum_64)."""
    saves    = swd.read_u32(swd.symbol(f"g_{prefix}_persist_saves"))
    last_us  = swd.read_u32(swd.symbol(f"g_{prefix}_persist_save_us_last"))
    min_us   = swd.read_u32(swd.symbol(f"g_{prefix}_persist_save_us_min"))
    max_us   = swd.read_u32(swd.symbol(f"g_{prefix}_persist_save_us_max"))
    sum_lo   = swd.read_u32(swd.symbol(f"g_{prefix}_persist_save_us_sum_lo"))
    sum_hi   = swd.read_u32(swd.symbol(f"g_{prefix}_persist_save_us_sum_hi"))
    sum_64   = (sum_hi << 32) | sum_lo
    return saves, last_us, min_us, max_us, sum_64


def trigger_dm_save(swd, peer_id, text):
    """Inject outbound DM (dirties dm_store) then bump the flush trigger."""
    text_b = text.encode("utf-8")
    addr_text = swd.symbol("g_dm_persist_last_text")
    addr_text_len = swd.symbol("g_dm_inject_outbound_text_len")
    addr_peer = swd.symbol("g_dm_inject_outbound_peer")
    addr_pkt_id = swd.symbol("g_dm_inject_outbound_packet_id")
    addr_req = swd.symbol("g_dm_inject_outbound_request")
    addr_done = swd.symbol("g_dm_inject_outbound_done")

    swd.write_u8_many([(addr_text + i, b) for i, b in enumerate(text_b)])
    swd.write_u32(addr_peer, peer_id)
    swd.write_u32(addr_pkt_id, 0xCAFE0000 | (peer_id & 0xFFFF))
    # Set length first, then bump request (last)
    swd.write_u8_many([(addr_text_len, len(text_b) & 0xFF),
                       (addr_text_len + 1, (len(text_b) >> 8) & 0xFF)])
    cur = swd.read_u32(addr_done)
    nxt = (cur + 1) & 0xFFFFFFFF
    swd.write_u32(addr_req, nxt)
    deadline = time.time() + 2.0
    while time.time() < deadline:
        if swd.read_u32(addr_done) == nxt:
            return True
        time.sleep(0.02)
    return False


def trigger_dm_flush(swd):
    """Synchronous dm_persist flush (writes all dirty peers to LFS)."""
    addr_req = swd.symbol("g_dm_persist_flush_request")
    addr_done = swd.symbol("g_dm_persist_flush_done")
    cur = swd.read_u32(addr_done)
    nxt = (cur + 1) & 0xFFFFFFFF
    swd.write_u32(addr_req, nxt)
    deadline = time.time() + 5.0
    while time.time() < deadline:
        if swd.read_u32(addr_done) == nxt:
            return True
        time.sleep(0.02)
    return False


def trigger_lru_save(swd):
    """Force LRU save (skips IME-task dirty gate via the test trigger)."""
    addr_req = swd.symbol("g_lru_persist_save_request")
    addr_done = swd.symbol("g_lru_persist_save_done")
    cur = swd.read_u32(addr_done)
    nxt = (cur + 1) & 0xFFFFFFFF
    swd.write_u32(addr_req, nxt)
    deadline = time.time() + 5.0
    while time.time() < deadline:
        if swd.read_u32(addr_done) == nxt:
            return True
        time.sleep(0.02)
    return False


def trigger_notif_save(swd):
    """Force notif save: bump SWD op DIRTY_PULSE (op=2) → s_dirty=true,
    then bump persist flush request which calls
    notification_settings_consume_dirty() → returns true → write."""
    NOTIF_OP_DIRTY_PULSE = 2
    a_op   = swd.symbol("g_notif_swd_op")
    a_req  = swd.symbol("g_notif_swd_request")
    a_done = swd.symbol("g_notif_swd_done")
    swd.write_u8_many([(a_op, NOTIF_OP_DIRTY_PULSE)])
    cur = swd.read_mem(a_done, 1)[0]
    nxt = (cur + 1) & 0xFF
    swd.write_u8_many([(a_req, nxt)])
    deadline = time.time() + 2.0
    while time.time() < deadline:
        if swd.read_mem(a_done, 1)[0] == nxt:
            break
        time.sleep(0.02)
    else:
        return False
    # Now bump flush
    addr_freq = swd.symbol("g_notif_persist_flush_request")
    addr_fdone = swd.symbol("g_notif_persist_flush_done")
    cur32 = swd.read_u32(addr_fdone)
    nxt32 = (cur32 + 1) & 0xFFFFFFFF
    swd.write_u32(addr_freq, nxt32)
    deadline = time.time() + 5.0
    while time.time() < deadline:
        if swd.read_u32(addr_fdone) == nxt32:
            return True
        time.sleep(0.02)
    return False


def report(label, n, end, start):
    """Print per-module stats. start/end are (count,last,min,max,sum64)."""
    saved = end[0] - start[0]
    if saved == 0:
        print(f"  [{label:<6}] no saves observed in window")
        return
    window_sum = end[4] - start[4]
    mean_us = window_sum // saved if saved else 0
    print(f"  [{label:<6}] saves={saved} (asked={n})  "
          f"min={end[2]:>7} us  mean={mean_us:>7} us  "
          f"max={end[3]:>7} us  last={end[1]:>7} us")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=30)
    args = ap.parse_args()

    print("=== LFS persist-latency stats (M-6) ===")
    print(f"rounds per module: {args.rounds}")

    with MokyaSwd() as swd:
        # Sanity check key inject magic — ensure Core 1 view is up
        # (P0-4 wedge would surface here if regression returns).
        view = swd.read_u32(swd.symbol("s_view_router_active"))
        print(f"  view_id = {view}  (expect != 0xFFFFFFFF)")
        if view == 0xFFFFFFFF:
            print("  [FATAL] Core 1 view never initialised (P0-4?)")
            return 2

        # Snapshot baselines
        dm0    = read_stats(swd, "dm")
        lru0   = read_stats(swd, "lru")
        notif0 = read_stats(swd, "notif")

        # ── DM persist: N save cycles via inject+flush ───────────────
        print(f"\n--- DM persist ({args.rounds} cycles) ---")
        dm_saved_in_window = 0
        for i in range(args.rounds):
            peer = 0xB0000001 + i      # distinct peers each round
            if not trigger_dm_save(swd, peer, f"latency-test-{i}"):
                print(f"  [WARN] inject {i} timed out")
                continue
            if not trigger_dm_flush(swd):
                print(f"  [WARN] flush {i} timed out")
                continue
            dm_saved_in_window += 1

        dm1 = read_stats(swd, "dm")
        report("dm", args.rounds, dm1, dm0)

        # ── LRU persist: N forced saves ──────────────────────────────
        print(f"\n--- LRU persist ({args.rounds} cycles) ---")
        for i in range(args.rounds):
            if not trigger_lru_save(swd):
                print(f"  [WARN] lru save {i} timed out")
                continue
        lru1 = read_stats(swd, "lru")
        report("lru", args.rounds, lru1, lru0)

        # ── Notif persist: N forced saves ────────────────────────────
        print(f"\n--- Notif persist ({args.rounds} cycles) ---")
        for i in range(args.rounds):
            if not trigger_notif_save(swd):
                print(f"  [WARN] notif save {i} timed out")
                continue
        notif1 = read_stats(swd, "notif")
        report("notif", args.rounds, notif1, notif0)

    print("\n=== Done ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
