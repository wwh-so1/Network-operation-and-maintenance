# ============================================================
# 网络运维工具手册 - 智能网络故障诊断系统
# Windows 一键启动脚本（PowerShell 主体）
#
# 用法：
#   通常由项目根目录的「启动控制台.bat」双击调用，无需直接运行；
#   也可在命令行执行：
#     powershell -NoProfile -ExecutionPolicy Bypass -File scripts\start_console.ps1 8501
#
# 说明：
#   - 首次运行自动创建 .venv 虚拟环境并安装 requirements.txt；
#   - 后续运行跳过重复安装，requirements.txt 变化时自动补装；
#   - 启动后由 Streamlit 自动打开浏览器；
#   - 本文件以 UTF-8（带 BOM）+ CRLF 保存，
#     保证 Windows PowerShell 5.1 下中文注释与提示正常显示。
# ============================================================

param(
    [string]$Port = "8501"
)

$ErrorActionPreference = "Stop"

# 与启动壳中的 chcp 65001 配合，统一 UTF-8 输出
$utf8 = New-Object System.Text.UTF8Encoding($false)
try {
    [Console]::OutputEncoding = $utf8
    $OutputEncoding = $utf8
} catch {
    # 无控制台等特殊情况，忽略编码设置失败
}

# 让 Python 及其子进程统一使用 UTF-8，避免中文日志乱码
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

# 切换到项目根目录（本脚本位于 scripts 子目录）
$ProjectDir = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $ProjectDir

try {
    $Host.UI.RawUI.WindowTitle = "网络运维工具手册 - 智能网络故障诊断系统"
} catch {
}

function Show-Fail([string]$Message) {
    Write-Host ""
    Write-Host "[错误] $Message" -ForegroundColor Red
    Write-Host ""
    exit 1
}

# ---------- 0. 校验端口参数 ----------
if ($Port -notmatch "^\d{1,5}$" -or [int]$Port -lt 1 -or [int]$Port -gt 65535) {
    Show-Fail "端口参数无效：$Port`n       用法：双击直接运行使用默认端口 8501，或在命令行执行「启动控制台.bat 8602」指定端口。"
}
$PortNumber = [int]$Port

Write-Host "============================================================"
Write-Host "  网络运维工具手册 - 智能网络故障诊断系统"
Write-Host "  Windows 一键启动"
Write-Host "============================================================"
Write-Host ""

if (-not (Test-Path -LiteralPath "requirements.txt")) {
    Show-Fail "未找到 requirements.txt，请确认脚本与项目文件位于同一目录。"
}

# ---------- 1. 检测 Python ----------
function Test-PythonCandidate([string]$Exe, [string[]]$PreArgs) {
    try {
        $output = & $Exe @PreArgs -c "import sys; print('OK' if sys.version_info >= (3, 10) else 'OLD')" 2>$null
    } catch {
        return $null
    }
    if ($LASTEXITCODE -ne 0) {
        return $null
    }
    $text = ($output | Out-String).Trim()
    if ($text -eq "OK") { return "OK" }
    if ($text -eq "OLD") { return "OLD" }
    return $null
}

$candidates = @(
    @{ Exe = "py"; Args = @("-3") },
    @{ Exe = "python"; Args = @() }
)

$pythonExe = $null
$pythonArgs = @()
$oldVersionFound = $false

foreach ($candidate in $candidates) {
    $result = Test-PythonCandidate $candidate.Exe $candidate.Args
    if ($result -eq "OK") {
        $pythonExe = $candidate.Exe
        $pythonArgs = $candidate.Args
        break
    }
    if ($result -eq "OLD") {
        $oldVersionFound = $true
    }
}

if (-not $pythonExe) {
    if ($oldVersionFound) {
        Write-Host "[错误] 检测到的 Python 版本低于 3.10，本项目需要 Python 3.10 及以上版本。" -ForegroundColor Red
        Write-Host "       请前往 https://www.python.org/downloads/ 安装新版后重试。"
    } else {
        Write-Host "[错误] 未检测到可用的 Python。" -ForegroundColor Red
        Write-Host ""
        Write-Host "请按以下步骤安装："
        Write-Host "  1. 打开 https://www.python.org/downloads/ 下载 Python 3.10 或更高版本；"
        Write-Host "  2. 安装时务必勾选「Add python.exe to PATH」；"
        Write-Host "  3. 安装完成后重新双击本脚本。"
    }
    exit 1
}

