@echo off
REM Start AllDoors + Vault Proptech SEO pipeline on LAN
REM Access from other devices: http://<this-machine-IP>:8000
REM
REM First-time setup: run this once in an elevated PowerShell:
REM   netsh advfirewall firewall add rule name="SEO Pipeline" dir=in action=allow protocol=TCP localport=8000
REM
REM IMPORTANT: This is the ONLY way this app should be started. Never run
REM `uvicorn app:app ...` manually in another terminal — a second instance
REM writing to the same database at the same time causes intermittent
REM errors for everyone on the LAN. This script refuses to start a second
REM copy for that reason.

cd /d "%~dp0"
call venv\Scripts\activate.bat

echo Checking port 8000...
powershell -NoProfile -Command ^
    "if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) { " ^
    "Write-Host 'ERROR: Port 8000 is already in use — a server instance is already running.' -ForegroundColor Red; " ^
    "Write-Host 'Find it with: Get-NetTCPConnection -LocalPort 8000 -State Listen' -ForegroundColor Yellow; " ^
    "Write-Host 'Stop it with: Stop-Process -Id <OwningProcess> -Force' -ForegroundColor Yellow; " ^
    "exit 1 }"
if errorlevel 1 (
    pause
    exit /b 1
)

if not exist logs mkdir logs

echo.
echo Starting SEO Pipeline on http://0.0.0.0:8000
echo Full output (including any crash tracebacks) is also saved to logs\server.log
echo Press Ctrl+C to stop.
echo.

powershell -NoProfile -Command "uvicorn app:app --host 0.0.0.0 --port 8000 --reload --timeout-keep-alive 75 2>&1 | Tee-Object -FilePath logs\server.log"
