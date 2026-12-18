# desk-dashboard 자동 실행 설정 (Windows 로그인 시 서버를 창 없이 실행)
#   .\autostart.ps1            → 시작프로그램 폴더에 바로가기 등록 + 지금 바로 서버 실행
#   .\autostart.ps1 -Remove    → 바로가기 삭제 (실행 중인 서버는 그대로 둠)
#   .\autostart.ps1 -Status    → 등록 여부·서버 실행 여부·로그 위치 확인
#   .\autostart.ps1 -Run       → (바로가기가 쓰는 모드) 서버를 숨김 창으로 실행
# 관리자 권한·레지스트리·작업 스케줄러를 쓰지 않는다. 바로가기 하나만 만든다.
param([switch]$Remove, [switch]$Status, [switch]$Run, [int]$Port = 8000)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$startup  = [Environment]::GetFolderPath("Startup")
$lnk      = Join-Path $startup "desk-dashboard.lnk"
$logDir   = Join-Path $env:LOCALAPPDATA "desk-dashboard"
$log      = Join-Path $logDir "server.log"        # 서버 로그(stderr)
$outLog   = Join-Path $logDir "server.out.log"    # 콘솔 출력(stdout)
$py       = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"

function Test-Listening {
    [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}

function Start-Hidden {
    if (Test-Listening) { return "already" }
    if (-not (Test-Path $py)) { throw "가상환경이 없습니다: $py" }
    New-Item -ItemType Directory -Force $logDir | Out-Null
    foreach ($f in $log, $outLog) { if (Test-Path $f) { Move-Item $f "$f.1" -Force } }
    $env:PYTHONIOENCODING = "utf-8"
    Start-Process -FilePath $py -ArgumentList @("server.py", "--port", "$Port") `
        -WorkingDirectory $PSScriptRoot -WindowStyle Hidden `
        -RedirectStandardError $log -RedirectStandardOutput $outLog | Out-Null
    return "started"
}

if ($Run) {
    Start-Hidden | Out-Null
    exit 0
}

if ($Remove) {
    if (Test-Path $lnk) { Remove-Item $lnk; Write-Host "자동 실행을 해제했습니다: $lnk" -ForegroundColor Green }
    else { Write-Host "등록된 자동 실행이 없습니다." }
    Write-Host "실행 중인 서버는 그대로입니다. 끄려면 작업 관리자에서 python.exe(server.py)를 종료하세요."
    exit 0
}

if ($Status) {
    Write-Host ("자동 실행 등록: " + $(if (Test-Path $lnk) { "예 ($lnk)" } else { "아니오" }))
    Write-Host ("서버 실행 중(포트 $Port): " + $(if (Test-Listening) { "예" } else { "아니오" }))
    Write-Host "로그: $log"
    exit 0
}

# 등록
$ws = New-Object -ComObject WScript.Shell
$s = $ws.CreateShortcut($lnk)
$s.TargetPath       = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
$s.Arguments        = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Run -Port $Port"
$s.WorkingDirectory = $PSScriptRoot
$s.WindowStyle      = 7   # 최소화로 시작 (PowerShell 창이 잠깐도 보이지 않게)
$s.Description      = "desk-dashboard 서버 자동 실행"
$s.Save()
Write-Host "자동 실행을 등록했습니다: $lnk" -ForegroundColor Green

switch (Start-Hidden) {
    "already" { Write-Host "포트 $Port 에서 이미 서버가 실행 중이라 새로 켜지 않았습니다." }
    "started" { Write-Host "서버를 창 없이 실행했습니다. 로그: $log" -ForegroundColor Green }
}
