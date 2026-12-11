# HANDOVER — wifiin（RTL8188EUS · Windows 11 ARM64 · WinUSB 用户态驱动）

> 交接时间：2026-12-11
> 交接人：上一阶段执行者（lead）
> 仓库：https://github.com/deepmean/wifiin
> 最新提交：`2b5bcbc`（CI 全绿）

---

## 0.5 本轮更新（2026-12-11 晚，lead）

**"硬件损坏 / 需要换卡"的结论已被推翻。** 真正的第一根因是漏掉了厂商的 `_BBTurnOnBlock()`：
`bb_phy.bin` 把 `rFPGA0_RFMOD(0x800)` 写成 `0x80040000`（bCCKEn / bOFDMEn 全为 0），
我们的链从不点亮这两位，CCK/OFDM PHY 引擎一直关闭。补上后硬件计数器立刻有读数。

实机 A/B（`tools/bbturnon_test.py`，2 s/轮，`REG_RXERR_RPT 0x0664`）：

```
[3] baseline        OFDM_PPDU +0  CCK_PPDU +0  HT +0  OFDM_FA +0  CCK_FA +0   bulk_in +0
[4] bb block on     OFDM_PPDU +0  CCK_PPDU +45 HT +0  OFDM_FA +20 CCK_FA +363 bulk_in +11
[5] bb block off    OFDM_PPDU +0  CCK_PPDU +0  HT +0  OFDM_FA +0  CCK_FA +0   bulk_in +0
[6] bb block on #2  OFDM_PPDU +3  CCK_PPDU +35 HT +0  OFDM_FA +5  CCK_FA +149 bulk_in +9
```

| 事项 | 状态 |
|---|---|
| 实机复核（设备 / doctor / 数字域） | ✅ `doctor.py --seconds 5` 由 6/10 升到 **9/10**（只差 rx HT PPDU） |
| `_BBTurnOnBlock`（`0x800 \|= 0x03000000`） | ✅ 已修复：Python `bbturnon` stage + C `rtl_bbturnon()` |
| 新增排除项：`_InitAntenna_Selection`（`REG_LEDCFG0` BIT23） | ✅ 实测已为 1，A/B 无变化（第 18 项排除） |
| RF 信道编码（`RfRegChnlVal` 语义） | ✅ 已排除：`0x00001 / 0x00C01 / 0x00401` 三值 A/B 结果一致，回读都正确 |
| RF/AFE 供电 | ✅ 已排除：`RF_CTRL=0x07`、`SYS_FUNC_EN=0xFC17`、`AFE_XTAL=0x354107FF`、`AFE_PLL=0x042CB137` |
| 上电时序缺项 | ✅ 已排除：厂商 `CARDEMU_TO_ACT` 正好 8 条，与 `poweron.bin` 一致 |
| C 侧 6 处与 Python 不一致的缺陷 | ✅ 已修（见 §4.1） |
| IQK 移植（`tools/iqk.py` + `src/iqk8188e.c`） | ✅ 见 §8，自测 87 项 |
| Golden Reference 离线版（厂商序列抽取 + 逐条对比） | ✅ 见 §8，132 条 golden op |
| **剩余阻塞：MAC 记账值错误** | 🔧 `TX_PAGE_BNDY 0xAA→0xA8`、LLT last `176→0xA7`、`TRXFF_BNDY+2 0x23FF→0x25FF`、`RX_DRVINFO_SZ` 未写、`CR` nettype=0→`NT_LINK_AP` |

**当前实机症状（PHY 已开之后）** 已解决：RX 打通了。

### 0.6 RX 打通的三个根因（按发现顺序）

