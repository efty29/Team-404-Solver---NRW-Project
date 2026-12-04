@echo off
REM NRW Command Platform - local run without Docker (Windows)
cd /d %~dp0
if not exist .venv (
  python -m venv .venv
)
call .venv\Scripts\activate
python -m pip install --upgrade pip >nul
pip install -r requirements.txt
set "AS_OF=2025-12-01T18:30:00Z"
set "API_URL=http://127.0.0.1:8000"
start "NRW API" cmd /k "call .venv\Scripts\activate && uvicorn app.main:app --host 127.0.0.1 --port 8000"
timeout /t 8 >nul
start "NRW UI" cmd /k "call .venv\Scripts\activate && streamlit run ui/app.py --server.port 8501"
echo.
echo API: http://127.0.0.1:8000/docs     UI: http://127.0.0.1:8501
