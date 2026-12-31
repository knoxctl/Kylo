#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
  echo "[!] python3 not found. Please install Python 3.9+."
  exit 1
fi

if ! python3 -c "import requests, rich" >/dev/null 2>&1; then
  echo "[*] Installing required packages..."
  python3 -m pip install -r requirements.txt
fi

exec python3 kylo.py "$@"