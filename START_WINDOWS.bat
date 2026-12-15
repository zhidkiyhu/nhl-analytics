@echo off
setlocal
cd /d "%~dp0"
title NHL Analytics 0.4.0
where py >nul 2>nul
if not errorlevel 1 goto use_py
where python >nul 2>nul
if not errorlevel 1 goto use_python
echo Python was not found. Install Python 3.11+ and enable Add Python to PATH.
pause
exit /b 1
:use_py
set "PY=py"
goto install
:use_python
set "PY=python"
:install
echo Installing required packages...
%PY% -m pip install -r requirements.txt
if errorlevel 1 goto install_error
echo Starting NHL Analytics at http://127.0.0.1:8000
start "" http://127.0.0.1:8000
%PY% -m uvicorn server:app --host 0.0.0.0 --port 8000
goto end
:install_error
echo Package installation failed. Check your internet connection and Python installation.
pause
exit /b 1
:end
pause
endlocal
