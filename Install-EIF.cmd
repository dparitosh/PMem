@echo off
rem One-click EIF installation and verification. Run from the top folder of the extracted customer release ZIP.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy\infra\windows\install-oneclick.ps1" %*
set "installExit=%ERRORLEVEL%"
if not "%installExit%"=="0" echo Installation stopped. Read the report above, correct the problem and double-click Install-EIF.cmd again.
pause
exit /b %installExit%
