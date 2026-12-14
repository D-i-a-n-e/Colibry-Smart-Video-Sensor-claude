#!/usr/bin/env python3
"""Receive EdgeGuard people counts over BLE on the PC (roadmap step 5).

The nRF52832 on the Tiny Evalboard advertises as "ColibryNPU" and puts the
8 bytes sent by the firmware into its advertising data:
    id(2, 0x54AC little-endian) seq(1) in(2) out(2) visible(1)

    pip install bleak
    python receiver/ble_receiver.py            # prints counts as they change
    python receiver/ble_receiver.py --raw      # also dumps raw advertising data

Works on macOS directly (run it on the Mac, not inside the VM, since UTM VMs
usually have no Bluetooth).
"""
import argparse
import asyncio
import struct
import time

DEMO_ID = 0x54AC
NAMES = ("ColibryNPU", "ColibryNPU Demo")


def find_payload(blobs):
    """Return (seq, in, out, visible) from any advertising field that starts
    with the EdgeGuard demo ID."""
    marker = struct.pack("<H", DEMO_ID)
    for blob in blobs:
        pos = blob.find(marker)
        if pos >= 0 and len(blob) >= pos + 8:
            seq, cin, cout, vis = struct.unpack_from("<BHHB", blob, pos + 2)
            return seq, cin, cout, vis
    return None


async def run(raw: bool, timeout: float):
    from bleak import BleakScanner

    last = None

    def callback(device, adv):
        nonlocal last
        name = adv.local_name or device.name or ""
        if not any(n in name for n in NAMES):
            return
        blobs = [bytes(v) for v in adv.manufacturer_data.values()]
        blobs += [struct.pack("<H", k) + bytes(v) for k, v in adv.manufacturer_data.items()]
        blobs += [bytes(v) for v in adv.service_data.values()]
        if raw:
            print(f"{time.strftime('%H:%M:%S')} {device.address} rssi={adv.rssi} "
                  f"manuf={ {k: bytes(v).hex() for k, v in adv.manufacturer_data.items()} } "
                  f"service={ {k: bytes(v).hex() for k, v in adv.service_data.items()} }")
        p = find_payload(blobs)
        if p and p != last:
            seq, cin, cout, vis = p
            print(f"{time.strftime('%H:%M:%S')}  IN={cin}  OUT={cout}  TOTAL={cin + cout}  "
                  f"visible={vis}  (seq {seq}, rssi {adv.rssi})")
            last = p

    print("Scanning for ColibryNPU ... (Ctrl+C to stop)")
    async with BleakScanner(callback):
        if timeout > 0:
            await asyncio.sleep(timeout)
        else:
            while True:
                await asyncio.sleep(1)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raw", action="store_true", help="print raw advertising data")
    ap.add_argument("--timeout", type=float, default=0, help="stop after N seconds (0 = forever)")
    args = ap.parse_args()
    try:
        asyncio.run(run(args.raw, args.timeout))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
