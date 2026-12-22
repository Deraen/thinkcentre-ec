#!/usr/bin/env python3
"""Read EC internal memory pages through the firmware's EC mailbox (M70q Gen 3).

Replays the read half of \\_SB.GEMC from the DSDT:
    CHEC(0xFE0B00EC) = hi; CHED(0xFE0B00ED) = lo; old = CHF0(0xFE0B00F0)
    CHEF(0xFE0B00EF) = 0x80          ; read command
    wait for CHF0 != old            ; EC acknowledges
    page appears at 0xFE0B0000..0xFE0B00FF
    CHEC = CHED = CHEF = 0          ; idle, as the AML leaves it
Only the read command (0x80) is ever issued; the write command (0x40) is not.
Pages default to an allowlist (the ones the firmware itself reads); pass
--allow-any to read others.

Usage: sudo ./ec_pages.py HI:LO [HI:LO ...] [--raw] [--allow-any]
       e.g. sudo ./ec_pages.py 10:00 10:01 00:03
"""
import mmap
import os
import sys
import time

WINDOW = 0xFE0B0000
CHEC, CHED, CHEF, CHF0 = 0xEC, 0xED, 0xEF, 0xF0
RD = 0x80
FIRMWARE_PAGES = {(0x00, 0x03), (0x10, 0x00), (0x10, 0x01)}


class Mailbox:
    def __init__(self):
        fd = os.open("/dev/mem", os.O_RDWR | os.O_SYNC)
        self.m = mmap.mmap(fd, 0x1000, mmap.MAP_SHARED,
                           mmap.PROT_READ | mmap.PROT_WRITE, offset=WINDOW)
        os.close(fd)
        if bytes(self.m[0x2E8 + i] for i in range(4)) != b"M43C":
            sys.exit("EC firmware id is not M43C, refusing")

    def _w(self, off, val):
        assert off in (CHEC, CHED, CHEF)
        assert off != CHEF or val in (RD, 0)   # never the write command
        self.m[off] = val

    def read_page(self, hi, lo, timeout=0.05):
        if self.m[CHEF] != 0:
            raise RuntimeError("mailbox busy (CHEF != 0), firmware is using it")
        self._w(CHEC, hi)
        self._w(CHED, lo)
        old = self.m[CHF0]
        self._w(CHEF, RD)
        acked = False
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.m[CHF0] != old:
                acked = True
                break
        time.sleep(0.002)
        data = bytes(self.m[i] for i in range(0x100))
        self._w(CHEC, 0)
        self._w(CHED, 0)
        self._w(CHEF, 0)
        return acked, data


def hexdump(data):
    for r in range(0, 256, 16):
        row = data[r:r + 16]
        txt = "".join(chr(b) if 32 <= b < 127 else "." for b in row)
        print(f"  {r:02X}: " + " ".join(f"{b:02x}" for b in row) + "  " + txt)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    raw = "--raw" in sys.argv
    allow_any = "--allow-any" in sys.argv
    if not args:
        sys.exit(__doc__)
    mb = Mailbox()
    for a in args:
        hi, lo = (int(x, 16) for x in a.split(":"))
        if (hi, lo) not in FIRMWARE_PAGES and not allow_any:
            sys.exit(f"page {hi:02x}:{lo:02x} is not one the firmware reads; use --allow-any")
        acked, data = mb.read_page(hi, lo)
        if raw:
            print(f"{hi:02x}:{lo:02x} {int(acked)} {data.hex()}")
        else:
            print(f"page {hi:02x}:{lo:02x} ack={acked}")
            hexdump(data)


if __name__ == "__main__":
    main()
