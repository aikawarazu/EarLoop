#requires -Version 5.1
<#
.SYNOPSIS
    EarLoop 可再生成产物清理（交互式，默认只勾安全项）。

.DESCRIPTION
    只删除可以重新生成或可以重新下载的内容：构建产物、缓存、日志、临时文件。
    绝不删除 data/（课程与学习数据）、.toolchain/（本地工具链）、.git/。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\clean.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\clean.ps1 -DryRun

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\clean.ps1 -Yes            # 全部安全项
    powershell -ExecutionPolicy Bypass -File scripts\clean.ps1 -Yes -IncludeExports
#>
[CmdletBinding()]
param(
    # 跳过交互，直接执行全部安全项
    [switch]$Yes,
    # 只列出将删除的内容与体积，不实际删除
    [switch]$DryRun,
    # 连导出成品（lrc-studio/output）一起清理
    [switch]$IncludeExports,
    # 只清理指定编号，例如 -Only 1,3
    [int[]]$Only
)

$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot

$Items = @(
    [pscustomobject]@{ Id = 1; Name = 'Python 缓存（__pycache__）';                  Safe = $true;  Kind = 'pycache' },
    [pscustomobject]@{ Id = 2; Name = '运行日志（.logs/、根目录 *.log）';            Safe = $true;  Paths = @('.logs', '_full_generate.log', '_full_generate.err') },
    [pscustomobject]@{ Id = 3; Name = 'Android 构建产物（build/.gradle/.kotlin）';   Safe = $true;  Paths = @('lingua-android\app\build', 'lingua-android\build', 'lingua-android\.gradle', 'lingua-android\.kotlin') },
    [pscustomobject]@{ Id = 4; Name = '浏览器验证配置（lingua-web/.verify）';        Safe = $true;  Paths = @('lingua-web\.verify') },
    [pscustomobject]@{ Id = 5; Name = 'Studio 工作区（lrc-studio/_work）';           Safe = $true;  Paths = @('lrc-studio\_work') },
    [pscustomobject]@{ Id = 6; Name = '临时目录（.tmp）';                            Safe = $true;  Paths = @('.tmp') },
    [pscustomobject]@{ Id = 7; Name = 'Playwright 记录（.playwright-cli）';          Safe = $true;  Paths = @('.playwright-cli') },
    [pscustomobject]@{ Id = 8; Name = 'Studio 导出成品（lrc-studio/output）';        Safe = $false; Paths = @('lrc-studio\output') },
    [pscustomobject]@{ Id = 9; Name = '站点打包产物（dist）';                         Safe = $false; Paths = @('dist') }
)

function Get-ItemTargets {
    param([pscustomobject]$Item)
    $result = @()
    if ($Item.Kind -eq 'pycache') {
        $result = @(Get-ChildItem -Path $Root -Recurse -Directory -Filter '__pycache__' -ErrorAction SilentlyContinue |
            Where-Object {
                $_.FullName -notlike '*\.toolchain\*' -and
                $_.FullName -notlike '*\data\*' -and
                $_.FullName -notlike '*\.git\*'
            } |
            Select-Object -ExpandProperty FullName)
    } else {
        foreach ($rel in $Item.Paths) {
            $path = Join-Path $Root $rel
            if (Test-Path -LiteralPath $path) { $result += $path }
        }
    }
    return $result
}

function Get-TargetSize {
    param([string[]]$Targets)
    [int64]$sum = 0
    foreach ($path in $Targets) {
        if (Test-Path -LiteralPath $path -PathType Leaf) {
            $sum += (Get-Item -LiteralPath $path).Length
        } else {
            $size = (Get-ChildItem -LiteralPath $path -Recurse -Force -File -ErrorAction SilentlyContinue |
                Measure-Object -Property Length -Sum).Sum
            if ($size) { $sum += $size }
        }
    }
    return $sum
}

