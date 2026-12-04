#!/usr/bin/env bash
# Single-service launcher for Render (or any host that gives one $PORT):
# API runs privately on 127.0.0.1:8000, the Streamlit UI is served on $PORT.
set -e
export STATE_DIR="${STATE_DIR:-/tmp/nrw_state}"
export API_URL="http://127.0.0.1:8000"
mkdir -p "$STATE_DIR"
uvicorn app.main:app --host 127.0.0.1 --port 8000 &
python - <<'PY'
import time, urllib.request
for _ in range(90):
    try:
        urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=2); print("API ready"); break
    except Exception:
        time.sleep(1)
PY
exec streamlit run ui/app.py --server.port "${PORT:-8501}" --server.address 0.0.0.0 --server.headless true --browser.gatherUsageStats false
