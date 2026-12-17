#!/bin/bash
# ==============================================================================
# SegretarIA - Avvio Rapido Dashboard Web Locale su macOS (Episodio 8)
# ==============================================================================

DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

UI_VENV="$HOME/.segretaria_ui_env"

if [ ! -f "$UI_VENV/bin/streamlit" ]; then
    echo "[*] Primo avvio: installazione Streamlit e Mermaid in $UI_VENV..."
    python3 -m venv "$UI_VENV"
    "$UI_VENV/bin/pip" install --upgrade pip
    "$UI_VENV/bin/pip" install streamlit streamlit-mermaid
fi

echo "[*] Avvio SegretarIA Dashboard su http://localhost:8501 ..."
"$UI_VENV/bin/streamlit" run "$DIR/segretaria_dashboard.py" --browser.gatherUsageStats false
