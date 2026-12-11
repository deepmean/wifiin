# wifiin 实机报告：RTL8188EUS 在 Windows 11 ARM64 上的用户态驱动

生成时间：2026-12-11
目标设备：`USB\VID_0BDA&PID_8179`（RTL8188EUS，2.4G 1T1R）
主机：Windows 11 Pro 10.0.26300 ARM64

---

## 1. 结论摘要

| 能力 | 结果 |
|---|---|
| WinUSB 用户态接管（自签驱动 + catalog 签名） | ✅ 完成 |
| 固件下载与 8051 启动 | ✅ 完成（`MCUFWDL=0x000300C6`） |
| MAC / BB / RF 全表写入 | ✅ 完成（与厂商源数组逐条一致） |
| 初始化时序（上电→队列→固件→MAC→BB→RF→信道→LLT→状态机） | ✅ 完成 |
| TX 通路（描述符、队列、回收） | ✅ 完成（144 帧/30s 稳定） |
| **空口发射** | ❌ 无辐射 |
| **空口接收** | ❌ 硬件计数器零 PPDU |
| deauth + 握手抓取工具链 | ✅ 代码完成、离线自测通过 |

**判定**：数字域（MAC/BB 配置、固件、链表、队列、描述符）全部正确；模拟/RF 前端不产生也不接收任何能量。
本报告列出全部证据与该判定所依赖的排除项。

---

## 2. 实机验证通过的部分

### 2.1 传输层

- 句柄必须 `FILE_FLAG_OVERLAPPED`，所有 control/bulk 传输必须带 `OVERLAPPED`
- 端点：`0x81` bulk IN（RX/C2H，无中断端点）、`0x02`/`0x03` bulk OUT
- `WinUsb_AbortPipe` + `WinUsb_ResetPipe` 可清端点 STALL

### 2.2 固件

```
镜像 13904 字节 → 剥 32 字节厂商头 → 13872 字节
校验位 FWDL_ChkSum_rpt = BIT(2)（不是 BIT(6)）
_FWFreeToGo: MCUFWDL |= MCUFWDL_RDY → &= ~WINTINI_RDY
             → _8051Reset88E()（REG_SYS_FUNC_EN+1 的 BIT2 脉冲）
             → 轮询 WINTINI_RDY = BIT(6)
成功标志 MCUFWDL = 0x000300C6（实测 5ms 内完成）
```

### 2.3 四张表

| 表 | 条数 | 与厂商源数组 |
|---|---|---|
| MAC | 90 | 90/90 一致 |
| BB PHY | 191 | 191/191 一致 |
| BB AGC | 128 | 128/128 一致 |
| RF (RadioA 1T) | 95 | 修正后（见 §3.4） |

### 2.4 状态机与信道

```
REG_CR = 0x06FF（ENSEC|CALTMR_EN|MACTXEN|MACRXEN|HCI_TXDMA_EN|RXDMA_EN…）
RCR = 0x700060CE、RRSR = 0x000FFFF1、RL = 0x0707
SIFS_CTX/TRX = 0x100A、EDCA VO/VI/BE/BK = 0x002FA226/0x005EA324/0x005EA42B/0x0000A44F
LLT 170 条、RF 0x18 信道写 1 读 1 / 写 5 读 5
```

### 2.5 TX

```
描述符：OWN=BIT31、FSG=BIT27、LSG=BIT26、BMC=BIT24、OFFSET=32<<16、QSEL=0x12
实测：144 帧/30s 稳定，TXPKT_EMPTY 正常回收
```

---

## 3. 修复过的关键缺陷（全部实机验证）

| # | 缺陷 | 后果 |
|---|---|---|
| 1 | control/bulk 传 NULL OVERLAPPED | 每次写阻塞 1 秒 / 挂死 |
| 2 | 漏队列/页边界/TRXDMA 初始化 | MAC 表写入把芯片写死 |
| 3 | 固件未剥 32B 头、校验位用 BIT6 | 固件从未真正运行（假阳性） |
| 4 | 漏 `_FWFreeToGo` | 固件不启动 |
| 5 | MAC 表用 32 位写 | 88/90 失败、芯片假死 |
| 6 | `FUNC_EN` 低字节写 `0x0F` | 关掉 USB 块 |
| 7 | `REG_CR` 写 `0x033F` | 漏 `CALTMR_EN` |
| 8 | TX 描述符 `FSG/LSG` 用 30/29 | 帧被丢、缓冲不释放 |
| 9 | 上电序列用 32 位读改写 | 踩坏 `SYS_CLKR`（`0x0005+4B` 越界） |
| 10 | `rxset` 的 RCR 被覆盖成 `0x0000FFFF` | RX 过滤配置丢失 |
| 11 | `REG_CR` 缺 `MACTXEN`/`MACRXEN`（BIT6/7） | MAC 收发使能从未打开 |
| 12 | RF 表条件分支处理错误 | 第 36 条起全部错位（92 条 vs 95 条） |
| 13 | 未做 RF 路径切换（默认 Aux） | 天线路径未连到 Main |

---

## 4. 判定"射频前端不工作"的证据

### 4.1 硬件 RX 统计计数器为零