$versionOutput = & $pythonExe @pythonArgs --version 2>$null
$versionText = ($versionOutput | Out-String).Trim()
Write-Host "[环境] 已检测到 $versionText"

# ---------- 2. 创建或复用虚拟环境 ----------
$VenvDir = Join-Path $ProjectDir ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$DepsFlag = Join-Path $VenvDir ".deps_ready"

if (-not (Test-Path -LiteralPath $VenvPython)) {
    Write-Host "[环境] 首次运行，正在创建虚拟环境 .venv …"
    & $pythonExe @pythonArgs -m venv $VenvDir
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $VenvPython)) {
        Write-Host "[错误] 虚拟环境创建失败。请确认 Python 安装完整（包含 venv 与 pip 组件）。" -ForegroundColor Red
        Write-Host "       也可删除 .venv 目录后重新运行本脚本。"
        exit 1
    }
}

# ---------- 3. 安装依赖（首次或依赖变化时） ----------
$RequirementsPath = Join-Path $ProjectDir "requirements.txt"
$RequirementsHash = (Get-FileHash -LiteralPath $RequirementsPath -Algorithm MD5).Hash
$NeedInstall = $true

if (Test-Path -LiteralPath $DepsFlag) {
    $savedHash = ""
    try {
        $savedHash = (Get-Content -LiteralPath $DepsFlag -Raw -ErrorAction Stop).Trim()
    } catch {
        $savedHash = ""
    }

    & $VenvPython -c "import streamlit,pandas,sklearn,altair" 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[环境] 检测到依赖不完整，将重新安装。"
    } elseif ($savedHash -ne $RequirementsHash) {
        Write-Host "[环境] requirements.txt 已更新，将重新安装依赖。"
    } else {
        $NeedInstall = $false
    }
}

if ($NeedInstall) {
    Write-Host "[依赖] 正在安装依赖，首次运行需要几分钟，请耐心等待 …"

    # 升级 pip（失败不阻断，后续安装会给出明确结果）
    & $VenvPython -m pip install --upgrade pip --disable-pip-version-check 2>$null | Out-Null

    & $VenvPython -m pip install -r $RequirementsPath --disable-pip-version-check
    if ($LASTEXITCODE -ne 0) {
        Write-Host ""
        Write-Host "[错误] 依赖安装失败，请检查网络连接后重试。" -ForegroundColor Red
        Write-Host "       网络较慢时可先设置国内镜像，再重新运行："
        Write-Host "       set PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple"
        exit 1
    }

    & $VenvPython -c "import streamlit,pandas,sklearn,altair" 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Write-Host ""
        Write-Host "[错误] 依赖安装完成但导入失败，请尝试删除 .venv 目录后重新运行。" -ForegroundColor Red
        exit 1
    }

    Set-Content -LiteralPath $DepsFlag -Value $RequirementsHash -Encoding ASCII -NoNewline
    Write-Host "[依赖] 依赖安装完成。"
} else {
    Write-Host "[依赖] 依赖已就绪，跳过重复安装。"
}

# ---------- 4. 启动控制台 ----------
Write-Host ""
Write-Host "[启动] 正在启动控制台，浏览器将自动打开 …"
Write-Host "[地址] http://localhost:$PortNumber"
Write-Host "[提示] 关闭本窗口或按 Ctrl+C 可停止服务。"
Write-Host ""

& $VenvPython -m streamlit run (Join-Path $ProjectDir "app.py") --server.port $PortNumber --server.headless false --browser.gatherUsageStats false --server.showEmailPrompt false
$exitCode = $LASTEXITCODE

if ($exitCode -ne 0) {
    Write-Host ""
    Write-Host "[错误] 控制台启动失败或异常退出，请查看上方日志排查。" -ForegroundColor Red
    exit 1
}

Write-Host ""
Write-Host "[完成] 服务已停止。"
exit 0
