# 📦 SegretarIA — Kit Script Ufficiali (`v1.1`)

> **Versione attuale:** **`v1.1`** *(Serie completa Episodi 1–11 `v1.0` + aggiornamenti post-serie)* — vedi tutte le novità in [`CHANGELOG.md`](CHANGELOG.md).

Questo pacchetto contiene tutti gli script mostrati nella serie YouTube **SegretarIA — Il Secondo Cervello IA 100% in Locale**, già ripuliti e pronti per essere personalizzati con i tuoi dati.

▶️ **[Playlist completa su YouTube](https://www.youtube.com/playlist?list=PLKI9tKya7AFw)** • 📥 **[Download diretto ZIP completo](https://github.com/Salvia83/SegretarIA/raw/main/SegretarIA_Kit_Script_Pubblico.zip)**

---

## 📂 Contenuto delle Cartelle

### `1_Syncthing_Proxmox_LXC/`
- **`COMANDI_TERMINALE_EP04.txt`**: I 6 comandi esatti mostrati nell'Episodio 4 pronti per il copia-incolla nella Console del Container LXC.
- **`installa_syncthing_lxc.sh`**: Script unico automatico da eseguire nella Console di un Container LXC (Debian/Ubuntu) su Proxmox VE. Installa Syncthing, crea la struttura a 2 cartelle (`/root/SegretarIA/1_Input` e `/root/SegretarIA/2_Archivio`), attiva l'avvio automatico al boot e sblocca l'interfaccia Web sulla rete locale (`0.0.0.0:8384`).

### `2_Bot_Telegram/`
- **`telegram_bot_ingestor.py`**: Il Bot Telegram privato ("Imbuto Universale") scritto in Python 3 standard (**zero librerie esterne da installare**). Riceve note vocali, audio, foto, documenti, testi e link web salvandoli subito in `1_Input`.
  - Apri il file e sostituisci `INSERISCI_QUI_IL_TUO_TOKEN` con il Token fornito da `@BotFather`.
  - Al primo avvio lascia `ALLOWED_USER_ID = 0` e invia `/start` al bot: ti risponderà con il tuo User ID numerico personale da incollare in `ALLOWED_USER_ID` per blindare il bot!
- **`installa_servizio_bot.sh`**: Rende il Bot Telegram un servizio automatico (`systemd`) attivo H24.

### `3_Scarico_USB_Proxmox/` *(Opzione A: Mini-PC Server con Proxmox VE)*
- **`usb_recorder_ingest.sh`**: Scarica i file audio dal registratore vocale USB direttamente nel container LXC (`pct push`), ripara al volo eventuali errori `exFAT` dei chip Jieli, sincronizza data e ora in `MRECSET.txt`, smonta la memoria lasciando attiva la ricarica a `+5V`, riproduce il doppio tono dallo speaker interno e invia una notifica su Telegram.
  - Prima di installarlo, apri `usb_recorder_ingest.sh` e verifica il valore `LXC_ID` (ed eventualmente Token/ID Telegram).
- **`installa_usb_proxmox.sh`**: Eseguilo sulla Shell del nodo principale Proxmox per installare tutto e attivare la regola `udev`.

### `4_Scarico_USB_macOS/` *(Opzione B: Mac)*
- **`mac_usb_recorder_ingest.sh`**: Modifica `TARGET_DIR` con il percorso della tua cartella Syncthing sul Mac.
- **`installa_usb_macos.sh`**: Compila automaticamente la micro-app nativa `SegretarIA_USB.app` (necessaria per il permesso di macOS sui volumi rimovibili) e attiva il guardiano automatico su `/Volumes`.
  - ⚠️ **Nota importante:** Non spostare la cartella dopo aver eseguito `installa_usb_macos.sh` (oppure rieseguilo dalla nuova posizione).

### `5_Scarico_USB_Windows/` *(Opzione C: PC Windows)*
- **`windows_usb_recorder_ingest.ps1`**: Apri il file con Blocco Note e imposta `$TargetDir` sul percorso della tua cartella Syncthing (es. `"D:\Syncthing\SegretarIA - Input"`).
- **`Avvia_USB_Windows.bat`**: Doppio clic per testare subito lo scarico con finestra visibile a schermo.
- **`Installa_Avvio_Automatico_Nascosto.bat`**: Doppio clic (una sola volta) per registrare l'avvio automatico **100% invisibile** a ogni accensione di Windows.

### `6_Trascrizione_Whisper_e_Voci/` *(Episodio 6: Trascrizione Offline, VAD e Riconoscimento Voci)*
- **`segretaria_transcribe_diarize.py`**: Il motore unificato che usa Faster-Whisper (`large-v3`), filtro silenzi Silero VAD, e SpeechBrain ECAPA-TDNN per riconoscere chi parla confrontando con i campioni audio nella cartella `voci_note/` (es. vocali WhatsApp/Telegram). Funziona su Proxmox Linux, macOS e Windows (con supporto automatico GPU NVIDIA CUDA e CPU multithread).
- **`Avvia_Trascrizione_Mac.command`**: Launcher 1-Click per macOS (crea l'ambiente virtuale isolato, trascrive e apre il risultato in TextEdit).
- **`Avvia_Trascrizione_Windows.bat`** + **`windows_transcribe_runner.ps1`**: Launcher 1-Click per Windows 10/11 (scarica Python 3.11 in automatico se assente, attiva CUDA/Tensor Cores su GPU NVIDIA e trascrive tutto).

### `7_Cervello_Ollama_Estrazione/` *(Episodio 7: Ollama Locale, Structured Output & Automazione Notturna)*
- **`segretaria_extract_ollama.py`**: Interroga Ollama in locale (`qwen2.5:7b` / `qwen2.5:32b`) con JSON Schema rigido per generare `analisi.json` e `appunto.md` (Context Priming, 6 Template, Mermaid.js, Promesse, Task, Spesa, Trigger Geografici).
- **`segretaria_pipeline_notturna.py`** + **`segretaria_notte_proxmox_host.sh`** + **`segretaria-notte.service`**: Pipeline notturna unificata per Proxmox (attesa Syncthing, Whisper, Ollama, auto-spegnimento).
- **`esempio_trascrizione_test.txt`**: Trascrizione demo pronta per i primi test offline.

### `8_Dashboard_Streamlit_e_HomeAssistant/` *(Episodio 8: Web App H24 & Home Assistant)*
- **`segretaria_dashboard.py`**: Dashboard web Streamlit con player audio, % parlato, mappe mentali Mermaid, scadenzario globale, cassaforte credenziali e link Amazon.
- **`segretaria_ha_sync.py`**: Ponte API REST verso Home Assistant (`todo.shopping_list` e `todo.segretaria_geofence` senza duplicati).
- **`Avvia_Dashboard_Mac.command`** e **`Avvia_Dashboard_Windows.bat`**: Launcher 1-Click desktop.
- **`segretaria-dashboard.service`**, **`segretaria-ha-sync.service`**, **`segretaria-ha-sync.timer`**: Servizi systemd per Lenovo Tiny / Linux H24.

### `9_Google_Calendar_Tasks_e_Glossario/` *(Episodio 9: Google Calendar & Tasks, `32B` & Glossario)*
- **`segretaria_google_sync.py`**: Ponte OAuth 2.0 gratuito per `@gmail.com` verso **Google Calendar API v3** e **Google Tasks API v1** con conferma manuale e stato anti-duplicati (`google_sync_state.json`).
- **`segretaria_glossary.py`**: Gestione condivisa di `glossario.json` (Whisper `hotwords`, sostituzioni post-trascrizione, normalizzazione Ollama) ed eliminazione selettiva `analisi.json`/`appunto.md` per rielaborare note già trascritte.
- **`segretaria_dashboard.py`**, **`segretaria_transcribe_diarize.py`**, **`segretaria_extract_ollama.py`**, **`segretaria_pipeline_notturna.py`**: Script completi aggiornati con `keep_alive: 0`, continuità spezzoni `PART:2` e nuove schede Streamlit.
- **`Avvia_Dashboard_Mac.command`** e **`Avvia_Dashboard_Windows.bat`**: Launcher desktop 1-Click aggiornati con le librerie Google ufficiali.
- **`glossario_esempio.json`** e **`demo_ep09_archivio/`**: Dati di esempio sicuri per test immediato.

### `10_Vision_PDF_Diario_e_RAG/` *(Episodio 10: Vision, PDF, Fusione Audio+Foto, Diario HA+Google & Chat col Passato RAG)*
- **`segretaria_vision_ingest.py`**: Analisi locale con Ollama Vision (`qwen3.5:9b` / `qwen2.5vl:7b`), OCR, estrazione PDF nativa/OCR, ingestione note testuali/link `TG_TESTO_*.txt` e **Fusione Retroattiva Audio + Foto (`--fuse-archive`)**.
- **`segretaria_rag.py`**: Motore di ricerca ibrido locale (**BM25+ italiano** + LLM LAN quando acceso) **"Chat col Passato"** su note, foto, PDF, vini, prezzi e diario giornaliero.
- **`segretaria_daily_journal.py`** + **`segretaria-daily-journal.service`** / **`.timer`**: Collettore H24 da Home Assistant, Garmin, Google Calendar condivisi (`calendar.readonly`) e **meteo reale Open-Meteo dei luoghi visitati**.
- **`segretaria_extract_ollama.py`**, **`segretaria_pipeline_notturna.py`**, **`segretaria_dashboard.py`**, **`segretaria_google_sync.py`**: Pipeline notturna completa e nuove tab **`💬 Chat col Passato (RAG)`**, **`📅 Diario Giornaliero`** e **`🍷 Cantina & Prezzi`**.
- **`Avvia_Dashboard_Mac.command`** e **`Avvia_Dashboard_Windows.bat`**: Launcher 1-Click aggiornati con `pillow` e `pypdf`.
- **`demo_ep10_archivio/`** e **`demo_ep10_input/`**: Asset dimostrativi sicuri al 100% per test immediati.

### `11_Pulizia_Sicurezza_Gemma4_MQTT_e_Bilancio/` *(Episodio 11: Gemma 4, Router, Pulizia, Calendar Multi-Giorno, HA MQTT & `v1.1`)*
- **`segretaria_ollama_router.py`**: Router a scalare orientato alla qualita' (`gemma4:31b` GPU LAN -> `gemma4:26b` Mini-PC locale) con controllo `/api/ps`, guardia Home Assistant anti-contesa (WebODM + CPU/RAM/GPU `60%`), failover automatico e scarico VRAM finale.
- **`segretaria_cleanup_30gg.py`** + **`segretaria-cleanup-30gg.service`**, **`.timer`**: Gestione sicura spazio audio con **avviso automatico a 1 anno (`365gg`) + conferma manuale in Dashboard** (oppure `--days 30 --apply` per dischi piccoli) solo dopo verifica d'integrita' di trascrizione, JSON e appunto.
- **`segretaria_context_linker.py`** *(novita' `v1.1`)*: **Premessa / Contesto a Posteriori** — aggancia note Telegram (`CONTESTO:` / `CONTESTO 10:00:` / `CONTESTO IERI 15:30:`), vocali o brevi registrazioni a posteriori alle relative catene audio `PART:1..N` (rielaborando automaticamente in caso di modifica retroattiva) e integra il pannello manuale in Dashboard Streamlit.
- **`segretaria_pipeline_notturna.py`**, **`segretaria_extract_ollama.py`**, **`segretaria_vision_ingest.py`**, **`segretaria_google_sync.py`**, **`segretaria_dashboard.py`**: Quarantena `0-byte` in `_scarti/`, supporto `--think off` su Gemma 4, **Google Calendar Tutto il giorno / Multi-giorno** con data registrazione e rollover anno, più tab Contesto in Streamlit.
- **`dell_segretaria_mqtt.py`**, **`segretaria-ha-mqtt.service`**, **`segretaria-ha-mqtt.env.example`**: Daemon MQTT Auto-Discovery Home Assistant (temperature, ventola, code pipeline, `Nodo IA Attivo`, SSD SMART, switch manutenzione e spegnimento).

---

## ⚠️ Avvertenza Importante per Registratori USB Economici (Chip Jieli)
**NON impostare mai la cartella `RECORD` come "Nascosta" (`attrib +h`) sulla chiavetta USB!**  
Molti microchip dei registratori vocali tascabili non leggono l'attributo `Hidden` e finiscono per creare una **seconda cartella `RECORD` duplicata** con lo stesso nome, bloccando Esplora File su Windows. Lascia `RECORD` sempre visibile: gli script la svuotano automaticamente in 3 secondi a ogni inserimento!
