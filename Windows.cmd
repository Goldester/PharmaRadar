@echo off
setlocal
set "run=py -3.12"
%run% -V >nul 2>&1
if "%errorlevel%"=="0" goto start
set "run=python"
%run% -c "import sys; sys.exit(sys.version_info[:2] != (3,12))" >nul 2>&1
if "%errorlevel%"=="0" goto start
where uv >nul 2>&1
if errorlevel 1 goto missing
set "run=uv run --no-project --python 3.12 python"
:start
%run% -I -X utf8 "%~dp0tools\start.py" %*
if "%errorlevel%"=="0" exit /b 0
goto failed
:missing
echo Install Python 3.12 (64-bit) and try again.
:failed
pause
exit /b 1
