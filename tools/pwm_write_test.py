#!/usr/bin/env python3
"""ONE-SHOT, guarded write test of the EC fan duty byte (EC RAM 0x76) on the
ThinkCentre M70q Gen 3, through the MMIO window at 0xFE0B0200.

- Writes exactly one address, 0xFE0B0276, and only a value ABOVE the current one.
- Uses an uncached (O_SYNC) mapping and single-byte stores, like the AML.
- Always writes the original value back (finally), then verifies RPM recovers.

Usage: sudo ./pwm_write_test.py [value] [hold_seconds]   (defaults 150, 10)
"""
import mmap
import os
import sys
import time

WINDOW = 0xFE0B0000
OFF_PWM = 0x276            # EC RAM 0x76
OFF_FAN_HI, OFF_FAN_LO = 0x25C, 0x25D
OFF_FWID = 0x2E8           # "M43C..."

value = int(sys.argv[1]) if len(sys.argv) > 1 else 150
hold = float(sys.argv[2]) if len(sys.argv) > 2 else 10.0

fd = os.open("/dev/mem", os.O_RDWR | os.O_SYNC)
m = mmap.mmap(fd, 0x1000, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE, offset=WINDOW)


def rpm():
    return (m[OFF_FAN_HI] << 8) | m[OFF_FAN_LO]


def write_pwm(v):
    assert OFF_PWM == 0x276 and 0 <= v <= 255
    m[OFF_PWM] = v            # single byte store, nothing else is ever written


if bytes(m[OFF_FWID + i] for i in range(4)) != b"M43C":
    sys.exit("EC firmware id is not M43C, refusing")

orig = m[OFF_PWM]
if not orig < value <= 255:
    sys.exit(f"refusing: value {value} must be above current duty {orig}")

t0 = time.monotonic()
log = lambda tag: print(f"{time.monotonic() - t0:6.2f}s {tag:9s} duty={m[OFF_PWM]:3d} rpm={rpm():5d}", flush=True)

for _ in range(3):
    log("before")
    time.sleep(0.5)

try:
    write_pwm(value)
    log("written")
    end = time.monotonic() + hold
    while time.monotonic() < end:
        time.sleep(0.2)
        log("hold")
finally:
    write_pwm(orig)
    log("restored")

end = time.monotonic() + 8
while time.monotonic() < end:
    time.sleep(1)
    log("after")
