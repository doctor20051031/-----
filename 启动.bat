@echo off
chcp 65001 >nul
setlocal
set "BASE=%~dp0"
set "TMP=%BASE%_tmp"
set "TEMP=%BASE%_tmp"
if not exist "%TMP%" mkdir "%TMP%"
set "PYTHONIOENCODING=utf-8"

set "PY="
if exist "%USERPROFILE%\.dsh\dsh-runtimes\dsh-plugin-desktop-primary-runtime\dependencies\python\python.exe" set "PY=%USERPROFILE%\.dsh\dsh-runtimes\dsh-plugin-desktop-primary-runtime\dependencies\python\python.exe"
if not defined PY ( where python >nul 2>&1 && set "PY=python" )
if not defined PY ( where py     >nul 2>&1 && set "PY=py -3" )
if not defined PY (
    echo [ERROR] Python not found. Please run 安装.bat first.
    pause
    exit /b 1
)

if not exist "%BASE%pylibs\numpy" (
    echo [ERROR] Dependencies missing. Please run 安装.bat first.
    pause
    exit /b 1
)

%PY% "%BASE%gui.py" --demo
if errorlevel 1 pause