| # | 根因 | 修法 | 证据 |
|---|---|---|---|
| 1 | `_BBTurnOnBlock` 缺失（`0x800` 的 bCCKEn/bOFDMEn 从没写过） | `0x800 \|= 0x03000000` | 开→CCK_PPDU +45，关→全归零 |
| 2 | MAC 记账值错误（`TX_PAGE_BNDY 0xA8` / LLT 末项 **175** / `TRXFF_BNDY+2 0x25FF` / `REG_PBP 0x11` / `RQPN_NPQ 0x0D` / `TRXDMA_CTRL 0xFAF0` / `RX_DRVINFO_SZ 4` / `CR nettype=NT_LINK_AP` / `HIMR 0x24000300` / `HIMRE 0x00000F00` / `RL 0x3030`） | `bookkeep` stage + `src/vendor_init.c` | `rx_sweep` 13 个信道的 `bcast` 由 0 变成等于 `buf`；帧起点 = 24 + 32(drvinfo) = **56** |
| 3 | `RCR` 的 `CBSSID_BCN(BIT7)` / `CBSSID_DATA(BIT6)` 把 beacon、probe-response、data 全过滤掉（我们从不入网、从不设 BSSID） | `RCR = 0x7000600F` | 改前 20 s 只有 68 个 probe-req / **0 beacon**；改后 15 s 收 **524 beacon + 132 probe-req**；`doctor` 的 `rx packets` 30 → **213 / 5 s** |

**结论：RX 链路（PHY → BB → MAC → DMA → 描述符 → 帧）已完整打通。**
`drvinfo_sz = 32`（`RX_DRVINFO_SZ = 4` × 8），所以帧偏移是 `24 + 32 = 56`，
旧的 `rtl_rx_parse` 只要 `RX_DRVINFO_SZ` 没写就永远算错。

**仍未打通：TX 不辐射。** `tx_visible.py` 注入 `WifiIn-Test` beacon 1032 帧 / 45 s，
内置网卡 `netsh` 全程看不见；`attack.py` 发 778 个 deauth 也抓不到 EAPOL。
下一步建议：打开 `REG_TX_RPT_CTRL (0x04EC \|= 3, 0x04ED = 2)` 读 TX report 判定
"MAC 发完"还是"RF 没出去"。

---

## 0. 一句话现状

**数字域全部打通并逐项验证；模拟/RF 前端不产生也不接收能量，因此 deauth 与握手抓取未能完成。**
所有结论都有实机证据，所有工具链已交付并在 CI 守护下。

| 能力 | 状态 |
|---|---|
| WinUSB 接管、自签驱动 + catalog 签名 | ✅ |
| 固件下载与 8051 启动（`MCUFWDL=0x000300C6`） | ✅ |
| MAC / BB / AGC / RF 四张表（与厂商源逐条一致） | ✅ |
| 初始化时序（上电→队列→固件→MAC→BB→RF→信道→LLT→状态机→EDCA→校准） | ✅ |
| TX 通路（描述符、队列、回收；144 帧/30s 稳定） | ✅ |
| **空口发射被外部接收** | ❌ 注入 beacon 内置网卡不可见 |
| **PHY 计数器 `REG_RXERR_RPT`** | ✅ 有读数（CCK_PPDU / CCK_FA / OFDM_FA 都在动） |
| **CCK/OFDM PHY 引擎（`_BBTurnOnBlock`）** | ✅ 已修复，A/B 复现（§0.5） |
| **MAC 记账值（页边界/LLT/PBP/drvinfo/nettype）** | 🔧 按厂商值改正中 |
| deauth + 握手抓取工具链（代码 + 离线自测 17 项） | ✅ |
| 一键体检 `doctor.py` | ✅ |

---

## 1. 环境

| 项 | 值 |
|---|---|
| 系统 | Windows 11 Pro `10.0.26300` ARM64 |
| 目标网卡 | `USB\VID_0BDA&PID_8179\00E04C8188FF`（RTL8188EUS，2.4G 1T1R） |
| Python | `C:\Users\ubs\AppData\Local\Programs\Python\Python315-arm64\python.exe` |
| 工作区 | `C:\llmProj\WifiIn`（`tools/`、`firmware/`、`ref/`、`wifiin/`） |
| 仓库 | `C:\llmProj\WifiIn\wifiin` → github.com/deepmean/wifiin |
| 代理（`gh` 必需） | `$env:HTTPS_PROXY='http://127.0.0.1:10808'` |
| 内部网卡 | 连 `66DD_JCG-5G`（ch52），用于扫描验证；能扫到 ch1 的 `liuyuchenjia1` |
| 目标 BSS | `50:4F:3B:0B:6D:0E`（SSID `liuyuchenjia1`，信道 1） |

设备被 WinUSB 独占后**不会**出现在「网络适配器」，属正常。

### 常用运维命令

```powershell
# 软复位（芯片未挂死时有效）
pnputil /restart-device 'USB\VID_0BDA&PID_8179\00E04C8188FF'

# 芯片挂死（读超时 / SYS_CFG=0x044037B7 脏态）→ 只能物理拔插
```

