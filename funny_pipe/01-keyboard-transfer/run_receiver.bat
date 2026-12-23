@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title funny_pipe - receiver (8790)

if not exist ".venv\Scripts\python.exe" (
    echo [funny_pipe] .venv не найден. Сначала запустите install.bat
    pause
    exit /b 1
)

echo =========================================================
echo  FunnyPipe Receiver - приёмник
echo  Интерфейс: http://127.0.0.1:8790
echo  Окно браузера с этой страницей = окно-цель для передатчика
echo  Остановка: Ctrl+C
echo =========================================================
echo.

".venv\Scripts\python.exe" -m receiver.app
echo.
echo Сервер остановлен.
pause
