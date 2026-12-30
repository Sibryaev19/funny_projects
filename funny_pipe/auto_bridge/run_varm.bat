@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title funny_pipe auto_bridge - VARM (8800)

if not exist ".venv\Scripts\python.exe" (
    echo [bridge] .venv не найден. Сначала запустите install.bat
    pause
    exit /b 1
)

echo =========================================================
echo  FunnyPipe bridge - ВАРМ (удалённый комп)
echo  приём клавиатуры с АРМ + отдача экраном
echo  Интерфейс: http://127.0.0.1:8800  (порт в .env: VARM_PORT)
echo  Это окно браузера = окно-цель для АРМ
echo  Остановка: Ctrl+C
echo =========================================================
echo.

".venv\Scripts\python.exe" -m pc.app
echo.
echo Сервер остановлен.
pause
