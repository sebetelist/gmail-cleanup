@echo off
title Gmail Cleanup
if not exist "%~dp0gmail_cleaner.py" (
  echo Unpack the whole ZIP first, then open start.bat from the unpacked folder.
  pause
  exit /b 1
)
set "PY=python"
set "PYW=pythonw"
where py >nul 2>nul && set "PY=py -3" && set "PYW=pyw -3"
%PY% -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul
if errorlevel 1 (
  echo This app needs Python 3.10 or newer. Get it at https://www.python.org/downloads/
  pause
  exit /b 1
)
rem A batch file can't have an icon, so the first start makes a shortcut that has one and shows no console.
set "APP=%~dp0"
if not exist "%~dp0Gmail Cleanup.lnk" powershell -NoProfile -Command "$null = New-Item ($env:APP + 'Gmail Cleanup.lnk'); $s = (New-Object -ComObject Shell.Application).Namespace($env:APP).ParseName('Gmail Cleanup.lnk').GetLink; $s.Path = $env:APP + 'start.bat'; $s.SetIconLocation($env:APP + 'docs\icon.ico', 0); $s.WorkingDirectory = $env:APP; $s.ShowCommand = 7; $s.Save()" >nul 2>nul
start "" %PYW% "%~dp0gmail_cleaner.py"
