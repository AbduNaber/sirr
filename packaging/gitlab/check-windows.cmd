@echo off
rem Starts check-windows.ps1 without changing the PowerShell execution policy.
rem Usage: check-windows.cmd [-Target DIR] [-Python PATH]
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0check-windows.ps1" %*
exit /b %ERRORLEVEL%
