#!/usr/bin/env python3
"""Get/set the ThinkCentre M70q Gen 3 smart fan mode without a kernel module.

Replays what the firmware's WMI method \\WMI2.WMG0 (GUID 887B54F3-..., method 5,
"SetSmartFanMode") does, because Secure Boot blocks acpi_call:

  mode 2: ICE4=1, ODV0=2 (if ODV0 != 0), SMI 0x93 to port 0xB2
  mode 3: ICE4=0, ODV0=1 (if ODV0 != 0), SMI 0x94
  mode 4: ICE4=2, ODV0=5 (if ODV0 != 0), SMI 0x95

ICE4 and ODV0 live in the ACPI GNVS region (0x40EBE000, BIOS M43KT34A); the
offsets were computed from the DSDT field list. Skipped vs. the AML: the GWMI
mutex and Notify(IETM, 0x88) / Notify(WMI2, 0xA0) (the DPTF policy hint).

Usage: sudo ./fanmode.py            # print current mode
       sudo ./fanmode.py set 2|3|4
"""
import os
import sys

GNVS = 0x40EBE000
ICE4 = GNVS + 0xC9E
ODV0 = GNVS + 0x84F
SMI_PORT = 0xB2

MODES = {2: (1, 2, 0x93), 3: (0, 1, 0x94), 4: (2, 5, 0x95)}
ICE4_TO_MODE = {v[0]: k for k, v in MODES.items()}  # as WMG0 method 6


def get():
    fd = os.open("/dev/mem", os.O_RDONLY)
    try:
        ice4, odv0 = os.pread(fd, 1, ICE4)[0], os.pread(fd, 1, ODV0)[0]
    finally:
        os.close(fd)
    return ICE4_TO_MODE.get(ice4), ice4, odv0


def set_mode(mode):
    ice4, odv0_new, smi = MODES[mode]
    fd = os.open("/dev/mem", os.O_RDWR)
    try:
        os.pwrite(fd, bytes([ice4]), ICE4)
        if os.pread(fd, 1, ODV0)[0] != 0:
            os.pwrite(fd, bytes([odv0_new]), ODV0)
    finally:
        os.close(fd)
    pfd = os.open("/dev/port", os.O_WRONLY)
    try:
        os.pwrite(pfd, bytes([smi]), SMI_PORT)
    finally:
        os.close(pfd)


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "set":
        mode = int(sys.argv[2])
        if mode not in MODES:
            sys.exit("mode must be 2, 3 or 4")
        set_mode(mode)
    elif len(sys.argv) != 1:
        sys.exit(__doc__)
    mode, ice4, odv0 = get()
    print(f"mode={mode} (ICE4={ice4} ODV0={odv0})")


if __name__ == "__main__":
    main()
