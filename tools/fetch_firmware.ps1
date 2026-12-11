# Fetch RTL8188EUS firmware and verify it.
# ASCII only: Windows PowerShell 5.1 reads .ps1 as ANSI, so non-ASCII breaks parsing.
#
# Usage:  powershell -NoProfile -ExecutionPolicy Bypass -File fetch_firmware.ps1 [-OutDir .\firmware]
#
# Verified: 13904 bytes, SHA256 below. Mismatch = hard error.
param(
  [string]$OutDir = (Join-Path (Split-Path $PSScriptRoot -Parent) 'firmware'),
  [string]$Proxy  = $env:HTTPS_PROXY
)

$ErrorActionPreference = 'Stop'
$name = 'rtl8188eufw.bin'
$size = 13904
$sha  = '1241DDBFC87F0495E0BF09D8B94C94680B60A3D8EEAB89462B3C4D8D3E8A1EE0'

$urls = @(
  'https://raw.githubusercontent.com/lwfinger/rtl8188eu/master/rtl8188eufw.bin',
  'https://github.com/lwfinger/rtl8188eu/raw/master/rtl8188eufw.bin'
)

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$dest = Join-Path $OutDir $name

if ((Test-Path $dest) -and (Get-Item $dest).Length -eq $size) {
  $h = (Get-FileHash $dest -Algorithm SHA256).Hash
  if ($h -eq $sha) { Write-Host "[=] cached and verified: $dest"; exit 0 }
}

$orig = $env:HTTPS_PROXY
if ($Proxy) { $env:HTTPS_PROXY = $Proxy }

foreach ($u in $urls) {
  try {
    Write-Host "[*] trying $u"
    Invoke-WebRequest -Uri $u -OutFile $dest -UseBasicParsing -TimeoutSec 60
    $len = (Get-Item $dest).Length
    $h = (Get-FileHash $dest -Algorithm SHA256).Hash
    if ($len -eq $size -and $h -eq $sha) {
      Write-Host "[+] verified ($len bytes, $h)"
      if ($orig) { $env:HTTPS_PROXY = $orig } else { Remove-Item Env:HTTPS_PROXY -ErrorAction SilentlyContinue }
      exit 0
    }
    Write-Host "[!] verification failed: size=$len sha=$h"
    Remove-Item $dest -Force -ErrorAction SilentlyContinue
  } catch {
    Write-Host "[!] failed: $($_.Exception.Message)"
    if (Test-Path $dest) { Remove-Item $dest -Force -ErrorAction SilentlyContinue }
  }
}

if ($orig) { $env:HTTPS_PROXY = $orig } else { Remove-Item Env:HTTPS_PROXY -ErrorAction SilentlyContinue }
Write-Error "all mirrors failed; place rtl8188eufw.bin manually in $OutDir (must be $size bytes)"
exit 1
