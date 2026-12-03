@echo off
setlocal
cd /d "%~dp0"
if exist "%~dp0SceneFlowSetup.exe" goto ready
if not exist "%~dp0temp" mkdir "%~dp0temp"
set "TMP=%~dp0temp"
set "TEMP=%TMP%"
"%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.IO.Compression.dll /r:System.IO.Compression.FileSystem.dll /r:System.Web.Extensions.dll /out:"%~dp0SceneFlowSetup.exe" "%~dp0scripts\SceneFlowSetup.cs" "%~dp0scripts\WindowsSetupPayload.cs" "%~dp0scripts\WindowsSetupForm.cs" "%~dp0scripts\WindowsSetupRepair.cs"
if errorlevel 1 (
  echo Could not build the setup helper. Open the full SceneFlow-Setup.exe to install Studio.
  exit /b 1
)
:ready
if "%~1"=="" (
  "%~dp0SceneFlowSetup.exe" --setup-only
) else (
  "%~dp0SceneFlowSetup.exe" %*
)
exit /b %ERRORLEVEL%
