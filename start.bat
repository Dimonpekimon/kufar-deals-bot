@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
where python >nul 2>nul
if errorlevel 1 (
  echo Python не найден. Установи Python 3 с https://www.python.org/downloads/
  echo и при установке отметь галочку "Add python.exe to PATH".
  pause
  exit /b 1
)
python bot.py
echo.
pause
