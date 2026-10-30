@echo off
REM Same as start_server.bat, but also SAVES every picture the phone sends
REM (logs\frames\<date_time>\) - test data for tuning. Zip that folder and send it.
cd /d "%~dp0"
call venv\Scripts\activate
set SMARTNAV_SAVE_FRAMES=1
python server\app.py
pause
