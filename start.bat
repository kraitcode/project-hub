@echo off
chcp 65001 >nul
title Project Hub
cd /d "%~dp0"

where py >nul 2>nul && (set "PY=py") || (set "PY=python")

%PY% -c "import sys" >nul 2>nul
if errorlevel 1 (
  echo Python не найден. Установи с https://www.python.org/downloads/ ^(галочка "Add Python to PATH"^).
  pause
  exit /b 1
)

echo Запускаю Project Hub...
%PY% server.py
pause
