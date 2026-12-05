@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0support\Worker-Start.ps1"
if errorlevel 1 pause
