@echo off
rem Starts install-windows.ps1 without changing the PowerShell execution policy.
rem Usage: install-windows.cmd [-Target DIR] [-Python PATH] [-Test]
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-windows.ps1" %*
exit /b %ERRORLEVEL%
