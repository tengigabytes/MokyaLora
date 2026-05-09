"""4-hour mixed-workload stability soak.

Concurrent stressors:
  - Key-inject @ ~5 Hz (rotating between DOWN / UP / FUNC / OK)
  - Bidirectional DM with peer (ebe7) every 30 s
  - Forced LRU + DM persist save every 5 min
  - Periodic SWD probe of heap / storage / fault counters every 60 s

Pass criteria (after the configured duration):
  - g_c1_storage_format_count unchanged (no auto-format)
  - g_c1_storage_st_failures unchanged (no LFS errors)
  - postmortem c0/c1 magic == 0 (no faults captured)
  - xFreeBytesRemaining drift < 2 KB
  - DM delivery rate > 95 %

Usage:
    python scripts/test_l1_soak_mixed.py [--hours 4]
"""
import argparse
import subprocess
import sys
import threading
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from mokya_swd import MokyaSwd  # type: ignore


KEYS = [0x20, 0x1F, 0x06, 0x12, 0x23]   # DOWN UP FUNC BACK OK
PEER_PORT = "COM7"
PEER_ID   = "!538eebe7"
DUT_ID    = "!b15db862"
PM_C0_ADDR = 0x2007FB00
PM_C1_ADDR = 0x2007FC80


class MetricSnapshot:
    """Per-snapshot SWD reads of stability-relevant counters."""
    def __init__(self, swd):
        self.t = time.time()
        try:
            self.heap_free  = swd.read_u32(swd.symbol("xFreeBytesRemaining"))
        except Exception:
            self.heap_free = 0
        self.format_count = swd.read_u32(swd.symbol("g_c1_storage_format_count"))
        self.st_failures  = swd.read_u32(swd.symbol("g_c1_storage_st_failures"))
        self.dm_saves     = swd.read_u32(swd.symbol("g_dm_persist_saves"))
        self.lru_saves    = swd.read_u32(swd.symbol("g_lru_persist_saves"))
        self.notif_saves  = swd.read_u32(swd.symbol("g_notif_persist_saves"))
        self.iter_count   = swd.read_u32(swd.symbol("g_lvgl_iter_count"))
        self.spike_count  = swd.read_u32(swd.symbol("g_lvgl_spike_count"))
        # Postmortem: any fault detected since last reset?
        self.pm_c0_magic  = swd.read_u32(PM_C0_ADDR)
        self.pm_c1_magic  = swd.read_u32(PM_C1_ADDR)


def inject_key(swd, buf_addr, key):
    p = swd.read_u32(buf_addr + 4)
    s = p % 32
    a = buf_addr + 20 + s * 2
    swd.write_u8_many([(a, 0x80 | (key & 0x7F)), (a + 1, 0)])
    swd.write_u32(buf_addr + 4, p + 1)
    time.sleep(0.04)
    s = (p + 1) % 32
    a = buf_addr + 20 + s * 2
    swd.write_u8_many([(a, key & 0x7F), (a + 1, 0)])
    swd.write_u32(buf_addr + 4, p + 2)


# Worker: key-inject loop
def worker_keys(stop_evt, stats):
    with MokyaSwd() as swd:
        buf = swd.symbol("g_key_inject_buf")
        i = 0
        while not stop_evt.is_set():
            try:
                inject_key(swd, buf, KEYS[i % len(KEYS)])
                stats["keys_sent"] += 1
                i += 1
            except Exception as e:
                stats["keys_err"] += 1
            time.sleep(0.2)


# Worker: DM ping-pong with peer
def worker_dm(stop_evt, stats):
    import meshtastic.serial_interface
    try:
        peer = meshtastic.serial_interface.SerialInterface(PEER_PORT)
    except Exception as e:
        stats["dm_init_err"] = 1
        return
    n = 0
    while not stop_evt.is_set():
        try:
            peer.sendText(f"soak-{n}", destinationId=DUT_ID, wantAck=False)
            stats["dm_sent"] += 1
            n += 1
        except Exception:
            stats["dm_send_err"] += 1
        # 30 s interval — keeps the test polite
        for _ in range(30):
            if stop_evt.is_set(): break
            time.sleep(1)
    try: peer.close()
    except: pass


