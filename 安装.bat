@echo off
chcp 65001 >nul
setlocal
set "BASE=%~dp0"
set "TMP=%BASE%_tmp"
set "TEMP=%BASE%_tmp"
if not exist "%TMP%" mkdir "%TMP%"

rem --- 1. find a python ---
set "PY="
if exist "%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" set "PY=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
if not defined PY if exist "%USERPROFILE%\.dsh\dsh-runtimes\dsh-plugin-desktop-primary-runtime\dependencies\python\python.exe" set "PY=%USERPROFILE%\.dsh\dsh-runtimes\dsh-plugin-desktop-primary-runtime\dependencies\python\python.exe"
if not defined PY ( where python >nul 2>&1 && set "PY=python" )
if not defined PY ( where py     >nul 2>&1 && set "PY=py -3" )
if not defined PY (
    echo.
    echo [ERROR] Python not found.
    echo Please install Python 3.10+ from https://www.python.org/downloads/
    echo Remember to tick "Add Python to PATH" during setup.
    echo.
    pause
    exit /b 1
)
echo Using Python: %PY%

echo.
echo [1/2] Installing dependencies into pylibs\ ...
if exist "%BASE%tools\_pip.py" (
    %PY% "%BASE%tools\_pip.py" install -r "%BASE%requirements.txt" --target "%BASE%pylibs" -i https://pypi.tuna.tsinghua.edu.cn/simple --no-cache-dir
) else (
    %PY% -m pip install -r "%BASE%requirements.txt" --target "%BASE%pylibs" -i https://pypi.tuna.tsinghua.edu.cn/simple --no-cache-dir
)
if errorlevel 1 (
    echo.
    echo [WARN] Mirror install failed. Retrying with the default package index ...
    if exist "%BASE%tools\_pip.py" (
        %PY% "%BASE%tools\_pip.py" install -r "%BASE%requirements.txt" --target "%BASE%pylibs" --no-cache-dir
    ) else (
        %PY% -m pip install -r "%BASE%requirements.txt" --target "%BASE%pylibs" --no-cache-dir
    )
)
if errorlevel 1 (
    echo.
    echo [ERROR] Install failed. Check your network, then run this file again.
    pause
    exit /b 1
)

echo.
echo [2/2] Checking ...
%PY% -c "import sys; sys.path.insert(0,'%BASE%pylibs'); import numpy,scipy,soundfile,sounddevice,pyworld,matplotlib,fastapi,uvicorn,multipart,websockets; print('all dependencies OK (desktop + web)')"
if errorlevel 1 (
    echo [WARN] Some packages failed to import. Run this file again.
    pause
    exit /b 1
)

echo.
echo ============================================
echo   Install finished.
echo   Desktop app : run "启动.bat"
echo   Web app     : run "启动网页版.bat"
echo ============================================
pause
