@echo off
setlocal EnableExtensions
rem One-click install of AutoTube on a new Windows computer: Python, FFmpeg, AutoTube's packages, your video
rem history and the AutoTube Studio icon. Safe to run again (it skips what's already there).
rem   /test   check only: don't open AutoTube Studio or wait for a key at the end
title Install AutoTube
cd /d "%~dp0"
echo.
echo  ==================================================
echo    Installing AutoTube on this computer
echo  ==================================================
echo   This takes about 5-10 minutes. Keep this window open.
echo.

rem Keep AutoTube's own files on this PC (OneDrive "Always keep on this device"); old video folders stay online.
attrib +P "%~dp0*.*" >nul 2>nul
for %%D in (autotube assets credentials backup) do if exist "%~dp0%%D" attrib +P "%~dp0%%D\*" /s /d >nul 2>nul

where winget >nul 2>nul
if errorlevel 1 (
  echo  Windows' installer tool "winget" is missing.
  echo  Open the Microsoft Store, install "App Installer", then double-click this file again.
  goto :fail
)

echo  [1/4] Python
call :find_python
if not defined AUTOTUBE_PY (
  echo        installing Python 3.13 ...
  winget install --id Python.Python.3.13 -e --silent --accept-package-agreements --accept-source-agreements --disable-interactivity >nul 2>nul
  call :find_python
)
if not defined AUTOTUBE_PY (
  echo  Python couldn't be installed. Install it from https://www.python.org/downloads/
  echo  ^(tick "Add python.exe to PATH"^), then double-click this file again.
  goto :fail
)
echo        OK

echo  [2/4] FFmpeg ^(makes the videos^)
call :find_ffmpeg
if not defined FFMPEG_OK (
  echo        installing FFmpeg ...
  winget install --id Gyan.FFmpeg -e --silent --accept-package-agreements --accept-source-agreements --disable-interactivity >nul 2>nul
  call :find_ffmpeg
)
if not defined FFMPEG_OK (
  echo  FFmpeg couldn't be installed. Check the internet connection, then double-click this file again.
  goto :fail
)
echo        OK

echo  [3/4] AutoTube ^(packages, your video history, the AutoTube Studio icon^)
call "%~dp0setup.bat" /nopause
if errorlevel 1 goto :fail

echo  [4/4] Opening AutoTube Studio
if /i not "%~1"=="/test" start "" "%USERPROFILE%\AutoTube\venv\Scripts\pythonw.exe" "%~dp0main.py" app
echo.
echo  ==================================================
echo    Done! AutoTube is installed.
echo  ==================================================
echo   1. In AutoTube Studio, click "Connect YouTube" and sign in.
echo   2. Next time, open it with the AutoTube Studio icon on your Desktop.
echo   3. Use AutoTube on ONE computer at a time. On your other computer,
echo      close AutoTube Studio and restart that PC, or both make the same videos.
echo.
if /i not "%~1"=="/test" pause
exit /b 0

:fail
echo.
echo  The install didn't finish. Take a photo of this window and ask for help.
if /i not "%~1"=="/test" pause
exit /b 1

:find_python
set "AUTOTUBE_PY="
if exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" set "AUTOTUBE_PY="%LOCALAPPDATA%\Programs\Python\Python313\python.exe""
if not defined AUTOTUBE_PY if exist "%ProgramFiles%\Python313\python.exe" set "AUTOTUBE_PY="%ProgramFiles%\Python313\python.exe""
if not defined AUTOTUBE_PY (
  py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul && set "AUTOTUBE_PY=py -3"
)
if not defined AUTOTUBE_PY (
  python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul && set "AUTOTUBE_PY=python"
)
exit /b 0

:find_ffmpeg
set "FFMPEG_OK="
where ffmpeg >nul 2>nul && set "FFMPEG_OK=1"
if not defined FFMPEG_OK dir /b "%LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg*" >nul 2>nul && set "FFMPEG_OK=1"
exit /b 0
