#!/usr/bin/env python3
"""Fast preview frames from the EdgeGuard board over SPIS.

Two speed-ups over the SDK path (Colibry_spis_api.mmap_readburst + the vendor
5 -> 10 handshake, ~1.5 s per frame during which the board WAITS):

1. Non-blocking handshake (firmware protocol 6 -> 11, see main.c
   app_messages): the PC writes MSG_WAIT_IMAGE_COPY to SCU_CORE_MSG_0; on its
   next frame the board copies the image to an SRAM buffer (~1 ms), puts the
   buffer address in SCU_CORE_MSG_2 and the number of the 'F' UART line of
   that frame in SCU_CORE_MSG_3, sets MSG_IMAGE_COPIED and carries on. The
   board never waits for the PC. While MSG_0 is MSG_IMAGE_COPIED it does not
   deep-sleep (the SPIS DMA needs clocks).

2. Bigger SPI transfers: the SDK clocks 4 words (16 bytes) per USB round trip,
   1200 round trips per frame. read_burst() clocks `chunk_words` per round
   trip (up to the whole frame in one). The chip's SPIS DMA refills its TX
   FIFO much faster than the SPI drains it, but this was not specified by the
   vendor, so autotune() reads the same copied frame with the SDK's 4-word
   chunks and with each bigger chunk, and only uses a chunk size that returns
   identical bytes every time.

Register accesses stay on the SDK functions at the SDK's 10 MHz.
"""
import struct
import sys
import time
from pathlib import Path

import numpy as np

SCU_CORE_MSG0 = 0x20010050
SCU_CORE_MSG1 = SCU_CORE_MSG0 + 4
SCU_CORE_MSG2 = SCU_CORE_MSG0 + 8
SCU_CORE_MSG3 = SCU_CORE_MSG0 + 12

MSG_NO_STREAMING = 0
MSG_WAIT_IMAGE_COPY = 6
MSG_IMAGE_COPIED = 11

EG_CMD_RESET_COUNTS = 0xEC0DE001
EG_CMD_SET_FPS = 0xEC0DF000            # | fps

SPIS_NOP_OPCODE = 0xF8000000
SPIS_BURST_RD_INIT_OPCODE = 0xA1B2C335

IMG_W, IMG_H = 160, 120
FRAME_BYTES = IMG_W * IMG_H            # NNPA input layout, 1 byte per pixel
SAFE_FREQ = 10e6                       # SDK default
# Words per SPI transfer. Measured on the board (2026-12-04): 4 and 8 read
# correctly; 16 and more return corrupted data (the SPIS TX FIFO holds 8 words
# and is not refilled fast enough inside one long transfer), and a transfer
# that comes back short leaves the chip's burst DMA unfinished, which hangs
# the board until PWR_OFF. So never more than 8.
MAX_CHUNK = 8
CHUNKS = (4, 8)


def connect(sdk, freq=SAFE_FREQ, p=None):
    sys.path.append(str(Path(sdk).expanduser() / "riscv_runtime" / "tools"))
    from colibry_interfaces.colibry_spis_api import Colibry_spis_api
    intf = Colibry_spis_api(freq=freq, channel=2, p=p, api_test=False)
    resync(intf)
    return intf


def resync(intf, tries=8):
    """After a session that did not close the FTDI cleanly, or a burst read cut
    short, reads come back out of step (they echo the NOP opcode). Read until a
    register that is never 0xF8000000 (the CAMIF image size) looks sane."""
    for _ in range(tries):
        try:
            if intf.mmap_read(0x2001E004) != SPIS_NOP_OPCODE:
                return True
        except Exception:  # noqa: BLE001
            time.sleep(0.05)
    return False


UART_URL = "ftdi://ftdi:4232hp/3"      # board UART = 3rd FTDI channel (= /dev/ttyUSB2)


