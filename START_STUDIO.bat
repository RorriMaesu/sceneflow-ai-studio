@echo off
setlocal
call "%~dp0SETUP_STUDIO.bat" --open %*
exit /b %ERRORLEVEL%