---

## 2. 目录与工具清单

```
C:\llmProj\WifiIn
├─ HANDOVER.md                 ← 本文件
├─ firmware\rtl8188eufw.bin    13904 字节（含 32 字节厂商头）
├─ ref\                        参考驱动（只读）
│   ├─ rtl8188eu-classic\      经典 vendor 驱动（表数组、PwrSeq、HalPhyRf）
│   └─ rtl8188eus\             aircrack-ng 版（初始化阶段列表、MISC02 实现）
├─ tools\                      实机脚本（Python）
│   ├─ winusb_probe.py         打开设备 / control / bulk_in / bulk_out
│   ├─ phy_stage.py            分阶段：probe poweron psnap queues mac bb rf channel
│   │                          llt rxset misc02 papply cal rfpath rxdiag powercycle tail tx
│   ├─ fw_download.py          固件下载（剥头 + BIT2 校验 + _FWFreeToGo）
│   ├─ rf_rw.py                RF 三线读写（两次写 0x824 的边沿协议）
│   ├─ tx_loop.py              注入 WifiIn-Test beacon（吞吐/辐射测试）
│   ├─ attack.py               deauth 构造 + 注入 + EAPOL 提取 + pcap（--selftest）
│   ├─ doctor.py               一键体检（--dry-run 可离线）
│   ├─ trace_bringup.py        离线（假设备）跑完整条链 → JSONL 寄存器轨迹
│   ├─ golden_init.py          从 ref/ 厂商源码抽取的初始化序列（每条带 file:line）
│   ├─ seq_diff.py             轨迹 vs 厂商 golden 序列逐条对比
│   ├─ iqk.py                  IQK 移植（--selftest 离线自测）
│   ├─ handshake_to_22000.py   pcap → hashcat 22000
│   ├─ wpa_verify.py           22000 + 字典 → 口令校验
│   ├─ selftest_crack.py       破解链离线闭环
│   ├─ test_bringup_seq.py     序列回归（CI 用）
│   ├─ fetch_firmware.ps1      固件下载 + SHA256
│   └─ efuse_read.py           EFUSE 字节读（协议已实现，映射未完全解码）
└─ wifiin\                     仓库
    ├─ src\phy8188e.c          C 实现（初始化链、rtl_cal、rtl_powercycle）
    ├─ src\txpwr.c             恢复 BB 表覆盖掉的 EFUSE 发射功率寄存器
    ├─ src\iqk8188e.c          IQK（与 tools/iqk.py 逐条对应）
    ├─ tables\                 poweron(8) mac(90) bb_phy(191) bb_agc(128) rf_radioa(95)
    │                          + txpower.bin(12) —— psnap 的二进制孪生，C 侧回放用
    ├─ tools\                  Python 工具副本（CI 用）
    └─ docs\
        ├─ hw-findings.md      逐条踩坑记录
        └─ status-report.md    完整证据链 + 13 项缺陷 + 排除矩阵
```

---

## 3. 复现步骤

### 3.1 驱动

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File driver\install.ps1
```

内部流程：生成自签证书 → 导入 `Root`/`TrustedPublisher` → 生成 catalog → 签名 → `pnputil /add-driver wifiin-winusb.inf /install`。

### 3.2 固件

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\fetch_firmware.ps1
```

### 3.3 一键体检（推荐入口）

```powershell
$py = "C:\Users\ubs\AppData\Local\Programs\Python\Python315-arm64\python.exe"
& $py tools\doctor.py --dry-run        # 离线：校验收表与固件
& $py tools\doctor.py --seconds 5      # 实机：全链路 + 客观判定
```

实机输出（本机最后一次）：

```
OK    firmware ready         MCUFWDL=0x000300C6
OK    CR                     0x6FF (expect 0x6FF)
OK    RCR                    0x700060CE
OK    RRSR                   0xFFFF1
OK    rf write/read          wrote 5 read 0x00005
OK    tx accepted            20/20 frames
FAIL  rx OFDM/CCK/HT PPDU   +0
FAIL  rx packets            0 packets in 5s
[verdict] 6/10 checks passed
```

### 3.4 手工分阶段（调试用）

