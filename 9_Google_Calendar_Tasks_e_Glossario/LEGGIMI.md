# 📦 Episodio 9: Google Calendar & Tasks, `qwen2.5:32b` & Glossario Personalizzato

Questa cartella contiene tutti gli script puliti dell'**Episodio 9** di *SegretarIA*, pronti per Proxmox VE, macOS e Windows.

## Contenuto

- **`segretaria_google_sync.py`**: Ponte OAuth 2.0 ufficiale verso **Google Calendar API v3** e **Google Tasks API v1** (stesso account `@gmail.com`, invio solo dietro conferma manuale, registro anti-duplicati `google_sync_state.json`).
  - *Nota su Google Keep:* l'API ufficiale `keep.googleapis.com` è riservata agli account aziendali Google Workspace; Google Tasks usa invece lo stesso login OAuth 2.0 gratuito ed è integrato nativamente in Calendar e su Android/iOS.
- **`segretaria_glossary.py`**: Gestione di `glossario.json` (sincronizzato via Syncthing dentro l'Archivio) su 3 livelli — Whisper (`hotwords` / `initial_prompt`), sostituzioni deterministiche (`sbagliato -> corretto`) e normalizzazione Ollama — più riaccodamento selettivo (`analisi.json` / `appunto.md`) per rielaborare note già trascritte saltando Whisper.
- **`segretaria_dashboard.py`**: Dashboard Streamlit aggiornata a 6 schede con **Google Calendar & Tasks**, **Glossario**, **Editor Trascrizioni / Rimetti in coda Ollama** e banner di continuità tra spezzoni `PART:2`.
- **`segretaria_transcribe_diarize.py`**, **`segretaria_extract_ollama.py`**, **`segretaria_pipeline_notturna.py`**: Pipeline del motore notturno aggiornata con `"keep_alive": 0` (anti-OOM), continuità automatica spezzoni consecutivi (`≤ 90s`), ordinamento cronologico `RYYYYMMDD_HHMMSS` e supporto `glossario.json`.
- **`Avvia_Dashboard_Mac.command`** & **`Avvia_Dashboard_Windows.bat`**: Lanciatori desktop 1-Click aggiornati con l'installazione automatica delle librerie Google ufficiali.
- **`glossario_esempio.json`** & **`demo_ep09_archivio/`**: Dati demo sicuri per provare subito Google Calendar/Tasks, continuità `PART:2` e Glossario senza toccare registrazioni personali.

## Sicurezza

Non copiare mai `google_credentials.json` né `google_token.json` dentro le cartelle sincronizzate da Syncthing o su repository pubblici: salvali sempre in `/root/.config/segretaria/` (Linux, `chmod 600`) o `~/.config/segretaria/` (Mac/Windows).
