[CmdletBinding()]
param(
    [ValidateSet("", "antigravity", "claude", "all")]
    [string]$Target = "",
    [switch]$Uninstall,
    [switch]$SkipDeps,
    [switch]$NonInteractive
)

$ErrorActionPreference = "Stop"
try {
    [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    $OutputEncoding = [System.Text.UTF8Encoding]::new($false)
} catch {}

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

function Write-Header([string]$Title) {
    Write-Host ""
    Write-Host "============================================================" -ForegroundColor Cyan
    Write-Host "  $Title" -ForegroundColor Cyan
    Write-Host "============================================================" -ForegroundColor Cyan
}

function Write-Ok([string]$Msg)   { Write-Host "[OK]   $Msg" -ForegroundColor Green }
function Write-Info([string]$Msg) { Write-Host "[INFO] $Msg" -ForegroundColor Gray }
function Write-Warn([string]$Msg) { Write-Host "[WARN] $Msg" -ForegroundColor Yellow }
function Write-Err([string]$Msg)  { Write-Host "[ERR]  $Msg" -ForegroundColor Red }

function Test-ValidPython([string]$ExePath) {
    if ([string]::IsNullOrWhiteSpace($ExePath)) { return $null }
    if ($ExePath -like "*\WindowsApps\python*.exe") { return $null }
    try {
        $out = & $ExePath -c "import sys, tkinter; print('%d.%d|%s' % (sys.version_info.major, sys.version_info.minor, sys.executable))" 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $out) { return $null }
        $parts = ($out | Select-Object -Last 1).Trim().Split("|", 2)
        if ($parts.Count -lt 2) { return $null }
        $ver = [version]$parts[0]
        if ($ver.Major -lt 3 -or ($ver.Major -eq 3 -and $ver.Minor -lt 10)) { return $null }
        return $parts[1].Trim()
    } catch {
        return $null
    }
}

function Find-Python {
    $candidates = New-Object System.Collections.Generic.List[string]

    $candidates.Add((Join-Path $env:LOCALAPPDATA "Python\bin\python.exe"))
    foreach ($v in @("Python314", "Python313", "Python312", "Python311", "Python310")) {
        $candidates.Add((Join-Path $env:LOCALAPPDATA "Programs\Python\$v\python.exe"))
        $candidates.Add("C:\$v\python.exe")
    }

    $cmdPys = Get-Command python -All -ErrorAction SilentlyContinue
    foreach ($cmdPy in $cmdPys) {
        if ($cmdPy -and $cmdPy.Source -and ($cmdPy.Source -notlike "*\WindowsApps\*")) {
            $candidates.Add($cmdPy.Source)
        }
    }

    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($pyLauncher -and $pyLauncher.Source) {
        try {
            $resolved = & $pyLauncher.Source -3 -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $resolved) {
                $candidates.Add(($resolved | Select-Object -Last 1).Trim())
            }
        } catch {}
    }

    $seen = @{}
    foreach ($c in $candidates) {
        if (-not $c -or $seen.ContainsKey($c.ToLower())) { continue }
        $seen[$c.ToLower()] = $true
        if (Test-Path $c) {
            $valid = Test-ValidPython $c
            if ($valid) { return $valid }
        }
    }
    return $null
}

function Find-AgyCli {
    $paths = @(
        (Join-Path $env:LOCALAPPDATA "agy\bin\agy.exe"),
        (Join-Path $env:USERPROFILE "AppData\Local\agy\bin\agy.exe"),
        (Join-Path $env:USERPROFILE ".local\bin\agy.exe")
    )
    foreach ($p in $paths) {
        if (Test-Path $p) { return $p }
    }
    $cmd = Get-Command agy -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source) { return $cmd.Source }
    return $null
}