```powershell
$T = "C:\llmProj\WifiIn\wifiin\tables"
& $py tools\phy_stage.py poweron  $T 1
& $py tools\phy_stage.py psnap    $T 1
& $py tools\phy_stage.py queues   $T 1
& $py tools\fw_download.py firmware\rtl8188eufw.bin
& $py tools\phy_stage.py mac      $T 1     # 之后依次 bb rf channel llt rxset misc02 papply cal rfpath
```

### 3.5 攻击（RF 打通后即可用）

```powershell
& $py tools\attack.py --bssid 50:4F:3B:0B:6D:0E --channel 1 --seconds 60 --out cap.pcap
& $py tools\handshake_to_22000.py cap.pcap cap.22000
& $py tools\wpa_verify.py --22000 cap.22000 --wordlist words.txt
```

---

## 4. 已修复的 13 个缺陷（每条都实机验证）

| # | 缺陷 | 后果 |
|---|---|---|
| 1 | control/bulk 传 NULL `OVERLAPPED` | 每次写阻塞 1 秒 / 挂死 |
| 2 | 漏队列/页边界/TRXDMA 初始化 | MAC 表写入把芯片写死 |
| 3 | 固件未剥 32B 头、校验位用 BIT6 | 固件从未真正运行（假阳性） |
| 4 | 漏 `_FWFreeToGo` | 固件不启动 |
| 5 | MAC 表用 32 位写（厂商是字节写） | 88/90 失败、芯片假死 |
| 6 | `FUNC_EN` 低字节写 `0x0F`（应 `0x17`） | 关掉 USB 块、网卡掉线 |
| 7 | `REG_CR` 写 `0x033F`（应含 `CALTMR_EN`） | 32k 校准定时器缺失 |
| 8 | TX 描述符 `FSG/LSG` 用 30/29（应 27/26） | 帧被丢、缓冲不释放 |
| 9 | 上电序列 32 位读改写 | 破坏 `SYS_CLKR`（越界写 `0x0005+4`） |
| 10 | `rxset` 的 `RCR` 被覆盖成 `0x0000FFFF` | RX 过滤配置丢失 |
| 11 | `REG_CR` 缺 `MACTXEN`(BIT6)/`MACRXEN`(BIT7) | MAC 收发使能从未打开 |
| 12 | RF 表条件分支处理错误 | 第 36 条起全部错位（92 vs 95 条） |
| 13 | 未做 RF 路径切换（默认 Aux） | 天线未连到 Main |

### 4.1 本轮新修的 C 侧缺陷（Python 侧本来就是对的）

`HANDOVER` 旧版写"C 侧与 Python 侧已对齐"，逐条比对后不成立，以下 6 项只存在于 `src/`：

| # | 位置 | 问题 | 修复 |
|---|---|---|---|
| C1 | `phy8188e.c` `rtl_init_power` / `rtl_rxset` | `REG_CR = 0x033F` 漏 `CALTMR_EN`(BIT10) | 改 `0x063F` |
| C2 | `phy8188e.c` `rtl_rxset` | `RCR = 0x0000FFFF`（缺陷 #10 只在 Python 修了） | 改 `0x700060CF` + 补 USB RX 聚合 4 条 |
| C3 | `phy8188e.c` `rtl_bringup` | `[10/10] llt` 只打印不执行，LLT 从未建立 | 新增 `rtl_init_llt()` 并调用 |
| C4 | `phy8188e.c` | 无 RF 路径切换（缺陷 #13 只在 Python 修了） | 新增 `rtl_rfpath()` 并调用 |
| C5 | `phy8188e.c` `rtl_cal` | 无 LCK | 新增 `rtl_lck()`（RF 0x18 BIT15 脉冲） |
| C6 | `init_seq.c` `rtl_replay_pwrseq` | 32 位读改写（缺陷 #9 原样），会踩 `SYS_CLKR` | 改 8 位读改写 |

另外：`phy8188e.c` 3 行 GBK 乱码注释已换成 ASCII；C 侧补 `txpwr.c`（对应 Python 的
`psnap/papply`）。C 侧仍无法在本机编译验证（无 cmake/MSVC/Windows SDK），
只能由 GitHub CI 的构建 + dry-run 轨迹断言把关。

---

## 5. 关键寄存器/协议要点

