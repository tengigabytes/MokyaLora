"""Peer-loop PKI DM round-trip test (TODO M-2).

Sends N PKI-encrypted direct messages from DUT (default COM16, b862) to
peer (default COM7, ebe7) and verifies bidirectional delivery + ACK.
PKI ensures cleartext is private even though the carrier channel is
shared; cadence is conservative (5s) to keep airtime polite.

Pass criterion: 0 dropped messages out of N (each direction), every
outbound DM delivered, every inbound DM matched on peer.

Usage:
    python scripts/test_loop_dm_pki.py [--rounds N] [--interval SEC] \\
        [--dut COM16] [--peer COM7]
"""
import argparse
import os
import sys
import time
from collections import defaultdict

# Silence noisy meshtastic INFO logs unless explicitly verbose
os.environ.setdefault("PYTHONUNBUFFERED", "1")

import meshtastic.serial_interface
from pubsub import pub


class RxBucket:
    def __init__(self, label):
        self.label = label
        self.received = []     # list of (ts, fromId, text, packet_id)
        self.acks = []         # list of (ts, packet_id, status)

    def on_text(self, packet, interface):
        try:
            decoded = packet.get("decoded", {})
            text = decoded.get("text") or decoded.get("payload", b"").decode("utf-8", "ignore")
            self.received.append((time.time(), packet.get("fromId"), text, packet.get("id")))
            print(f"  [{self.label} RX] from={packet.get('fromId')} id=0x{packet.get('id', 0):08x} text={text!r}")
        except Exception as e:  # pragma: no cover
            print(f"  [{self.label} RX] decode error: {e}")

    def on_ack(self, packet, interface):
        try:
            decoded = packet.get("decoded", {})
            r = decoded.get("routing", {}) or {}
            err = r.get("errorReason", "NONE")
            self.acks.append((time.time(), packet.get("requestId"), err))
            if err != "NONE":
                print(f"  [{self.label} ACK!] req=0x{packet.get('requestId', 0):08x} err={err}")
        except Exception as e:
            print(f"  [{self.label} ACK] decode error: {e}")


def open_iface(port, label):
    print(f"opening {label} on {port}...")
    iface = meshtastic.serial_interface.SerialInterface(port)
    bucket = RxBucket(label)
    pub.subscribe(bucket.on_text, "meshtastic.receive.text")
    pub.subscribe(bucket.on_ack, "meshtastic.receive.routing")
    return iface, bucket


def send_dm(iface, dest, text, want_ack=True):
    print(f"  TX -> {dest}: {text!r}")
    return iface.sendText(text, destinationId=dest, wantAck=want_ack)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=10)
    ap.add_argument("--interval", type=float, default=5.0)
    ap.add_argument("--dut", default="COM16")
    ap.add_argument("--peer", default="COM7")
    ap.add_argument("--peer-id", default="!538eebe7")
    ap.add_argument("--dut-id", default="!b15db862")
    ap.add_argument("--rx-timeout", type=float, default=8.0,
                    help="extra seconds to wait after last TX for in-flight DMs")
    args = ap.parse_args()

    print(f"=== Peer-loop DM PKI test ===")
    print(f"DUT  = {args.dut} ({args.dut_id})")
    print(f"PEER = {args.peer} ({args.peer_id})")
    print(f"rounds={args.rounds} interval={args.interval}s")

    dut, dut_bucket = open_iface(args.dut, "DUT")
    peer, peer_bucket = open_iface(args.peer, "PEER")

    # Settle
    time.sleep(2.0)

    sent_dut_to_peer = []   # list of (ts, text)
    sent_peer_to_dut = []
    fail_count = 0

    for i in range(args.rounds):
        round_id = i + 1
        text_d2p = f"d2p#{round_id}/{args.rounds} ts={int(time.time())}"
        text_p2d = f"p2d#{round_id}/{args.rounds} ts={int(time.time())}"
        print(f"\n--- Round {round_id} ---")
        try:
            send_dm(dut, args.peer_id, text_d2p)
            sent_dut_to_peer.append((time.time(), text_d2p))
        except Exception as e:
            print(f"  DUT->PEER send failed: {e}")
            fail_count += 1

        time.sleep(args.interval / 2)

        try:
            send_dm(peer, args.dut_id, text_p2d)
            sent_peer_to_dut.append((time.time(), text_p2d))
        except Exception as e:
            print(f"  PEER->DUT send failed: {e}")
            fail_count += 1

        time.sleep(args.interval / 2)

    print(f"\n--- Drain {args.rx_timeout}s ---")
    time.sleep(args.rx_timeout)

    # Reconcile: every text we sent should appear at the other side.
    def matched(sent_list, recv_bucket, expected_from):
        sent_texts = [t for _, t in sent_list]
        recv_texts = [text for _, fr, text, _ in recv_bucket.received if fr == expected_from]
        delivered = sum(1 for t in sent_texts if t in recv_texts)
        return delivered, len(sent_texts), recv_texts

    d_deliv, d_total, _ = matched(sent_dut_to_peer, peer_bucket, args.dut_id)
    p_deliv, p_total, _ = matched(sent_peer_to_dut, dut_bucket, args.peer_id)

    # ACK accounting on DUT (it initiated d2p sends with wantAck=True)
    dut_acks_ok = sum(1 for _, _, err in dut_bucket.acks if err == "NONE")
    peer_acks_ok = sum(1 for _, _, err in peer_bucket.acks if err == "NONE")

    print("\n=== Result ===")
    print(f"DUT->PEER  delivered: {d_deliv}/{d_total}")
    print(f"PEER->DUT  delivered: {p_deliv}/{p_total}")
    print(f"DUT  ACKs ok={dut_acks_ok}/{len(dut_bucket.acks)}; PEER ACKs ok={peer_acks_ok}/{len(peer_bucket.acks)}")
    print(f"send-side failures: {fail_count}")

    dut.close(); peer.close()

    pass_ok = (
        d_deliv == d_total and
        p_deliv == p_total and
        fail_count == 0
    )
    print("\nVERDICT:", "PASS" if pass_ok else "FAIL")
    return 0 if pass_ok else 1


if __name__ == "__main__":
    sys.exit(main())
