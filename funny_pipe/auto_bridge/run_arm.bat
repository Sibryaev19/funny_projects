@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title funny_pipe auto_bridge - ARM (8801)

if not exist ".venv\Scripts\python.exe" (
    echo [bridge] .venv не найден. Сначала запустите install.bat
    pause
    exit /b 1
)

echo =========================================================
echo  FunnyPipe bridge - АРМ (ноутбук)
echo  отдача клавиатурой на ВАРМ + приём экраном
echo  Интерфейс: http://127.0.0.1:8801  (порт в .env: ARM_PORT)
echo  Остановка: Ctrl+C
echo =========================================================
echo.

".venv\Scripts\python.exe" -m laptop.app
echo.
echo Сервер остановлен.
pause
