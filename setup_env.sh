#!/usr/bin/env bash
# Tạo virtual environment .venv và cài thư viện (Linux/macOS)
set -e
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
[ -f config/firebase_config.json ] || cp config/firebase_config.example.json config/firebase_config.json
echo "Xong. Điền apiKey vào config/firebase_config.json rồi chạy ./run.sh"
echo "Lưu ý Linux: cần gói hệ thống python3-tk (sudo apt install python3-tk)."
