@echo off
rem Explains what is missing or wrong in .env.local and what to enter. Read only; no value is shown. See INSTALLATION.md, step 2.3.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy\infra\windows\check-eif-settings.ps1" %*
set "checkExit=%ERRORLEVEL%"
pause
exit /b %checkExit%
