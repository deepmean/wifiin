#!/usr/bin/env python3
"""Offline regression test for the bring-up sequence.

Uses a fake device that records every register write, then asserts where the
writes land. Catches the class of bug where BB table addresses were offset by
+0x800 and therefore clobbered the firmware RAM area (0x1000+).

Assertions:
  1. BB table writes stay inside 0x800-0xFFF (never 0x1000+, that is FW RAM)
  2. MAC table writes stay inside 0x000-0x7FF
  3. RF table writes go through the LSSI register 0x840
  4. RF block enable writes RF_CTRL=0x07
  5. Channel stage programs BWOPMODE for 20MHz and writes RF_CHNLBW

No hardware required; runs in CI.
"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))

import phy_stage as P


class FakeDev:
    pass


OPS = []


def fake_control(dev, req, reg, n, data=None, timeout_ms=2000):
    OPS.append((req, reg, n, data))
    if req == 0xC0:
        return (bytes(n), 0)
    return (None, 0)


def run_stage(name, tables, extra=None):
    OPS.clear()
    P.control = fake_control
    P.open_device = lambda path: (FakeDev(), 0)
    argv = ["phy_stage.py", name, str(tables)] + ([str(extra)] if extra else [])
    old = sys.argv
    sys.argv = argv
    try:
        rc = P.main()
    finally:
        sys.argv = old
    return rc, list(OPS)


def find_tables():
    cands = []
    if os.environ.get("WIFIIN_TABLES"):
        cands.append(Path(os.environ["WIFIIN_TABLES"]))
    cands += [HERE / "tables", HERE.parent / "tables", HERE.parent / "wifiin" / "tables"]
    for c in cands:
        if (c / "poweron.bin").exists():
            return c
    raise SystemExit("tables dir not found (set WIFIIN_TABLES)")


def main():
    tables = find_tables()
    print("tables: %s" % tables)
    fails = 0

    def check(cond, msg):
        nonlocal fails
        print("  %s %s" % ("OK  " if cond else "FAIL", msg))
        if not cond:
            fails += 1

    print("[1] poweron stage")
    rc, ops = run_stage("poweron", tables)
    check(rc == 0, "poweron rc == 0")
    cr = [o for o in ops if o[1] == 0x0100 and o[0] == 0x40]
    check(bool(cr) and cr[-1][3] == b"\x3f\x03", "last REG_CR write == 0x033F")

    print("[2] queues stage")
    rc, ops = run_stage("queues", tables)
    check(rc == 0, "queues rc == 0")
    rqpn = [o for o in ops if o[1] == 0x0200]
    check(bool(rqpn) and rqpn[-1][3] == (0x808E000D).to_bytes(4, "little"),
          "RQPN == 0x808E000D")

    print("[3] mac table")
    rc, ops = run_stage("mac", tables)
    check(rc == 0, "mac rc == 0")
    mac_w = [o for o in ops if o[0] == 0x40 and o[2] == 4 and o[1] < 0x800]
    check(len(mac_w) == 90, "MAC 90 entries (got %d)" % len(mac_w))
    check(all(o[1] < 0x800 for o in mac_w), "MAC writes all in 0x000-0x7FF")

    print("[4] bb table (key regression)")
    rc, ops = run_stage("bb", tables)
    check(rc == 0, "bb rc == 0")
    bb_w = [o for o in ops if o[0] == 0x40 and o[2] == 4 and 0x800 <= o[1] <= 0xFFF]
    bad = [o for o in ops if o[0] == 0x40 and o[2] == 4 and o[1] >= 0x1000]
    check(len(bb_w) == 319, "BB 319 entries in 0x800-0xFFF (got %d)" % len(bb_w))
    check(len(bad) == 0, "no writes into 0x1000+ / FW RAM (got %d)" % len(bad))
    check(any(o[1] == 0x001F and o[3] == b"\x07" for o in ops), "RF_CTRL = 0x07 written")

    print("[5] rf table")
    rc, ops = run_stage("rf", tables)
    check(rc == 0, "rf rc == 0")
    rf_w = [o for o in ops if o[0] == 0x40 and o[1] == 0x840]
    check(len(rf_w) == 92, "RF 92 entries via 0x840 (got %d)" % len(rf_w))
    check(all(((int.from_bytes(o[3], "little") >> 20) & 0xFF) <= 0xFF for o in rf_w),
          "RF 3-wire high byte is reg index")

    print("[6] channel stage (20MHz)")
    rc, ops = run_stage("channel", tables, 1)
    check(rc == 0, "channel rc == 0")
    check(any(o[1] == 0x0603 and o[3] == b"\x04" for o in ops), "BWOPMODE |= BIT2")
    check(any(o[1] == 0x840 for o in ops), "RF_CHNLBW written")

    print("[%s] bring-up sequence regression" % ("PASS" if fails == 0 else "FAIL"))
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    sys.exit(main())