@echo off
setlocal EnableExtensions
rem One-click update: downloads the latest AutoTube from GitHub and copies it over this folder.
rem Keeps your config.yaml, .env, YouTube sign-in, music and videos. Then installs new packages.
title Update AutoTube
set "APP=%~dp0"
cd /d "%APP%"
if not exist "%APP%main.py" (
  echo  Put this file in your AutoTube folder ^(the one with main.py^), then double-click it again.
  goto :fail
)
echo.
echo  ==================================================
echo    Updating AutoTube to the latest version
echo  ==================================================
echo.

set "UPD=%TEMP%\autotube-update"
if exist "%UPD%" rmdir /s /q "%UPD%"
mkdir "%UPD%" || goto :fail

echo  [1/4] Downloading
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ProgressPreference='SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -UseBasicParsing -Uri 'https://github.com/yashvasin1970/AutoTube-Studio/archive/refs/heads/main.zip' -OutFile '%UPD%\main.zip'; Expand-Archive -Force -Path '%UPD%\main.zip' -DestinationPath '%UPD%'"
set "SRC=%UPD%\AutoTube-Studio-main"
if not exist "%SRC%\main.py" (
  echo  The download didn't work. Check the internet connection, then try again.
  goto :fail
)
echo        OK

echo  [2/4] Copying the new files ^(your config.yaml, .env and sign-in stay as they are^)
for %%D in (autotube tests assets .claude) do call :copydir "%%D" || goto :fail
for %%F in (main.py requirements.txt README.md .gitignore .env.example setup.bat autotube.bat "Install AutoTube.bat" "Set Up Wake-Ups.bat" "Start Autopilot.bat" "Start Dashboard.bat") do (
  if exist "%SRC%\%%~F" copy /Y "%SRC%\%%~F" "%APP%%%~F" >nul || goto :fail
)
echo        OK

echo  [3/4] Settings
if not exist "%APP%config.yaml" copy /Y "%SRC%\config.yaml" "%APP%config.yaml" >nul
findstr /R /C:"^self_heal:" "%APP%config.yaml" >nul 2>nul
if errorlevel 1 (
  >>"%APP%config.yaml" echo.
  >>"%APP%config.yaml" echo self_heal: true
  echo        turned on self-heal
) else (
  echo        OK
)

echo  [4/4] Packages and check-up
call "%APP%setup.bat" /nopause
if errorlevel 1 goto :fail

rmdir /s /q "%UPD%" >nul 2>nul
echo.
echo  ==================================================
echo    Done! AutoTube is up to date.
echo  ==================================================
echo   If AutoTube Studio or the Autopilot was open, close it and open it again.
echo   New: the /yt- YouTube skills in a Claude Code chat opened in this folder.
echo.
pause
exit /b 0

:copydir
if not exist "%SRC%\%~1" exit /b 0
robocopy "%SRC%\%~1" "%APP%%~1" /E /R:2 /W:2 /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 (
  echo  Couldn't copy the %~1 folder. Close AutoTube Studio and the Autopilot, then try again.
  exit /b 1
)
exit /b 0

:fail
echo.
echo  The update didn't finish. Take a photo of this window and ask for help.
pause
exit /b 1