`REG_RXERR_RPT (0x0664)` 由 PHY 直接计数，不受软件过滤影响。
先验证寄存器可写且选择位保持：

```
读 0xB0000000 → 写 sel=2 读回 0x20000000 → 写 sel=8 读回 0x80000000
厂商要求：读计数前清 BIT26（已确认 BIT26 = 0）
```

3 秒测量（同信道存在 32% 信号强度的 AP）：

```
OFDM_PPDU      0 → 0  flat      OFDM_MPDU_OK   0 → 0  flat
CCK_PPDU       0 → 0  flat      CCK_MPDU_OK    0 → 0  flat
HT_PPDU        0 → 0  flat      HT_MPDU_OK     0 → 0  flat
RX_FULL_DROP   0 → 0  flat
```

**结论：PHY 未检测到任何前导码，连误报都没有。** 这不是过滤、DMA 或 FIFO 问题。

### 4.2 TX 无辐射

内部网卡（连接 5G，但支持 2.4G 扫描）在同一次扫描中能看到 ch1 的
`liuyuchenjia1 (50:4F:3B:0B:6D:0E)`，却始终看不到注入的 `WifiIn-Test`：

- 常规速率 144 帧/30s → 未命中（4~6 次扫描）
- 密集突发 200 帧/轮（每 500ms 一轮）→ 未命中
- 开放网络（`cap=0x0401`）与 WPA（`0x0431`）两种帧都试过

### 4.3 排除项清单

| 假设 | 结果 |
|---|---|
| QSEL/队列选择 | 已排除（各值表现一致） |
| 512 字节对齐 | 已排除 |
| TX 功率为 0 | 已排除（EFUSE 值 `0x30/0x33` 等，且已回写） |
| BB 表未生效 | 已排除（逐条读回，差异仅为硬件自改位与 EFUSE 回写） |
| 不写 BB 表 | RX 仍为 0 |
| RX DMA 聚合 | 试 4 种阈值（0/0、1/1、8/6、关闭）全为 0 |
| `USB_SPECIAL_OPTION` | 试 0x10 / 0x11 / 0x18 / 0x00 全为 0 |
| RCR / RXFLTMAP | 已设为厂商值（`0x700060CE`、全开） |
| 隐私位导致被隐藏 | 改用开放网络，仍扫不到 |
| RF path B | 95 条写入 `0x844` + 信道，计数器仍全平 |
| RF 路径开关在 Aux | 已切 Main（`BB860[9:8]=2`），计数器仍全平 |
| 晶振电容 | 已是正确值（`0x0024 & 0x7FF800 = 0x410000` 即 `cap=0x20`） |
| EFUSE 访问锁 | `REG_EFUSE_ACCESS = 0x00` |
| 板级天线选项 | EFUSE `0xC1 = 0xFF`（未烧写）→ 无分集配置可依 |
| 8051 被按在复位 | `FUNC_EN+1 = 0xFC`（BIT2=1）、`MCUFWDL+2 = 0x03` |

### 4.4 RF 芯片本身有响应

部分 RF 寄存器写入后完美保持：

```
RF[0x08] 0x84000 ✓   RF[0x57] 0xD0000 ✓   RF[0x58] 0xBE180 ✓
RF_CTRL(0x001F) = 0x07（RF_EN|RF_RSTB|RF_SDMRSTB）
```

说明 LSSI 三线接口正常、RF 芯片有供电，但射频前端不产生/不接收能量。

---

## 5. 未实现的最后一项：IQK

`PHY_IQCalibrate_8188E` / `_PHY_IQCalibrate_8188E`（RX/TX IQ imbalance 测量与补偿）
尚未移植。**注意**：厂商在正常初始化中是把 IQK 打标记延后执行的，且 IQK 属于
精度补偿，理论上不会导致"零 PPDU"，因此不作为主要嫌疑。

---

## 6. 交付物

```
wifiin/                     C 实现（x64 + ARM64，CI 构建）
  src/phy8188e.c            初始化链、rtl_cal、rtl_powercycle
  tools/phy_stage.py        实机分阶段脚本（Python）
  tools/fw_download.py      固件下载
  tools/attack.py           deauth 构造 + 注入 + EAPOL 抓取 + pcap
  tools/handshake_to_22000.py / wpa_verify.py / selftest_crack.py
  tools/test_bringup_seq.py 离线序列回归
  docs/hw-findings.md       逐条踩坑记录
  docs/status-report.md     本文件
```

CI 四道闸门（全部无需硬件）：

1. 构建 `wifiin.exe`（x64 + ARM64）
2. `wifiin.exe selftest`
3. `tools/test_bringup_seq.py`（回放 + C dry-run 轨迹断言）
4. `tools/attack.py --selftest`（deauth 帧 / 描述符 / EAPOL 定位，17 项）

---

## 7. 后续路径

1. **换一颗同型号模块**：若新款可用，本工具链无需改动即可验证到射频环节
2. **确认天线连接**：若模块天线虚焊/未接，会精确表现为"双向零能量"
3. **Golden Reference**：在 Linux 主机上用 `rtl8188eus` + `usbmon` 抓一份初始化
   USB 流，与本实现逐包对比，可定位任何剩余差异
4. **移植 IQK**：最后一块未实现的软件因素