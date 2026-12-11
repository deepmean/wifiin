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
| **CCK/OFDM PHY 引擎（`_BBTurnOnBlock`）** | ✅ 已修复（§7.1），A/B 复现 |
| **PHY 计数器 `REG_RXERR_RPT`** | ✅ 有读数（CCK_PPDU / CCK_FA / OFDM_FA 都在动） |
| **IQK（Path A 1T1R）** | ✅ 已移植（`src/iqk8188e.c` + `tools/iqk.py`，自测 87 项） |
| **RX 真帧进 DMA** | ✅ **已打通**（15 s：524 beacon + 132 probe-req，§7.3） |
| **空口发射被外部接收** | ❌ 注入 beacon 仍不可见（唯一未打通项，§7.4） |
| **MAC 记账值（页边界/LLT/PBP/drvinfo/nettype）** | ✅ 已按厂商值改正 |
| deauth + 握手抓取工具链 | ✅ 代码完成、离线自测通过（等 TX 打通即可用） |

**判定（2026-12-11 深夜更新）**：原先"模拟/RF 前端损坏、需要换卡"的判定**已被彻底推翻**。
RX 打通需要三个根因一起修：① `_BBTurnOnBlock` 缺失（§7.1）；② MAC 记账值错误（§7.3 表第 2 行）；
③ `RCR` 的 `CBSSID_BCN`/`CBSSID_DATA` 把所有 beacon 过滤掉（§7.3 表第 3 行）。
三条都修之后，15 s 内收到 524 个 beacon，RX 链路完整可用。
现在唯一未打通的是 TX 辐射（§7.4）。§4 保留的是被推翻的旧证据链，仅作对照。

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

## 4. 判定"射频前端不工作"的证据（**已于 §7 被推翻**）

> 保留本节是为了记录当时的证据与推理。结论部分请看 §7：
> 计数器为零的真实原因是 PHY 引擎（`rFPGA0_RFMOD` 的 bCCKEn/bOFDMEn）从未被打开。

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

## 6. 2026-12-11 复核与新增证据

### 6.1 实机复核（结论不变）

```
设备      USB\VID_0BDA&PID_8179\00E04C8188FF  Status=OK  Service=WINUSB
doctor    6/10（firmware 0x000300C6 / CR 0x6FF / RCR 0x700060CE / RRSR 0xFFFF1 /
          RF 写 5 读 5 / TX 20 帧全部通过；OFDM·CCK·HT PPDU 与 bulk IN 全部为 0）
```

### 6.2 新增排除项：`_InitAntenna_Selection`（REG_LEDCFG0 BIT23）

厂商 `usb_halinit.c:1085-1098` 在 `AntDivCfg != 0` 时写 `REG_LEDCFG0 |= BIT23`，
而 `rtl8188e_hal_init.c:3290-3310` 表明：EFUSE 未烧写（`0xC2 == 0xFF`）时
`TRxAntDivType = CG_TRX_HW_ANTDIV` → `AntDivCfg = 1`，即厂商驱动在本卡上**会**写该位，
而 doctor 链（poweron…rfpath）不含该写（只有 `phy_stage.py tail` 里有）。

A/B 实测（`tools/ant_sel_test.py`）：

```
REG_LEDCFG0 = 0x00828282（BIT23 已经是 1）
baseline        OFDM +0  CCK +0  HT +0  bulk_in 0
BIT23=1         OFDM +0  CCK +0  HT +0  bulk_in 0
BIT23 还原       OFDM +0  CCK +0  HT +0  bulk_in 0
BIT23=1 + tail  OFDM +0  CCK +0  HT +0  bulk_in 0
```

结论：上电自举已把 BIT23 置 1，该项**排除**，加入排除清单（第 18 项）。

### 6.3 C 侧与 Python 侧此前并未真正对齐（已修）

`HANDOVER.md` 曾写"C 侧与 Python 侧已对齐"，逐条比对后不成立。以下 6 项在
`src/` 里仍然存在，本次全部修复（Python 侧本来就是对的）：

