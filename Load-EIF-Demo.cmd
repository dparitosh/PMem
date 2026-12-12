@echo off
rem Loads the EIF demo (Engineering ODS history and investigations, Windchill source) into a running EIF.
rem Run after Install-EIF.cmd, from the top folder. Safe to run again.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy\infra\windows\load-eif-demo.ps1" %*
set "demoExit=%ERRORLEVEL%"
if not "%demoExit%"=="0" echo Demo loading stopped. Read the message above, correct the problem and run Load-EIF-Demo.cmd again.
pause
exit /b %demoExit%
