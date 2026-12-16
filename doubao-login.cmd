@echo off
cd /d "%~dp0"
set "PYTHONUTF8=1"
"%~dp0integrations\doubao-web-mcp\.venv\Scripts\python.exe" -u "%~dp0doubao_login.py"
set "DOUBAO_LOGIN_EXIT=%ERRORLEVEL%"
pause
exit /b %DOUBAO_LOGIN_EXIT%
