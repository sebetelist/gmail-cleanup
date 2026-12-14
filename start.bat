@echo off
title Gmail Cleanup
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
%PY% "%~dp0gmail_cleaner.py"
if errorlevel 1 (
  echo.
  echo If Python is missing, get it at https://www.python.org/downloads/
  pause
)
