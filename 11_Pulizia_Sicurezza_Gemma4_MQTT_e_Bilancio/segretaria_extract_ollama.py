#!/usr/bin/env python3
"""
SegretarIA - Motore di Estrazione & Comprensione con Ollama
Episodio 7: "Il Cervello: Estrazione, Task, Mappe Mentali e Trigger Geografici"

Questo script analizza le trascrizioni generate da Whisper/WhisperX (file 'trascrizione.txt')
e interroga Ollama in locale con Structured Output (JSON Schema rigoroso).
Estrae:
  1. Context Priming (risoluzione automatica nomi da premessa vocale)
  2. Router di 6 Template Contestuali (Meeting, Medico, Lezione, Brainstorming, Telefonata, Memo)
  3. Mappa Mentale concettuale in sintassi nativa Mermaid.js
  4. Le 4 Liste Atomiche:
     - Promesse di Luca verso altri (Alta Priorità ⚠️)
     - Task generici
     - Lista della spesa / acquisti
     - Trigger geografici ("Quando arrivo a casa" / "In Italia")
  5. Eventi per Google Calendar (con data/ora normalizzata)
  6. Cassaforte Credenziali (PIN, Wi-Fi, Password dettate a voce)
  7. Tono e registro della conversazione (tone_and_mood)
  8. Tag tematici (#lavoro, #domotica, ecc.)
  9. Prompt pronto per Antigravity / Gemini (se contiene idee di automazione)

Genera:
  - analisi.json: archivio dati machine-readable per Streamlit e Home Assistant
  - appunto.md: nota finale formattata con Mermaid renderizzabile e checkbox
"""

import os
import re
import sys
import json
import glob
import time
import argparse
import urllib.request
import urllib.parse
import urllib.error
from pathlib import Path
from datetime import datetime, timedelta

try:
    import segretaria_glossary as sg_glossary
    HAS_GLOSSARY = True
except ImportError:
    sg_glossary = None
    HAS_GLOSSARY = False

try:
    import segretaria_context_linker as sg_context
    HAS_CONTEXT_LINKER = True
except ImportError:
    sg_context = None
    HAS_CONTEXT_LINKER = False

# ==============================================================================
# CONFIGURAZIONE PREDEFINITA & NORMALIZZAZIONE
# ==============================================================================
def normalize_ollama_host(host_str):
    """Normalizza l'host Ollama (gestisce OLLAMA_HOST=0.0.0.0 tipico dei server Proxmox/Linux)."""
    if not host_str:
        return "http://127.0.0.1:11434"
    if "://" not in host_str:
        host_str = "http://" + host_str
    host_str = host_str.replace("://0.0.0.0", "://127.0.0.1")
    parsed = urllib.parse.urlsplit(host_str)
    if not parsed.port:
        host_str = f"{parsed.scheme}://{parsed.hostname}:11434"
    return host_str

def parse_keep_alive(value):
    """Converte OLLAMA_KEEP_ALIVE: '0' -> int 0 (scarica subito modello/cache dalla RAM), altrimenti stringa."""
    s = str(value).strip()
    if s == "0":
        return 0
    return s or 0

DEFAULT_OLLAMA_HOST = normalize_ollama_host(os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434"))
DEFAULT_MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5:7b")
DEFAULT_TIMEOUT = int(os.environ.get("OLLAMA_TIMEOUT", "14400"))  # 4 ore default per elaborazioni notturne CPU
DEFAULT_NUM_CTX = int(os.environ.get("OLLAMA_NUM_CTX", "16384"))
DEFAULT_KEEP_ALIVE = os.environ.get("OLLAMA_KEEP_ALIVE", "0")
DEFAULT_CONTINUITY_MAX_GAP_SEC = int(os.environ.get("OLLAMA_CONTINUITY_MAX_GAP_SEC", "90"))
MAX_PREV_SUMMARY_CHARS = 600
MAX_PREV_TAIL_CHARS = 1500
MAX_PREV_TAIL_LINES = 18

# Percorsi di default per SegretarIA (Linux Proxmox o macOS/Windows)
SEARCH_ARCHIVE_DIRS = [
    Path("/root/SegretarIA/2_Archivio"),
    Path.home() / "SyncMela/SegretarIA/2_Archivio",
    Path.home() / "SyncThing/SegretarIA - Archivio",
    Path("./2_Archivio"),
    Path.home() / "SyncMela/SegretarIA/Antigravity/2_Archivio",
]

# ==============================================================================
# JSON SCHEMA PER STRUCTURED OUTPUT
# ==============================================================================
EXTRACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "context_type": {
            "type": "string",
            "enum": [
                "MEETING_LAVORO",
                "VISITA_MEDICA_SALUTE",
                "LEZIONE_CORSO",
                "BRAINSTORMING_PROGETTO",
                "TELEFONATA_VELOCE",
                "MEMO_PERSONALE"
            ]
        },
        "title": {"type": "string"},
        "executive_summary": {"type": "string"},
        "tone_and_mood": {"type": "string"},
        "attendees": {
            "type": "array",
            "items": {"type": "string"}
        },
        "context_sections": {
            "type": "object",
            "additionalProperties": {"type": "string"}
        },
        "mindmap_mermaid": {"type": "string"},
        "promises": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "who": {"type": "string"},
                    "to_whom": {"type": "string"},
                    "commitment": {"type": "string"},
                    "deadline": {"type": "string"}
                },
                "required": ["who", "commitment"]
            }
        },
        "tasks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "task": {"type": "string"},
                    "assignee": {"type": "string"},
                    "priority": {"type": "string", "enum": ["alta", "media", "bassa"]},
                    "due_date": {"type": "string"}
                },
                "required": ["task", "priority"]
            }
        },
        "shopping_list": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "item": {"type": "string"},
                    "quantity": {"type": "string"},
                    "category": {"type": "string"}
                },
                "required": ["item"]
            }
        },
        "location_triggers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "task": {"type": "string"},
                    "location": {"type": "string"},
                    "category": {"type": "string", "enum": ["micro", "macro"]},
                    "condition": {"type": "string", "enum": ["arrive", "leave"]}
                },
                "required": ["task", "location", "category", "condition"]
            }
        },
        "calendar_events": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "datetime_text": {"type": "string"},
                    "start_date": {"type": "string"},
                    "end_date": {"type": "string"},
                    "start_time": {"type": "string"},
                    "all_day": {"type": "boolean"},
                    "duration_minutes": {"type": "integer"},
                    "location": {"type": "string"},
                    "description": {"type": "string"}
                },
                "required": ["title", "datetime_text", "location"]
            }
        },
        "credentials": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "service_or_device": {"type": "string"},
                    "username": {"type": "string"},
                    "password_or_pin": {"type": "string"},
                    "notes": {"type": "string"}
                },
                "required": ["service_or_device", "password_or_pin"]
            }
        },
        "tags": {
            "type": "array",
            "items": {"type": "string"}
        },
        "amazon_links": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "search_query": {"type": "string"},
                    "reason": {"type": "string"}
                },
                "required": ["search_query"]
            }
        },
        "wine_tasting": {
            "type": "object",
            "properties": {
                "wine_name": {"type": "string"},
                "producer": {"type": "string"},
                "vintage": {"type": "string"},
                "appellation": {"type": "string"},
                "grape_variety": {"type": "string"},
                "region_country": {"type": "string"},
                "wine_type": {"type": "string"},
                "alcohol_pct": {"type": "string"},
                "tasting_notes": {"type": "string"},
                "rating_10": {"type": "string"},
                "pairing": {"type": "string"},
                "price_eur": {"type": "string"}
            }
        },
        "price_record": {
            "type": "object",
            "properties": {
                "product_name": {"type": "string"},
                "brand": {"type": "string"},
                "price_eur": {"type": "string"},
                "unit_price": {"type": "string"},
                "quantity_size": {"type": "string"},
                "store_name": {"type": "string"},
                "city": {"type": "string"},
                "notes": {"type": "string"}
            }
        },
        "prompt_per_antigravity": {"type": "string"}
    },
    "required": [
        "context_type",
        "title",
        "executive_summary",
        "tone_and_mood",
        "attendees",
        "context_sections",
        "mindmap_mermaid",
        "promises",
        "tasks",
        "shopping_list",
        "location_triggers",
        "calendar_events",
        "credentials",
        "tags"
    ]
}

