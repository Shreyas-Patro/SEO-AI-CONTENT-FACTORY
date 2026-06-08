@echo off
REM Start AllDoors + Vault Proptech SEO pipeline on LAN
REM Access from other devices: http://<this-machine-IP>:8000
REM
REM First-time setup: run this once in an elevated PowerShell:
REM   netsh advfirewall firewall add rule name="SEO Pipeline" dir=in action=allow protocol=TCP localport=8000

cd /d "%~dp0"
call .venv\Scripts\activate.bat 2>nul || python -m venv .venv && call .venv\Scripts\activate.bat

echo.
echo Starting SEO Pipeline on http://0.0.0.0:8000
echo Press Ctrl+C to stop.
echo.

uvicorn app:app --host 0.0.0.0 --port 8000 --reload
