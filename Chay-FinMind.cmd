@echo off
setlocal
set "BOOTSTRAP=%~dp0scripts\bootstrap-finmind.ps1"
if not exist "%BOOTSTRAP%" (
  echo [LOI] Thieu scripts\bootstrap-finmind.ps1.
  if /i not "%~1"=="--check" pause
  exit /b 1
)
set "PS_EXE=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if not exist "%PS_EXE%" set "PS_EXE=powershell.exe"
set "CHECK_ARG="
if not "%~2"=="" goto usage
if not "%~1"=="" if /i not "%~1"=="--check" goto usage
if /i "%~1"=="--check" set "CHECK_ARG=-Check"
"%PS_EXE%" -NoProfile -ExecutionPolicy Bypass -File "%BOOTSTRAP%" -Root "%~dp0." %CHECK_ARG%
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" if /i not "%~1"=="--check" pause
exit /b %EXIT_CODE%

:usage
echo Cach dung: Chay-FinMind.cmd [--check]
exit /b 2
