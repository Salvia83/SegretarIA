# 📦 Episodio 10 — Visione Computazionale, PDF, Fusione Audio+Foto, Diario HA+Google & Chat col Passato (RAG)

Questa cartella contiene tutti gli script aggiornati dell'Episodio 10 della serie **SegretarIA**, già pronti per Proxmox (`LXC 100` + `LXC 101`) e per uso Desktop standalone (macOS / Windows).

---

## 📁 Contenuto

- **`segretaria_vision_ingest.py`**:
  - Analisi **Ollama Vision** (`qwen3.5:9b`, `qwen2.5vl:7b` o `gemma4:12b`) su foto `.jpg`/`.png`, Motion Photo `*.MP.jpg` e Apple `.HEIC`/`.HEIF` (`pillow-heif`), con ridimensionamento automatico `1600px`, lettura EXIF Data/Ora e GPS OpenStreetMap (file RAW fotografici esclusi per evitare intasamenti).
  - Estrazione testo **PDF** (nativa `pdftotext`/`pypdf` + fallback Vision OCR per PDF scansionati).
  - Ingestione note testuali e link web **`TG_TESTO_*.txt`** saltando Whisper.
  - **Fusione Retroattiva Audio + Foto (`--fuse-archive`)**: collega automaticamente foto scattate nello stesso intervallo di una registrazione audio anche se scaricate giorni dopo!
- **`segretaria_rag.py`**:
  - Indice ibrido locale `_rag_index/index.json` (**BM25+ italiano** istantaneo + embeddings vettoriali opzionali) su trascrizioni, OCR, PDF, cantina vini, prezzi e diario giornaliero.
  - Funziona **H24** anche sui 2 GB del Lenovo Tiny e quando il Dell è spento (`search_only`), e usa automaticamente un server Ollama in LAN appena disponibile.
- **`segretaria_daily_journal.py`** + **`segretaria-daily-journal.service`** / **`.timer`**:
  - Raccoglie ogni giorno alle `08:30` e `23:50` presenza/soste da Home Assistant, dati sonno/sport Garmin, eventi Google Calendar (inclusi calendari condivisi con scope `calendar.readonly`) e **meteo reale Open-Meteo dei luoghi visitati**.
  - Imposta opzionalmente le entità HA tramite variabili ambiente `HA_PERSON_ENTITY`, `HA_GEOCODED_ENTITY`, `HA_WEATHER_ENTITY`.
- **`segretaria_extract_ollama.py`**, **`segretaria_pipeline_notturna.py`**, **`segretaria_dashboard.py`**, **`segretaria_google_sync.py`**:
  - Pipeline notturna unificata + nuove schede Streamlit **`💬 Chat col Passato (RAG)`**, **`📅 Diario Giornaliero`** e **`🍷 Cantina & Prezzi`**.
- **`Avvia_Dashboard_Mac.command`** & **`Avvia_Dashboard_Windows.bat`**:
  - Launcher desktop 1-Click aggiornati con `pillow`, `pillow-heif` e `pypdf`.
- **`demo_ep10_archivio/`** & **`demo_ep10_input/`**:
  - Set di file sintetici al 100% sicuri (locandina sagra, cartellino prezzo, etichetta Barolo + audio fuso, preventivo PDF, nota Telegram e 2 giornate demo di Diario) per testare tutto all'istante senza esporre dati reali.
