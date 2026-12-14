@echo off
chcp 65001 >nul
title Gmail Cleaner
py -3 "%~dp0gmail_cleaner.py"
if errorlevel 1 pause
