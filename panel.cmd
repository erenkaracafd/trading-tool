@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    echo Kurulum eksik: .venv klasoru yok. README.md dosyasina bak.
    pause
    exit /b 1
)
rem No "Deploy" button and no menu at the top of the page: both are in English.
set STREAMLIT_CLIENT_TOOLBAR_MODE=minimal
.venv\Scripts\python.exe -m streamlit run panel.py --server.address 127.0.0.1 --browser.gatherUsageStats false --theme.primaryColor "#4C8BF5"