# ==============================================================================
# SYSTEM PROMPT PER OLLAMA
# ==============================================================================
SYSTEM_PROMPT = """Sei l'assistente esecutivo e secondo cervello personale di Luca ('SegretarIA').
Il tuo compito è analizzare la trascrizione di una registrazione vocale o di una riunione ed estrarre tutte le informazioni rilevanti compilando ESCLUSIVAMENTE un oggetto JSON valido conforme allo schema richiesto.

LINEE GUIDA CHIAVE:
1. CONTEXT PRIMING & PARTECIPANTI:
   - Se all'inizio della registrazione Luca fa una premessa vocale introduttiva (es. 'Sto andando in macchina con Matteo, poi al ristorante troveremo Ciccio e Giulia'), sfrutta questa premessa per assegnare i nomi reali agli speaker generici ('SPEAKER_01', 'SPEAKER_02'...) e compila la lista 'attendees'.
   - Se nel messaggio è presente un blocco `[CONTESTO / PREMESSA A POSTERIORI FORNITA DA LUCA]` (aggiunto da Telegram, registratore o Dashboard dopo la registrazione), usalo con PRIORITÀ MASSIMA per riconoscere luogo, partecipanti reali, argomento ed esiti della conversazione.
   - Se un partecipante parla al telefono con terzi di argomenti esterni, ignora le attività altrui e concentrati solo su ciò che impatta Luca (Filtro Attribuzione Target).

2. ROUTER DEI 6 TEMPLATE (campo 'context_type'):
   - Scegli la categoria più appropriata tra:
     * MEETING_LAVORO: compila in context_sections: "decisioni_prese", "problemi_aperti", "prossimi_passi".
     * VISITA_MEDICA_SALUTE: compila: "sintomi_diagnosi", "terapia_e_farmaci", "esami_prescritti", "controlli_futuri".
     * LEZIONE_CORSO: compila: "concetti_chiave", "definizioni_formule", "esempi_citati", "da_approfondire".
     * BRAINSTORMING_PROGETTO: compila: "idea_principale", "vantaggi_e_svantaggi", "scaletta_operativa", "risorse_necessarie".
     * TELEFONATA_VELOCE: compila: "interlocutore", "motivo_chiamata", "azione_richiesta".
     * MEMO_PERSONALE: compila: "riflessione", "punti_focali".

3. MAPPA MENTALE MERMAID ('mindmap_mermaid'):
   - Genera una stringa valida Mermaid.js con sintassi 'mindmap'.
   - Usa un nodo centrale root((Titolo)) e 3-5 rami principali con sotto-nodi sintetici.
   - Esempio di formato:
     mindmap
       root((Progetto Casa))
         Impianto Elettrico
           Fascette
           Cavi 2.5mm
         Scadenze
           Martedì sopralluogo

4. LE 4 LISTE ATOMICHE (Rigorosa Regola di Atomicità: un'azione per ogni elemento!):
   - 'promises' (ALTA PRIORITÀ): Impegni e promesse assunti da Luca in prima persona verso altri (es. "Ti mando il preventivo entro stasera", "Ti chiamo domani"). Indica chiaramente who: "Luca", to_whom, commitment, deadline.
   - 'tasks': Cose da fare generali (operative, di manutenzione o studio). Indica priorità ("alta", "media", "bassa") e assignee.
   - 'shopping_list': Qualsiasi prodotto, alimento o materiale da acquistare (es. alimenti, ferramenta, elettronica).
   - 'location_triggers': Promemoria vincolati al trovarsi in un luogo specifico (es. "Quando arrivo a casa", "Quando vado al Brico", "Quando sono in Italia").
     * category: "micro" per luoghi precisi (casa, ufficio), "macro" per città o nazioni.
     * condition: "arrive" (quando arrivi) o "leave" (quando parti).

5. CASSAFORTE CREDENZIALI & CALENDARIO:
   - 'credentials': PIN, password dettate, codici antifurto o reti Wi-Fi citate (per le reti Wi-Fi: service_or_device: "Wi-Fi", username: nome della rete/SSID, password_or_pin: password della rete).
   - 'calendar_events': Appuntamenti, visite o sopralluoghi con data e ora indicata nel dialogo.
     * Valorizza SEMPRE `location` separatamente (es. `"Livigno"`, mai dentro `datetime_text`; usa `""` se il luogo non è citato).
     * Usa il contesto `[DATA REGISTRAZIONE: YYYY-MM-DD]` per risolvere date relative ("domani", "venerdì prossimo") e mesi futuri senza anno esplicito: se a dicembre 2026 si parla dell'8-9 marzo, è marzo dell'anno successivo (`start_date: "2027-03-08"`, `end_date: "2027-03-09"`, `all_day: true`). Compila sempre anche `start_date` (`YYYY-MM-DD`), `end_date` (`YYYY-MM-DD`), `start_time` (`HH:MM` o `""`) e `all_day`.

6. TONO, TAG E SVILUPPO:
   - 'tone_and_mood': descrivi il registro emotivo e relazionale (es. 'Professionale e collaborativo', 'Informale / conviviale', 'Frettoloso / urgente').
   - 'tags': 2-5 hashtag (es. ['#lavoro', '#energia', '#spesa']).
   - 'amazon_links': se viene citato esplicitamente l'acquisto di qualcosa su Amazon, compila query di ricerca.
   - 'prompt_per_antigravity': se nel dialogo Luca esprime un'idea di nuova automazione o codice software per SegretarIA, formula un prompt dettagliato pronto all'uso da incollare in Antigravity/Gemini.

7. CONTINUITÀ TRA SPEZZONI CONSECUTIVI:
   - Se il messaggio utente contiene una sezione iniziale `[CONTESTO DALLO SPEZZONE PRECEDENTE ...]`, usala ESCLUSIVAMENTE per capire il filo delle frasi troncate a metà all'inizio della trascrizione attuale e per mantenere coerenti i nomi dei partecipanti ('attendees') e la categoria ('context_type') già identificati nello spezzone precedente (Context Priming continuato).
   - DIVIETO ASSOLUTO DI DUPLICAZIONE: non estrarre in 'promises', 'tasks', 'shopping_list', 'location_triggers', 'calendar_events', 'credentials' o 'amazon_links' elementi presenti SOLO nel contesto precedente (sono già stati estratti nello spezzone prima). Estrai soltanto ciò che emerge, viene confermato o si conclude nella TRASCRIZIONE ATTUALE.

8. GLOSSARIO PERSONALIZZATO (NORMALIZZAZIONE NOMI E AZIENDE):
   - Se il messaggio utente contiene una sezione `[GLOSSARIO PERSONALIZZATO ...]`, usa ESATTAMENTE la grafia indicata per nomi propri di aziende, cognomi, luoghi e termini tecnici nei titoli, nei riassunti, nei partecipanti, nei task e nelle mappe mentali, anche se nella trascrizione compaiono lievi varianti fonetiche.

9. IMMAGINI, PDF, TESTI TELEGRAM, VINI E PREZZI (EPISODIO 10):
   - Il testo può provenire da OCR di foto/locandine/screenshot, da documenti PDF, da note testuali/link Telegram oppure da una fusione Audio+Foto (sezione `[📸 ALLEGATO VISIVO FUSO AUTOMATICAMENTE ...]`).
   - Se è una locandina o un invito con data e luogo, estrai sempre l'evento in `calendar_events` con luogo e descrizione completi.
   - Se descrive un vino assaggiato/fotografato (etichetta o note di degustazione), compila `wine_tasting` unendo i dati dell'etichetta (nome, produttore, annata, denominazione, vitigno, regione, gradazione) alle note di degustazione, voto (`rating_10`), abbinamento (`pairing`) e prezzo eventualmente detti a voce.
   - Se riguarda un cartellino prezzo su scaffale o un confronto prezzi, compila `price_record` con prodotto, marca, prezzo, prezzo unitario (`€/kg` o `€/L`), formato, negozio e città.

Rispondi ESCLUSIVAMENTE con l'oggetto JSON formattato. Niente saluti, niente markdown introduttivo, solo il JSON."""


