@echo off
rem Checks the Windchill agents end to end: settings, Windchill reads, trigger states, poller health, agent outcomes,
rem EIF services, language model and lessons. Read only. Add --run-agents to also run each agent once.
rem Run from the top folder of the installation, with EIF started.
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "Set-Location -LiteralPath '%~dp0'; . .\deploy\infra\windows\runtime-config.ps1; Import-EifEnvironment -Root (Get-Location).Path -EnvFile '.env.local'; $env:PYTHONUTF8='1'; & .\backend\.dt_venv\Scripts\python.exe -m backend.windchill_mcp.acceptance %*; exit $LASTEXITCODE"
set "checkExit=%ERRORLEVEL%"
if not "%checkExit%"=="0" echo One or more checks failed. Each FAIL line says what to fix; see INSTALLATION.md, "Check the agents".
pause
exit /b %checkExit%