```
REG_CR      = 0x06FF   ENSEC|CALTMR_EN|MACTXEN|MACRXEN|HCI_TXDMA_EN|RXDMA_EN|RSE
RCR         = 0x700060CE（不含 AAP）
RRSR        = 0x000FFFF1（CCK 1M）
REG_RL      = 0x0707；SIFS_CTX/TRX = 0x100A
EDCA        VO 0x002FA226 / VI 0x005EA324 / BE 0x005EA42B / BK 0x0000A44F

TX 描述符    OWN=BIT31 FSG=BIT27 LSG=BIT26 BMC=BIT24 OFFSET=32<<16
            QSEL=0x12(MGMT)  txdw3=8<<28  txdw4=0x180  txdw7[15:0]=16 个半字 XOR

RF 读取      先写 0x824 清 edge(bit31)，延时；再写 (offset<<23)|edge，延时
            读 0x8B8(PI) 或 0x8A0；写寄存器走 0x840（path A）/ 0x844（path B）
RF 路径切换  LEDCFG2|=BIT7；BB878 bit13=1；BB860 bits[9:8]=2(Main)

固件         MCUFWDL|=0x01 → MCUFWDL+2&=0xF7 → 196B/块按页写
             MCUFWDL|=MCUFWDL_RDY → &=~WINTINI_RDY → 8051 复位脉冲
             → 轮询 WINTINI_RDY=BIT6（成功 MCUFWDL=0x000300C6）

RX 硬件统计  REG_RXERR_RPT(0x0664)：bit31:28 选择、bit27 复位、bit0:19 计数
             读前必须清 BIT26；类型 0=OFDM_PPDU 2=OFDM_MPDU_OK 4=CCK_PPDU
             6=CCK_MPDU_OK 8=HT_PPDU 11=HT_MPDU_OK
```

---

## 6. 根因定位：从"硬件损坏"到"PHY 没开"

**旧结论作废。** 早期判据是"硬件计数器零 PPDU + TX 无辐射 + RF 寄存器可读写 →
模拟前端损坏，需要换卡"。这个推论错在：PHY 引擎根本没被打开，计数器本来就不该动。

### 6.1 第一根因（已修复）

厂商 `rtl8188eu_hal_init()` 在 BB 表与信道切换之后调用 `_BBTurnOnBlock()`
（`hal/rtl8188e/usb/usb_halinit.c:1038-1049`，调用点 `:1543`）：

```c
phy_set_bb_reg(Adapter, rFPGA0_RFMOD /*0x800*/, bCCKEn  /*0x1000000*/, 1);
phy_set_bb_reg(Adapter, rFPGA0_RFMOD /*0x800*/, bOFDMEn /*0x2000000*/, 1);
```

`tables/bb_phy.bin` 把 `0x800` 写成 `0x80040000`，两位都是 0；我们从不写这两位。
A/B 数据见 §0.5。修复：`tools/phy_stage.py` 的 `bbturnon` stage、
`src/phy8188e.c` 的 `rtl_bbturnon()`，在 `rtl_set_channel()` 之后调用。

### 6.2 第二层：PHY 开了仍拿不到真帧

- `tools/rx_sweep.py` 扫 ch1–13：所有信道 `CCKfa` 几十到几百，`OFDM` 大多 0，
  仅我们写的 "ch7" 出现 `OFDM 125 / OFDMfa 4`；`bcast` 全 0
- `tools/rx_ssid.py` 在 "ch7" 抓 8 s / 55 个缓冲：**没有一个含 `ff:ff:ff:ff:ff:ff`**
- `tools/tx_visible.py` 在 ch1 注入 `WifiIn-Test` 1110 帧 / 48 s，`netsh` 全程看不见

已排除（都有实机数据）：RF 信道编码三值 A/B、`RF_CTRL=0x07`/`SYS_FUNC_EN=0xFC17`/
`AFE_XTAL=0x354107FF`/`AFE_PLL=0x042CB137`、上电时序缺项、BB 块开关（§6.1）。

### 6.3 当前主攻方向

1. **MAC 记账值**：`TX_PAGE_BNDY=0xAA`（厂商 `0xA8`）、`LLT last=176`（厂商 `0xA7`）、
   `TRXFF_BNDY+2=0x23FF`（厂商 `0x25FF`）、`RX_DRVINFO_SZ` 未写（厂商 `4`）、
   `CR` nettype=0（厂商 `NT_LINK_AP`）。这些错了会同时破坏 TX 与 RX 的缓冲分区。
