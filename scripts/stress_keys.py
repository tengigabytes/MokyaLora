"""Inject keys via pylink (fast — no JLink CLI overhead) for FPS stress.

Usage:
    python scripts/stress_keys.py [--key DOWN] [--rate 50] [--count 200]
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from mokya_swd import MokyaSwd  # type: ignore


KEYCODE = {
    "FUNC":  0x06,
    "BACK":  0x12,
    "UP":    0x1F,
    "DOWN":  0x20,
    "LEFT":  0x21,
    "RIGHT": 0x22,
    "OK":    0x23,
    "A":     0x61,
    "B":     0x62,
    "C":     0x63,
    "D":     0x64,
    "E":     0x65,
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--key", default="DOWN")
    ap.add_argument("--rate", type=float, default=50.0,
                    help="injects per second (best-effort)")
    ap.add_argument("--count", type=int, default=200)
    args = ap.parse_args()
    k = KEYCODE[args.key]
    period = 1.0 / args.rate

    with MokyaSwd() as swd:
        buf = swd.symbol("g_key_inject_buf")
        prod_addr = buf + 4
        ring_base = buf + 20
        producer = swd.read_u32(prod_addr)
        for i in range(args.count):
            slot1 = producer % 32
            slot2 = (producer + 1) % 32
            a1 = ring_base + slot1 * 2
            a2 = ring_base + slot2 * 2
            swd.write_u8_many([(a1, 0x80 | (k & 0x7F)), (a1 + 1, 0)])
            swd.write_u32(prod_addr, producer + 1)
            time.sleep(period / 2)
            swd.write_u8_many([(a2, k & 0x7F), (a2 + 1, 0)])
            swd.write_u32(prod_addr, producer + 2)
            producer += 2
            time.sleep(period / 2)
    print(f"injected {args.count} {args.key} press+release at ~{args.rate}/s")


if __name__ == "__main__":
    sys.exit(main())
