# Golden init reference (RTL8188EUS)

Extracted from the Realtek reference driver used as the vendor oracle:

    ref/rtl8188eus/hal/rtl8188e/usb/usb_halinit.c   rtl8188eu_hal_init()  (line 1215)
    ref/rtl8188eus/hal/rtl8188e/rtl8188e_phycfg.c   PHY_MAC/BB/RFConfig, PHY_SetTxPowerLevel, PHY_SetRFEReg
    ref/rtl8188eus/hal/rtl8188e/rtl8188e_rf6052.c   phy_RF6052_Config_ParaFile (RF_ENV dance)
    ref/rtl8188eus/hal/rtl8188e/rtl8188e_hal_init.c firmware download, LLT, beacon params
    ref/rtl8188eus/include/hal_com_reg.h, rtl8188e_spec.h, Hal8188EPhyReg.h, Hal8188EPwrSeq.h

Machine-readable form: `tools/golden_init.py` (`GOLDEN`, `STAGE_ORDER`).
Comparator: `tools/seq_diff.py`.

Build assumptions used to resolve conditional code: `include/autoconf.h` of this USB
build (CONFIG_USB_HCI, CONFIG_XMIT_ACK, CONFIG_SUPPORT_USB_INT, CONFIG_USB_TX/RX_AGGREGATION,
ENABLE_USB_DROP_INCORRECT_OUT, CONFIG_TX_MCAST2UNI, CONFIG_IOL_EFUSE_PATCH defined;
CONFIG_ANTENNA_DIVERSITY, CONFIG_RTW_LED, CONFIG_TX_EARLY_MODE, CONFIG_IOL_IOREG_CFG,
CONFIG_WOWLAN, CONFIG_CHECK_AC_LIFETIME not defined).  CONFIG_SFW_SUPPORTED is ODM_WIN only,
so `pHalData->fw_ractrl` is always FALSE in this build.

## 1. Vendor stage order

Called from `rtl8188eu_hal_init()` in this order (usb_halinit.c line in brackets):

     1. _InitPowerOn_8188EU            [1334, via rtw_hal_power_on]
     2. _InitRFType                    [1340]   (no register access)
     3. _InitQueueReservedPage         [1362]
     4. _InitQueuePriority             [1363]
     5. _InitPageBoundary              [1364]
     6. _InitTransferPageSize          [1365]
     7. rtl8188e_FirmwareDownload      [1375]
     8. PHY_MACConfig8188E             [1393]
     9. PHY_BBConfig8188E              [1405]
    10. PHY_RFConfig8188E              [1415]
    11. rtl8188e_iol_efuse_patch       [1424]   (IOL offload, registry gated)
    12. _InitTxBufferBoundary          [1431]
    13. InitLLTTable                   [1434]
    14. _InitDriverInfoSize            [1441]
    15. _InitInterrupt                 [1443]
    16. _InitNetworkType               [1444]
    17. _InitWMACSetting               [1445]
    18. _InitAdaptiveCtrl              [1446]
    19. _InitEDCA                      [1447]
    20. _InitRetryFunction             [1448]
    21. InitUsbAggregationSetting      [1449]
    22. InitBeaconParameters_8188e     [1450]
    23. _InitBeaconMaxError            [1451]   (empty function, no register access)
    24. _InitHardwareDropIncorrectBulkOut [1462]
    25. _InitRDGSetting                [1466]   (registry gated)
    26. _BBTurnOnBlock                 [1543]
    27. invalidate_cam_all             [1547]
    28. PHY_SetTxPowerLevel8188E       [1551]
    29. _InitAntenna_Selection         [1556]   (compiled out in this build)
    30. PHY_SetRFEReg_8188E            [1568]   (EFUSE / board type gated)
    31. rtl8188eu_hal_init             inline code at [1458-1483], [1511-1528],
                                       [1562-1574], [1597-1609], [1629-1633]

## 2. Register table (stage -> register count)

"ops" counts the golden entries of that stage; a `table` op stands for a whole
vendor register table and is never enumerated.

| # | vendor stage | ops | required | optional | vendor table entries |
|---|--------------|-----|----------|----------|----------------------|
| 1 | _InitPowerOn_8188EU | 10 | 10 | 0 | 8 power-on flow steps (Hal8188EPwrSeq.h:56-66) |
| 2 | _InitRFType | 0 | 0 | 0 | - |
| 3 | _InitQueueReservedPage | 2 | 2 | 0 | - |
| 4 | _InitQueuePriority | 1 | 1 | 0 | - |
| 5 | _InitPageBoundary | 1 | 1 | 0 | - |
| 6 | _InitTransferPageSize | 1 | 1 | 0 | - |
| 7 | rtl8188e_FirmwareDownload | 25 | 17 | 8 | firmware payload window 0x1000-0x1FFF (196-byte blocks) |
| 8 | PHY_MACConfig8188E | 2 | 2 | 0 | MAC table: 96 byte writes, 0x026-0x70B |
| 9 | PHY_BBConfig8188E | 6 | 6 | 0 | BB PHY_REG 361 entries 0x800-0xF4C; AGC_TAB 867 entries 0xC50-0xC78 |
| 10 | PHY_RFConfig8188E | 7 | 7 | 0 | radioa 452 entries (RF reg 0x00-0x2F) replayed over the BB 3-wire registers 0x840-0x8A4 |
| 11 | rtl8188e_iol_efuse_patch | 2 | 0 | 2 | EFUSE map offloaded to FW |
| 12 | _InitTxBufferBoundary | 5 | 5 | 0 | - |
| 13 | InitLLTTable | 2 | 2 | 0 | LLT ring, one write per entry |
| 14 | _InitDriverInfoSize | 1 | 1 | 0 | - |
| 15 | _InitInterrupt | 4 | 4 | 0 | - |
| 16 | _InitNetworkType | 1 | 1 | 0 | - |
| 17 | _InitWMACSetting | 3 | 3 | 0 | - |
| 18 | _InitAdaptiveCtrl | 3 | 2 | 1 | - |
| 19 | _InitEDCA | 8 | 8 | 0 | - |
| 20 | _InitRetryFunction | 2 | 2 | 0 | - |
| 21 | InitUsbAggregationSetting | 7 | 0 | 7 | - |
| 22 | InitBeaconParameters_8188e | 7 | 7 | 0 | - |
| 23 | _InitBeaconMaxError | 0 | 0 | 0 | - |
| 24 | _InitHardwareDropIncorrectBulkOut | 1 | 1 | 0 | - |
| 25 | _InitRDGSetting | 3 | 0 | 3 | - |
| 26 | _BBTurnOnBlock | 2 | 2 | 0 | - |
| 27 | invalidate_cam_all | 1 | 1 | 0 | - |
| 28 | PHY_SetTxPowerLevel8188E | 1 | 0 | 1 | per-rate TxAGC, values from EFUSE |
| 29 | _InitAntenna_Selection | 2 | 0 | 2 | - |
| 30 | PHY_SetRFEReg_8188E | 3 | 0 | 3 | - |
| 31 | rtl8188eu_hal_init (inline) | 19 | 15 | 4 | - |
|   | **total** | **132** | **101** | **31** | |

