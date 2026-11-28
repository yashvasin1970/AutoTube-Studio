@echo off
rem Starts (or restarts) the daily autopilot hidden in the background: 2 Shorts + 2 long videos a day,
rem uploaded to your YouTube drafts. It also starts by itself whenever you log in to Windows.
rem Double-click it again after an app update so the autopilot uses the new version.
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*main.py*autopilot*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
timeout /t 2 >nul
start "" "%USERPROFILE%\AutoTube\venv\Scripts\pythonw.exe" "%~dp0main.py" autopilot
echo AutoTube autopilot is running in the background. You can close this window.
timeout /t 5 >nul
