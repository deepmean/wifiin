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

## 6. 固件与射频使能（第 2/3 轮）

- 固件镜像前 **32 字节是厂商头**，必须跳过（`rtl8188e_hal_init.c:658 pFirmwareBuf + 32`）。
- 固件校验标志是 **`FWDL_ChkSum_rpt = BIT(2)`**（不是 BIT(6)）。正确下载后
  `MCUFWDL = 0x00030004`。
- 射频使能序列（`PHY_BBConfig8188E`）——此前完全缺失：
  ```
  FUNC_EN(0x0002) |= BIT13 | BIT0 | BIT1
  RF_CTRL(0x001F)  = 0x07            // RF_EN|RF_RSTB|RF_SDMRSTB
  write8(0x0002, 0x0F)               // USBA|USBD|BB_GLB_RSTn|BBRSTB
  ```
- MAC 状态机（`_InitRxSetting` / `_InitRetryFunction` / `_InitInterrupt`）：
  ```
  REG_MACID(0x0610)=0x87654321, 0x0700=0x87654321
  FWHW_TXQ_CTRL(0x0420) |= BIT7, ACKTO(0x0640)=0x40
  HISR(0x00B4)=0xFFFFFFFF, HIMR/HIMRE=0
  USB_SPECIAL_OPTION(0xFE55) |= BIT4
  REG_HMETFR(0x01CC)=0x0F     <-- 之前误写成 0x0020
  ```
- 已将上述全链路移植进 C：`wifiin bringup <tables> <fw> <ch>` / `wifiin tx <ch>`，
  云端 x64+ARM64 编译通过。

## 7. 致命地址 bug（第 6 轮，已修）

`bb_phy.bin` / `bb_agc.bin` 里的地址**本身就是 BB 寄存器地址**（0x800–0xF4C），
而早期实现按 `0x800 + addr` 写入 —— 结果是 319 条 BB 初始化全部落到
`0x1000`–`0x174C`，**正好是固件下载区（FW_START=0x1000）**，等于反复破坏刚下载的固件。

这解释了此前所有异常现象：TX 只接受 2–3 帧、RX 收不到任何帧、扫描不到信标。

修复：BB 表直接写 `addr`。`phy_stage.py` / `phy8188e.c` / `mp_run.py` /
`tx_probe.py` / `phy_init.py` / `gen_hwimg.py` 全部更正。

## 8. 20MHz 信道配置（第 6 轮，已补）

`PHY_SwChnl8188E` 在 20MHz 下还要：
```
REG_BWOPMODE(0x0603) |= BIT2 (BW_OPMODE_20MHZ)
BB 0x800 (rFPGA0_RFMOD) bit0 = 0     # bRFMOD
BB 0x900 (rFPGA1_RFMOD) bit0 = 0
RF 0x18 (RF_CHNLBW) = channel
```

## 9. TX 打通的关键位域（第 16 轮，实测）

- `REG_CR` 必须是 **0x063F**：`ENSEC=BIT(9)`、`CALTMR_EN=BIT(10)`。
  之前写的 `0x033F` 漏了 32k 校准定时器。
- TX 描述符 `OWN=BIT(31)`、**`FSG=BIT(27)`、`LSG=BIT(26)`**、`BMC=BIT(24)`、
  `OFFSET=32<<16`、`QSEL_SHT=8`。位域写错会让 MAC 丢弃帧且永不释放缓冲
  （表现为"只进 1 帧"）。
- 修正后实测：单次 20/20 帧，持续 **144 帧/30s**，`TXPKT_EMPTY` 正常回收。

## 10. 仍在查的问题（第 17-18 轮）

- **空口无辐射**：MAC 层 TX 正常排空，但内部网卡（能扫到 ch1 的 liyuchenjia1）
  扫不到我们注入的 beacon；开放网络（cap=0x0401）与 WPA（0x0431）都试过。
- **RX 全聋**：RCR=0x700060CF、RXFLTMAP 全开、RX DMA 聚合
  （`TRXDMA_CTRL|=BIT2`，`RXDMA_AGG_PG_TH=48/4`）后仍 0 包。
- **TSF 正常**（0x0560，实测 0.5s 递增 ~500k）。注意 `0x0520` 是
  `REG_TX_PTCL_CTRL` 不是 TSF，其硬件默认值 `0x00003F0F`，不要清零。
- EFUSE 读取需要完整 `Hal_EfuseReadEFuse88E` 状态机（两个参考驱动都没有
  直接操作 `REG_EFUSE_CTRL`），尚未实现。
