#!/usr/bin/env python3
"""READ-ONLY reader for the EC RAM window of the ThinkCentre M70q Gen 3.

On this board the ACPI EC (H_EC) is a stub and the classic EC on ports
0x62/0x66 answers the RD_EC handshake but returns 0x00 for every byte (see
ec_probe.py). The firmware itself reads the EC through a memory-mapped window
(LPC/eSPI generic memory range) at 0xFE0B0000; EC RAM offset N is at
0xFE0B0200 + N (\\_SB.GERC in the DSDT). Offsets used by the firmware:

  0x5C:0x5D  fan RPM, 16-bit big-endian       (WMI1.WQD4 FANH/FANL)
  0x30       CPU temp, degC, 0xFF = invalid   (WMI1.WQD1 ECCT, \\_TZ.TZ00._TMP)
  0x32       PCH temp, degC                   (WMI1.WQD2 PCHT)
  0x26       ambient temp, degC               (WMI1.WQD3 AMBT)

Only byte-wide reads are performed, exactly like the AML (ByteAcc). Needs root;
works with CONFIG_STRICT_DEVMEM because the range is not claimed by a driver.

Usage:
  sudo ./ec_window.py dump            # hex dump of EC RAM 0x00-0xFF
  sudo ./ec_window.py watch [secs]    # RPM + named temps every N s
  sudo ./ec_window.py log FILE [secs] # append "<time> <256 hex bytes>" lines
"""
import mmap
import os
import sys
import time

WINDOW_BASE = 0xFE0B0000
RAM_OFF = 0x200

FAN_HI, FAN_LO = 0x5C, 0x5D
TEMPS = {"cpu": 0x30, "pch": 0x32, "ambient": 0x26}


class EcWindow:
    def __init__(self):
        self.fd = os.open("/dev/mem", os.O_RDONLY | os.O_SYNC)
        self.m = mmap.mmap(self.fd, 0x1000, mmap.MAP_SHARED, mmap.PROT_READ,
                           offset=WINDOW_BASE)

    def read(self, off):
        return self.m[RAM_OFF + off]  # single byte load

    def dump(self):
        return bytes(self.read(i) for i in range(256))

    def rpm(self):
        return (self.read(FAN_HI) << 8) | self.read(FAN_LO)

    def close(self):
        self.m.close()
        os.close(self.fd)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "dump"
    ec = EcWindow()
    try:
        if cmd == "dump":
            d = ec.dump()
            print("     " + " ".join(f"{i:02X}" for i in range(16)))
            for r in range(0, 256, 16):
                print(f"{r:02X}:  " + " ".join(f"{b:02x}" for b in d[r:r + 16]))
            print(f"fan={ec.rpm()} rpm " +
                  " ".join(f"{k}={d[v]}C" for k, v in TEMPS.items()))
        elif cmd == "watch":
            iv = float(sys.argv[2]) if len(sys.argv) > 2 else 1.0
            while True:
                t = " ".join(f"{k}={ec.read(v):3d}C" for k, v in TEMPS.items())
                print(f"{time.strftime('%H:%M:%S')} fan={ec.rpm():5d} rpm  {t}", flush=True)
                time.sleep(iv)
        elif cmd == "log":
            iv = float(sys.argv[3]) if len(sys.argv) > 3 else 1.0
            with open(sys.argv[2], "a") as f:
                while True:
                    f.write(f"{time.time():.2f} {ec.dump().hex()}\n")
                    f.flush()
                    time.sleep(iv)
        else:
            sys.exit(__doc__)
    finally:
        ec.close()


if __name__ == "__main__":
    main()
