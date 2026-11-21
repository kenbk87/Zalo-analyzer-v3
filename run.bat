@echo off
if not exist .venv\Scripts\python.exe (
  echo Chua co .venv, hay chay setup_env.bat truoc.
  exit /b 1
)
.venv\Scripts\python.exe main.py
