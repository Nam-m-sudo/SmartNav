@echo off
REM One-time setup: creates the venv folder and installs packages.
REM Run it again whenever a new part says requirements.txt changed.
cd /d "%~dp0"
if not exist venv (
  echo Creating virtual environment...
  python -m venv venv
)
call venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
echo.
echo Setup finished. Now double-click start_server.bat
pause