# ==============================================================================
# FUNZIONI OPERATIVE
# ==============================================================================
def check_ollama_status(host=DEFAULT_OLLAMA_HOST):
    """Verifica che Ollama sia raggiungibile e restituisce l'elenco dei modelli disponibili."""
    url = f"{host}/api/tags"
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            models = [m.get("name") for m in data.get("models", [])]
            return True, models
    except Exception as e:
        return False, []


_REC_TS_RE = re.compile(r"(?:^|_)R(\d{8})_(\d{6})(?:$|[._])")
_DURATION_LINE_RE = re.compile(r"Durata totale\s*:\s*(\d+:\d+(?::\d+)?)")
_SEGMENT_TS_RE = re.compile(r"^\[(\d+:\d+(?::\d+)?)\s*->\s*(\d+:\d+(?::\d+)?)\]")


def parse_recording_start_dt(name_or_text):
    """Estrae la data/ora reale di inizio registrazione da nomi tipo R20261124_190622(.mp3)."""
    if not name_or_text:
        return None
    m = _REC_TS_RE.search(str(name_or_text))
    if not m:
        return None
    try:
        return datetime.strptime(f"{m.group(1)}{m.group(2)}", "%Y%m%d%H%M%S")
    except ValueError:
        return None


def parse_duration_str(dur_str):
    """Converte una stringa MM:SS o HH:MM:SS in secondi interi."""
    if not dur_str:
        return 0
    parts = [int(p) for p in str(dur_str).strip().split(":")]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return 0


