# wifiin — RTL8188EUS 在 Windows 上的原生（WinUSB）802.11 工具

在 **Windows 11 ARM64**（Snapdragon 860 / Xiaomi Pad 5）上实机跑通的 RTL8188EUS
（`USB\VID_0BDA&PID_8179`）用户态驱动，零第三方依赖（不用 libusb、不用 WSL）。

目标场景：monitor 抓包 + 802.11 帧注入（deauth / beacon / probe），用于授权的
无线安全测试。

```
wifiin.exe info                      列出设备与 SYS_CFG
wifiin.exe reg <hex>                 读 32-bit 寄存器
wifiin.exe fw <rtl8188eufw.bin>      下载固件
wifiin.exe init <poweron.bin>        回放上电序列表
wifiin.exe bringup <tables> <fw> <ch>  完整初始化（上电/队列/固件/MAC/BB/RF/信道）
wifiin.exe tx <ch>                   发 10 个 WifiIn-Test 信标
wifiin.exe mon <out.pcap> [sec]      监听抓包（radiotap）
wifiin.exe deauth <bssid> <sta> [n]  注入 deauth
wifiin.exe beacon <bssid> <ssid> <ch>
wifiin.exe probe <ssid>
wifiin.exe selftest                  离线自测（无需硬件）
```

## 1. 准备

```powershell
# 固件（自动下载 + SHA256 校验，13904 字节）
powershell -NoProfile -ExecutionPolicy Bypass -File tools\fetch_firmware.ps1

# 驱动（首次，需管理员；WinUSB 自签 + 安装）
powershell -NoProfile -ExecutionPolicy Bypass -File driver\install.ps1
```

`install.ps1` 内部流程：生成自签证书 → 导入 `Root`/`TrustedPublisher` →
生成 catalog → 签名 → `pnputil /add-driver wifiin-winusb.inf /install`。

**注意**：设备被 WinUSB 独占后，**不会**出现在「网络适配器」里，这是设计如此，
不是故障。上网请用机器自带的无线网卡。

## 2. 构建

云端 CI 已产出 x64/ARM64 二进制（见 Actions artifacts）。本地构建：

```powershell
cmake -S . -B build -A ARM64
cmake --build build --config Release --parallel
build\Release\wifiin.exe selftest      # 应输出 [PASS] selftest
```

## 3. 使用

```powershell
# 完整初始化到信道 1
wifiin.exe bringup .\tables .\firmware\rtl8188eufw.bin 1

# 验证射频：发送信标后扫描
wifiin.exe tx 1
netsh wlan show networks mode=bssid | findstr WifiIn-Test

# 抓包（radiotap，可直接喂 wireshark / 本项目转换器）
wifiin.exe mon cap.pcap 60

# 注入 deauth
wifiin.exe deauth 50:4F:3B:0B:6D:0E FF:FF:FF:FF:FF:FF 8
```

## 4. 破解链路（纯 Python，不依赖 hcxtools/hashcat）

```powershell
python tools\handshake_to_22000.py cap.pcap cap.22000    # pcap -> hashcat 22000
python tools\wpa_verify.py cap.22000 --dict rockyou.txt   # 字典校验/破解
python tools\wpa_verify.py cap.22000 "某个口令"            # 单口令验证
```

离线自测（生成合成握手 → 转换 → 校验闭环）：

```powershell
python tools\selftest_crack.py     # 期望 [PASS] 闭环自测
```

## 5. 回归测试（不需要硬件）

```powershell
python tools\test_bringup_seq.py   # 断言每一条寄存器写落到正确地址
```

覆盖内容：BB 表必须落在 `0x800-0xFFF`（绝不能碰 `0x1000+` 固件 RAM）、
MAC 表落在 `0x000-0x7FF`、RF 走 `0x840` 三线、固件按 4KB 分页 + 196 字节块、
校验标志 `FWDL_ChkSum_rpt = BIT(2)`。

## 6. 已知坑（全部实机踩过，见 docs/hw-findings.md）

| 症状 | 根因 |
|---|---|
| 每次寄存器写要 1 秒 / 偶发挂死 | 句柄以 `FILE_FLAG_OVERLAPPED` 打开，control/bulk 必须传 `OVERLAPPED` |
| 芯片被写死，后续读超时 | `REG_CR` 读回是 `0xEAEA`，不能 read-modify-write，要写绝对掩码 `0x033F` |
| 固件"下载成功"但不起作用 | 固件镜像前 **32 字节是厂商头**；校验位是 **BIT(2)** 不是 BIT(6) |
| TX 只吃 2~3 帧 | ①描述符缺 `OFFSET=32<<16` 与 XOR 校验和 ②BB 表地址误加 `0x800` 把固件 RAM 覆盖了 |
| 收不到任何帧、扫不到信标 | 未使能 RF：`RF_CTRL(0x001F)=0x07`、`FUNC_EN |= BIT13` |
| 设备掉出总线（`CM_PROB_PHANTOM`） | 写错寄存器导致；`pnputil /restart-device`，无效则物理拔插 |

## 7. 目录

```
src/            驱动实现（usb_rtl8188 / fwdl / phy8188e / tx / rx / pcap / frame）
tables/         从厂商驱动抽取的初始化表（bb_phy 191 / bb_agc 128 / mac 90 / rf 92 / poweron 8）
tools/          Python 工具链（序列回归、抓包转换、口令校验、固件下载）
driver/         WinUSB INF + 签名 + 安装脚本
docs/           实机结论（hw-findings.md）
```

## 8. 回滚

```powershell
pnputil /delete-driver oem125.inf /uninstall /force
```
