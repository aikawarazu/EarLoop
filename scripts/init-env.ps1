#requires -Version 5.1
<#
.SYNOPSIS
    EarLoop 环境初始化：克隆仓库后跑一次，检查并尽量补齐运行 / 构建依赖。

.DESCRIPTION
    仓库不提交任何二进制依赖（工具链、模型、媒体）。本脚本负责：
      1. 检查 Python 3.10+、ffmpeg/ffprobe、JDK 17、Android SDK
      2. 创建 data/ 等运行时目录
      3. 从 ai_config.example.json 生成 lrc-studio/ai_config.json
      4. 可选：安装 pywebview（桌面窗口）、FunASR（语音转写）

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\init-env.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\init-env.ps1 -Install -WithDesktop
#>
[CmdletBinding()]
param(
    # 缺失项尝试用 winget 自动安装
    [switch]$Install,
    # 额外安装 pywebview（仅 Studio 桌面窗口需要）
    [switch]$WithDesktop,
    # 额外安装 FunASR 转写环境（约 2GB，放在 .toolchain/funasr-venv）
    [switch]$WithAsr,
    # 跳过 Android 构建环境检查
    [switch]$SkipAndroid
)

$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
$Failures = New-Object System.Collections.ArrayList
$Warnings = New-Object System.Collections.ArrayList

function Write-Step([string]$text) { Write-Host ""; Write-Host "== $text" -ForegroundColor Cyan }
function Write-Ok([string]$text) { Write-Host "  [OK]   $text" -ForegroundColor Green }
function Write-Warn([string]$text) { Write-Host "  [WARN] $text" -ForegroundColor Yellow; [void]$Warnings.Add($text) }
function Write-Err([string]$text) { Write-Host "  [MISS] $text" -ForegroundColor Red; [void]$Failures.Add($text) }

Write-Host "EarLoop 环境初始化" -ForegroundColor White
Write-Host "仓库：$Root"

# ---------------------------------------------------------------- Python
$script:PyExe = $null
$script:PyArgs = @()

function Resolve-Python {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $v = (& py -3 -c "import sys;print('%d.%d'%sys.version_info[:2])" 2>&1 | Out-String).Trim()
        if ($LASTEXITCODE -eq 0 -and $v -match '^\d+\.\d+$') {
            $script:PyExe = 'py'
            $script:PyArgs = @('-3')
            return $v
        }
    }
    if (Get-Command python -ErrorAction SilentlyContinue) {
        $v = (& python -c "import sys;print('%d.%d'%sys.version_info[:2])" 2>&1 | Out-String).Trim()
        if ($LASTEXITCODE -eq 0 -and $v -match '^\d+\.\d+$') {
            $script:PyExe = 'python'
            $script:PyArgs = @()
            return $v
        }
    }
    return $null
}

function Invoke-Py {
    param([string[]]$Arguments)
    & $script:PyExe @($script:PyArgs + $Arguments)
}

function Get-NativeVersion {
    param([string]$Exe, [string[]]$Arguments)
    return (& $Exe @Arguments 2>&1 | Out-String).Trim()
}

Write-Step "Python"
$pyVersion = Resolve-Python
if (-not $pyVersion) {
    Write-Err "未找到 Python 3。安装后重开终端：winget install Python.Python.3.12（勾选 Add to PATH）"
} elseif ([version]$pyVersion -lt [version]'3.10') {
    Write-Err "Python $pyVersion 版本过低，需要 3.10+（3.12 已验证）"
} else {
    Write-Ok "Python $pyVersion（$script:PyExe $($script:PyArgs -join ' ')）"
}

