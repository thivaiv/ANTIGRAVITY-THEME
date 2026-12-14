@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Dang khoi dong Antigravity Theme Studio...
python server.py
if errorlevel 1 (
    echo.
    echo [LOI] Khong khoi dong duoc server. Hay kiem tra da cai Python 3 chua.
    pause
)
