# wifiin — RTL8188EUS 在 Windows 上做真正的 802.11 注入

目标设备：`USB\VID_0BDA&PID_8179`（Realtek RTL8188EUS，设备管理器显示 `802.11n NIC`）
目标平台：Windows 11 **ARM64**（也在 x64 上工作）

## 为什么 NDIS 路线走不通，而这条路走得通

| 路线 | 能否注入 | 原因 |
|---|---|---|
| Realtek `rtwlanu` NDIS miniport | 否 | NDIS 6.x Wi-Fi 栈不暴露裸帧 TX，无 monitor/DOT11 injection 接口 |
| Npcap monitor mode | 否 | 只给 RX（radiotap），`pcap_sendpacket` 在 802.11 接口上不落到 MAC |
| 虚拟 Wi-Fi / hosted network | 否 | 由系统软 AP 实现，不接触射频帧 |
| **WinUSB + 用户态驱动（本项目）** | **是** | 8188E 是 softMAC：帧头/MAC 全在**主机侧**拼，芯片只负责 USB 搬运与射频。谁拥有 USB，谁就能发任意帧 |

关键前提：本机这颗网卡当前是 **Code 28（无驱动）**，没有 NDIS 抢占，正好可以整颗交给 WinUSB。

## 结构

```
src/usb_rtl8188.c  vendor 请求 (0xC0/0x40, bReq=0x05) + 寄存器读写 + bulk IN/OUT
src/fwdl.c         固件下载：REG_MCUFWDL(0x0080) / FW_START(0x1000) / 196B 分块 / checksum 轮询
src/tx.c           32 字节 TX 描述符 + bulk OUT 0x02（注入核心）
src/rx.c           RX 描述符解析 → radiotap → pcap
src/frame.c        deauth / beacon / probe-request 帧构造
src/pcap.c         pcap 写出（linktype 127 radiotap）
driver/            WinUSB INF + 安装脚本
```

寄存器与固件流程逐行对齐 `aircrack-ng/rtl8188eus`：
`hal/rtl8188e/rtl8188e_hal_init.c`（`_FWDownloadEnable_8188E` / `_BlockWrite` / `polling_fwdl_chksum`）、
`include/hal_com_reg.h`、`include/rtl8188e_hal.h`。

## 构建

GitHub Actions 同时产出 `x64` 与 `ARM64`：`.github/workflows/build.yml`。
本地：

```powershell
cmake -S . -B build -A ARM64
cmake --build build --config Release
```

## 绑定与使用

```powershell
# 1) 绑定 WinUSB（管理员）
.\driver\install.ps1 -EnableTestSigning   # 首次：开测试签名 → 重启
.\driver\install.ps1                      # 重启后：装 INF

# 2) 设备/寄存器/固件三连验证
.\wifiin.exe info
.\wifiin.exe reg F0
.\wifiin.exe fw rtl8188eufw.bin

# 3) 抓包
.\wifiin.exe mon cap.pcap 60

# 4) 注入
.\wifiin.exe deauth 11:22:33:44:55:66 AA:BB:CC:DD:EE:FF 64
.\wifiin.exe beacon 11:22:33:44:55:66 FreeWiFi 6
.\wifiin.exe probe MyHome
```

环境变量覆盖队列与速率：`WIFIIN_QSEL=12`、`WIFIIN_RATE=0`。

## 剩余工程（按顺序）

1. **RF/BB 上电序列**：`hal/rtl8188e/Hal8188EPwrSeq.c` 的 `WLAN_PWR_CFG` 表 + `hal8188e_phycfg.c` 的通道调谐。
   做法不是手抄，而是构建期用 `tools/gen_init_tables.py` 把 C 表机械转成二进制，由 `wifiin fw` 之后回放。
2. **EFUSE 读取**（`REG_EFUSE_CTRL=0x0030`）：拿到 MAC 地址、TX 功率、晶振校准值。
3. **TX 功率/速率表**：`Hal8188EPHYTab.c` + 每信道 `RTL8188E_CCK_* / OFDM_*`。
4. **4-way handshake 抓取 → hashcat 22000**：RX 侧已能出 pcap，Wireshark/hcxtools 直接吃。

第 1 步不做完，`deauth` 会出现"bulk OUT 成功但空口无辐射"——描述符正确、射频未上电。