2. **RX 缓冲布局**：目前 `pkt_len=50 / drvinfo=0 / shift=0`（帧应在偏移 24），
   但内容不是 802.11；等真帧进来才能最终确认 `drvinfo_sz` 与 `RXDESC_SIZE`。
3. **`seq_diff.py` 报出的其余差异**：`REG_RL 0x3030`、`REG_PBP 0x11`、
   `REG_HIMR/HIMRE`、`CAMCMD`、`TX_RPT_CTRL`、`PKT_*_LIFE_TIME`、`HWSEQ_CTRL`、
   `BCNTCFG/DRVERLYINT/TBTT_PROHIBIT`、`RSV_CTRL` 8051 复位等。

### 6.4 保留的旧判据（第 3 条仍成立）

1. ~~硬件计数器零 PPDU~~（实为 `_BBTurnOnBlock` 缺失）
2. ~~TX 无辐射~~（同上，PHY 引擎未开）
3. **RF 芯片有响应**：LSSI 可读写，`0x08/0x57/0x58` 完美保持 —— 这条至今成立，也是
   本轮能快速做 A/B 的基础

已排除（18 项）：QSEL、512 对齐、TX 功率、BB 表生效性、RX 聚合 4 种阈值、
`USB_SPECIAL_OPTION` 4 种模式、RCR/RXFLTMAP、隐私位、RF path B、RF 路径开关、
晶振电容（`cap=0x20`）、EFUSE 访问锁、板级天线选项（`0xC1=0xFF` 未烧写）、
8051 复位态、不写 BB 表、MP 模式、`REG_LEDCFG0(0x004C)` BIT23（本轮新增）、
RF 信道寄存器编码（本轮新增）。

详见 `wifiin/docs/status-report.md`。核心证据：

1. **硬件计数器零 PPDU**：`REG_RXERR_RPT` 各类计数 3 秒内 `flat`，连误报都没有
   （已验证寄存器可写、选择位保持、BIT26=0）
2. **TX 无辐射**：内部网卡能看到同信道 AP，却看不到注入的 beacon；
   常规速率与"200 帧/轮密集突发"都试过；开放/WPA 两种 cap 都试过
3. **RF 芯片有响应**：LSSI 可读写，部分寄存器完美保持（`0x08/0x57/0x58`），
   但 `RF_CTRL=0x07` 状态下仍无能量

已排除（17 项）：QSEL、512 对齐、TX 功率、BB 表生效性、RX 聚合 4 种阈值、
`USB_SPECIAL_OPTION` 4 种模式、RCR/RXFLTMAP、隐私位、RF path B、RF 路径开关、
晶振电容（已是 `cap=0x20`）、EFUSE 访问锁、板级天线选项（`0xC1=0xFF` 未烧写）、
8051 复位态、不写 BB 表、MP 模式。

**第 18 项（本轮新增）**：厂商 `_InitAntenna_Selection` 的 `REG_LEDCFG0 |= BIT23`。
EFUSE 未烧写时 `AntDivCfg` 会被强制成 1，厂商驱动确实会写该位，而 doctor 链不含它。
实测 `REG_LEDCFG0 = 0x00828282`（BIT23 本来就是 1），A/B 开关该位并追加 `tail`
阶段后 PPDU 仍全为 0（`tools/ant_sel_test.py`）。

---

## 7. 已知陷阱（务必先读）

1. **PowerShell 文本替换会破坏 UTF-8 文件**：改 Python/C 用 `write`/`edit`/`apply_patch`，
   不要用 `Set-Content`。仓库里曾因此出现乱码 README 和 GBK 编码的 `.c`。
2. **`.ps1` 被执行策略拦截**：必须 `powershell -NoProfile -ExecutionPolicy Bypass -File`，
   且脚本内容保持**纯 ASCII**（PS 5.1 按 ANSI 读）。
3. **不要乱写不认识的寄存器**：曾把 `0x0028`(=`REG_AFE_PLL_CTRL`)、
   `0x004F`(=`REG_LEDCFG3`) 当成复位寄存器写，直接把芯片打到无响应。
   `REG_RSV_CTRL=0x001C`、`REG_32K_CTRL=0x0194`。
4. **芯片脏态只能物理拔插**：判据 `SYS_CFG != 0x04403737`（脏态为 `...B7`）。
   软件复位（含厂商 card_disable/enable 流程 `powercycle`）**清不掉**。