def parse_transcript_duration_sec(transcript_path):
    """Legge la durata totale dall'intestazione di trascrizione.txt (fallback: ultimo timestamp dialogo)."""
    last_end_sec = 0
    try:
        with open(transcript_path, "r", encoding="utf-8", errors="replace") as f:
            for idx, raw_line in enumerate(f):
                line = raw_line.strip()
                if idx < 20:
                    m = _DURATION_LINE_RE.search(line)
                    if m:
                        return parse_duration_str(m.group(1))
                m_seg = _SEGMENT_TS_RE.match(line)
                if m_seg:
                    last_end_sec = parse_duration_str(m_seg.group(2))
    except OSError:
        return 0
    return last_end_sec


def extract_transcript_tail(transcript_path, max_chars=MAX_PREV_TAIL_CHARS, max_lines=MAX_PREV_TAIL_LINES):
    """Estrae le ultime righe utili del dialogo da una trascrizione (escludendo header e righe vuote)."""
    dialog_lines = []
    try:
        with open(transcript_path, "r", encoding="utf-8", errors="replace") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line:
                    continue
                if line.startswith(("===", "---", "🎙", "📁", "⏱", "🗣")):
                    continue
                dialog_lines.append(line)
    except OSError:
        return []

    selected = []
    total_chars = 0
    for line in reversed(dialog_lines):
        if len(selected) >= max_lines:
            break
        line_cost = len(line) + (1 if selected else 0)
        if selected and total_chars + line_cost > max_chars:
            break
        if not selected and len(line) > max_chars:
            selected.append(line[-max_chars:])
            total_chars = max_chars
            break
        selected.append(line)
        total_chars += line_cost
    selected.reverse()
    return selected


def find_previous_contiguous_chunk(file_path, current_transcript_text="", max_gap_sec=DEFAULT_CONTINUITY_MAX_GAP_SEC):
    """Individua l'eventuale spezzone precedente contiguo (taglio automatico PART:2 / registrazione consecutiva)."""
    file_path = Path(file_path)
    curr_folder = file_path.parent
    archive_dir = curr_folder.parent
    curr_start = parse_recording_start_dt(curr_folder.name)
    if curr_start is None and current_transcript_text:
        for line in current_transcript_text.splitlines()[:10]:
            if "File originale:" in line:
                curr_start = parse_recording_start_dt(line)
                if curr_start is not None:
                    break
    if curr_start is None or not archive_dir.exists():
        return None

    best_candidate = None
    best_sort_metric = None
    for cand_folder in archive_dir.iterdir():
        if not cand_folder.is_dir() or cand_folder == curr_folder:
            continue
        cand_txt = cand_folder / "trascrizione.txt"
        if not cand_txt.exists():
            continue
        cand_start = parse_recording_start_dt(cand_folder.name)
        if cand_start is None or cand_start >= curr_start:
            continue
        # Non aprire trascrizioni più vecchie di 4 ore rispetto allo spezzone corrente
        if (curr_start - cand_start).total_seconds() > 14400:
            continue

        cand_dur = parse_transcript_duration_sec(cand_txt)
        if cand_dur <= 0:
            continue
        cand_end = cand_start + timedelta(seconds=cand_dur)
        gap_sec = (curr_start - cand_end).total_seconds()
        if -10 <= gap_sec <= max_gap_sec:
            metric = (abs(gap_sec), -cand_start.timestamp())
            if best_sort_metric is None or metric < best_sort_metric:
                best_sort_metric = metric
                best_candidate = (cand_folder, cand_txt, int(round(gap_sec)))

    if best_candidate is None:
        return None

    prev_folder, prev_txt, gap_sec = best_candidate
    title = ""
    context_type = ""
    attendees = []
    summary = ""

    prev_json = prev_folder / "analisi.json"
    if prev_json.exists():
        try:
            with open(prev_json, "r", encoding="utf-8") as f:
                prev_data = json.load(f)
            if isinstance(prev_data, dict):
                title = str(prev_data.get("title", "")).strip()
                context_type = str(prev_data.get("context_type", "")).strip()
                raw_att = prev_data.get("attendees", [])
                if isinstance(raw_att, list):
                    attendees = [str(a).strip() for a in raw_att if str(a).strip()][:15]
                raw_sum = str(prev_data.get("executive_summary", "")).strip()
                if len(raw_sum) > MAX_PREV_SUMMARY_CHARS:
                    summary = raw_sum[:MAX_PREV_SUMMARY_CHARS].rsplit(" ", 1)[0] + "..."
                else:
                    summary = raw_sum
        except Exception:
            pass

    tail_char_budget = 600 if len(current_transcript_text) > 40000 else MAX_PREV_TAIL_CHARS
    tail_lines = extract_transcript_tail(prev_txt, max_chars=tail_char_budget, max_lines=MAX_PREV_TAIL_LINES)
    if not summary and not tail_lines:
        return None

    return {
        "folder_name": prev_folder.name,
        "gap_seconds": gap_sec,
        "title": title,
        "context_type": context_type,
        "attendees": attendees,
        "summary": summary,
        "tail_lines": tail_lines,
    }


def build_user_prompt(transcript_text, prev_context=None, glossary_block="", recording_date="", user_context_block=""):
    """Costruisce il messaggio user per Ollama includendo data, glossario, contesto a posteriori e ponte spezzone."""
    sections = []
    if recording_date:
        sections.append(f"[DATA REGISTRAZIONE: {recording_date}]")
    if glossary_block:
        sections.append(glossary_block)
    if user_context_block:
        sections.append(user_context_block)

    if prev_context:
        ctx_lines = [
            "[CONTESTO DALLO SPEZZONE PRECEDENTE - SOLO PER COMPRENSIONE, NON DUPLICARE TASK/PROMESSE DA QUI]",
            f"Spezzone precedente: {prev_context.get('folder_name', '')} (terminato {prev_context.get('gap_seconds', 0)}s prima di questo blocco)",
        ]
        if prev_context.get("context_type"):
            ctx_lines.append(f"Categoria precedente: {prev_context['context_type']}")
        if prev_context.get("title"):
            ctx_lines.append(f"Titolo precedente: {prev_context['title']}")
        if prev_context.get("attendees"):
            ctx_lines.append(f"Partecipanti noti: {', '.join(prev_context['attendees'])}")
        if prev_context.get("summary"):
            ctx_lines.append(f"Sintesi precedente: {prev_context['summary']}")
        if prev_context.get("tail_lines"):
            ctx_lines.append("Ultime battute dello spezzone precedente:")
            ctx_lines.extend(prev_context["tail_lines"])
        ctx_lines.append("[/CONTESTO DALLO SPEZZONE PRECEDENTE]")
        sections.append("\n".join(ctx_lines))

    if not sections:
        return f"Ecco la trascrizione audio da analizzare:\n\n---\n{transcript_text}\n---"

    prefix = "\n\n".join(sections)
    label = "TRASCRIZIONE ATTUALE" if prev_context else "trascrizione audio"
    return f"{prefix}\n\nEcco la {label} da analizzare:\n\n---\n{transcript_text}\n---"