| # | 位置 | 问题 | 修复 |
|---|---|---|---|
| C1 | `phy8188e.c rtl_init_power` / `rtl_rxset` | `REG_CR = 0x033F`，漏 `CALTMR_EN`(BIT10) | 改 `0x063F` |
| C2 | `phy8188e.c rtl_rxset` | `RCR = 0x0000FFFF`（缺陷 #10 只在 Python 修了） | 改 `0x700060CF`，并补 USB RX 聚合 4 条 |
| C3 | `phy8188e.c rtl_bringup` | `[10/10] llt` 只打印不执行，LLT 从未建立 | 新增 `rtl_init_llt()` 并调用 |
| C4 | `phy8188e.c` | 无 RF 路径切换（缺陷 #13 只在 Python 修了） | 新增 `rtl_rfpath()` 并调用 |
| C5 | `phy8188e.c rtl_cal` | 无 LCK | 新增 `rtl_lck()`（RF 0x18 BIT15 脉冲） |
| C6 | `init_seq.c rtl_replay_pwrseq` | 32 位读改写（缺陷 #9 的原样），会踩 `SYS_CLKR` | 改 8 位读改写 |

另外：`phy8188e.c` 里 3 行 GBK 乱码注释已替换为 ASCII；C 侧新增
`txpwr.c` + `tables/txpower.bin`，与 Python 的 `psnap/papply` 等价（恢复 BB 表覆盖掉的
EFUSE 发射功率寄存器）。

### 6.4 新增工具

```
tools/trace_bringup.py   离线（假设备）跑完整条链，输出 JSONL 寄存器轨迹（1172 条）
tools/seq_diff.py        与厂商 golden 序列逐条对比（见 docs/golden-init.md）
tools/golden_init.py     从 ref/ 厂商源码抽取的初始化序列（每条带 file:line）
tools/iqk.py             IQK 移植（含 --selftest）
tools/ant_sel_test.py    REG_LEDCFG0 BIT23 的 A/B 实测（工作区 tools/）
```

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

## 7. 2026-12-11 晚：根因推翻与第二层问题

### 7.1 第一根因：漏了 `_BBTurnOnBlock()`

厂商 `rtl8188eu_hal_init()` 在 BB 表与信道切换之后调用 `_BBTurnOnBlock()`
（`hal/rtl8188e/usb/usb_halinit.c:1038-1049`，调用点 `:1543`）：

```c
phy_set_bb_reg(Adapter, rFPGA0_RFMOD /*0x800*/, bCCKEn  /*0x1000000*/, 1);
phy_set_bb_reg(Adapter, rFPGA0_RFMOD /*0x800*/, bOFDMEn /*0x2000000*/, 1);
```

`tables/bb_phy.bin` 把 `0x800` 写成 `0x80040000`（两位都是 0），我们的链从不写这两位。
实机 A/B（`tools/bbturnon_test.py`，2 s/轮，`REG_RXERR_RPT 0x0664`）：

```
[2] rFPGA0_RFMOD(0x800) = 0x80040000  bCCKEn=0 bOFDMEn=0
[3] baseline        OFDM_PPDU +0  CCK_PPDU +0  HT +0  OFDM_FA +0  CCK_FA +0   bulk_in +0
[4] bb block on     OFDM_PPDU +0  CCK_PPDU +45 HT +0  OFDM_FA +20 CCK_FA +363 bulk_in +11
[5] bb block off    OFDM_PPDU +0  CCK_PPDU +0  HT +0  OFDM_FA +0  CCK_FA +0   bulk_in +0
[6] bb block on #2  OFDM_PPDU +3  CCK_PPDU +35 HT +0  OFDM_FA +5  CCK_FA +149 bulk_in +9
```

开→有、关→归零完全对应：**§4.1 的"零 PPDU"不是硬件损坏，是 PHY 引擎没开。**
修复：`tools/phy_stage.py` 的 `bbturnon` stage、`src/phy8188e.c` 的 `rtl_bbturnon()`。
修复后 `doctor.py --seconds 5` 从 6/10 升到 **9/10**（只差 rx HT PPDU）。

### 7.2 已排除的新方向（都有实机数据）

