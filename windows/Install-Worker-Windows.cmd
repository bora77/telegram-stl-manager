@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0support\Worker-Install.ps1"
if errorlevel 1 pause
