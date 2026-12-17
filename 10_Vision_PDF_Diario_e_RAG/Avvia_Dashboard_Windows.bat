@echo off
title SegretarIA - Dashboard Web Locale (Episodi 8, 9 ^& 10)
cd /d "%~dp0"

set "UI_VENV=%USERPROFILE%\.segretaria_ui_env"

if not exist "%UI_VENV%\Scripts\streamlit.exe" (
    echo [*] Primo avvio: creazione virtualenv e installazione Streamlit + Mermaid + Google API + Pillow + pypdf in "%UI_VENV%"...
    py -3 -m venv "%UI_VENV%" 2>nul || python -m venv "%UI_VENV%"
    if not exist "%UI_VENV%\Scripts\python.exe" (
        echo [!] Python 3 non trovato. Installa Python 3.11+ da python.org o dal Microsoft Store.
        pause
        exit /b 1
    )
    "%UI_VENV%\Scripts\python.exe" -m pip install --upgrade pip
    "%UI_VENV%\Scripts\python.exe" -m pip install streamlit streamlit-mermaid google-api-python-client google-auth-httplib2 google-auth-oauthlib pillow pillow-heif pypdf
    if errorlevel 1 (
        echo [!] Errore durante l'installazione di Streamlit e dipendenze.
        pause
        exit /b 1
    )
) else (
    "%UI_VENV%\Scripts\python.exe" -c "import googleapiclient, PIL, pypdf, pillow_heif" 2>nul
    if errorlevel 1 (
        echo [*] Aggiornamento Episodio 10: installazione Google API, Pillow, pillow-heif e pypdf...
        "%UI_VENV%\Scripts\python.exe" -m pip install google-api-python-client google-auth-httplib2 google-auth-oauthlib pillow pillow-heif pypdf
    )
)

echo [*] Avvio SegretarIA Dashboard su http://localhost:8501 ...
"%UI_VENV%\Scripts\streamlit.exe" run "%~dp0segretaria_dashboard.py" --browser.gatherUsageStats false
if errorlevel 1 pause
