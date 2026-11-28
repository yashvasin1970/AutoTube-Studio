@echo off
title AutoTube Studio
rem Opens the dashboard in your browser. Keep this window open while you use it.
"%USERPROFILE%\AutoTube\venv\Scripts\python.exe" "%~dp0main.py" dashboard
pause
