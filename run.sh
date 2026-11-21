#!/usr/bin/env bash
[ -x .venv/bin/python ] || { echo "Chưa có .venv, hãy chạy ./setup_env.sh trước."; exit 1; }
exec .venv/bin/python main.py