# ---------------------------------------------------------------- ffmpeg
Write-Step "ffmpeg / ffprobe"
$ffmpeg = Get-Command ffmpeg -ErrorAction SilentlyContinue
$ffprobe = Get-Command ffprobe -ErrorAction SilentlyContinue
if ($ffmpeg) {
    $ffOut = Get-NativeVersion -Exe 'ffmpeg' -Arguments @('-version')
    $ffLine = [string](@($ffOut -split "`r?`n")[0])
    Write-Ok "ffmpeg：$($ffmpeg.Source)"
    if ($ffLine.Trim()) { Write-Host "         $($ffLine.Trim())" -ForegroundColor DarkGray }
} elseif ($Install -and (Get-Command winget -ErrorAction SilentlyContinue)) {
    Write-Host "  正在通过 winget 安装 ffmpeg ..."
    & winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements
    $ffmpeg = Get-Command ffmpeg -ErrorAction SilentlyContinue
    if ($ffmpeg) { Write-Ok "ffmpeg 已安装，重开终端后生效" }
    else { Write-Err "ffmpeg 安装后仍未找到，请重开终端或手动把 bin 目录加入 PATH" }
} else {
    Write-Err "缺少 ffmpeg（音频转码与精确 seek 必需）。安装：winget install Gyan.FFmpeg，或用 -Install 参数自动装"
}
if ($ffmpeg -and -not $ffprobe) {
    Write-Warn "缺少 ffprobe：只影响 lingua-sync 的样例生成脚本，主流程用不到，可忽略"
}

# ---------------------------------------------------------------- 运行时目录
Write-Step "运行时目录"
$dirs = @(
    'data', 'data\courses', 'data\inbox', 'data\imports', 'data\trash', 'data\cache', 'data\work',
    '.logs', 'lrc-studio\output', 'lrc-studio\_work'
)
$created = 0
foreach ($rel in $dirs) {
    $p = Join-Path $Root $rel
    if (-not (Test-Path -LiteralPath $p)) {
        New-Item -ItemType Directory -Path $p -Force | Out-Null
        $created++
    }
}
Write-Ok "运行时目录就绪（新建 $created 个）"

# ---------------------------------------------------------------- AI 配置
Write-Step "AI 配置"
$cfg = Join-Path $Root 'lrc-studio\ai_config.json'
$example = Join-Path $Root 'lrc-studio\ai_config.example.json'
if (Test-Path -LiteralPath $cfg) {
    Write-Ok "ai_config.json 已存在，未覆盖"
} elseif (Test-Path -LiteralPath $example) {
    Copy-Item -LiteralPath $example -Destination $cfg
    Write-Ok "已从 ai_config.example.json 生成 ai_config.json（API Key 为空，需在 Studio 界面填写）"
} else {
    Write-Warn "找不到 ai_config.example.json，AI 功能将使用内置默认配置"
}

