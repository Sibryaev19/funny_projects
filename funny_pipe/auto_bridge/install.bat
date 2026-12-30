@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"
title funny_pipe auto_bridge - install

echo === funny_pipe: установка окружения (auto_bridge) ===
echo.

if not exist ".env" if exist ".env.example" copy ".env.example" ".env" >nul

rem --- 1) ищем Python 3.10+ ---
set "MINVER=310"
set "VFILE=%TEMP%\fpipe_python_ver.tmp"
set "BESTCMD="
set "BESTV=0"
rem кандидаты из PATH (заглушка WindowsApps версию не печатает — отфильтруется)
call :consider py -3
call :consider python
rem типовые папки установки (не зависят от PATH)
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do call :consider "%%~D\python.exe"
for /d %%D in ("%ProgramFiles%\Python3*") do call :consider "%%~D\python.exe"
for /d %%D in ("!ProgramFiles(x86)!\Python3*") do call :consider "%%~D\python.exe"
rem реестр: Python 3.x в любой папке (HKCU и HKLM)
for %%R in (HKCU HKLM) do call :regscan %%R
del "!VFILE!" >nul 2>nul
if defined BESTCMD goto :have_py

rem вручную
echo Python 3.10+ не найден автоматически.
set "MANUAL="
set /p "MANUAL=Укажите полный путь к python.exe (или Enter — отмена): "
if not defined MANUAL (echo Отменено. & pause & exit /b 1)
call :consider "!MANUAL!"
if defined BESTCMD goto :have_py
echo По этому пути не найден рабочий Python 3.10+.
pause
exit /b 1

:have_py
echo.
echo Интерпретатор: !BESTCMD! ^(версия !BESTV!^)
if exist ".venv\Scripts\python.exe" (
    echo .venv уже существует — пропускаю создание.
) else (
    echo Создаю .venv...
    !BESTCMD! -m venv .venv
    if errorlevel 1 (echo Не удалось создать .venv. & pause & exit /b 1)
)

rem --- 2) читаем .env ---
echo.
echo Читаю .env...
set "USE_CORP_PYPI="
set "CORP_PYPI_HOST="
set "CORP_PYPI_TOKEN="
if exist ".env" (
    for /f "usebackq tokens=1,* delims==" %%a in (".env") do (
        if /i "%%a"=="USE_CORP_PYPI" set "USE_CORP_PYPI=%%b"
        if /i "%%a"=="CORP_PYPI_HOST" set "CORP_PYPI_HOST=%%b"
        if /i "%%a"=="CORP_PYPI_TOKEN" set "CORP_PYPI_TOKEN=%%b"
    )
)
rem обрезаем пробелы/комментарии в значениях (оставляем первый токен)
for /f "tokens=1" %%t in ("!USE_CORP_PYPI!") do set "USE_CORP_PYPI=%%t"
for /f "tokens=1" %%t in ("!CORP_PYPI_HOST!") do set "CORP_PYPI_HOST=%%t"
for /f "tokens=1" %%t in ("!CORP_PYPI_TOKEN!") do set "CORP_PYPI_TOKEN=%%t"
if not defined USE_CORP_PYPI (
    echo ОШИБКА: в .env не задан USE_CORP_PYPI ^(true или false^).
    pause
    exit /b 1
)

rem --- 3) установка зависимостей ---
set "PYTHONUTF8=1"
if /i "!USE_CORP_PYPI!"=="true" goto :pip_corporate
if /i "!USE_CORP_PYPI!"=="false" goto :pip_internet
echo ОШИБКА: USE_CORP_PYPI="!USE_CORP_PYPI!" — нужно true или false.
pause
exit /b 1

:pip_corporate
echo Режим установки: корпоративный PyPI
if not defined CORP_PYPI_HOST (
    echo ОШИБКА: при USE_CORP_PYPI=true в .env нужен CORP_PYPI_HOST.
    pause
    exit /b 1
)
if not defined CORP_PYPI_TOKEN (
    echo ОШИБКА: при USE_CORP_PYPI=true в .env нужен CORP_PYPI_TOKEN.
    pause
    exit /b 1
)
echo Установка зависимостей с корпоративного сервера !CORP_PYPI_HOST! ...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --index-url "https://token:!CORP_PYPI_TOKEN!@!CORP_PYPI_HOST!/repo/pypi/simple" --trusted-host "!CORP_PYPI_HOST!" -r requirements.txt
if errorlevel 1 (echo pip завершился с ошибкой. & pause & exit /b 1)
goto :done

:pip_internet
echo Режим установки: публичный PyPI ^(интернет^)
echo Установка зависимостей с публичного PyPI ...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 (echo pip завершился с ошибкой. & pause & exit /b 1)
goto :done

:done
echo.
echo === Готово. Дальше: run_varm.bat (ВАРМ, удалённый комп) или run_arm.bat (АРМ, ноутбук) ===
pause
exit /b 0

rem ================= helpers =================
rem :consider <python-command> — проверить версию, оставить самую новую >= 3.10.
rem Версия читается через temp-файл: for /f ненадёжно запускает кавыченные
rem команды с пробелами в пути (C:\Program Files\Python312).
:consider
set "V="
del "!VFILE!" >nul 2>nul
%* -c "import sys;print(sys.version_info[0]*100+sys.version_info[1])" >"!VFILE!" 2>nul
if exist "!VFILE!" set /p V=<"!VFILE!"
if not defined V goto :eof
echo !V!| findstr /r "^[0-9][0-9]*$" >nul
if errorlevel 1 goto :eof
set /a VN=!V!
if !VN! LSS %MINVER% goto :eof
if !VN! GTR !BESTV! (
    set BESTV=!VN!
    set "BESTCMD=%*"
)
goto :eof

rem :regscan HKCU|HKLM — перечислить ключи PythonCore 3.x
:regscan
for /f "delims=" %%k in ('reg query "%1\Software\Python\PythonCore" /k /reg:64 2^>nul ^| findstr /r "PythonCore\\3\."') do call :regpath "%%k"
goto :eof

rem :regpath "<registry key>" — прочитать InstallPath и предложить python.exe
:regpath
set "IP="
for /f "tokens=2,*" %%a in ('reg query %~1\InstallPath /ve /reg:64 2^>nul') do set "IP=%%b"
if not defined IP goto :eof
if "!IP:~-1!" neq "\" set "IP=!IP!\"
if exist "!IP!python.exe" call :consider "!IP!python.exe"
goto :eof
