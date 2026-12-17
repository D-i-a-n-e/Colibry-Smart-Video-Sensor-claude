#!/usr/bin/env python3
"""EdgeGuard BLE receiver: people in/out counts on a local web page.

The nRF52832 on the Colibry Tiny Evalboard advertises as "ColibryNPU" with
manufacturer data (company 0xABAA) carrying the 8 bytes the firmware sends:

    id(2) = 0x54AC little-endian | seq(1) | in(2) | out(2) | visible(1)

The board sends on boot (B), on every counted crossing (C), on a count reset
(R) and as a heartbeat every EG_BLE_HEARTBEAT_MS (H, 10 s; 30 s in the
low-power build lp=5: use --heartbeat 30). The UART shows
the same message as "EG_BLE <why> seq=.. in=.. out=.. visible=..".
Every message has a new seq, so this script counts a message once even though
the nRF repeats the same advertisement every advertising interval.

    uv run python receiver/edgeguard_ble_web.py          # scan + page at http://127.0.0.1:8080
                                                         # (all messages, chart, CSV: /history)
    uv run python receiver/edgeguard_ble_web.py --demo   # no Bluetooth: simulated counts
    uv run python receiver/edgeguard_ble_web.py --raw    # also print every advertisement seen

Needs Python 3 and bleak (Linux, macOS or Windows). On macOS the first run asks
to allow Bluetooth for the terminal application
(System Settings > Privacy & Security > Bluetooth).
"""
import argparse
import asyncio
import csv
import json
import os
import random
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

COMPANY_ID = 0xABAA
DEMO_ID = 0x54AC
HEARTBEAT_S = 10.0          # must match EG_BLE_HEARTBEAT_MS in app_config.h
HERE = os.path.dirname(os.path.abspath(__file__))


def decode(manufacturer_data):
    """bleak manufacturer_data {company: bytes} -> (seq, in, out, visible) or None.
    bleak strips the 2 company-ID bytes, so the payload starts with 0x54AC."""
    data = manufacturer_data.get(COMPANY_ID)
    if data is None or len(data) < 8:
        return None
    data = bytes(data)
    if struct.unpack_from("<H", data, 0)[0] != DEMO_ID:
        return None
    return struct.unpack_from("<BHHB", data, 2) + (data.hex(" "),)


class State:
    def __init__(self, heartbeat_s, log_path):
        self.lock = threading.Lock()
        self.heartbeat_s = heartbeat_s
        self.started = time.time()
        self.seq = None
        self.cin = self.cout = self.visible = 0
        self.rssi = None
        self.address = ""
        self.last_msg = None          # time of the last new seq
        self.msgs = 0                 # new messages (distinct seq)
        self.adv_seen = 0             # advertisements seen (with repeats)
        self.seq_gaps = 0             # messages missed between two received ones
        self.gaps = []                # recent gaps between messages, s
        self.events = []              # newest first
        self.frames = []              # every distinct message (heartbeats too), newest first
        self.boots = 0                # board restarts seen (seq back to 0 with 0/0)
        self.log_path = log_path
        if log_path:
            new = not os.path.exists(log_path)
            self.log_f = open(log_path, "a", newline="")
            self.log = csv.writer(self.log_f)
            if new:
                self.log.writerow(["time", "seq", "in", "out", "visible", "rssi", "kind"])
        else:
            self.log = None

    def update(self, seq, cin, cout, vis, rssi, address, raw=""):
        now = time.time()
        with self.lock:
            self.adv_seen += 1
            self.rssi, self.address = rssi, address
            if seq == self.seq and (cin, cout) == (self.cin, self.cout):
                return None           # repeat of the same advertisement
            kind = "heartbeat"
            if self.seq is None:
                kind = "first"
            elif seq == 0 and cin == 0 and cout == 0:
                kind = "boot"                 # firmware starts at seq 0 with 0/0
                self.boots += 1
            elif (cin, cout) != (self.cin, self.cout):
                if cin + cout < self.cin + self.cout:
                    kind = "reset" if cin + cout == 0 else "restart"
                else:
                    kind = "change"
            dt = None
            missed = 0
            if self.seq is not None and kind != "boot":
                gap = (seq - self.seq - 1) & 0xFF
                if gap < 128:
                    self.seq_gaps += gap
                    missed = gap
            if self.last_msg:
                dt = round(now - self.last_msg, 1)
                self.gaps = (self.gaps + [dt])[-20:]
            d_in, d_out = cin - self.cin, cout - self.cout
            self.seq, self.cin, self.cout, self.visible = seq, cin, cout, vis
            self.last_msg = now
            self.msgs += 1
            ev = {"t": now, "seq": seq, "in": cin, "out": cout, "visible": vis,
                  "rssi": rssi, "kind": kind, "d_in": d_in, "d_out": d_out}
            if kind != "heartbeat":
                self.events = ([ev] + self.events)[:50]
            self.frames = ([dict(ev, raw=raw, dt=dt, missed=missed)] + self.frames)[:2000]
            if self.log:
                self.log.writerow([time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
                                   seq, cin, cout, vis, rssi, kind])
                self.log_f.flush()
            return ev

    def snapshot(self):
        now = time.time()
        with self.lock:
            age = None if self.last_msg is None else now - self.last_msg
            if age is None:
                link = "waiting"
            elif age <= 2.5 * self.heartbeat_s:
                link = "ok"
            else:
                link = "stale"
            return {"in": self.cin, "out": self.cout, "total": self.cin + self.cout,
                    "inside": self.cin - self.cout, "visible": self.visible,
                    "seq": self.seq, "rssi": self.rssi, "address": self.address,
                    "age": age, "link": link, "msgs": self.msgs, "adv_seen": self.adv_seen,
                    "seq_gaps": self.seq_gaps, "gaps": self.gaps, "events": self.events,
                    "frames": self.frames[:200], "boots": self.boots,
                    "history": [[f["t"], f["in"], f["out"], f["visible"]] for f in self.frames[::-1]],
                    "heartbeat_s": self.heartbeat_s, "uptime": now - self.started,
                    "now": now}