function Invoke-UninstallFlow {
    Write-Header "Antigravity / Claude Code 한도 위젯 등록 해제"
    $py = Find-Python

    if ($py) {
        Write-Info "Antigravity Sidecar 자동 실행 해제 중..."
        & $py (Join-Path $ScriptDir "antigravity_quota_widget.pyw") --disable-sidecar
        if ($LASTEXITCODE -eq 0) { Write-Ok "Antigravity Sidecar 해제 완료" }

        Write-Info "Claude Code SessionStart 훅 해제 중..."
        & $py (Join-Path $ScriptDir "install_claude_hook.py") --remove
        if ($LASTEXITCODE -eq 0) { Write-Ok "Claude Code 훅 해제 완료" }
    } else {
        Write-Warn "Python을 찾지 못해 스크립트 기반 해제를 건너뜁니다."
    }

    $startupVbs = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup\AntigravityQuotaWidget.vbs"
    if (Test-Path $startupVbs) {
        Remove-Item $startupVbs -Force -ErrorAction SilentlyContinue
        Write-Ok "Windows 시작프로그램 항목 제거 완료"
    }

    Write-Host ""
    Write-Ok "자동 실행 등록이 모두 해제되었습니다."
    Write-Info "앱 파일 자체는 삭제하지 않았습니다. 완전히 제거하려면 현재 폴더를 삭제하세요."
}

if ($Uninstall) {
    Invoke-UninstallFlow
    exit 0
}

Write-Header "Antigravity / Claude Code 실시간 한도 위젯 설치"
Write-Info "설치 경로: $ScriptDir"

# 1. Python 3.10+ (with tkinter) 확인
$pythonExe = Find-Python
if (-not $pythonExe) {
    Write-Warn "Python 3.10 이상(tkinter 포함)이 감지되지 않았습니다."
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($winget -and -not $NonInteractive) {
        $ans = Read-Host "winget으로 Python 3.12를 지금 자동 설치할까요? [Y/n]"
        if ([string]::IsNullOrWhiteSpace($ans) -or $ans -match "^[yY]") {
            Write-Info "Python 3.12 설치 중..."
            & $winget.Source install --id Python.Python.3.12 -e --source winget --accept-package-agreements --accept-source-agreements
            $pythonExe = Find-Python
        }
    }
    if (-not $pythonExe) {
        Write-Err "Python 3.10 이상을 먼저 설치한 뒤 다시 실행해 주세요."
        Write-Info "다운로드: https://www.python.org/downloads/ (설치 시 'Add python.exe to PATH' 체크 권장)"
        exit 1
    }
}
Write-Ok "Python 확인됨: $pythonExe"

# 2. 필수 패키지 (Pillow) 설치
if (-not $SkipDeps) {
    & $pythonExe -c "import PIL" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Info "필수 패키지(Pillow) 설치 중..."
        $reqFile = Join-Path $ScriptDir "requirements.txt"
        & $pythonExe -m pip install --disable-pip-version-check -r $reqFile
        if ($LASTEXITCODE -ne 0) {
            Write-Err "Pillow 설치에 실패했습니다. 네트워크 상태를 확인하거나 'pip install Pillow'를 직접 실행해 주세요."
            exit 1
        }
        Write-Ok "Pillow 설치 완료"
    } else {
        Write-Ok "Pillow 패키지 이미 설치됨"
    }
}

# 3. 설치 대상 선택
if ([string]::IsNullOrWhiteSpace($Target)) {
    if ($NonInteractive) {
        $Target = "all"
    } else {
        Write-Host ""
        Write-Host "설치할 위젯을 선택하세요:" -ForegroundColor White
        Write-Host "  [1] Antigravity 한도 위젯만 설치"
        Write-Host "  [2] Claude Code 한도 위젯만 설치"
        Write-Host "  [3] 둘 다 설치 (기본값)"
        $choice = Read-Host "번호 입력 (1/2/3, 엔터=3)"
        switch ($choice.Trim()) {
            "1" { $Target = "antigravity" }
            "2" { $Target = "claude" }
            default { $Target = "all" }
        }
    }
}

