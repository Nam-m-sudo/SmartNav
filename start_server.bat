@echo off
cd /d "%~dp0"
call venv\Scripts\activate
python server\app.py
pause
