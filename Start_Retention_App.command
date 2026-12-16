#!/bin/bash
cd "$(dirname "$0")"

echo "=========================================================="
echo "   Retention Analytics Agent - HR & OB Dashboard"
echo "=========================================================="
echo ""
echo "Starting up... Your browser will open automatically."
echo "Keep this small window open while using the dashboard,"
echo "and simply close it when you are done."
echo ""

PY_CMD=""
if command -v python3 >/dev/null 2>&1; then
    PY_CMD="python3"
elif command -v python >/dev/null 2>&1; then
    PY_CMD="python"
fi

if [ -z "$PY_CMD" ]; then
    echo "[Setup Needed] Python 3 was not found on this Mac."
    echo "Please install Python 3 from https://www.python.org/downloads/"
    read -p "Press Return to close..."
    exit 1
fi

# Check if already running on port 8000
if $PY_CMD -c "import socket, sys; s=socket.socket(); s.settimeout(0.5); r=s.connect_ex(('127.0.0.1', 8000)); s.close(); sys.exit(0 if r==0 else 1)" >/dev/null 2>&1; then
    echo "Dashboard is already running! Opening your browser..."
    open "http://127.0.0.1:8000"
    exit 0
fi

# Install lightweight Flask package quietly if missing
if ! $PY_CMD -c "import flask" >/dev/null 2>&1; then
    echo "Installing lightweight dashboard helper (first-time only)..."
    $PY_CMD -m pip install -q -r requirements.txt >/dev/null 2>&1 || true
fi

# Ensure SQLite HR database exists
if [ ! -f "hr_retention.db" ]; then
    echo "Preparing HR database (300 employee records)..."
    $PY_CMD setup_db.py
fi

echo "Dashboard ready at http://127.0.0.1:8000"
$PY_CMD app.py --open-browser
