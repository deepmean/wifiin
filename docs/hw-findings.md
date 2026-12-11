# RTL8188EUS 在 Windows 11 ARM64 上的实机事实（WinUSB 用户态）

## 1. 端点布局（WinUsb_QueryPipe 枚举，interface 0 / alt 0，Class 0xFF）

| pipe | 类型 | 端点 | 包长 | 用途 |
|---|---|---|---|---|
| 0 | bulk | 0x81 | 512 | RX / C2H（**没有中断端点，C2H 走 bulk**） |
| 1 | bulk | 0x02 | 512 | TX（可用） |
| 2 | bulk | 0x03 | 512 | TX（当前映射下不可用，err=1460） |

## 2. 寄存器访问的坑

- `REG_CR(0x0100)` 在固件未运行时读回是垃圾值 `0xEAEA`，
  必须"先写 0，再写绝对掩码 `0x033F`"，**不能 read-modify-write**。
- BB 寄存器（0x800/0x81C）与 MAC 寄存器（0x0520）写入后可读回一致，BB 可写。
- 8051 停掉（清 MCUFWDL bit0 / 复位）后，所有寄存器读写失效 → MP 模式不可行。

## 3. 已验证通过的初始化链（约 1.2–1.4 s）

```
poweron (8 条 masked write)
  → REG_CR = 0x033F
  → queues: RQPN_NPQ=0x0D, RQPN=0x808E000D, 页边界 0xAA, TRXFF_BNDY+2=0x23FF,
            PBP=0x00, TRXDMA_CTRL=0xFFF0, MSR=AP, TXPAUSE=0
  → 固件 4KB 分页下载（MCUFWDL=0x00030040）
  → MAC 表 90 条
  → FUNC_EN |= 0x0003
  → BB PHY 191 条 / AGC 128 条
  → RF RadioA 92 条（LSSI: write32(0x840, (reg<<20)|data&0xFFFFF)）
  → RF_CHNLBW = 1
```

## 4. TX 现状与结论

- bulk OUT **固定只接受 2 帧**，第 3 帧起 `err=1460`；
- 所有 QSEL(0..5) 表现一致；512/1024 字节对齐无效；
- 0x81 读不到任何 TX 报告；
- 12 轮"发送 + 内部网卡扫描"未扫到 `WifiIn-Test` 信标。

结论：**MAC 未真正排空 TX 队列，射频未辐射**。缺的是 EFUSE 功率基准与
`PHY_SetTxPowerLevel` 等价实现，以及 RF 间接通道的回读校验。

## 5. 已修的两个硬 bug

1. TX 描述符 `txdw0` 漏填 `OFFSET = 32<<16`（厂商 `rtl8188eu_xmit.c:80`），
   导致硬件把描述符当负载；`QSEL_SHT=8`（不是 16）。
2. WinUSB 句柄以 `FILE_FLAG_OVERLAPPED` 打开，**所有** control/bulk 调用必须传
   `OVERLAPPED`，否则出现"每次写 1 秒 / 无界等待"。
