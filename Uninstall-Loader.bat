@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ================================================================
echo  Antigravity Theme Studio - Go cai dat & Khoi phuc goc
echo ================================================================
echo Tool se dong Antigravity va khoi phuc file app.asar nguyen ban tu ban backup.
echo.
choice /C YN /M "Ban chac chan muon go theme loader khong"
if errorlevel 2 exit /b 0

python -m core.patcher uninstall --kill-running
if errorlevel 1 (
    echo.
    echo [LOI] Go cai dat that bai.
    pause
    exit /b 1
)
echo.
echo [OK] Da khoi phuc Antigravity ve nguyen ban!
pause
