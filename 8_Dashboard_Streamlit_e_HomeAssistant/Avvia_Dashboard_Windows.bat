@echo off
title SegretarIA - Dashboard Web Locale (Episodio 8)
cd /d "%~dp0"

set "UI_VENV=%USERPROFILE%\.segretaria_ui_env"

if not exist "%UI_VENV%\Scripts\streamlit.exe" (
    echo [*] Primo avvio: creazione virtualenv e installazione Streamlit + Mermaid in "%UI_VENV%"...
    py -3 -m venv "%UI_VENV%" 2>nul || python -m venv "%UI_VENV%"
    if not exist "%UI_VENV%\Scripts\python.exe" (
        echo [!] Python 3 non trovato. Installa Python 3.11+ da python.org o dal Microsoft Store.
        pause
        exit /b 1
    )
    "%UI_VENV%\Scripts\python.exe" -m pip install --upgrade pip
    "%UI_VENV%\Scripts\python.exe" -m pip install streamlit streamlit-mermaid
    if errorlevel 1 (
        echo [!] Errore durante l'installazione di Streamlit.
        pause
        exit /b 1
    )
)

echo [*] Avvio SegretarIA Dashboard su http://localhost:8501 ...
"%UI_VENV%\Scripts\streamlit.exe" run "%~dp0segretaria_dashboard.py" --browser.gatherUsageStats false
if errorlevel 1 pause
