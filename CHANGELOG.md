# 📋 Changelog — SegretarIA (Il Secondo Cervello IA 100% Locale)

Tutte le modifiche al kit pubblico rispetto alla conclusione della serie YouTube (Episodi 1–11).

---

## `v1.1` — Aggiornamenti Post-Serie (`2026-12-15` → `2026-12-17`)
*Evoluzioni nate dall'uso quotidiano dopo le riprese dell'Episodio 11 (tutte compatibili e retro-attive con la `v1.0`):*

- **Premessa / Contesto a Posteriori ([`segretaria_context_linker.py`](11_Pulizia_Sicurezza_Gemma4_MQTT_e_Bilancio/segretaria_context_linker.py)):**
  - Aggiunge contesto (*dove ero, con chi ero, di cosa si parlava*) **dopo** una registrazione senza doverla rifare:
    1. **Via Telegram (testo o vocale):** prefisso `CONTESTO:` / `PREMESSA:` (opzionalmente con orario/giorno, es. `CONTESTO 10:00:`, `CONTESTO 2 ore fa:`, `CONTESTO IERI 15:30:`).
    2. **Via registratore vocale:** breve audio a posteriori (`<= 120s`) che inizia con *"Contesto..."* o *"Premessa..."*.
    3. **Da Dashboard Streamlit:** nuovo pannello **`📝 Contesto a Posteriori (Premessa per Ollama)`** con propagazione ai `PART:1..N` contigui e rielaborazione automatica o su richiesta.
- **Guardia Home Assistant anti-contesa GPU/RAM nel Router ([`segretaria_ollama_router.py`](11_Pulizia_Sicurezza_Gemma4_MQTT_e_Bilancio/segretaria_ollama_router.py)):**
  - Controllo reale di WebODM (`sensor.webodm_fotogrammetria_stato_cluster` / `sensor.webodm_stato`), switch manuale (`input_boolean.segretaria_blocca_trooper`) e soglie `CPU / RAM / GPU >= 60%` (con filtro anti-picchi `>100%`), più caricamento automatico da `/etc/default/segretaria-ha` e attesa intelligente sui job brevi.
- **Telemetria Nodo IA Attivo su Home Assistant ([`dell_segretaria_mqtt.py`](11_Pulizia_Sicurezza_Gemma4_MQTT_e_Bilancio/dell_segretaria_mqtt.py)):**
  - Aggiunto sensore `Nodo IA Attivo` (`sensor.dell_segretaria_nodo_ollama`) per vedere in plancia chi sta elaborando o chi partirà per primo (`Trooper gemma4:31b` vs `Dell gemma4:26b`), più dettaglio stato pipeline (`Vision OCR` / `Analisi Ollama`).
- **Supporto Offload Whisper CUDA su Workstation Remota:**
  - Esteso il router e la pipeline notturna (`--remote-host`) per inviare anche la trascrizione + diarizzazione Whisper a una workstation GPU in LAN quando accesa e libera, con failover trasparente sulla CPU locale.

---

## `v1.0` — Versione Completa Fine Serie (`Episodi 1–11`)
*Stato completo del sistema al termine dell'undicesima puntata (*Gran Finale*):*

- **Ep. 1–5 (`1_` → `5_`):** Architettura Proxmox + Syncthing H24, Bot Telegram "Imbuto Universale", scarico USB automatico da registratore su Linux/macOS/Windows.
- **Ep. 6 (`6_Trascrizione_Whisper_e_Voci`):** Faster-Whisper (`large-v3`), Silero VAD, diarizzazione SpeechBrain + `voci_note/` e launcher 1-Click Mac/Windows.
- **Ep. 7 (`7_Cervello_Ollama_Estrazione`):** Ollama Structured Output JSON Schema, 6 Template, Mermaid.js, 4 liste atomiche, pipeline notturna `systemd`.
- **Ep. 8 (`8_Dashboard_Streamlit_e_HomeAssistant`):** Dashboard Web Streamlit H24 + ponte Home Assistant (`todo.shopping_list` e geofence).
- **Ep. 9 (`9_Google_Calendar_Tasks_e_Glossario`):** Sincronizzazione OAuth 2.0 manuale verso Google Calendar & Tasks, `keep_alive=0`, continuità `PART:2` (`<= 90s`) e Glossario Personalizzato su 3 livelli (inclusi termini temporanei a scadenza).
- **Ep. 10 (`10_Vision_PDF_Diario_e_RAG`):** Vision/OCR foto & PDF, Motion Photo & GPS EXIF, Cantina & Diario Prezzi, Fusione Retroattiva Audio+Foto, note testuali/link `TG_TESTO_*`, Diario Giornaliero (HA + Google Calendar + Open-Meteo) e **Chat col Passato (RAG)**.
- **Ep. 11 (`11_Pulizia_Sicurezza_Gemma4_MQTT_e_Bilancio`):** Quarantena file audio `0-byte` in `_scarti/`, gestione spazio (`--days 365` con avviso in Dashboard o `--days 30 --apply`), Google Calendar Tutto il giorno / Multi-giorno con parsing mesi italiani, upgrade a **Gemma 4 (`26B` / `31B`)**, Router GPU LAN → Mini-PC e daemon MQTT Auto-Discovery per Home Assistant.
