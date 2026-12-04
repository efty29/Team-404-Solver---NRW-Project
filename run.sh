#!/usr/bin/env bash
# NRW Command Platform - local run without Docker (Linux/macOS)
set -e
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
. .venv/bin/activate
pip install -q -r requirements.txt
export AS_OF=2025-12-01T18:30:00Z
uvicorn app.main:app --host 127.0.0.1 --port 8000 &
sleep 6
API_URL=http://127.0.0.1:8000 streamlit run ui/app.py --server.port 8501