def query_ollama_structured(
    prompt_text,
    model=DEFAULT_MODEL,
    host=DEFAULT_OLLAMA_HOST,
    timeout=DEFAULT_TIMEOUT,
    keep_alive=DEFAULT_KEEP_ALIVE,
    prev_context=None,
    glossary_block="",
    recording_date="",
    user_context_block="",
):
    """Invia il testo a Ollama richiedendo Structured Output con JSON Schema."""
    url = f"{host}/api/chat"
    ka_val = parse_keep_alive(keep_alive)
    user_content = build_user_prompt(
        prompt_text,
        prev_context=prev_context,
        glossary_block=glossary_block,
        recording_date=recording_date,
        user_context_block=user_context_block,
    )
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_content}
        ],
        "format": EXTRACTION_SCHEMA,
        "stream": False,
        "keep_alive": ka_val,
        "think": False,
        "options": {
            "temperature": 0.2,
            "num_ctx": DEFAULT_NUM_CTX
        }
    }
    
    req_data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=req_data,
        headers={"Content-Type": "application/json", "X-AI-Client": "SegretarIA"},
        method="POST",
    )
    
    if glossary_block:
        print("[+] Glossario personalizzato iniettato nel prompt Ollama.")
    if prev_context:
        print(
            f"[+] Continuità attiva da '{prev_context['folder_name']}' "
            f"(stacco {prev_context['gap_seconds']}s, sintesi={'sì' if prev_context.get('summary') else 'no'}, "
            f"righe_coda={len(prev_context.get('tail_lines', []))})"
        )
    print(f"[+] Invio a Ollama ({model}) su {host} (timeout={timeout}s, keep_alive={ka_val})...")
    t0 = time.time()
    try:
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw_res = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as http_err:
            if http_err.code == 400:
                retry_payload = dict(payload)
                retry_payload.pop("think", None)
                retry_req = urllib.request.Request(
                    url,
                    data=json.dumps(retry_payload).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-AI-Client": "SegretarIA"},
                    method="POST",
                )
                with urllib.request.urlopen(retry_req, timeout=timeout) as resp:
                    raw_res = json.loads(resp.read().decode("utf-8"))
            else:
                raise
        content = raw_res.get("message", {}).get("content", "")
        duration = time.time() - t0
        print(f"[+] Risposta ricevuta in {duration:.1f} secondi.")
        return json.loads(content)
    except urllib.error.URLError as e:
        print(f"[-] Errore di connessione a Ollama: {e}")
        raise
    except json.JSONDecodeError as e:
        print(f"[-] Errore nel decodificare il JSON restituito dal modello: {e}")
        raise


