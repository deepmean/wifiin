# MAC bookkeeping pass (stage "bookkeep") -- result note

Vendor reference: `ref/rtl8188eus` (new driver). Old values came from
`ref/rtl8188eu-classic`, which is a different generation of the same chip
family: it uses `TX_TOTAL_PAGE_NUMBER 0xA9` / boundary `0xAA`,
`LAST_ENTRY_OF_TX_PKT_BUFFER 176` and `MAX_RX_DMA_BUFFER_SIZE 0x2400`
(`0x23FF`). That is exactly where our old `0xAA / 176 / 0x23FF` came from.

## Values now written (vendor truth)

| constant | old | new | source |
|---|---|---|---|
| RX_DMA_SIZE_88E | - | 0x2800 | rtl8188e_hal.h:114 (CONFIG_USB_HCI) |
| RX_DMA_RESERVD_FW_FEATURE | - | 0x200 | :125 |
| MAX_RX_DMA_BUFFER_SIZE | 0x2400 | 0x2600 | :127 |
| REG_TRXFF_BNDY+2 (0x0116) | 0x23FF | 0x25FF | _InitPageBoundary, usb_halinit.c:391 |
| TOTAL_PAGE_NUMBER_88E | - | 0xAF | :152 (0xB0 - 1) |
| TX_TOTAL_PAGE_NUMBER_88E | 0xA9 | 0xA7 | :156 (- BCNQ 8, WOWLAN 0) |
| TX_PAGE_BOUNDARY_88E | 0xAA | 0xA8 | :157 |
| LAST_ENTRY_OF_TX_PKT_BUFFER | 176 | 175 | hal_com_reg.h:1815 |
| REG_PBP (0x0104) | 0x00 | 0x11 | _InitTransferPageSize, hal_init.c:3471 |
| REG_RQPN_NPQ (0x0214) | w16 x2 | w8 0x0D | rtl8188eu-classic usb_halinit.c:196-198 |
| REG_RQPN (0x0200) | 0x808E000D | 0x808E000D (kept) | same, and it sums to 0xA8 |
| REG_TRXDMA_CTRL (0x010C) | 0xFFF0 | 0xFAF0 | 2 bulk OUT pipes, wifi_spec 0 |
| REG_RX_DRVINFO_SZ (0x060F) | never written | 4 | _InitDriverInfoSize |
| REG_CR nettype (0x0102) | 0x00 | NT_LINK_AP | _InitNetworkType |
| REG_HIMR / HIMRE | 0 / 0 | 0x24000300 / 0x00000F00 | _InitInterrupt |
| REG_RL (0x042A) | 0x0707 | 0x3030 | RL_VAL_STA 0x30 |

The RQPN split is self-consistent with the new boundary:
13 (HPQ) + 142 (PUBQ) + 13 (NPQ) = 168 = 0xA8 = TX_PAGE_BOUNDARY, so
InitLLTTable(0xA8) describes exactly the pages RQPN hands out. That is why
RQPN was left at the proven 0x808E000D instead of the newer driver's computed
0x80A70000 (HQ 0 pages), which would give the management queue no pages.

## Fixture facts used

`tools/pipe_enum.py` (new) reads the real interface descriptor:
interface 0 alt 0, class 0xFF, 3 endpoints -- 1 bulk IN (0x81), 2 bulk OUT
(0x02, 0x03), no interrupt IN. So OutEpQueueSel = TX_SELE_HQ|TX_SELE_NQ and
OutEpNumber = 2, and _InitQueuePriority takes the two-out-EP branch.

## Hardware result

* doctor.py: 9/10 before (quoted baseline) -> 9/10 after, only HT PPDU = 0.
* RX: real 802.11 frames now arrive. Every RX buffer has
  `ff:ff:ff:ff:ff:ff` at offset 0x3C, i.e. frame start 56 = 24-byte recv_stat
  + 32-byte drvinfo (dw0[19:16] = 4 units of 8 bytes, written by
  _InitDriverInfoSize). Frames parsed: probe requests for `CU_Pfta`,
  `66DD_JCG`, and one frame carrying DS parameter ch=1 (so the RF really is on
  channel 1).
* TX: still not radiating. 1032 injected beacons over 45 s, `netsh wlan show
  networks` never shows `WifiIn-Test`.
* seq_diff: required missing 21 -> 12, mismatch 18 -> 2.

## Still open

Only CCK frames are decoded; zero beacons/probe responses were captured in
12 s on channel 1 even though the AP is at 100% signal, HT PPDU stays 0 and
the vendor MPDU_OK counters read 0 even while frames arrive (so that counter
block is not usable here). The Python chain runs no IQK (only LCK); the C
chain does (`src/iqk8188e.c`, `tools/iqk.py`). That is the next candidate for
both the OFDM receive gap and TX radiation.