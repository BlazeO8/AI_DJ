#!/usr/bin/env bash
# Needs: python3.10+, ffmpeg (with the rubberband filter and libmp3lame), pip packages in requirements.txt
set -e
cd "$(dirname "$0")"
pip install -r requirements.txt
ffmpeg -hide_banner -filters 2>/dev/null | grep -q rubberband || echo "WARNING: your ffmpeg has no 'rubberband' filter - time-stretch/pitch-shift will fail"
python3 backend/app.py   # http://127.0.0.1:5000
