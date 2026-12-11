#!/usr/bin/env python3
"""Offline bring-up tracer.

Runs every phy_stage.py stage of the doctor chain against a fake device and
writes a JSON Lines trace of every register access, in execution order.  The
trace is the input of tools/seq_diff.py (vendor golden sequence comparison).

No hardware is touched: phy_stage / rf_rw / fw_download are all redirected to
a recording fake, exactly like tools/test_bringup_seq.py does for its own
assertions.

usage:
  trace_bringup.py [--out trace.jsonl] [--channel 1] [--with-tail]

Trace record:
  {"stage": "mac", "seq": 12, "op": "w8", "reg": 256, "val": 63}
op is r8/r16/r32 (read, width in bytes), w8/w16/w32 (write) or wblk (a
firmware payload block write, which carries "len" instead of "val").

The fake device answers reads with 0 except where a stage would otherwise
misbehave or where a real value is known:
  * REG_MCUFWDL (0x0080) reports 0x000300C6 once the 8051 reset pulse is done,
    so the firmware-download poll loop terminates like it does on hardware
  * the TX-power registers are answered from tables/txpower.json (the EFUSE
    autoload snapshot taken on the real unit), so psnap/papply trace realistic
    values instead of zeros

Tables are copied to a temporary directory first because the psnap stage
rewrites tables/txpower.json.

ASCII only.
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import phy_stage as P
import rf_rw as R
import fw_download as F

STAGES_PRE_FW = ["poweron", "psnap", "queues"]
STAGES_POST_FW = ["mac", "bb", "rf", "channel", "bbturnon", "bookkeep", "rxset",
                  "misc02", "papply", "cal", "rfpath"]

OPS = []
STATE = {"stage": "?", "fw_done": False, "txpower": {}}


class FakeDev:
    pass


def _read_value(reg, n):
    if reg == 0x0080 and STATE["fw_done"]:
        return 0x000300C6 & ((1 << (8 * n)) - 1)
    if reg in STATE["txpower"]:
        return STATE["txpower"][reg] & ((1 << (8 * n)) - 1)
    return 0


def _control(dev, req, reg, n, data=None, timeout_ms=2000):
    if req == 0xC0:
        val = _read_value(reg, n)
        OPS.append({"stage": STATE["stage"], "op": "r%d" % n,
                    "reg": reg, "val": val})
        return val.to_bytes(n, "little"), 0
    if reg in (0x0081, 0x0003):
        STATE["fw_done"] = True
    if n > 4:
        OPS.append({"stage": STATE["stage"], "op": "wblk", "reg": reg,
                    "val": None, "len": n})
    else:
        val = int.from_bytes(data, "little") if data else 0
        OPS.append({"stage": STATE["stage"], "op": "w%d" % n,
                    "reg": reg, "val": val})
    return None, 0


def _open(path):
    return FakeDev(), 0


def find_tables():
    for c in (HERE / "tables", HERE.parent / "tables",
              HERE.parent / "wifiin" / "tables"):
        if (c / "poweron.bin").exists():
            return c
    raise SystemExit("tables dir not found")


def synth_fw(tmp):
    data = bytes([0xE1, 0x88, 0x10, 0x00]) + bytes(28) + bytes(13872)
    p = Path(tmp) / "wifiin_synth_fw.bin"
    p.write_bytes(data)
    return str(p)


def run_stage(name, tables, channel):
    STATE["stage"] = name
    old = sys.argv
    sys.argv = ["phy_stage.py", name, str(tables), str(channel)]
    try:
        rc = P.main()
    finally:
        sys.argv = old
    return rc


def run_fw(fw):
    STATE["stage"] = "fw"
    old = sys.argv
    sys.argv = ["fw_download.py", fw]
    try:
        return F.main()
    finally:
        sys.argv = old


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="trace.jsonl")
    ap.add_argument("--channel", type=int, default=1)
    ap.add_argument("--with-tail", action="store_true")
    a = ap.parse_args()

    src_tables = find_tables()
    tmp = tempfile.mkdtemp(prefix="wifiin-trace-")
    tables = Path(tmp) / "tables"
    shutil.copytree(src_tables, tables)

    snap = tables / "txpower.json"
    if snap.exists():
        STATE["txpower"] = {int(k, 16): v
                            for k, v in json.loads(snap.read_text()).items()}

    P.control = _control
    P.open_device = _open
    R.control = _control
    R.open_device = _open
    F.control = _control
    F.open_device = _open

    stages = list(STAGES_PRE_FW) + ["fw"] + list(STAGES_POST_FW)
    if a.with_tail:
        stages.append("tail")

    rc_all = 0
    for st in stages:
        if st == "fw":
            fw = os.environ.get("WIFIIN_FW")
            if not fw or not Path(fw).exists():
                fw = synth_fw(tmp)
            rc = run_fw(fw)
        else:
            rc = run_stage(st, tables, a.channel)
        print("  stage %-9s rc=%s" % (st, rc))
        rc_all = rc_all or (rc or 0)

    out = Path(a.out)
    with out.open("w", encoding="ascii", newline="\n") as f:
        for i, rec in enumerate(OPS):
            rec["seq"] = i
            f.write(json.dumps(rec, sort_keys=True) + "\n")
    print("[trace] %d records -> %s" % (len(OPS), out))
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if rc_all == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
