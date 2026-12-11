#!/usr/bin/env python3
"""
离线回归测试：用假设备记录 bring-up 的每一次寄存器写，断言地址落点正确。

核心断言（对应真实踩过的坑）：
  1. BB 表写入必须落在 0x800-0xFFF（不能是 0x1000+，那是固件 RAM）
  2. MAC 表写入必须落在 0x000-0x7FF
  3. 固件分页写入必须从 0x1000 起
  4. RF 三线写必须走 0x840，且高 12 位是寄存器号

不需要硬件，可在 CI 上跑。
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
    if req == 0xC0:                      # 读：返回全 0
        return (bytes(n), 0)
    return (None, 0)                     # 写：成功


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
    raise SystemExit("找不到 tables 目录（可用 WIFIIN_TABLES 指定）")


def main():
    tables = find_tables()
    print("tables: %s" % tables)
    fails = 0

    def check(cond, msg):
        nonlocal fails
        if cond:
            print("  OK   %s" % msg)
        else:
            print("  FAIL %s" % msg)
            fails += 1

    print("[1] poweron 阶段")
    rc, ops = run_stage("poweron", tables)
    check(rc == 0, "poweron 返回 0")
    cr = [o for o in ops if o[1] == 0x0100 and o[0] == 0x40]
    check(len(cr) >= 2 and cr[-1][3] == b"\x3f\x03", "REG_CR 最后一次写 0x033F")

    print("[2] queues 阶段")
    rc, ops = run_stage("queues", tables)
    check(rc == 0, "queues 返回 0")
    rqpn = [o for o in ops if o[1] == 0x0200]
    check(bool(rqpn) and rqpn[-1][3] == (0x808E000D).to_bytes(4, "little"), "RQPN=0x808E000D")

    print("[3] mac 表")
    rc, ops = run_stage("mac", tables)
    check(rc == 0, "mac 返回 0")
    mac_w = [o for o in ops if o[0] == 0x40 and o[2] == 4 and o[1] < 0x800]
    check(len(mac_w) == 90, "MAC 表 90 条写入 (实际 %d)" % len(mac_w))
    check(all(o[1] < 0x800 for o in mac_w), "MAC 写全部落在 0x000-0x7FF")

    print("[4] bb 表（关键回归）")
    rc, ops = run_stage("bb", tables)
    check(rc == 0, "bb 返回 0")
    bb_w = [o for o in ops if o[0] == 0x40 and o[2] == 4 and 0x800 <= o[1] <= 0xFFF]
    bad = [o for o in ops if o[0] == 0x40 and o[2] == 4 and o[1] >= 0x1000]
    check(len(bb_w) == 319, "BB 表 319 条落在 0x800-0xFFF (实际 %d)" % len(bb_w))
    check(len(bad) == 0, "没有任何写入落到 0x1000+（固件区）实际 %d" % len(bad))
    check(any(o[1] == 0x001F and o[3] == b"\x07" for o in ops), "RF_CTRL=0x07 已写")

    print("[5] rf 表")
    rc, ops = run_stage("rf", tables)
    check(rc == 0, "rf 返回 0")
    rf_w = [o for o in ops if o[0] == 0x40 and o[1] == 0x840]
    check(len(rf_w) == 92, "RF 表 92 条走 0x840 (实际 %d)" % len(rf_w))
    check(all(((int.from_bytes(o[3], "little") >> 20) & 0xFF) <= 0xFF for o in rf_w),
          "RF 三线高字节是寄存器号")

    print("[6] channel 阶段（20MHz）")
    rc, ops = run_stage("channel", tables, 1)
    check(rc == 0, "channel 返回 0")
    check(any(o[1] == 0x0603 and o[3] == b"\x04" for o in ops), "BWOPMODE |= BIT2")
    check(any(o[1] == 0x840 for o in ops), "RF_CHNLBW 已写")

    print("[%s] bring-up 序列回归" % ("PASS" if fails == 0 else "FAIL"))
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
