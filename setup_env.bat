@echo off
REM Tao virtual environment .venv va cai thu vien (Windows)
python -m venv .venv || goto :error
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt || goto :error
if not exist config\firebase_config.json copy config\firebase_config.example.json config\firebase_config.json
echo.
echo Xong. Dien apiKey vao config\firebase_config.json roi chay: .venv\Scripts\python.exe main_qt.py
exit /b 0
:error
echo Cai dat that bai.
exit /b 1