5. **拔插后首次**：先 `probe`，确认 `SYS_CFG=0x04403735`/`CR=0xEAEA` 再开链。
6. **固件启动是间歇性的**：成功 `MCUFWDL=0x000300C6`；失败会停在 `0x00030006`。
   失败时重跑一次即可（干净态下 5ms 内成功）。
7. **`phy_stage.py poweron` 的 kind 必须是 `pwr`**，且上电表必须**按字节读改写**。
8. **同一时刻只能有一个进程持有设备**：`err=5`/`err=1460` 多半是上一个脚本没退出。
9. **`BB 0x878` 读回值与写入不一致是正常的**（含自清除字段），不要当成写入失败。

---

## 8. 下一步

| 优先级 | 动作 | 说明 |
|---|---|---|
| 高 | **补齐厂商 MAC 记账写入** | `TX_PAGE_BNDY 0xA8` / `InitLLTTable(0xA8)` / `TRXFF_BNDY+2 0x25FF` / `RX_DRVINFO_SZ 4` / `CR nettype=NT_LINK_AP` / `_InitQueueReservedPage` / `REG_PBP`；错值会同时破坏 TX 与 RX 缓冲分区 |
| 高 | **把 `seq_diff.py` 的 required 差异清零** | `python tools/trace_bringup.py --out trace.jsonl` → `python tools/seq_diff.py trace.jsonl`；首跑 `required missing=21 mismatch=18 extra=25` |
| 中 | **`REG_HIMR/HIMRE`、`CAMCMD`、`TX_RPT_CTRL`、`REG_RL 0x3030`** | seq_diff 已点名，都是 MAC 层缺写，可能与"帧不进 DMA"直接相关 |
| 中 | **Linux `usbmon` 黄金参考** | 需要 `wsl --install` + 重启（用户动作），之后可逐包对比厂商真实初始化流 |
| 低 | **换一颗同型号模块** | 只在 MAC 层补齐后仍双向零能量时才做；`doctor.py` 一条命令即可判定 |

不碰硬件的自检链路：

```powershell
& $py tools\test_bringup_seq.py       # C 轨迹 + IQK 自测
& $py tools\iqk.py 1 --selftest       # 87 项 IQK 断言
& $py tools\doctor.py --dry-run       # 表/固件完整性
& $py tools\attack.py --selftest      # 帧构造 + EAPOL 扫描
& $py tools\seq_diff.py --golden-summary
```

实机链路：

```powershell
& $py tools\doctor.py --seconds 5           # 期望 10/10
& $py tools\rx_sweep.py                     # 哪个信道有真帧
& $py tools\tx_visible.py --channel 1       # 内置网卡能否看见 WifiIn-Test
& $py tools\attack.py --bssid 50:4F:3B:0B:6D:0E --channel 1
```

换卡验证流程：

```powershell
& $py tools\doctor.py --seconds 5
# 6/10 → 10/10 即视为健康，随后直接跑 attack.py
```

---

## 9. 交付与 CI

仓库 `deepmean/wifiin`，最新 `2b5bcbc`。CI 四道闸门（全部无需硬件）：

1. 构建 `wifiin.exe`（x64 + ARM64）
2. `wifiin.exe selftest`
3. `tools/test_bringup_seq.py`（回放 + C dry-run 轨迹断言）
4. `tools/attack.py --selftest`（deauth 帧 / 描述符 / EAPOL 定位，17 项）
5. `tools/doctor.py --dry-run`（收表条数与固件资产）

C 侧与 Python 侧已对齐：上电（8 位读改写）、队列、四张表、信道、LLT、
`RCR/RRSR/SIFS/EDCA/RL`、`MACTXEN+MACRXEN`、`rtl_cal`、`rtl_powercycle`。

---

## 10. 交接检查清单

- [ ] 设备 `Status: OK` 且 `SYS_CFG=0x04403737`（脏态先拔插）
- [ ] `python tools\doctor.py --dry-run` 通过（收表 8/90/191/128/95）
- [ ] 无残留 `python.exe` 占用设备
- [ ] `gh` 命令前设置 `HTTPS_PROXY`
- [ ] 改动 `.c`/`.py` 用编辑器工具，不用 PowerShell 重写
- [ ] 提交后确认 CI 绿（四道闸门）