def open_uart(dev=UART_URL, timeout=0.2):
    """Board UART at 115200. Through pyftdi by default: with the kernel's
    ftdi_sio driver on the UART channel (/dev/ttyUSB2), pyftdi's SPI on channel
    2 of the same chip returns stale words (seen 2026-12-04, without sudo).
    A /dev/tty... path still works when SPIS is not used."""
    if dev.startswith("ftdi://"):
        from pyftdi.serialext import serial_for_url
        return serial_for_url(dev, baudrate=115200, timeout=timeout)
    import serial
    return serial.Serial(dev, 115200, timeout=timeout)


def send_command(intf, value, timeout=5.0):
    """Write a command to SCU_CORE_MSG_1 and wait until the firmware has taken
    it (cleared the register). Reads that land while the chip sleeps between
    frames (PLL off) echo SPIS_NOP_OPCODE and are ignored; a write that did not
    land (never read back) is repeated. Returns True when taken."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = intf.mmap_read(SCU_CORE_MSG1)
        if r not in (0, SPIS_NOP_OPCODE, value):      # another command still pending
            time.sleep(0.02)
            continue
        if r == SPIS_NOP_OPCODE:
            continue
        intf.mmap_write(SCU_CORE_MSG1, value)
        seen, t1 = False, time.time()
        while time.time() - t1 < 1.0:
            r = intf.mmap_read(SCU_CORE_MSG1)
            if r == value:
                seen = True                            # landed, not taken yet
            elif r == 0 and seen:
                return True                            # taken
            elif r == 0 and time.time() - t1 > 0.3:
                break                                  # never seen: write again
            time.sleep(0.01)
    return False


def close(intf):
    """Release the FTDI cleanly (the next session then starts in step)."""
    try:
        intf.cleanup()
        intf.spictrl.terminate()
    except Exception:  # noqa: BLE001
        pass


def read_burst(intf, addr, nbytes, chunk_words=4, freq=SAFE_FREQ):
    """Burst read like Colibry_spis_api.mmap_readburst(byte_array=True), with
    `chunk_words` 32-bit words per SPI transfer. Returns np.uint8[nbytes]."""
    port = intf.spi_ctrl
    if freq != SAFE_FREQ:
        port.set_frequency(freq)
    try:
        port.exchange(struct.pack(">III", SPIS_BURST_RD_INIT_OPCODE, addr, nbytes), duplex=True)
        chunk_words = min(chunk_words, MAX_CHUNK)
        nwords = (nbytes + 3) // 4
        tx = struct.pack(">I", SPIS_NOP_OPCODE) + bytes(4 * chunk_words - 4)
        out, k = bytearray(), 0
        while k < nwords:
            n = min(chunk_words, nwords - k)
            rx = port.exchange(tx[:4 * n], duplex=True)
            out += rx.ljust(4 * n, b"\0")       # a short USB read: keep the word count right
            k += n                               # (the chip's DMA still gets every clock)
    finally:
        if freq != SAFE_FREQ:
            port.set_frequency(SAFE_FREQ)
    # each 32-bit word arrives MSB first; memory byte order is little-endian
    return np.frombuffer(bytes(out), np.uint8).reshape(-1, 4)[:, ::-1].reshape(-1)[:nbytes]


def descramble(raw):
    """NNPA input layout -> (120, 160) image. Row r is bytes [r*160, r*160+160);
    inside a row, 16-byte memory words hold 8 pixels of bank 0 then 8 of bank 1
    (same mapping as Colibry_spis_api.descramble_spi_img_nnpa)."""
    from nnpa_image import descramble_nnpa_image
    return descramble_nnpa_image(bytes(raw), IMG_H, IMG_W)


class Preview:
    """Non-blocking frame requests (firmware protocol 6 -> 11)."""

    def __init__(self, intf, chunk_words=4, freq=SAFE_FREQ):
        self.intf, self.chunk, self.freq = intf, chunk_words, freq
        self.requested = False

    def request(self, tries=20):
        """Ask for the next frame. A write that lands while the chip sleeps
        between frames can be lost, which used to cost a 2 s wait: read the
        register back and write again until the board has the request."""
        for _ in range(tries):
            self.intf.mmap_write(SCU_CORE_MSG0, MSG_WAIT_IMAGE_COPY)
            if self.intf.mmap_read(SCU_CORE_MSG0) in (MSG_WAIT_IMAGE_COPY, MSG_IMAGE_COPIED):
                break
            time.sleep(0.005)
        self.requested = True

    def ready(self):
        return self.intf.mmap_read(SCU_CORE_MSG0) == MSG_IMAGE_COPIED

    def fetch(self):
        """-> (raw uint8[19200], board frame number of its 'F' line)."""
        addr = self.intf.mmap_read(SCU_CORE_MSG2)
        fno = self.intf.mmap_read(SCU_CORE_MSG3)
        raw = read_burst(self.intf, addr, FRAME_BYTES, self.chunk, self.freq)
        self.requested = False
        return raw, fno

    def release(self):
        self.intf.mmap_write(SCU_CORE_MSG0, MSG_NO_STREAMING)
        self.requested = False

    def wait_frame(self, timeout=3.0):
        """Request one copy and wait for it. Returns True when it is ready.
        False after `timeout` means the firmware does not know protocol 6."""
        if not self.requested:
            self.request()
        t0 = time.time()
        while time.time() - t0 < timeout:
            if self.ready():
                return True
            time.sleep(0.002)
        return False

    def send_command(self, word):
        self.intf.mmap_write(SCU_CORE_MSG1, word)


def autotune(intf, addr, chunks=CHUNKS, freqs=(SAFE_FREQ,), repeats=3, log=print):
    """Read the copied frame at `addr` with the SDK chunk (4 words) twice, then
    with every (freq, chunk) candidate `repeats` times. Returns (best, rows):
    best = (freq, chunk, seconds) of the fastest candidate that matched the
    reference on every read; rows = all results. The copy must stay put while
    this runs (MSG_0 left at MSG_IMAGE_COPIED: the board does not refill it)."""
    t = time.perf_counter()
    ref = read_burst(intf, addr, FRAME_BYTES, 4)
    t_ref = time.perf_counter() - t
    rows = [dict(freq=SAFE_FREQ, chunk=4, seconds=t_ref, ok=True, note="SDK chunk (reference)")]
    if not np.array_equal(ref, read_burst(intf, addr, FRAME_BYTES, 4)):
        log("reference reads differ: the copy changed during the test; keeping SDK settings")
        return (SAFE_FREQ, 4, t_ref), rows
    best = (SAFE_FREQ, 4, t_ref)
    for freq in freqs:
        for chunk in chunks:
            if freq == SAFE_FREQ and chunk == 4:
                continue
            ok, times = True, []
            for _ in range(repeats):
                t = time.perf_counter()
                d = read_burst(intf, addr, FRAME_BYTES, chunk, freq)
                times.append(time.perf_counter() - t)
                ok &= bool(np.array_equal(d, ref))
            row = dict(freq=freq, chunk=chunk, seconds=min(times), ok=ok)
            if not ok:
                row["bad_bytes"] = int(np.count_nonzero(d != ref))
            rows.append(row)
            log(f"  {freq / 1e6:4.0f} MHz {chunk:5d} words/transfer: {min(times) * 1000:7.1f} ms "
                f"{'OK' if ok else 'MISMATCH (%d bytes differ)' % row['bad_bytes']}")
            if ok and min(times) < best[2]:
                best = (freq, chunk, min(times))
    # final check of the winner against the reference
    if best[1] != 4 and not np.array_equal(read_burst(intf, addr, FRAME_BYTES, best[1], best[0]), ref):
        log("winner failed its final check; keeping SDK settings")
        best = (SAFE_FREQ, 4, t_ref)
    return best, rows
