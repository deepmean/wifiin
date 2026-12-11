<#  把 0bda:8179 从"未安装驱动"改成 WinUSB 独占，供 wifiin.exe 使用 #>
param([switch]$EnableTestSigning)
$ErrorActionPreference = 'Stop'

Write-Host "[*] 当前设备状态"
Get-PnpDevice -PresentOnly | Where-Object InstanceId -like '*VID_0BDA&PID_8179*' |
  Select-Object FriendlyName, Status, Problem, InstanceId | Format-List

if ($EnableTestSigning) {
  Write-Host "[*] 开启测试签名（需要重启）"
  bcdedit /set testsigning on
  Write-Host "    重启后重新运行本脚本，不使用 -EnableTestSigning"
  return
}

$inf = Join-Path $PSScriptRoot 'wifiin-winusb.inf'
if (-not (Test-Path $inf)) { throw "缺少 $inf" }

Write-Host "[*] 安装 WinUSB 绑定"
$out = pnputil /add-driver $inf /install 2>&1
$out

if ($out -match '0x800B0109|0xE0000247|哈希|signature') {
  Write-Warning "签名被拒。用 -EnableTestSigning 开启测试签名并重启，或改用 Zadig 绑定 WinUSB。"
}

Write-Host "[*] 复查"
Get-PnpDevice -PresentOnly | Where-Object InstanceId -like '*VID_0BDA&PID_8179*' |
  Select-Object FriendlyName, Status, Problem | Format-List