def generate_markdown_note(data, original_transcript_path=None):
    """Genera la nota formattata 'appunto.md' con rendering Mermaid, tabelle ed elenchi."""
    title = data.get("title", "Appunto Senza Titolo")
    context_type = data.get("context_type", "MEMO_PERSONALE")
    summary = data.get("executive_summary", "")
    tone = data.get("tone_and_mood", "Neutro")
    attendees = data.get("attendees", [])
    tags = data.get("tags", [])
    continuity = data.get("continuity") if isinstance(data.get("continuity"), dict) else None
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    
    md = []
    md.append(f"# 📝 {title}\n")
    md.append(f"- **Data Elaborazione:** `{now_str}`")
    md.append(f"- **Categoria:** `{context_type}`")
    md.append(f"- **Tono & Registro:** *{tone}*")
    if attendees:
        md.append(f"- **Partecipanti Rilevati:** {', '.join(attendees)}")
    if continuity and continuity.get("previous_folder"):
        md.append(
            f"- **Continuazione di:** `{continuity['previous_folder']}` "
            f"*(stacco: {continuity.get('gap_seconds', 0)}s)*"
        )
    if data.get("source_type"):
        md.append(f"- **Tipo Fonte:** `{data['source_type']}`")
    if data.get("fused_photos"):
        names = [fp.get("filename", "") for fp in data["fused_photos"] if isinstance(fp, dict) and fp.get("filename")]
        if names:
            md.append(f"- **Foto Fuse:** {', '.join(f'`{n}`' for n in names)}")
    if tags:
        md.append(f"- **Tag:** {' '.join(tags)}")
    md.append("\n---\n")
    
    # BOX PROMESSE DI LUCA (SE PRESENTI)
    promises = data.get("promises", [])
    if promises:
        md.append("## ⚠️ Promesse di Luca verso Altri (Alta Priorità)")
        md.append("> *Questi sono impegni presi direttamente da Luca nel dialogo che non vanno assolutamente dimenticati!*\n")
        for p in promises:
            who = p.get("who", "Luca")
            to_whom = p.get("to_whom", "Interlocutore")
            comm = p.get("commitment", "")
            dl = p.get("deadline", "Nessuna data specificata")
            md.append(f"- [ ] **Verso {to_whom}:** {comm} *(Scadenza: {dl})*")
        md.append("\n---\n")
        
    # EXECUTIVE SUMMARY
    md.append("## 💡 Sintesi Esecutiva")
    md.append(f"{summary}\n")
    
    # SEZIONI SPECIFICHE DEL TEMPLATE
    sections = data.get("context_sections", {})
    if sections:
        md.append("### Dettagli del Contesto")
        for sec_name, sec_content in sections.items():
            label = sec_name.replace("_", " ").title()
            md.append(f"#### {label}")
            md.append(f"{sec_content}\n")
            
    # MAPPA MENTALE MERMAID
    mindmap = data.get("mindmap_mermaid", "")
    if mindmap:
        md.append("## 🧠 Mappa Mentale Concettuale")
        md.append("```mermaid")
        md.append(mindmap.strip())
        md.append("```\n")
        
    # LE LISTE ATOMICHE
    tasks = data.get("tasks", [])
    shopping = data.get("shopping_list", [])
    loc_triggers = data.get("location_triggers", [])
    
    if tasks:
        md.append("## ✅ Cose da Fare (Task Generici)")
        for t in tasks:
            task_desc = t.get("task", "")
            prio = t.get("priority", "media").upper()
            assignee = t.get("assignee", "Non specificato")
            due = t.get("due_date", "")
            due_str = f" *(Entro: {due})*" if due else ""
            md.append(f"- [ ] `[{prio}]` **{task_desc}** — Assegnato a: *{assignee}*{due_str}")
        md.append("")
        
    if shopping:
        md.append("## 🛒 Lista della Spesa & Acquisti")
        for s in shopping:
            item = s.get("item", "")
            qty = s.get("quantity", "")
            cat = s.get("category", "")
            qty_str = f" ({qty})" if qty else ""
            cat_str = f" `#{cat}`" if cat else ""
            md.append(f"- [ ] {item}{qty_str}{cat_str}")
        md.append("")
        
    if loc_triggers:
        md.append("## 📍 Promemoria Basati sulla Posizione (Geofence)")
        md.append("> *Pronti per scattare tramite Home Assistant al rientro o all'arrivo in zona!*\n")
        for lt in loc_triggers:
            task_desc = lt.get("task", "")
            loc = lt.get("location", "")
            cond = "all'arrivo a" if lt.get("condition") == "arrive" else "alla partenza da"
            cat = lt.get("category", "micro")
            md.append(f"- [ ] **{task_desc}** → Attivazione: *{cond} {loc}* (`{cat}`)")
        md.append("")
        
    # EVENTI CALENDARIO
    events = data.get("calendar_events", [])
    if events:
        md.append("## 📅 Eventi Rilevati (Google Calendar)")
        for ev in events:
            ev_title = ev.get("title", "")
            dt = ev.get("datetime_text", "")
            loc = ev.get("location", "")
            loc_str = f" presso *{loc}*" if loc else ""
            desc = ev.get("description", "")
            md.append(f"- **{ev_title}**: `{dt}`{loc_str}")
            if desc:
                md.append(f"  *{desc}*")
        md.append("")
        
    # CASSAFORTE CREDENZIALI
    creds = data.get("credentials", [])
    if creds:
        md.append("## 🔐 Cassaforte Credenziali e Codici")
        md.append("> *Dati sensibili estratti dal dialogo. Copia e conserva in sicurezza!*\n")
        for c in creds:
            srv = c.get("service_or_device", "")
            u = c.get("username", "-")
            p = c.get("password_or_pin", "")
            notes = c.get("notes", "")
            md.append(f"- **Dispositivo/Servizio:** `{srv}`")
            if u and u != "-":
                md.append(f"  - **Utente:** `{u}`")
            md.append(f"  - **Password/PIN:** `{p}`")
            if notes:
                md.append(f"  - **Note:** {notes}")
        md.append("")
        
    # LINK AMAZON
    amz = data.get("amazon_links", [])
    if amz:
        md.append("## 📦 Riacquisto su Amazon")
        for item in amz:
            q = item.get("search_query", "")
            url_orders = f"https://www.amazon.fr/gp/your-account/order-history?search={urllib.parse.quote(q)}"
            url_search = f"https://www.amazon.fr/s?k={urllib.parse.quote(q)}"
            md.append(f"- **{q}**: [🔍 Cerca nei Miei Ordini Amazon]({url_orders}) | [🛒 Cerca nel Catalogo]({url_search})")
        md.append("")
        
    # CANTINA PERSONALE / DEGUSTAZIONE VINO (EP. 10)
    wine = data.get("wine_entry") or data.get("wine_tasting")
    if isinstance(wine, dict) and any(str(v).strip() for v in wine.values()):
        md.append("## 🍷 Scheda Degustazione / Cantina")
        for k_lbl, k_key in [
            ("Vino", "wine_name"),
            ("Produttore", "producer"),
            ("Annata", "vintage"),
            ("Denominazione", "appellation"),
            ("Tipologia", "wine_type"),
            ("Vitigno", "grape_variety"),
            ("Regione/Paese", "region_country"),
            ("Gradazione", "alcohol_pct"),
            ("Prezzo", "price_eur"),
            ("Voto", "rating_10"),
            ("Abbinamento", "pairing"),
            ("Note di degustazione", "tasting_notes"),
            ("Note", "notes"),
        ]:
            val = str(wine.get(k_key) or "").strip()
            if val:
                md.append(f"- **{k_lbl}:** {val}")
        md.append("")

    # RILEVAZIONE PREZZO SCAFFALE (EP. 10)
    price = data.get("price_entry") or data.get("price_record")
    if isinstance(price, dict) and any(str(v).strip() for v in price.values()):
        md.append("## 🏷️ Rilevazione Prezzo Scaffale")
        for k_lbl, k_key in [
            ("Prodotto", "product_name"),
            ("Marca", "brand"),
            ("Prezzo (€)", "price_eur"),
            ("Prezzo unitario", "unit_price"),
            ("Formato", "quantity_size"),
            ("Negozio", "store_name"),
            ("Città", "city"),
            ("Note", "notes"),
        ]:
            val = str(price.get(k_key) or "").strip()
            if val:
                md.append(f"- **{k_lbl}:** {val}")
        md.append("")

    # PROMPT PER ANTIGRAVITY / GEMINI
    prompt_ag = data.get("prompt_per_antigravity", "")
    if prompt_ag:
        md.append("## 🤖 Idea di Sviluppo (Prompt Pronto per Antigravity)")
        md.append("```text")
        md.append(prompt_ag)
        md.append("```\n")
        
    return "\n".join(md)


