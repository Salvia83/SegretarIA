#!/bin/bash
# ==============================================================================
# SegretarIA - Avvio Rapido Dashboard Web Locale su macOS (Episodi 8, 9 & 10)
# ==============================================================================

DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

UI_VENV="$HOME/.segretaria_ui_env"

if [ ! -f "$UI_VENV/bin/streamlit" ]; then
    echo "[*] Primo avvio: installazione Streamlit, Mermaid, Google API, Pillow, pillow-heif e pypdf in $UI_VENV..."
    python3 -m venv "$UI_VENV"
    "$UI_VENV/bin/pip" install --upgrade pip
    "$UI_VENV/bin/pip" install streamlit streamlit-mermaid google-api-python-client google-auth-httplib2 google-auth-oauthlib pillow pillow-heif pypdf
elif ! "$UI_VENV/bin/python" -c "import googleapiclient, PIL, pypdf, pillow_heif" >/dev/null 2>&1; then
    echo "[*] Aggiornamento Episodio 10: installazione librerie Google, Pillow, pillow-heif e pypdf..."
    "$UI_VENV/bin/pip" install google-api-python-client google-auth-httplib2 google-auth-oauthlib pillow pillow-heif pypdf
fi

echo "[*] Avvio SegretarIA Dashboard su http://localhost:8501 ..."
"$UI_VENV/bin/streamlit" run "$DIR/segretaria_dashboard.py" --browser.gatherUsageStats false