## 3. Conditional vendor ops (required = False)

These are performed by the vendor only under a condition; `seq_diff.py` reports
them but they never fail a run.

| stage | op | condition |
|-------|----|-----------|
| rtl8188e_FirmwareDownload | poll 0x0080 (RAM_DL_SEL) + write 0x0080=0 + 6x `_8051Reset88E` (0x001C, 0x001D, 0x0003) | only when the 8051 already runs RAM code (`rtw_read8(REG_MCUFWDL) & RAM_DL_SEL`, hal_init.c:990) |
| rtl8188e_FirmwareDownload | (the same 6 `_8051Reset88E` writes) also appear as **required** | they are unconditional in `_FWFreeToGo` (hal_init.c:820) |
| rtl8188e_iol_efuse_patch | rmw 0x00F0 |= 0x80, rmw 0x0088 |= cmd | only when `rtw_IOL_applied()` (registry `fw_iol`, rtw_iol.c:94) |
| _InitAdaptiveCtrl | write 0x0428 = 0x1010 | superseded by the `_InitEDCA` write of 0x100A two stages later |
| InitUsbAggregationSetting | rmw 0x0208 (BLK_DESC_NUM), rmw 0x010C (RXDMA_AGG_EN), rmw 0xFE55 (USB_AGG_EN), write 0x0280/0x0281, write 0xFE5D/0xFE5C | registry `usb_rxagg_mode` (default RX_AGG_DMA -> 0x010C/0xFE55/0x0280/0x0281; RX_AGG_USB -> 0xFE5D/0xFE5C) and `UsbTxAggMode` |
| rtl8188eu_hal_init | write 0x04F0 = 0xCDF0 | superseded by the 0x3DF0 write at usb_halinit.c:1601 |
| rtl8188eu_hal_init | write 0x04ED = 0x00 | else branch, only when `fw_ractrl` is TRUE (I-cut + CONFIG_SFW_SUPPORTED, not this build) |
| _InitRDGSetting | write 0x0524=0xFF, 0x0544=0x0200, 0x0463=0x05 | only when `pHalData->bRDGEnable` (usb_halinit.c:1465) |
| PHY_SetTxPowerLevel8188E | TxAGC table op | values are EFUSE/board derived, not static; presence only |
| _InitAntenna_Selection | rmw 0x004C |= BIT23, rmw 0x0878 BIT13=1 | only when `AntDivCfg != 0`; `CONFIG_ANTENNA_DIVERSITY` is off in this build |
| PHY_SetRFEReg_8188E | rmw 0x0040, 0x0EE8, 0x087C | only when `ExternalPA_2G` or `ExternalLNA_2G` != 0 (EFUSE / board type) |
| rtl8188eu_hal_init | write 0x0460=0, 0x0652=0 | only when registry `wifi_spec` is set (usb_halinit.c:1570) |

## 4. Notes for the comparator

* Trace op names are accepted in both conventions: `w8/w16/w32` (bits, as in the
  spec example) and `w1/w2/w4` (bytes, which is what `tools/trace_bringup.py`
  emits today).  `wblk` and any other op is "unclassified": counted in the
  summary line, never reported as an extra write, never fatal.
* `table` ops carry `reg = None` plus a `range` (or `ranges`) window and an
  optional `stage_hint` (the trace stage the replay is expected in).  A table op
  is present when at least one trace write falls in the window (and stage); all
  leftover writes in the window count as explained, not extra.
* Order checking uses a running cursor over the *required* concrete ops: an op
  is flagged when the trace access that satisfies it happens earlier than an
  access already matched to an earlier vendor op.  One late op (for example our
  `REG_HMETFR` write in the rxset stage) therefore flags everything after it
  that we perform earlier - read the `why:` line for the op that set the cursor.
* Poll ops are checked for presence and value, not for order: our own
  read-modify-write reads would otherwise look like out-of-order polls.
* `--strict` additionally fails on out-of-order ops and extra writes.

## 5. Run

    python tools/trace_bringup.py --out trace.jsonl
    python tools/seq_diff.py trace.jsonl --json report.json
    python tools/seq_diff.py --golden-summary

Exit status 0 = no required op missing or mismatched, 1 = at least one, 2 = usage error.