def process_transcription_file(
    file_path,
    model=DEFAULT_MODEL,
    host=DEFAULT_OLLAMA_HOST,
    timeout=DEFAULT_TIMEOUT,
    keep_alive=DEFAULT_KEEP_ALIVE,
    enable_continuity=True,
    max_gap_sec=DEFAULT_CONTINUITY_MAX_GAP_SEC,
    enable_glossary=True,
):
    """Elabora un singolo file di trascrizione, interroga Ollama e scrive i file di output."""
    file_path = Path(file_path)
    if not file_path.exists():
        print(f"[-] File non trovato: {file_path}")
        return False
        
    print(f"\n=======================================================")
    print(f"[+] Elaborazione Trascrizione: {file_path}")
    print(f"=======================================================")
    
    with open(file_path, "r", encoding="utf-8") as f:
        transcript_text = f.read()
        
    if not transcript_text.strip():
        print("[-] Il file di trascrizione è vuoto. Salto.")
        return False
        
    target_dir = file_path.parent
    json_output_path = target_dir / "analisi.json"
    md_output_path = target_dir / "appunto.md"
    
    prev_context = None
    if enable_continuity:
        prev_context = find_previous_contiguous_chunk(
            file_path,
            current_transcript_text=transcript_text,
            max_gap_sec=max_gap_sec,
        )

    glossary_block = ""
    if enable_glossary and HAS_GLOSSARY:
        g_data = sg_glossary.load_glossary(archive_dir=target_dir.parent)
        glossary_block = sg_glossary.build_ollama_glossary_block(g_data)

    recording_date = ""
    m_rec_date = re.match(r"^(\d{4}-\d{2}-\d{2})(?:_|$)", target_dir.name)
    if m_rec_date:
        recording_date = m_rec_date.group(1)
    else:
        parsed_rec_dt = parse_recording_start_dt(target_dir.name)
        if parsed_rec_dt:
            recording_date = parsed_rec_dt.strftime("%Y-%m-%d")

    user_context_block = ""
    if HAS_CONTEXT_LINKER:
        user_context_block = sg_context.format_context_prompt_block(target_dir)
    else:
        ctx_file = target_dir / "contesto_utente.json"
        if ctx_file.is_file():
            try:
                cdata = json.loads(ctx_file.read_text(encoding="utf-8"))
                notes = cdata.get("notes", []) if isinstance(cdata, dict) else []
                txt_items = [str(n.get("text", "")).strip() for n in notes if isinstance(n, dict) and str(n.get("text", "")).strip()]
                if txt_items:
                    user_context_block = (
                        "[CONTESTO / PREMESSA A POSTERIORI FORNITA DA LUCA]:\n"
                        + "\n".join(f"- {t}" for t in txt_items)
                        + "\n[/CONTESTO A POSTERIORI]"
                    )
            except Exception:
                pass
    if user_context_block:
        print(f"    [+] Iniettato contesto a posteriori ({len(user_context_block)} caratteri) da {target_dir.name}/contesto_utente.json")

    # Chiamata Ollama
    result_json = query_ollama_structured(
        transcript_text,
        model=model,
        host=host,
        timeout=timeout,
        keep_alive=keep_alive,
        prev_context=prev_context,
        glossary_block=glossary_block,
        recording_date=recording_date,
        user_context_block=user_context_block,
    )

    if prev_context and isinstance(result_json, dict):
        result_json["continuity"] = {
            "previous_folder": prev_context["folder_name"],
            "gap_seconds": prev_context["gap_seconds"],
            "used_prev_summary": bool(prev_context.get("summary")),
            "used_prev_tail": bool(prev_context.get("tail_lines")),
        }

    # Merge metadati visivi / PDF / Fusione Audio+Foto (Episodio 10)
    media_meta_path = target_dir / "media_meta.json"
    if media_meta_path.exists() and isinstance(result_json, dict):
        try:
            mmeta = json.loads(media_meta_path.read_text(encoding="utf-8"))
        except Exception:
            mmeta = {}
        if isinstance(mmeta, dict):
            for field in ("source_type", "capture_datetime", "gps", "geo_info", "fused_photos", "vision_category"):
                if mmeta.get(field):
                    result_json[field] = mmeta[field]

            _PH_VALS = {
                "", "n/a", "n/d", "nd", "none", "null", "-", "--",
                "non presente", "non specificato", "non visibile",
                "non disponibile", "sconosciuto", "unknown",
            }
            _NON_WINE_KW = (
                "ginger ale", "boisson gaz", "spritz", "cocktail", "soda",
                "coca", "cola", "succo", "acqua", "tè ", "thé ",
                "geforce", "rtx", "ssd", "mini-pc",
            )

            def _clean_ph(val):
                s = str(val or "").strip()
                return "" if s.lower() in _PH_VALS else s

            def _merge_records(primary_ocr, secondary_llm):
                merged = {}
                for src in (primary_ocr, secondary_llm):
                    if isinstance(src, dict):
                        for k, v in src.items():
                            sv = _clean_ph(v)
                            if sv and not _clean_ph(merged.get(k)):
                                merged[k] = sv
                # Se secondary_llm ha campi degustazione/voto piu' ricchi, dai precedenza a quelli non vuoti
                if isinstance(secondary_llm, dict):
                    for k in ("tasting_notes", "rating_10", "pairing", "notes"):
                        sv = _clean_ph(secondary_llm.get(k))
                        if sv:
                            merged[k] = sv
                return merged or None

            merged_wine = _merge_records(mmeta.get("wine_entry"), result_json.get("wine_tasting"))
            if merged_wine:
                wine_hay = " ".join([
                    merged_wine.get("wine_name", ""),
                    merged_wine.get("producer", ""),
                    merged_wine.get("appellation", ""),
                ]).lower()
                if not merged_wine.get("wine_name") or any(kw in wine_hay for kw in _NON_WINE_KW):
                    merged_wine = None
                else:
                    m_yr = re.search(r"\b(\d{4})\b", merged_wine.get("vintage", ""))
                    if m_yr:
                        yr = int(m_yr.group(1))
                        merged_wine["vintage"] = str(yr) if 1900 <= yr <= (datetime.now().year + 1) else ""
                    else:
                        merged_wine["vintage"] = ""
            if merged_wine:
                result_json["wine_entry"] = merged_wine

            merged_price = _merge_records(mmeta.get("price_entry"), result_json.get("price_record"))
            if merged_price:
                pe_str = merged_price.get("price_eur", "")
                if (
                    not merged_price.get("product_name")
                    or not re.search(r"\d", pe_str)
                    or re.match(r"^\s*\d+(?:[.,]\d+)?\s*[-–]\s*\d+", pe_str)
                ):
                    merged_price = None
            if merged_price:
                result_json["price_entry"] = merged_price
    
    # Salvataggio analisi.json
    with open(json_output_path, "w", encoding="utf-8") as f:
        json.dump(result_json, f, ensure_ascii=False, indent=2)
    print(f"[+] Salvato file JSON: {json_output_path}")
    
    # Generazione e salvataggio appunto.md
    md_content = generate_markdown_note(result_json, original_transcript_path=file_path)
    with open(md_output_path, "w", encoding="utf-8") as f:
        f.write(md_content)
    print(f"[+] Salvata Nota Markdown: {md_output_path}")
    
    return True


