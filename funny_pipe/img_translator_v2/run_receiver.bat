@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title funny_pipe - img_translator_v2 receiver (%RX_PORT%)

if not exist ".venv\Scripts\python.exe" (
    echo [img_translator_v2] .venv не найден. Сначала запустите install.bat
    pause
    exit /b 1
)

echo =========================================================
echo  img_translator_v2 - приёмник кадров
echo  Интерфейс: http://127.0.0.1:8801
echo  Остановка: Ctrl+C
echo =========================================================
echo.

".venv\Scripts\python.exe" -m receiver.app
echo.
echo Сервер остановлен.
pause