# ---------------------------------------------------------------- Android
if (-not $SkipAndroid) {
    Write-Step "Android 构建环境（可选，只打包 APK 时需要）"
    $javaMajor = 0
    if (Get-Command java -ErrorAction SilentlyContinue) {
        $javaOut = Get-NativeVersion -Exe 'java' -Arguments '-version'
        if ($javaOut -match 'version "(\d+)(?:\.(\d+))?') {
            $javaMajor = [int]$Matches[1]
            if ($javaMajor -eq 1 -and $Matches[2]) { $javaMajor = [int]$Matches[2] }
        }
    }
    if ($javaMajor -ge 17) {
        Write-Ok "JDK $javaMajor"
    } elseif ($Install -and (Get-Command winget -ErrorAction SilentlyContinue)) {
        Write-Host "  正在通过 winget 安装 OpenJDK 17 ..."
        & winget install --id Microsoft.OpenJDK.17 -e --accept-source-agreements --accept-package-agreements
        Write-Warn "JDK 已安装，需重开终端并设置 JAVA_HOME 后重新运行本脚本"
    } else {
        Write-Warn "未找到 JDK 17+（只影响 APK 构建）。安装：winget install Microsoft.OpenJDK.17"
    }

    $sdk = $null
    $localProps = Join-Path $Root 'lingua-android\local.properties'
    if (Test-Path -LiteralPath $localProps) {
        $line = Get-Content -LiteralPath $localProps | Where-Object { $_ -match '^sdk\.dir=' } | Select-Object -First 1
        if ($line) {
            $candidate = ($line -replace '^sdk\.dir=', '').Replace('/', '\').Trim()
            if (Test-Path -LiteralPath $candidate) { $sdk = $candidate }
        }
    }
    foreach ($envName in @('ANDROID_HOME', 'ANDROID_SDK_ROOT')) {
        $value = [Environment]::GetEnvironmentVariable($envName)
        if (-not $sdk -and $value -and (Test-Path -LiteralPath $value)) { $sdk = $value }
    }
    if ($sdk) {
        $platform = Join-Path $sdk 'platforms\android-34'
        $buildTools = Get-ChildItem -LiteralPath (Join-Path $sdk 'build-tools') -Directory -ErrorAction SilentlyContinue
        if (Test-Path -LiteralPath $platform) { Write-Ok "Android SDK：$sdk" }
        else { Write-Warn "Android SDK 缺少 android-34 平台：sdkmanager `"platforms;android-34`"" }
        if (-not $buildTools) { Write-Warn "Android SDK 缺少 build-tools：sdkmanager `"build-tools;34.0.0`"" }
        if (-not (Test-Path -LiteralPath $localProps)) {
            $fwd = $sdk -replace '\\', '/'
            Set-Content -LiteralPath $localProps -Value "sdk.dir=$fwd" -Encoding ASCII
            Write-Ok "已写入 lingua-android/local.properties"
        }
    } else {
        Write-Warn "未找到 Android SDK。装 Android Studio，或用 cmdline-tools 的 sdkmanager 安装 platforms;android-34 与 build-tools;34.0.0，然后设置 ANDROID_HOME"
        Write-Host "         首次构建会由 gradlew 自动下载 Gradle 8.9（约 130MB）。"
    }
}

# ---------------------------------------------------------------- 可选依赖
if ($WithDesktop) {
    Write-Step "pywebview（桌面窗口）"
    if ($script:PyExe) {
        Invoke-Py @('-m', 'pip', 'install', '--upgrade', 'pip')
        Invoke-Py @('-m', 'pip', 'install', '-r', (Join-Path $Root 'lrc-studio\requirements.txt'))
        if ($LASTEXITCODE -eq 0) { Write-Ok "pywebview 已就绪" } else { Write-Warn "pywebview 安装失败，可手动执行：pip install -r lrc-studio\requirements.txt" }
    } else {
        Write-Err "缺少 Python，无法安装 pywebview"
    }
}

if ($WithAsr) {
    Write-Step "FunASR 转写环境（约 2GB，首次较慢）"
    if ($script:PyExe) {
        $venvDir = Join-Path $Root '.toolchain\funasr-venv'
        if (-not (Test-Path -LiteralPath $venvDir)) {
            Invoke-Py @('-m', 'venv', $venvDir)
        }
        $venvPy = Join-Path $venvDir 'Scripts\python.exe'
        if (Test-Path -LiteralPath $venvPy) {
            & $venvPy -m pip install --upgrade pip
            & $venvPy -m pip install torch==2.5.1 torchaudio==2.5.1 -f https://mirrors.aliyun.com/pytorch-wheels/cpu/
            & $venvPy -m pip install "funasr==1.4.29" "transformers<5"
            if ($LASTEXITCODE -eq 0) { Write-Ok "FunASR 已就绪：$venvDir" } else { Write-Warn "FunASR 安装未完成，可重跑本脚本或查看 lrc-studio/requirements.txt" }
        } else {
            Write-Warn "创建虚拟环境失败：$venvDir"
        }
    } else {
        Write-Err "缺少 Python，无法安装 FunASR"
    }
}

# ---------------------------------------------------------------- 汇总
Write-Host ""
Write-Host "================ 汇总 ================" -ForegroundColor White
if ($Failures.Count -eq 0) {
    Write-Host "必需依赖检查通过。" -ForegroundColor Green
} else {
    Write-Host "以下必需项未满足（$($Failures.Count) 项）：" -ForegroundColor Red
    foreach ($item in $Failures) { Write-Host "  - $item" -ForegroundColor Red }
}
if ($Warnings.Count -gt 0) {
    Write-Host "提醒（$($Warnings.Count) 项）：" -ForegroundColor Yellow
    foreach ($item in $Warnings) { Write-Host "  - $item" -ForegroundColor Yellow }
}

Write-Host ""
Write-Host "下一步：" -ForegroundColor White
Write-Host "  启动全部服务        start-all.bat"
Write-Host "  学习页              http://langsync.local:31366/web/"
Write-Host "  管理台              http://langsync.local:31366/admin/"
Write-Host "  字幕台              http://langsync.local:31366/studio/"
Write-Host "  跑后端测试          python -m unittest discover -s backend\tests -t ."
Write-Host "  清理生成物          powershell -ExecutionPolicy Bypass -File scripts\clean.ps1"
Write-Host ""

if ($Failures.Count -gt 0) { exit 1 }
exit 0
