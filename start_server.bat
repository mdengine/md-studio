@echo off
REM Enterprise MD Studio Windows Startup Script
echo Starting Enterprise MD Studio Server on http://127.0.0.1:8000 ...
set PYTHONPATH=..\md-generator\src;%PYTHONPATH%
python -m uvicorn app:app --host 127.0.0.1 --port 8000 --reload
