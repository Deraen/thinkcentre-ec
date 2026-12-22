#!/usr/bin/env python3
"""READ-ONLY probe of the physical embedded controller on ports 0x62/0x66.

Lenovo ThinkCentre M70q Gen 3 / M70t Gen 6: the ACPI EC (H_EC) is a firmware
stub (_STA returns 0), so Linux never binds an EC driver, but a real EC still
answers the standard ACPI EC protocol behind the legacy ports.

The only bytes this script ever writes are the RD_EC command (0x80) to 0x66 and
the register address to 0x62, i.e. the read handshake. It never issues WR_EC.

Needs root and kernel lockdown "none" (for /dev/port).

Usage:
  sudo ./ec_probe.py dump            # hex dump 0x00-0xFF
  sudo ./ec_probe.py raw             # one line of 256 hex bytes (for logging)
  sudo ./ec_probe.py watch [secs]    # print RPM + temp block every N s (default 1)
  sudo ./ec_probe.py log FILE [secs] # append timestamped raw dumps to FILE
"""
import os
import sys
import time

EC_DATA = 0x62
EC_SC = 0x66
OBF = 0x01
IBF = 0x02
RD_EC = 0x80

RPM_HI, RPM_LO = 0x00, 0x01
TEMP_FIRST, TEMP_LAST = 0x20, 0x2F


class EcError(Exception):
    pass


class Ec:
    def __init__(self):
        self.fd = os.open("/dev/port", os.O_RDWR)
        st = self._in(EC_SC)
        if st == 0xFF:
            raise EcError("status port 0x66 reads 0xFF: nothing there, aborting")

    def close(self):
        os.close(self.fd)

    def _in(self, port):
        assert port in (EC_DATA, EC_SC)
        return os.pread(self.fd, 1, port)[0]

    def _out(self, port, val):
        # Handshake writes only: RD_EC on the command port, an address on data.
        assert (port == EC_SC and val == RD_EC) or port == EC_DATA
        os.pwrite(self.fd, bytes([val & 0xFF]), port)

    def _wait(self, mask, want_set, timeout=0.05):
        end = time.monotonic() + timeout
        while True:
            if bool(self._in(EC_SC) & mask) == want_set:
                return True
            if time.monotonic() > end:
                return False

    def read(self, addr, retries=3):
        for _ in range(retries):
            # Drain a stale byte left by a timed-out transaction.
            for _ in range(16):
                if not self._in(EC_SC) & OBF:
                    break
                self._in(EC_DATA)
            if not self._wait(IBF, False):
                continue
            self._out(EC_SC, RD_EC)
            if not self._wait(IBF, False):
                continue
            self._out(EC_DATA, addr)
            if not self._wait(OBF, True):
                continue
            return self._in(EC_DATA)
        raise EcError(f"timeout reading 0x{addr:02x}")

    def dump(self):
        return bytes(self.read(a) for a in range(256))


def rpm(d):
    return (d[RPM_HI] << 8) | d[RPM_LO]


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "dump"
    ec = Ec()
    try:
        if cmd == "dump":
            print(f"status=0x{ec._in(EC_SC):02x}")
            d = ec.dump()
            print("     " + " ".join(f"{i:02X}" for i in range(16)))
            for r in range(0, 256, 16):
                print(f"{r:02X}:  " + " ".join(f"{b:02x}" for b in d[r:r + 16]))
            print(f"rpm(0x00:0x01 BE)={rpm(d)}")
        elif cmd == "raw":
            print(ec.dump().hex())
        elif cmd == "watch":
            iv = float(sys.argv[2]) if len(sys.argv) > 2 else 1.0
            while True:
                d = bytes(ec.read(a) for a in range(0x30))
                temps = " ".join(f"{b:3d}" for b in d[TEMP_FIRST:TEMP_LAST + 1])
                print(f"{time.strftime('%H:%M:%S')} rpm={rpm(d):5d} | 20-2F: {temps}", flush=True)
                time.sleep(iv)
        elif cmd == "log":
            path = sys.argv[2]
            iv = float(sys.argv[3]) if len(sys.argv) > 3 else 1.0
            with open(path, "a") as f:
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
