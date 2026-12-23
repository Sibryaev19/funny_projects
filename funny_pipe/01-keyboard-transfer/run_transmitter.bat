@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title funny_pipe - transmitter (8791)

if not exist ".venv\Scripts\python.exe" (
    echo [funny_pipe] .venv не найден. Сначала запустите install.bat
    pause
    exit /b 1
)

echo =========================================================
echo  FunnyPipe Transmitter - передатчик
echo  Интерфейс: http://127.0.0.1:8791
echo  Остановка: Ctrl+C
echo =========================================================
echo.

".venv\Scripts\python.exe" -m transmitter.app
echo.
echo Сервер остановлен.
pause
