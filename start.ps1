# desk-dashboard 실행 스크립트
#   .\start.ps1          → (adb가 있으면) adb reverse 설정 후 서버 실행
#   .\start.ps1 -Mock    → 가짜 데이터로 실행
param([switch]$Mock, [int]$Port = 8000)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Host "가상환경이 없습니다. README의 설치 단계를 먼저 실행하세요." -ForegroundColor Yellow
    exit 1
}

$adb = Get-Command adb -ErrorAction SilentlyContinue
if ($adb) {
    & adb reverse "tcp:$Port" "tcp:$Port"
    if ($?) { Write-Host "adb reverse 완료 → 태블릿 브라우저에서 http://localhost:$Port" -ForegroundColor Green }
} else {
    Write-Host "adb를 찾지 못했습니다. 태블릿 연결은 README의 'adb 설치' 항목을 참고하세요." -ForegroundColor Yellow
}

$serverArgs = @("server.py", "--port", "$Port")
if ($Mock) { $serverArgs += "--mock" }
& $py @serverArgs
