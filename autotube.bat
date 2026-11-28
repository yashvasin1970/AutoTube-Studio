@echo off
rem Runs the AutoTube CLI with its private Python environment. Example: autotube make --format short
"%USERPROFILE%\AutoTube\venv\Scripts\python.exe" "%~dp0main.py" %*
