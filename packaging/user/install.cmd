@echo off
rem Installs SIRR for the current user; see install.ps1 for the options.
setlocal EnableExtensions DisableDelayedExpansion
set "SIRR_SELF=%~f0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set "SIRR_EXIT=%ERRORLEVEL%"

rem Started by a double-click, Explorer runs cmd /c ""<this file>" " and the window
rem closes at the end: wait for a key, so that the last lines can be read. A terminal
rem stays open by itself. Delayed expansion reads the command line without parsing it,
rem so spaces, quotes and & in the path do no harm.
setlocal EnableDelayedExpansion
set "SIRR_LINE=!cmdcmdline!"
set "SIRR_AFTER_C=!SIRR_LINE:*/c=!"
set "SIRR_WITHOUT_SELF=!SIRR_AFTER_C:%SIRR_SELF%=!"
set "SIRR_CLICKED="
if /i not "!SIRR_AFTER_C!"=="!SIRR_LINE!" if /i not "!SIRR_WITHOUT_SELF!"=="!SIRR_AFTER_C!" set "SIRR_CLICKED=1"
if defined SIRR_CLICKED (
    echo.
    echo Press any key to close this window.
    pause >nul
)
endlocal & endlocal & exit /b %SIRR_EXIT%