$installAgy = ($Target -eq "all" -or $Target -eq "antigravity")
$installClaude = ($Target -eq "all" -or $Target -eq "claude")

# 4. Antigravity 위젯 등록
if ($installAgy) {
    Write-Host ""
    Write-Info "Antigravity 한도 위젯 자동 실행(Sidecar) 등록 중..."
    & $pythonExe (Join-Path $ScriptDir "antigravity_quota_widget.pyw") --enable-sidecar
    if ($LASTEXITCODE -ne 0) {
        Write-Err "Antigravity Sidecar 등록에 실패했습니다."
        exit 1
    }
    Write-Ok "Antigravity Sidecar 등록 완료 (Antigravity 실행 시 자동 시작 · 종료 시 자동 종료)"

    $agyBin = Find-AgyCli
    if ($agyBin) {
        Write-Ok "Antigravity CLI (agy) 확인됨: $agyBin"
    } else {
        Write-Warn "Antigravity CLI (agy.exe)가 아직 설치되어 있지 않습니다."
        Write-Info "Antigravity 위젯이 한도를 조회하려면 공식 agy CLI가 필요합니다."
        Write-Info "설치 명령 (PowerShell): irm https://antigravity.google/cli/install.ps1 | iex"
        if (-not $NonInteractive) {
            $ansAgy = Read-Host "지금 agy CLI도 함께 설치할까요? [y/N]"
            if ($ansAgy -match "^[yY]") {
                try {
                    Invoke-Expression (Invoke-RestMethod -Uri "https://antigravity.google/cli/install.ps1")
                    $agyBin = Find-AgyCli
                    if ($agyBin) { Write-Ok "agy CLI 설치 완료: $agyBin" }
                } catch {
                    Write-Warn "agy CLI 자동 설치 중 오류가 발생했습니다. 위 명령을 PowerShell에서 직접 실행해 주세요."
                }
            }
        }
    }
}

# 5. Claude Code 위젯 등록
if ($installClaude) {
    Write-Host ""
    Write-Info "Claude Code 한도 위젯 자동 실행(SessionStart 훅) 등록 중..."
    & $pythonExe (Join-Path $ScriptDir "install_claude_hook.py")
    if ($LASTEXITCODE -ne 0) {
        Write-Err "Claude Code 훅 등록에 실패했습니다."
        exit 1
    }
    Write-Ok "Claude Code 훅 등록 완료 (Claude Code 세션 시작 시 자동 실행 · 종료 시 자동 종료)"

    $claudeBase = if ($env:CLAUDE_CONFIG_DIR) { $env:CLAUDE_CONFIG_DIR } else { Join-Path $env:USERPROFILE ".claude" }
    $credPath = Join-Path $claudeBase ".credentials.json"
    if (Test-Path $credPath) {
        Write-Ok "Claude Code CLI 로그인 정보 확인됨"
    } else {
        Write-Warn "Claude Code CLI 로그인 정보($credPath)가 아직 없습니다."
        Write-Info "최초 1회 터미널에서 아래 순서로 로그인해 주세요:"
        Write-Info "  1) (미설치 시) irm https://claude.ai/install.ps1 | iex"
        Write-Info "  2) claude 실행 -> /login 으로 구독 계정 로그인 -> 종료"
    }
}

Write-Host ""
Write-Header "설치 완료"
if ($installAgy) {
    Write-Info "Antigravity 위젯: Antigravity 앱을 실행하면 자동으로 뜹니다. (수동 실행: 실행하기.vbs)"
}
if ($installClaude) {
    Write-Info "Claude Code 위젯: Claude Code 세션을 시작하면 자동으로 뜹니다. (수동 실행: start_claude_widget.vbs)"
}
Write-Info "나중에 폴더를 옮겼다면 설치.bat을 다시 한 번 실행해 주세요."
Write-Info "등록을 해제하려면 제거.bat을 실행하세요."
