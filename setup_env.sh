#!/usr/bin/env bash
# Tạo virtual environment .venv và cài thư viện (Linux/macOS)
set -e
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
[ -f config/firebase_config.json ] || cp config/firebase_config.example.json config/firebase_config.json
echo "Xong. Điền apiKey vào config/firebase_config.json rồi chạy: .venv/bin/python main_qt.py"
