# 🏁 SegretarIA — Episodio 11: Pulizia 30gg, Quarantena 0-byte, Gemma 4, Router, Calendar Multi-Giorno & HA MQTT

Questa cartella contiene tutti gli script finali dell'Episodio 11:

- **`segretaria_ollama_router.py`**: Router Ollama a scalare orientato alla qualita' (`PC GPU Remoto gemma4:31b` -> `Mini-PC Locale gemma4:26b`), con verifica `/api/tags`, `/api/ps`, blocco opzionale da Home Assistant (`WebODM`, switch manuale e soglie carico CPU/RAM/GPU al `60%` per evitare contese con lavori pesanti) e scarico automatico VRAM/RAM (`keep_alive=0`).
- **`segretaria_cleanup_30gg.py`** + **`segretaria-cleanup-30gg.service`** / **`.timer`**: Gestione sicura spazio audio con **avviso automatico dopo 1 anno (`365 giorni`, zero eliminazioni automatiche)** e scelta manuale in Streamlit `⚙️ Stato Sistema`, oppure modalita' automatica `--days 30 --apply` su SSD piccoli — solo se `trascrizione.txt`, `analisi.json` e `appunto.md` sono completi e validi.
- **`segretaria_pipeline_notturna.py`**: Pipeline notturna aggiornata con **quarantena preventiva in `1_Input/_scarti/`** per audio vuoti (`0 byte`) o corrotti, routing automatico `Trooper -> Dell` con failover locale e scarico finale VRAM remota.
- **`segretaria_extract_ollama.py`** + **`segretaria_vision_ingest.py`**: Supporto nativo ai modelli **Gemma 4** (`"think": False` con fallback HTTP 400), sanitizzazione record vino/prezzi, iniezione glossario in Vision OCR e `[DATA REGISTRAZIONE: YYYY-MM-DD]` + `start_date`/`end_date`/`all_day` per Google Calendar.
- **`segretaria_google_sync.py`** + **`segretaria_dashboard.py`**: Parsing prioritario dei mesi italiani prima dei formati numerici (`"8-9 marzo"` non diventa `8 settembre`), rollover automatico all'anno successivo, supporto eventi **Tutto il giorno / Multi-giorno** con data fine esclusiva API v3 e pannello **`📝 Contesto a Posteriori`** in Dashboard.
- **`segretaria_context_linker.py`** *(novita' `v1.1`)*: Premessa / Contesto a posteriori da Telegram (`CONTESTO: ...`, `CONTESTO 10:00: ...`, `CONTESTO IERI 15:30: ...`), vocale o audio breve del registratore (`<= 120s`), con propagazione a tutti i `PART:1..N` e retro-rielaborazione automatica.
- **`dell_segretaria_mqtt.py`** + **`segretaria-ha-mqtt.service`** + **`segretaria-ha-mqtt.env.example`**: Daemon di telemetria hardware, usura NVMe, stato code pipeline e comandi remoti (`Blocca Auto-Spegnimento` e `Spegni Dell`) per **Home Assistant via MQTT Auto-Discovery** sull'host Proxmox.

## ⚡ Verifica rapida in locale
```bash
python3 segretaria_ollama_router.py --check
python3 segretaria_cleanup_30gg.py --archive-dir "/percorso/2_Archivio" --days 30
```
