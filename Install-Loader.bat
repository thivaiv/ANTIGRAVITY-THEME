@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ================================================================
echo  Antigravity Theme Studio - Cai dat Loader (1 lan duy nhat)
echo ================================================================
echo Luu y: Tool se dong Antigravity de backup va chen loader nhe vao app.asar.
echo Sau khi cai xong, moi thay doi anh nen / avatar se hot-reload khong can dong app.
echo.
choice /C YN /M "Ban co muon tiep tuc khong"
if errorlevel 2 exit /b 0

python -m core.patcher install --kill-running
if errorlevel 1 (
    echo.
    echo [LOI] Cai dat that bai. Khong co thay doi nao bi hong.
    pause
    exit /b 1
)
echo.
echo [OK] Da cai dat xong! Hay mo lai Antigravity va chay Start-ThemeStudio.bat de tuy bien.
pause