| 方向 | 方法 | 结果 |
|---|---|---|
| RF 信道寄存器编码 | `tools/rf_chnl_test.py`，三值 A/B：`0x00001` / `0x00C01`（厂商 `RfRegChnlVal` 语义）/ `0x00401` | 回读都正确，`OFDM/CCK/bcast` 结果一致 → 不是信道编码问题 |
| RF / AFE 供电 | 直接读寄存器 | `RF_CTRL(0x001F)=0x07`、`SYS_FUNC_EN(0x0002)=0xFC17`、`AFE_XTAL(0x0024)=0x354107FF`、`AFE_PLL(0x0028)=0x042CB137` 全部正常 |
| 上电时序缺项 | 对比厂商 `RTL8188E_TRANS_CARDEMU_TO_ACT` | 厂商正好 8 条，与 `poweron.bin` 的 8 条一致 |
| 天线选择 LEDCFG0 BIT23 | `tools/ant_sel_test.py` | `0x004C=0x00828282`，BIT23 本来就是 1，A/B 无变化 |
| 目标不在范围 | `netsh wlan show networks mode=bssid` | 目标 `50:4f:3b:0b:6d:0e` 在 2.4GHz **ch1、信号 100%、802.11be**，就在旁边 |

### 7.3 RX 打通（三个根因，全部实机验证）

| # | 根因 | 修法 | 实测证据 |
|---|---|---|---|
| 1 | `_BBTurnOnBlock` 缺失 | `0x800 \|= 0x03000000` | 开→CCK_PPDU +45 / 关→全归零 |
| 2 | MAC 记账值错误 | `bookkeep` stage（`0xA8` / LLT 末项 **175** / `0x25FF` / `PBP 0x11` / `RQPN_NPQ 0x0D` / `TRXDMA_CTRL 0xFAF0` / `RX_DRVINFO_SZ 4` / `CR nettype=NT_LINK_AP` / `HIMR 0x24000300` / `HIMRE 0x00000F00` / `RL 0x3030`） | `rx_sweep` 13 信道 `bcast` 由 0 变为等于 `buf` |
| 3 | `RCR` 的 `CBSSID_BCN(BIT7)`/`CBSSID_DATA(BIT6)` 过滤掉所有 beacon / probe-resp / data | `RCR = 0x7000600F` | 改前 20 s：68 probe-req、**0 beacon**；改后 15 s：**524 beacon + 132 probe-req**；`doctor` `rx packets` 30 → **213 / 5 s** |

帧布局确认：`drvinfo_sz = 32`（`RX_DRVINFO_SZ = 4` × 8），
所以 MAC 帧偏移 = `RXDESC_SIZE(24) + 32 = 56`。实测 26 帧全部落在 56，
其中有 DS Parameter = ch1 的帧，证明 RF 确实调在信道 1。

**RX 链路（PHY → BB → MAC → DMA → 描述符 → 帧）已完整打通。**

### 7.4 仍未打通：TX 不辐射

`tx_visible.py` 注入 `WifiIn-Test` beacon 1032 帧 / 45 s，`netsh` 全程看不见；
`attack.py` 发 778 个 deauth、抓 40 s，0 个 EAPOL。`doctor` 的 TX drain 是 20/20
（只证明 DMA 吃掉了描述符，不证明辐射）。

建议下一步：`REG_TX_RPT_CTRL`（`0x04EC |= 3`、`0x04ED = 2`）打开 TX report，
用 tx-ok / tx-err 位区分"MAC 发完了"与"RF 没出去"；再核 TX 描述符的
rate / format 字段与 `QSEL_MGNT → HPQ` 映射（bookkeep 后 `TRXDMA_CTRL=0xFAF0`，
mgt→queue3=HPQ 13 页，已对齐）。

---

## 8. 后续路径

1. **补齐 MAC 记账写入**（§7.4），并用 `seq_diff.py` 把 required 差异清零
2. **`REG_HIMR/HIMRE`、`CAMCMD`、`TX_RPT_CTRL`、`REG_RL 0x3030`** 等 MAC 层缺写
3. **Golden Reference（真机版）**：Linux 主机 `rtl8188eus` + `usbmon` 抓真实初始化流逐包对比
   （需 `wsl --install` + 重启）
4. **换一颗同型号模块**：只在 MAC 层补齐后仍双向零能量时才做