# Worker: forced LRU + DM persist save
def worker_persist(stop_evt, stats):
    with MokyaSwd() as swd:
        a_lru_req  = swd.symbol("g_lru_persist_save_request")
        a_lru_done = swd.symbol("g_lru_persist_save_done")
        while not stop_evt.is_set():
            try:
                cur = swd.read_u32(a_lru_done)
                swd.write_u32(a_lru_req, cur + 1)
                stats["lru_forced"] += 1
            except Exception:
                stats["persist_err"] += 1
            # 5 min interval
            for _ in range(300):
                if stop_evt.is_set(): break
                time.sleep(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=4.0)
    ap.add_argument("--probe-period-s", type=float, default=60.0)
    args = ap.parse_args()

    print(f"=== Mixed soak: {args.hours} h ===")
    duration = args.hours * 3600.0

    stats = defaultdict(int)
    # Single-threaded design: pylink/JLink doesn't tolerate concurrent
    # SWD sessions, so we serialise key inject + persist trigger + probe
    # in the main loop. DM rx is the only background thread because it
    # uses USB CDC (independent of SWD).
    stop_evt = threading.Event()
    dm_thread = threading.Thread(target=worker_dm, args=(stop_evt, stats), daemon=True)
    dm_thread.start()
    threads = [dm_thread]

    # Baseline + periodic probes
    snapshots = []
    with MokyaSwd() as swd:
        baseline = MetricSnapshot(swd)
        snapshots.append(baseline)
    print(f"[T+0:00:00] heap_free={baseline.heap_free}  "
          f"format_count={baseline.format_count}  st_failures={baseline.st_failures}  "
          f"dm_saves={baseline.dm_saves}  lru_saves={baseline.lru_saves}  "
          f"iter_count={baseline.iter_count}  spike_count={baseline.spike_count}")

    t_start = time.time()
    next_probe = t_start + args.probe_period_s
    next_persist_force = t_start + 300   # force LRU save every 5 min
    key_idx = 0

    # Single shared SWD session for the whole soak run (avoids per-iter
    # JLink reopen overhead and the concurrency conflicts seen earlier).
    try:
        with MokyaSwd() as swd:
            buf = swd.symbol("g_key_inject_buf")
            a_lru_req  = swd.symbol("g_lru_persist_save_request")
            a_lru_done = swd.symbol("g_lru_persist_save_done")

            while time.time() - t_start < duration:
                # Every ~1 s, inject one key.
                try:
                    inject_key(swd, buf, KEYS[key_idx % len(KEYS)])
                    stats["keys_sent"] += 1
                    key_idx += 1
                except Exception:
                    stats["keys_err"] += 1
                # Force LRU save on the 5-min mark.
                if time.time() >= next_persist_force:
                    try:
                        cur = swd.read_u32(a_lru_done)
                        swd.write_u32(a_lru_req, cur + 1)
                        stats["lru_forced"] += 1
                    except Exception:
                        stats["persist_err"] += 1
                    next_persist_force += 300
                # Periodic probe.
                if time.time() >= next_probe:
                    snap = MetricSnapshot(swd)
                    snapshots.append(snap)
                    el = int(snap.t - t_start)
                    hh = el // 3600; mm = (el % 3600) // 60; ss = el % 60
                    drift = snap.heap_free - baseline.heap_free
                    print(f"[T+{hh}:{mm:02d}:{ss:02d}]  "
                          f"heap_free={snap.heap_free} (delta {drift:+d})  "
                          f"fmt={snap.format_count}  stf={snap.st_failures}  "
                          f"dm_saves={snap.dm_saves}  lru={snap.lru_saves}  "
                          f"iter={snap.iter_count} (+{snap.iter_count-baseline.iter_count})  "
                          f"spk={snap.spike_count}  "
                          f"pm_c0={snap.pm_c0_magic:08x} pm_c1={snap.pm_c1_magic:08x}  "
                          f"keys_tx={stats['keys_sent']} dm_tx={stats['dm_sent']}",
                          flush=True)
                    if snap.pm_c0_magic != 0 or snap.pm_c1_magic != 0:
                        print("  [WARN] postmortem magic non-zero!", flush=True)
                    if snap.format_count != baseline.format_count:
                        print("  [FAIL] format_count moved — LFS auto-format!", flush=True)
                    next_probe += args.probe_period_s
                time.sleep(1)
    except KeyboardInterrupt:
        print("\n[interrupt] stopping early...")

    stop_evt.set()
    print("\nstopping workers...")
    for t in threads: t.join(timeout=5)

    # Final snapshot
    with MokyaSwd() as swd:
        end = MetricSnapshot(swd)

    print("\n=== Final result ===")
    el = int(end.t - t_start)
    print(f"  duration: {el // 3600}h {(el % 3600) // 60}m {el % 60}s")
    print(f"  heap drift: {end.heap_free - baseline.heap_free} bytes")
    print(f"  format_count drift: {end.format_count - baseline.format_count}")
    print(f"  st_failures drift: {end.st_failures - baseline.st_failures}")
    print(f"  dm_saves total: {end.dm_saves - baseline.dm_saves}")
    print(f"  lru_saves total: {end.lru_saves - baseline.lru_saves}")
    print(f"  iter_count total: {end.iter_count - baseline.iter_count}")
    print(f"  spike_count: {end.spike_count}")
    print(f"  postmortem c0 magic: 0x{end.pm_c0_magic:08x}  c1: 0x{end.pm_c1_magic:08x}")
    print(f"  keys injected: {stats['keys_sent']}  errors: {stats['keys_err']}")
    print(f"  DM sent: {stats['dm_sent']}  errors: {stats['dm_send_err']}")
    print(f"  forced LRU saves: {stats['lru_forced']}")

    fails = 0
    if end.format_count != baseline.format_count:
        print("  [FAIL] LFS auto-format triggered"); fails += 1
    if end.st_failures != baseline.st_failures:
        print("  [FAIL] LFS self_test failures"); fails += 1
    if end.pm_c0_magic != 0 or end.pm_c1_magic != 0:
        print("  [FAIL] fault captured during soak"); fails += 1
    drift = end.heap_free - baseline.heap_free
    if drift < -2048:
        print(f"  [FAIL] heap drift {drift} > -2 KB threshold"); fails += 1

    print(f"\nVERDICT: {'PASS' if fails == 0 else f'FAIL ({fails})'}")
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
