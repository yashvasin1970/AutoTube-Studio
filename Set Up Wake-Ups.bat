@echo off
rem Lets AutoTube make videos while the PC sleeps: Windows wakes the PC (when it's plugged in) a couple of
rem minutes before each video time in config.yaml, the video is made, and the PC goes back to sleep.
rem Run it again after you change the schedule. To undo: autotube uninstall-wake
"%USERPROFILE%\AutoTube\venv\Scripts\python.exe" "%~dp0main.py" install-wake
echo.
pause