def make_handler(state, page, history_page):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/api/state"):
                body = json.dumps(state.snapshot()).encode()
                ctype = "application/json"
            elif self.path.startswith("/api/frames.csv"):
                with state.lock:
                    rows = state.frames[::-1]
                lines = ["time,seq,in,out,visible,kind,rssi,seconds_since_previous,missed_before,raw"]
                lines += [f'{time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(f["t"]))},{f["seq"]},{f["in"]},'
                          f'{f["out"]},{f["visible"]},{f["kind"]},{f["rssi"]},{f["dt"] if f["dt"] is not None else ""},'
                          f'{f["missed"]},{f["raw"]}' for f in rows]
                body, ctype = ("\n".join(lines) + "\n").encode(), "text/csv; charset=utf-8"
            elif self.path in ("/", "/index.html"):
                body, ctype = page, "text/html; charset=utf-8"
            elif self.path in ("/history", "/history.html"):
                body, ctype = history_page, "text/html; charset=utf-8"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    return Handler


def print_event(ev):
    ts = time.strftime("%H:%M:%S", time.localtime(ev["t"]))
    print(f"{ts}  IN={ev['in']:<4} OUT={ev['out']:<4} visible={ev['visible']}  "
          f"seq={ev['seq']:<3} rssi={ev['rssi']}  [{ev['kind']}]", flush=True)


async def scan(state, raw):
    from bleak import BleakScanner

    def callback(device, adv):
        if raw and (adv.manufacturer_data or (adv.local_name or "").startswith("Colibry")):
            print(f"  raw {device.address} name={adv.local_name!r} rssi={adv.rssi} "
                  f"manuf={ {hex(k): bytes(v).hex() for k, v in adv.manufacturer_data.items()} }",
                  flush=True)
        p = decode(adv.manufacturer_data)
        if p is None:
            return
        ev = state.update(*p[:4], adv.rssi, device.address, p[4])
        if ev:
            print_event(ev)

    print("Scanning for ColibryNPU (company 0xABAA, id 0x54AC) ...", flush=True)
    async with BleakScanner(callback):
        while True:
            await asyncio.sleep(1)


async def demo(state):
    """Fake board: heartbeat every HEARTBEAT_S, random crossings."""
    seq, cin, cout = 0, 0, 0
    ev = state.update(seq, cin, cout, 0, -60, "DEMO", "ac 54 00 00 00 00 00 00")
    print_event(ev)
    next_hb = time.time() + state.heartbeat_s
    while True:
        await asyncio.sleep(1)
        crossed = random.random() < 0.15
        if crossed:
            if random.random() < 0.55:
                cin += 1
            else:
                cout += 1
        if crossed or time.time() >= next_hb:
            seq = (seq + 1) & 0xFF
            vis = int(crossed) + (random.random() < 0.2)
            raw = bytes([0xAC, 0x54, seq, cin & 255, cin >> 8, cout & 255, cout >> 8, vis]).hex(" ")
            ev = state.update(seq, cin, cout, vis, random.randint(-75, -50), "DEMO", raw)
            if ev:
                print_event(ev)
            next_hb = time.time() + state.heartbeat_s


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--host", default="127.0.0.1",
                    help="0.0.0.0 to open the page from other devices on the network")
    ap.add_argument("--heartbeat", type=float, default=HEARTBEAT_S,
                    help="board heartbeat in s (page says 'stale' after 2.5x)")
    ap.add_argument("--log", default=os.path.join(HERE, "edgeguard_ble_log.csv"),
                    help="CSV of every message ('' = no log)")
    ap.add_argument("--demo", action="store_true", help="fake counts, no Bluetooth")
    ap.add_argument("--raw", action="store_true", help="print every advertisement seen")
    args = ap.parse_args()

    state = State(args.heartbeat, args.log or None)
    with open(os.path.join(HERE, "index.html"), "rb") as f:
        page = f.read()
    with open(os.path.join(HERE, "history.html"), "rb") as f:
        history_page = f.read()
    server = ThreadingHTTPServer((args.host, args.port), make_handler(state, page, history_page))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"Page: http://127.0.0.1:{args.port}   message history: http://127.0.0.1:{args.port}/history"
          "   (Ctrl+C to stop)", flush=True)
    if args.log:
        print(f"Log:  {args.log}", flush=True)
    try:
        asyncio.run(demo(state) if args.demo else scan(state, args.raw))
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
