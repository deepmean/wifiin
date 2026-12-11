# wifiin — RTL8188EUS 在 Windows 上的原生（WinUSB）802.11 工具

在 **Windows 11 ARM64** 上实机跑通的 RTL8188EUS（`USB\VID_0BDA&PID_8179`）用户态驱动，
零第三方依赖：不用 libusb、不用 WSL、不用 Linux。

目标场景：monitor 抓包 + 802.11 帧注入（deauth / beacon / probe）。

---

## 当前状态（如实记录）

| 模块 | 状态 | 证据 |
|---|---|---|
| WinUSB 接管（自签驱动 + catalog 签名） | ✅ | 设备 `Status: OK`，独占打开 |
| 固件下载（剥 32B 头 + `BIT(2)` 校验 + `WINTINI_RDY`） | ✅ 间歇 | 成功时 `MCUFWDL=0x000300C6` |
| 上电序列（8 条，**8 位读改写**） | ✅ | `SYS_ISO` / `SYS_CLKR` 与厂商一致 |
| 队列 / 页边界 / TRXDMA | ✅ | `RQPN=0x808E000D`、`TRXFF_BNDY+2=0x25FF`、`TX页面边界=0xA8`、`PBP=0x11` |
| MAC 表 90 条（**字节写**） | ✅ | 90/90 无失败 |
| BB 使能 + 表 191+128 条 | ✅ | 与厂商源数组逐条一致 |
| RF 表 95 条（含 USB 条件分支） | ✅ | 见 `docs/hw-findings.md` 第 12 节 |
| 信道设置（RF 0x18 + 20MHz） | ✅ | 写 1 读 1、写 5 读 5 |
| LLT 链表 170 条 | ✅ | `LLT init: ok` |
| RCR / RRSR / SIFS / EDCA / RL | ✅ | 按 `_InitWMACSetting` 等实现 |
| `MACTXEN` + `MACRXEN` | ✅ | `REG_CR = 0x06FF` |
| EFUSE 功率快照/回写 | ✅ | `0xE00=0x30333333` 恢复成功 |
| LC 校准（LCK）+ TX report | ✅ | `RF 0x18` bit15 脉冲 |
| **TX 通路** | ✅ | 144 帧/30s，`TXPKT_EMPTY` 正常回收 |
| **RX 收包** | ❌ | 恒 0 包（配置全部核对无误） |
| **空口辐射** | ❌ | 同信道 AP 可见，但扫不到注入的 beacon |
| deauth / 握手抓取工具 | ✅ 代码 | `tools/attack.py --selftest` 17/17 |

> 收发同时不通而寄存器全部正确，详见 `docs/hw-findings.md` 的"开放问题"一节。

---

## 快速开始

### 1. 固件与驱动

```powershell
# 固件：自动下载 + SHA256 校验（13904 字节）
powershell -NoProfile -ExecutionPolicy Bypass -File tools\fetch_firmware.ps1

# 驱动：生成自签证书 -> 导入 Root/TrustedPublisher -> 生成 catalog -> 签名 -> pnputil 安装
powershell -NoProfile -ExecutionPolicy Bypass -File driver\install.ps1
```

设备被 WinUSB 独占后**不会**出现在「网络适配器」里，这是设计如此。上网请用机器自带的无线网卡。

### 2. 构建

云端 CI 已产出 x64 / ARM64 二进制（见 Actions artifacts）。本地构建：

```powershell
cmake -B build -A ARM64
cmake --build build --config Release
```

### 3. 初始化链（Python，实机）

```powershell
$py = "C:\Users\<you>\AppData\Local\Programs\Python\Python315-arm64\python.exe"
$T  = "tables"

& $py tools\phy_stage.py poweron  $T 1
& $py tools\phy_stage.py psnap    $T 1
& $py tools\phy_stage.py queues   $T 1
& $py tools\fw_download.py firmware\rtl8188eufw.bin
& $py tools\phy_stage.py mac      $T 1
& $py tools\phy_stage.py bb       $T 1
& $py tools\phy_stage.py rf       $T 1
& $py tools\phy_stage.py channel  $T 1
& $py tools\phy_stage.py llt      $T 1
& $py tools\phy_stage.py rxset    $T 1
& $py tools\phy_stage.py misc02   $T 1
& $py tools\phy_stage.py papply   $T 1
& $py tools\phy_stage.py cal      $T 1
```

其它阶段：`probe` / `tail` / `powercycle`（软件电源循环，掉电+上电）。

### 4. 注入与抓包

```powershell
# 帧格式自测（无需硬件）
& $py tools\attack.py --selftest

# 打印将要发送的帧
& $py tools\attack.py --dry-run --bssid 50:4F:3B:0B:6D:0E --channel 1

# 实机：deauth + 抓 EAPOL 到 pcap
& $py tools\attack.py --bssid 50:4F:3B:0B:6D:0E --channel 1 --seconds 60 --out cap.pcap

# pcap -> hashcat 22000 -> 校验
& $py tools\handshake_to_22000.py cap.pcap cap.22000
& $py tools\wpa_verify.py --22000 cap.22000 --wordlist words.txt
```

---

## C 实现（`wifiin.exe`）

```text
wifiin.exe info                      列出设备与 SYS_CFG
wifiin.exe reg <hex>                 读 32-bit 寄存器
wifiin.exe fw <rtl8188eufw.bin>      下载固件
wifiin.exe init <poweron.bin>        回放上电序列表
wifiin.exe bringup <tables> <fw> <ch>  完整初始化
wifiin.exe tx <ch>                   发 10 个 WifiIn-Test 信标
wifiin.exe mon <out.pcap> [sec]      监听抓包
wifiin.exe deauth <bssid> <sta> [n]  注入 deauth
wifiin.exe beacon <bssid> <ssid> <ch>
wifiin.exe probe <ssid>
wifiin.exe selftest                  离线自测
```

C 侧已实现与 Python 对等的：上电（8 位读改写）、队列、MAC/BB/RF 表、信道、LLT、
RCR/RRSR/SIFS/EDCA/RL、`MACTXEN+MACRXEN`、`rtl_cal`、`rtl_powercycle`。

---

## CI 闸门（全部无需硬件）

1. 构建 `wifiin.exe`（x64 + ARM64）
2. `wifiin.exe selftest`
3. `tools/test_bringup_seq.py` — 回放序列 + C dry-run 轨迹断言
4. `tools/attack.py --selftest` — deauth 帧/描述符/EAPOL 定位 17 项断言

---

## 关键实现细节

完整踩坑记录见 [`docs/hw-findings.md`](docs/hw-findings.md)，其中每一条都是实机验证得出的：

- 所有 control/bulk 传输必须带 `OVERLAPPED`（否则每次 1 秒/挂死）
- 固件镜像前 **32 字节厂商头必须剥掉**；校验位是 `FWDL_ChkSum_rpt = BIT(2)`
- `_FWFreeToGo`：`MCUFWDL |= RDY` → 清 `WINTINI_RDY` → 8051 复位脉冲 → 轮询 `BIT(6)`
- MAC 表必须**按字节写**；上电序列也必须**按字节读改写**（32 位会踩坏 `SYS_CLKR`）
- `REG_CR` 需要 `MACTXEN=BIT(6)` / `MACRXEN=BIT(7)`（`0x063F` 不够，要 `0x06FF`）
- TX 描述符 `FSG=BIT(27)`、`LSG=BIT(26)`（写错会只进 1 帧后卡死）
- RF 表含条件分支，USB 接口取 TRUE 分支（95 条而非 92 条），否则第 36 条起全部错位

---

## 许可

仅用于自有设备的授权测试环境。