function Test-Protected {
    param([string]$Path)
    $full = [IO.Path]::GetFullPath($Path)
    foreach ($guard in @('\data\', '\.toolchain\', '\.git\')) {
        if ($full -like "*$guard*") { return $true }
    }
    return $false
}

function Format-Size {
    param([int64]$Bytes)
    if ($Bytes -ge 1GB) { return ('{0:N2} GB' -f ($Bytes / 1GB)) }
    if ($Bytes -ge 1MB) { return ('{0:N1} MB' -f ($Bytes / 1MB)) }
    if ($Bytes -ge 1KB) { return ('{0:N0} KB' -f ($Bytes / 1KB)) }
    return "$Bytes B"
}

# ---------------------------------------------------------------- 选择
$available = @($Items | Where-Object { $_.Safe -or $IncludeExports })
if ($Only) {
    $available = @($available | Where-Object { $Only -contains $_.Id })
    if ($available.Count -eq 0) {
        Write-Host "没有匹配的清理项：$($Only -join ',')" -ForegroundColor Yellow
        exit 1
    }
}

$selected = @()

if ($Yes -or $DryRun -or $Only) {
    $selected = $available
} else {
    Write-Host ""
    Write-Host "EarLoop 清理工具（仓库：$Root）" -ForegroundColor White
    Write-Host "可清理项：" -ForegroundColor Cyan
    foreach ($item in $available) {
        $targets = Get-ItemTargets -Item $item
        $size = Get-TargetSize -Targets $targets
        $mark = ' '
        if (-not $item.Safe) { $mark = '!' }
        Write-Host ("  {0}. {1,-46} {2,10} {3}" -f $item.Id, $item.Name, (Format-Size $size), $mark)
    }
    Write-Host ""
    Write-Host "  a = 全部安全项，回车 = 取消。" -ForegroundColor DarkGray
    if (-not $IncludeExports) {
        Write-Host "  带 ! 的项需要 -IncludeExports 才会出现在列表里。" -ForegroundColor DarkGray
    }
    $answer = Read-Host "要清理的编号（逗号分隔，例如 1,2,6）"
    $answer = "$answer".Trim()
    if (-not $answer) {
        Write-Host "已取消。" -ForegroundColor Yellow
        exit 0
    }
    if ($answer -eq 'a') {
        $selected = @($available | Where-Object { $_.Safe })
    } else {
        $ids = @()
        foreach ($part in ($answer -split '[,，\s]+')) {
            if ($part -match '^\d+$') { $ids += [int]$part }
        }
        $selected = @($available | Where-Object { $ids -contains $_.Id })
        if ($selected.Count -eq 0) {
            Write-Host "没有有效的编号，已取消。" -ForegroundColor Yellow
            exit 0
        }
    }
}

# ---------------------------------------------------------------- 执行
[int64]$totalBytes = 0
$skipped = 0

foreach ($item in $selected) {
    $targets = @(Get-ItemTargets -Item $item)
    if ($targets.Count -eq 0) {
        Write-Host "  [空]   $($item.Name)" -ForegroundColor DarkGray
        continue
    }
    $size = Get-TargetSize -Targets $targets
    $totalBytes += $size

    if ($DryRun) {
        Write-Host "  [预览] $($item.Name)  $(Format-Size $size)（$($targets.Count) 项）" -ForegroundColor Cyan
        foreach ($path in $targets) { Write-Host "         $($path.Replace($Root + '\', ''))" -ForegroundColor DarkGray }
        continue
    }

    Write-Host "  [清理] $($item.Name)  $(Format-Size $size)" -ForegroundColor Cyan
    foreach ($path in $targets) {
        if (Test-Protected -Path $path) {
            Write-Host "         [保护] 跳过 $path" -ForegroundColor Yellow
            $skipped++
            continue
        }
        try {
            Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction Stop
        } catch {
            $skipped++
            Write-Host "         [占用] 跳过 $path" -ForegroundColor Yellow
            Write-Host "                $($_.Exception.Message)" -ForegroundColor DarkGray
        }
    }
}

# ---------------------------------------------------------------- 汇总
Write-Host ""
if ($DryRun) {
    Write-Host "预览完成：共 $(Format-Size $totalBytes) 可清理。去掉 -DryRun 才会真正删除。" -ForegroundColor Green
    exit 0
}

Write-Host "清理完成：释放约 $(Format-Size $totalBytes)，跳过 $skipped 项。" -ForegroundColor Green
if ($skipped -gt 0) {
    Write-Host "被跳过的多半被进程占用（如浏览器、Gradle daemon），关闭后重跑即可。" -ForegroundColor Yellow
}
Write-Host "说明：data/（课程与学习数据）、.toolchain/（本地工具链）、.git/ 永远不会被清理。" -ForegroundColor DarkGray
exit 0
