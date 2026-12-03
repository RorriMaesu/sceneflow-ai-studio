@echo off
setlocal
call "%~dp0SETUP_STUDIO.bat" --stop --headless
exit /b %ERRORLEVEL%