# ==============================================================================
# MAIN CLI
# ==============================================================================
def main():
    parser = argparse.ArgumentParser(
        description="SegretarIA - Modulo di Estrazione e Sintesi Ollama (Episodio 7)"
    )
    parser.add_argument("path", nargs="?", help="Percorso di un file 'trascrizione.txt' o di una cartella contenente trascrizioni")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"Modello Ollama da usare (default: {DEFAULT_MODEL})")
    parser.add_argument("--host", default=DEFAULT_OLLAMA_HOST, help=f"Host Ollama (default: {DEFAULT_OLLAMA_HOST})")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help=f"Timeout richiesta HTTP in secondi (default: {DEFAULT_TIMEOUT}s)")
    parser.add_argument("--keep-alive", default=DEFAULT_KEEP_ALIVE, help=f"Durata modello/cache in RAM dopo la risposta (default: {DEFAULT_KEEP_ALIVE})")
    parser.add_argument("--no-continuity", action="store_true", help="Disabilita il collegamento automatico allo spezzone precedente contiguo")
    parser.add_argument("--no-glossary", action="store_true", help="Disabilita l'iniezione del glossario personalizzato nel prompt Ollama")
    parser.add_argument("--max-gap", type=int, default=DEFAULT_CONTINUITY_MAX_GAP_SEC, help=f"Stacco massimo in secondi per collegare due spezzoni consecutivi (default: {DEFAULT_CONTINUITY_MAX_GAP_SEC}s)")
    parser.add_argument("--check", action="store_true", help="Verifica solo la connessione a Ollama e i modelli disponibili")
    args = parser.parse_args()
    args.host = normalize_ollama_host(args.host)
    
    print("[*] SegretarIA - Motore di Estrazione Ollama (Episodio 7)")
    
    # Verifica stato Ollama
    ok, models = check_ollama_status(args.host)
    if not ok:
        print(f"[-] ERRORE: Impossibile contattare Ollama su {args.host}.")
        print("    Assicurati che Ollama sia in esecuzione ('ollama serve' o servizio attivo).")
        sys.exit(1)
        
    print(f"[+] Ollama è attivo su {args.host}. Modelli rilevati: {', '.join(models) if models else 'nessuno'}")
    
    if args.check:
        sys.exit(0)
        
    # Se il modello specificato non è disponibile ma ce ne sono altri, usa il primo disponibile
    chosen_model = args.model
    if chosen_model not in models and models:
        print(f"[!] Modello '{chosen_model}' non trovato. Uso il modello disponibile: '{models[0]}'")
        chosen_model = models[0]
        
    # Risoluzione percorso di input
    target_path = None
    if args.path:
        target_path = Path(args.path)
    else:
        # Cerca cartelle con 'trascrizione.txt' nei percorsi d'archivio standard
        for arch_dir in SEARCH_ARCHIVE_DIRS:
            if arch_dir.exists():
                found_files = list(arch_dir.glob("**/trascrizione.txt"))
                if found_files:
                    # Prendi il più recente
                    found_files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
                    target_path = found_files[0]
                    print(f"[+] Trovata trascrizione recente in archivio: {target_path}")
                    break
                    
    if not target_path or not target_path.exists():
        print("[-] Nessun file di trascrizione specificato o trovato nei percorsi di default.")
        print("    Uso: python3 segretaria_extract_ollama.py /percorso/a/trascrizione.txt")
        sys.exit(1)
        
    if target_path.is_dir():
        txt_files = list(target_path.glob("**/trascrizione.txt"))
        if not txt_files:
            print(f"[-] Nessun file 'trascrizione.txt' trovato dentro la directory {target_path}")
            sys.exit(1)
        txt_files.sort(key=lambda p: (parse_recording_start_dt(p.parent.name) or datetime.max, p.parent.name))
        for tf in txt_files:
            process_transcription_file(
                tf,
                model=chosen_model,
                host=args.host,
                timeout=args.timeout,
                keep_alive=args.keep_alive,
                enable_continuity=not args.no_continuity,
                max_gap_sec=args.max_gap,
                enable_glossary=not args.no_glossary,
            )
    else:
        process_transcription_file(
            target_path,
            model=chosen_model,
            host=args.host,
            timeout=args.timeout,
            keep_alive=args.keep_alive,
            enable_continuity=not args.no_continuity,
            max_gap_sec=args.max_gap,
            enable_glossary=not args.no_glossary,
        )
        
    print("\n[+] Elaborazione completata con successo!")


if __name__ == "__main__":
    import urllib.parse
    main()
