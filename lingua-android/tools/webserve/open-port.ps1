#Requires -Version 5.1
<#
.SYNOPSIS
    放行 Lingua 资源中心 Hub（backend/run.py）的入站端口，解决手机连不上 / 扫描不到的问题。

.DESCRIPTION
    默认放行 TCP 31366 以及 mDNS(UDP 5353)，规则同时作用于 域/专用/公用 三个配置文件，
    因此手机连 Windows 移动热点（192.168.137.x，通常被识别为"公用网络"）也能访问。
    脚本会自动申请管理员权限（弹 UAC）。

.PARAMETER Port
    要放行的 TCP 端口，默认 31366。

.PARAMETER SkipMdns
    不放行 UDP 5353（mDNS 自动发现）。若只用手工填 IP 访问，可加此开关。

.PARAMETER Remove
    删除脚本创建的全部规则。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\open-port.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\open-port.ps1 -Port 8080

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\open-port.ps1 -Remove
#>
[CmdletBinding()]
param(
    [int]$Port = 31366,
    [switch]$SkipMdns,
    [switch]$Remove
)

$ErrorActionPreference = 'Stop'

# ---------- 自提权 ----------
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
           ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

if (-not $isAdmin) {
    $argList = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"", '-Port', $Port)
    if ($SkipMdns) { $argList += '-SkipMdns' }
    if ($Remove)   { $argList += '-Remove' }

    Write-Host "需要管理员权限，正在申请提权（请在 UAC 弹窗点「是」）..." -ForegroundColor Yellow
    try {
        Start-Process -FilePath (Get-Process -Id $PID).Path -Verb RunAs -ArgumentList $argList
    } catch {
        Write-Host "提权被取消。请右键 PowerShell →「以管理员身份运行」后重试：" -ForegroundColor Red
        Write-Host "  powershell -ExecutionPolicy Bypass -File `"$PSCommandPath`"" -ForegroundColor Gray
        exit 1
    }
    exit 0
}

# ---------- 规则定义 ----------
$Group      = 'Lingua LAN Server'
$tcpRule    = "Lingua LAN Server (TCP $Port)"
$mdnsRule   = 'Lingua LAN Server (mDNS UDP 5353)'
$beaconRule = 'Lingua LAN Server (UDP 31367 discovery)'
$rules      = @($tcpRule, $mdnsRule, $beaconRule)

function Remove-LinguaRule {
    foreach ($r in $rules) {
        Get-NetFirewallRule -DisplayName $r -ErrorAction SilentlyContinue |
            Remove-NetFirewallRule -ErrorAction SilentlyContinue
    }
}

# ---------- 删除模式 ----------
if ($Remove) {
    Remove-LinguaRule
    Write-Host "已删除 Lingua 防火墙规则 (TCP $Port / UDP 5353 / UDP 31367)。" -ForegroundColor Yellow
    exit 0
}

# ---------- 添加模式（先清旧规则，保证幂等） ----------
Remove-LinguaRule

New-NetFirewallRule `
    -DisplayName $tcpRule `
    -Group $Group `
    -Description 'Lingua 资源中心 Hub（backend/run.py）HTTP 访问' `
    -Direction Inbound `
    -Action Allow `
    -Protocol TCP `
    -LocalPort $Port `
    -Profile Any `
    -Enabled True | Out-Null

Write-Host "✔ 已放行入站 TCP $Port（Domain/Private/Public 全部）" -ForegroundColor Green

if (-not $SkipMdns) {
    New-NetFirewallRule `
        -DisplayName $mdnsRule `
        -Group $Group `
        -Description 'Lingua 局域网资源站 mDNS 广播，供 App 扫描发现 langsync.local' `
        -Direction Inbound `
        -Action Allow `
        -Protocol UDP `
        -LocalPort 5353 `
        -Profile Any `
        -Enabled True | Out-Null

    New-NetFirewallRule `
        -DisplayName $beaconRule `
        -Group $Group `
        -Description 'Lingua 局域网资源站 UDP 应答器，供 App「扫描局域网」发现' `
        -Direction Inbound `
        -Action Allow `
        -Protocol UDP `
        -LocalPort 31367 `
        -Profile Any `
        -Enabled True | Out-Null

    Write-Host "✔ 已放行入站 UDP 5353（mDNS 自动发现）" -ForegroundColor Green
    Write-Host "✔ 已放行入站 UDP 31367（App 扫描发现）" -ForegroundColor Green
}

# ---------- 结果自检 ----------
Write-Host "`n--- 规则状态 ---" -ForegroundColor Cyan
Get-NetFirewallRule -DisplayName $rules -ErrorAction SilentlyContinue |
    Select-Object DisplayName, Enabled, Direction, Action, Profile |
    Format-Table -AutoSize

Write-Host "--- 端口监听 ---" -ForegroundColor Cyan
$listen = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($listen) {
    $listen | Select-Object LocalAddress, LocalPort, State |
        Format-Table -AutoSize

    $ips = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -notmatch '^(127\.|169\.254\.)' }
    Write-Host "手机与电脑连同一 WiFi（或电脑热点）后，浏览器/App 可访问：" -ForegroundColor Green
    foreach ($ip in $ips) {
        Write-Host "  http://$($ip.IPAddress):$Port/" -ForegroundColor White
    }
    Write-Host "  或 http://langsync.local:$Port/  （mDNS 生效时）" -ForegroundColor White
} else {
    Write-Host "⚠ 当前没有进程监听 TCP $Port，请先启动 Lingua Hub：" -ForegroundColor Yellow
    Write-Host "  python backend\run.py --port $Port --mdns-name langsync" -ForegroundColor Gray
}

Write-Host "`n提示：若仍连不上，请确认手机与电脑在同一网络、且热点未被其他安全软件拦截。" -ForegroundColor Gray
Write-Host "撤销规则：powershell -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Remove" -ForegroundColor Gray
