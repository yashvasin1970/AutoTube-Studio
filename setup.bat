@echo off
setlocal
rem One-time setup: creates the Python environment in %USERPROFILE%\AutoTube (outside OneDrive and
rem outside AppData) and installs the packages. "Install AutoTube.bat" runs this for you on a new computer.
rem   /nopause   don't wait for a key at the end (used by Install AutoTube.bat)
set "VENV=%USERPROFILE%\AutoTube\venv"
set "PY="
if defined AUTOTUBE_PY set "PY=%AUTOTUBE_PY%"
if not defined PY where py >nul 2>nul && set "PY=py -3"
if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" set "PY="%LOCALAPPDATA%\Programs\Python\Python313\python.exe""
if not defined PY if exist "%ProgramFiles%\Python313\python.exe" set "PY="%ProgramFiles%\Python313\python.exe""
if not defined PY set "PY=python"

if not exist "%VENV%\Scripts\python.exe" (
  echo Creating Python environment in %VENV% ...
  %PY% -m venv "%VENV%" || goto :fail
)
"%VENV%\Scripts\python.exe" -m pip install --upgrade pip --quiet --disable-pip-version-check
"%VENV%\Scripts\python.exe" -m pip install -r "%~dp0requirements.txt" --disable-pip-version-check || goto :fail
if not exist "%~dp0.env" copy "%~dp0.env.example" "%~dp0.env" >nul && echo Created .env - add your API keys to it.
rem On a new computer: bring the video history from the backup folder (never overwrites an existing one).
"%VENV%\Scripts\python.exe" "%~dp0main.py" restore
"%VENV%\Scripts\python.exe" "%~dp0main.py" install-app
echo.
"%VENV%\Scripts\python.exe" "%~dp0main.py" doctor
echo.
if /i not "%~1"=="/nopause" pause
exit /b 0

:fail
echo Setup failed. Make sure Python 3.11+ is installed: winget install Python.Python.3.13
if /i not "%~1"=="/nopause" pause
exit /b 1
