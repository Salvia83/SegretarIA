#!/usr/bin/env python3
"""
SegretarIA - Premessa / Contesto a Posteriori (Puro Stdlib)
Collega note di contesto inviate dopo una registrazione:
  1. Via Telegram testo (`TG_TESTO_*.txt` che inizia con `CONTESTO` o `PREMESSA`, anche con orario/giorno es. `CONTESTO 10:00:`, `CONTESTO 2 ore fa:`, `CONTESTO IERI 15:30:`)
  2. Via vocale Telegram (`TG_VOCALE_*` / `TG_AUDIO_*` che inizia con `Contesto...` o `Premessa...`)
  3. Via registratore vocale (`RYYYYMMDD_HHMMSS` breve <= 120s che inizia con `Contesto...` o `Premessa...`)
  4. Manualmente da Dashboard Streamlit (`contesto_utente.json` con `source="dashboard_manual"`).

Propaga automaticamente il contesto a tutti gli spezzoni contigui della stessa riunione (PART:1..N)
e, se una registrazione era gia' stata analizzata da Ollama, rimuove `analisi.json` e `appunto.md` per rielaborarla.
"""

import os
import re
import json
import argparse
from pathlib import Path
from datetime import datetime, timedelta

CONTEXT_FILE = "contesto_utente.json"
APPLIED_MARKER = "contesto_applicato.json"

DEFAULT_LOOKBACK_HOURS = int(os.environ.get("SEGRETARIA_CONTEXT_LOOKBACK_H", "8"))
DEFAULT_CHAIN_GAP_SEC = int(os.environ.get("OLLAMA_CONTINUITY_MAX_GAP_SEC", "90"))
MAX_RECORDER_CONTEXT_DURATION_SEC = int(os.environ.get("SEGRETARIA_CONTEXT_MAX_REC_SEC", "120"))

AUDIO_EXTENSIONS = (".mp3", ".wav", ".ogg", ".opus", ".m4a", ".flac", ".aac", ".wma")

_REC_TS_RE = re.compile(r"(?:^|_)R(\d{8})_(\d{6})(?:$|[._])")
_ANY_TS_RE = re.compile(r"(?:TG_TESTO|TG_VOCALE|TG_AUDIO|TG_FOTO|TG_DOC|R)_?(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})")
_DIR_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:_|$)")
_DURATION_LINE_RE = re.compile(r"Durata totale\s*:\s*(\d+:\d+(?::\d+)?)")
_SEGMENT_TS_RE = re.compile(r"^\[(\d+:\d+(?::\d+)?)\s*->\s*(\d+:\d+(?::\d+)?)\]\s*(?:\[[^\]]+\]\s*:)?\s*(.*)$")

_TRIGGER_RE = re.compile(
    r"^\s*(?:contesto|premessa(?:\s+a\s+posteriori)?|appunto\s+di\s+contesto)\b(.*)$",
    re.IGNORECASE | re.DOTALL,
)

_WORD_NUMS = {
    "un": 1, "una": 1, "uno": 1, "un'": 1,
    "due": 2, "tre": 3, "quattro": 4, "cinque": 5, "sei": 6,
    "sette": 7, "otto": 8, "nove": 9, "dieci": 10, "dodici": 12,
    "quindici": 15, "venti": 20, "trenta": 30, "quaranta": 40,
}

_STOPWORDS_IT = {
    "alla", "alle", "allo", "anche", "ancora", "avevo", "avuto", "casa", "ciao", "come",
    "con", "contesto", "cosa", "cose", "dal", "dalla", "dalle", "dallo", "degli", "dei",
    "del", "della", "delle", "dello", "dentro", "dopo", "dove", "era", "eravamo", "ero",
    "essere", "fatto", "fine", "fino", "giorno", "hanno", "ieri", "lavorato", "loro",
    "luca", "mattina", "mentre", "mio", "molto", "nella", "nelle", "nello", "noi", "non",
    "oggi", "ora", "ore", "parlato", "parte", "per", "perche", "piu", "poi", "pomeriggio",
    "premessa", "prima", "quando", "quella", "quelle", "quello", "quest", "questa",
    "queste", "questi", "questo", "qui", "registrazione", "registrato", "sera", "siamo",
    "solo", "sono", "sopra", "sotto", "stamattina", "stato", "stiamo", "sto", "sulla",
    "sulle", "sullo", "tutto", "tutti", "verso", "volta",
}


def _atomic_write_json(path_obj, payload):
    path_obj = Path(path_obj)
    tmp = path_obj.with_name(f".{path_obj.name}.tmp.{os.getpid()}")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path_obj)


def _parse_hms_seconds(hms_str):
    parts = [int(p) for p in str(hms_str).strip().split(":")]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return 0


def _tokenize_keywords(text):
    tokens = re.findall(r"[a-zàèéìòù0-9]{4,}", (text or "").lower())
    return {t for t in tokens if t not in _STOPWORDS_IT and not t.isdigit()}


def load_context_notes(folder_path):
    """Legge la lista di note in contesto_utente.json dentro folder_path."""
    ctx_path = Path(folder_path) / CONTEXT_FILE
    if not ctx_path.is_file():
        return []
    try:
        data = json.loads(ctx_path.read_text(encoding="utf-8"))
        notes = data.get("notes", []) if isinstance(data, dict) else []
        return [n for n in notes if isinstance(n, dict) and str(n.get("text", "")).strip()]
    except Exception:
        return []


def add_context_note(folder_path, text, source="telegram_text", source_folder="", note_id="", created_at=""):
    """Aggiunge in modo idempotente una nota di contesto a folder_path/contesto_utente.json."""
    clean = str(text or "").strip()
    if not clean:
        return False

    folder_path = Path(folder_path)
    notes = load_context_notes(folder_path)
    nid = str(note_id or source_folder or f"{source}:{clean[:40]}")
    for existing in notes:
        if existing.get("id") == nid:
            return False
        if existing.get("source") == source and existing.get("text", "").strip() == clean:
            return False

    notes.append({
        "id": nid,
        "source": source,
        "source_folder": str(source_folder or ""),
        "created_at": created_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "text": clean,
    })
    _atomic_write_json(folder_path / CONTEXT_FILE, {"notes": notes})
    return True


def set_manual_context_note(folder_path, text):
    """Imposta, aggiorna o rimuove la nota manuale da Dashboard preservando quelle automatiche."""
    folder_path = Path(folder_path)
    notes = [n for n in load_context_notes(folder_path) if n.get("source") != "dashboard_manual"]
    clean = str(text or "").strip()
    if clean:
        notes.append({
            "id": "dashboard_manual",
            "source": "dashboard_manual",
            "source_folder": "",
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "text": clean,
        })

    ctx_path = folder_path / CONTEXT_FILE
    if not notes:
        if ctx_path.exists():
            ctx_path.unlink()
        return None
    _atomic_write_json(ctx_path, {"notes": notes})
    return ctx_path


def format_context_prompt_block(folder_path):
    """Formatta le note in contesto_utente.json come blocco prompt per Ollama."""
    notes = load_context_notes(folder_path)
    if not notes:
        return ""
    source_labels = {
        "telegram_text": "Nota Telegram",
        "telegram_voice": "Vocale Telegram",
        "recorder_post": "Audio contesto su registratore",
        "dashboard_manual": "Nota manuale da Dashboard",
    }
    lines = [
        "[CONTESTO / PREMESSA A POSTERIORI FORNITA DA LUCA — USA QUESTI NOMI, LUOGHI E DETTAGLI CON PRIORITA' MASSIMA PER INTERPRETARE LA TRASCRIZIONE]:"
    ]
    for n in notes:
        lbl = source_labels.get(n.get("source", ""), n.get("source", "Nota"))
        lines.append(f"- ({lbl}) {n.get('text', '').strip()}")
    lines.append("[/CONTESTO A POSTERIORI]")
    return "\n".join(lines)


def _extract_folder_info(folder):
    """Estrae (start_dt, end_dt, dur_sec, source_kind, original_name) di una cartella archivio."""
    folder = Path(folder)
    txt_path = folder / "trascrizione.txt"
    meta_path = folder / "media_meta.json"

    txt_content = ""
    if txt_path.is_file():
        try:
            txt_content = txt_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass

    meta = {}
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            meta = {}

    orig_name = str(meta.get("original_filename") or "")
    if not orig_name and txt_content:
        m_orig = re.search(r"File originale\s*:\s*(.+)", txt_content)
        if m_orig:
            orig_name = m_orig.group(1).strip()

    source_kind = "other"
    if orig_name.startswith("TG_TESTO_") or "TG_TESTO_" in folder.name or meta.get("source_type") == "text_link":
        source_kind = "telegram_text"
    elif orig_name.startswith(("TG_VOCALE_", "TG_AUDIO_")) or "TG_VOCALE_" in folder.name or "TG_AUDIO_" in folder.name:
        source_kind = "telegram_voice"
    elif _REC_TS_RE.search(folder.name) or _REC_TS_RE.search(orig_name):
        source_kind = "recorder_audio"
    else:
        for p in folder.iterdir():
            if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS:
                source_kind = "recorder_audio" if _REC_TS_RE.search(p.name) else "other_audio"
                break

    start_dt = None
    for candidate in (orig_name, folder.name):
        m_ts = _ANY_TS_RE.search(candidate or "")
        if m_ts:
            try:
                start_dt = datetime(
                    int(m_ts.group(1)), int(m_ts.group(2)), int(m_ts.group(3)),
                    int(m_ts.group(4)), int(m_ts.group(5)), int(m_ts.group(6)),
                )
                break
            except ValueError:
                pass

    if start_dt is None and meta.get("capture_datetime"):
        try:
            start_dt = datetime.strptime(meta["capture_datetime"], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass

    if start_dt is None and txt_content:
        m_d = re.search(r"Data (?:invio|acquisizione|documento)\s*:\s*(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})", txt_content)
        if m_d:
            try:
                start_dt = datetime.strptime(m_d.group(1), "%Y-%m-%d %H:%M:%S")
            except ValueError:
                pass

    dur_sec = 0
    if txt_content:
        m_dur = _DURATION_LINE_RE.search(txt_content)
        if m_dur:
            dur_sec = _parse_hms_seconds(m_dur.group(1))
        else:
            for m_seg in re.finditer(r"^\[(\d+:\d+(?::\d+)?)\s*->\s*(\d+:\d+(?::\d+)?)\]", txt_content, re.MULTILINE):
                dur_sec = max(dur_sec, _parse_hms_seconds(m_seg.group(2)))

    end_dt = start_dt + timedelta(seconds=dur_sec) if start_dt else None
    return {
        "folder": folder,
        "start_dt": start_dt,
        "end_dt": end_dt,
        "dur_sec": dur_sec,
        "source_kind": source_kind,
        "orig_name": orig_name,
        "txt_content": txt_content,
        "meta": meta,
    }


def _extract_spoken_or_written_body(info):
    """Estrae il solo testo utile (messaggio originale o battute parlate) da trascrizione.txt."""
    folder = info["folder"]
    txt_orig = folder / "testo_originale.txt"
    if info["source_kind"] == "telegram_text" and txt_orig.is_file():
        try:
            raw = txt_orig.read_text(encoding="utf-8", errors="replace").strip()
            if raw:
                return raw
        except OSError:
            pass

    content = info["txt_content"] or ""
    if "[MESSAGGIO ORIGINALE]" in content:
        after = content.split("[MESSAGGIO ORIGINALE]", 1)[1]
        if "[CONTENUTO PAGINA WEB:" in after:
            after = after.split("[CONTENUTO PAGINA WEB:", 1)[0]
        return after.strip()

    spoken = []
    for line in content.splitlines():
        m = _SEGMENT_TS_RE.match(line.strip())
        if m and m.group(3).strip():
            spoken.append(m.group(3).strip())
    if spoken:
        return " ".join(spoken)

    # Fallback se trascrizione.txt e' testo libero senza header standard
    clean_lines = [
        ln.strip() for ln in content.splitlines()
        if ln.strip() and not ln.strip().startswith(("===", "---", "🎙️", "📁", "⏱️", "🗣️", "📊", "📝", "  •"))
    ]
    return "\n".join(clean_lines)


def _split_trigger_and_hint(body_text):
    """Se body_text inizia con CONTESTO / PREMESSA, separa (time_hint, clean_text)."""
    m = _TRIGGER_RE.match(body_text or "")
    if not m:
        return None
    raw_after = m.group(1)
    has_immediate_colon = raw_after.lstrip(" \t").startswith((":", "-", "–", "—"))
    rest = raw_after.lstrip(" \t,:;-–—")
    if not rest:
        return None

    # Caso esplicito senza due punti subito dopo CONTESTO (es. "CONTESTO 10:00: ..." / "CONTESTO IERI 15:30: ...")
    if not has_immediate_colon:
        m_colon = re.match(r"^([^\n]{1,65}?):\s+(.+)$", rest, re.DOTALL)
        if m_colon:
            candidate_hint = m_colon.group(1).strip()
            candidate_body = m_colon.group(2).strip()
            if candidate_body and (
                re.search(
                    r"\b(?:ieri|fa|alle|delle|ore|stamattina|mattina|pomeriggio|sera|precedente)\b",
                    candidate_hint,
                    re.IGNORECASE,
                )
                or re.match(r"^\d{1,2}[:.]\d{2}$", candidate_hint)
            ):
                return candidate_hint, candidate_body

    # Altrimenti cerca un indizio temporale iniziale (es. "per l'audio delle 10:00, ero..." o "2 ore fa: ero...")
    m_lead = re.match(
        r"^(?:(?:per|di|dell[' ]?audio|della registrazione)\s+)*"
        r"((?:l[' ]altro\s+ieri|ieri)(?:\s+(?:alle|delle|ore)?\s*\d{1,2}(?:[:.]\d{2})?)?|"
        r"(?:\d+|un[' ]?|due|tre|quattro|cinque|sei|mezz[' ]?)\s*(?:ora|ore|minuto|minuti)\s+fa|"
        r"(?:stamattina|mattina|pomeriggio|sera)(?:\s+(?:alle|verso\s+le)?\s*\d{1,2}(?:[:.]\d{2})?)?|"
        r"(?:alle|delle|ore)\s*\d{1,2}(?:[:.]\d{2})?)"
        r"[,:\s-]+(.+)$",
        rest,
        re.IGNORECASE | re.DOTALL,
    )
    if m_lead:
        return m_lead.group(1).strip(), m_lead.group(2).strip()

    # Rimuovi eventuale preambolo non temporale tipo "per la registrazione precedente, "
    clean_rest = re.sub(
        r"^(?:per\s+(?:la\s+registrazione|l[' ]?audio)\s+(?:precedente|di\s+prima)|di\s+prima)\s*[,:\s-]*",
        "",
        rest,
        flags=re.IGNORECASE,
    ).strip()
    return "", (clean_rest or rest)


def _replace_word_numbers(text):
    out = text.lower()
    for word, num in _WORD_NUMS.items():
        out = re.sub(rf"\b{re.escape(word)}\b", str(num), out)
    return out


def parse_target_time_hint(hint_text, note_dt):
    """Converte un indizio temporale ('10:00', '2 ore fa', 'ieri 15:30', 'stamattina') in datetime."""
    if not hint_text or not note_dt:
        return None
    low = _replace_word_numbers(hint_text)

    if "mezz'ora fa" in low or "mezzora fa" in low:
        return note_dt - timedelta(minutes=30)

    m_rel = re.search(r"(\d+)\s*(ora|ore|minuto|minuti)\s+fa\b", low)
    if m_rel:
        val = int(m_rel.group(1))
        unit = m_rel.group(2)
        return note_dt - (timedelta(hours=val) if unit.startswith("or") else timedelta(minutes=val))

    day_offset = 0
    if "altro ieri" in low:
        day_offset = -2
    elif "ieri" in low:
        day_offset = -1

    base_date = (note_dt + timedelta(days=day_offset)).date()

    # Orario esplicito HH:MM o HH.MM o alle HH
    m_hm = re.search(r"\b(\d{1,2})[:.](\d{2})\b", low)
    if m_hm:
        hh, mm = int(m_hm.group(1)), int(m_hm.group(2))
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            cand = datetime.combine(base_date, datetime.min.time()).replace(hour=hh, minute=mm)
            if day_offset == 0 and cand > note_dt + timedelta(minutes=5):
                cand -= timedelta(days=1)
            return cand

    m_h = re.search(r"\b(?:alle|delle|ore)\s+(\d{1,2})\b", low)
    if m_h:
        hh = int(m_h.group(1))
        if 0 <= hh <= 23:
            cand = datetime.combine(base_date, datetime.min.time()).replace(hour=hh, minute=0)
            if day_offset == 0 and cand > note_dt + timedelta(minutes=5):
                cand -= timedelta(days=1)
            return cand

    # Fasce del giorno
    if "stamattina" in low or "mattina" in low:
        return datetime.combine(base_date, datetime.min.time()).replace(hour=10, minute=0)
    if "pomeriggio" in low:
        cand = datetime.combine(base_date, datetime.min.time()).replace(hour=15, minute=30)
        if day_offset == 0 and cand > note_dt + timedelta(minutes=5):
            cand -= timedelta(days=1)
        return cand
    if "sera" in low:
        cand = datetime.combine(base_date, datetime.min.time()).replace(hour=20, minute=30)
        if day_offset == 0 and cand > note_dt + timedelta(minutes=5):
            cand -= timedelta(days=1)
        return cand

    if day_offset != 0:
        return datetime.combine(base_date, datetime.min.time()).replace(hour=12, minute=0)

    return None


def detect_context_note(folder_path):
    """Restituisce i metadati della nota di contesto se folder_path e' una premessa a posteriori, altrimenti None."""
    info = _extract_folder_info(folder_path)
    if info["source_kind"] not in ("telegram_text", "telegram_voice", "recorder_audio"):
        return None
    if info["source_kind"] == "recorder_audio" and info["dur_sec"] > MAX_RECORDER_CONTEXT_DURATION_SEC:
        return None
    if info["start_dt"] is None:
        return None

    body = _extract_spoken_or_written_body(info)
    parsed = _split_trigger_and_hint(body)
    if not parsed:
        return None
    hint_text, clean_text = parsed
    if len(clean_text) < 4:
        return None

    source_map = {
        "telegram_text": "telegram_text",
        "telegram_voice": "telegram_voice",
        "recorder_audio": "recorder_post",
    }
    target_dt = parse_target_time_hint(hint_text, info["start_dt"])
    return {
        "folder": Path(folder_path),
        "source": source_map[info["source_kind"]],
        "note_dt": info["start_dt"],
        "raw_text": body,
        "time_hint": hint_text,
        "target_dt": target_dt,
        "clean_text": clean_text,
    }


def _build_recording_chains(archive_dir, excluded_folders=None, max_gap_sec=DEFAULT_CHAIN_GAP_SEC):
    """Raggruppa tutte le cartelle audio/trascrizione (non contesto) in catene contigue PART:1..N."""
    archive_dir = Path(archive_dir)
    excluded = {Path(p).resolve() for p in (excluded_folders or ())}
    items = []
    if not archive_dir.is_dir():
        return []

    for sub in sorted(archive_dir.iterdir(), key=lambda p: p.name):
        if not sub.is_dir() or sub.name.startswith((".", "_")):
            continue
        if sub.resolve() in excluded:
            continue
        if not (sub / "trascrizione.txt").is_file():
            continue
        info = _extract_folder_info(sub)
        if info["start_dt"] is None or info["source_kind"] not in ("recorder_audio", "telegram_voice", "other_audio"):
            continue
        info["body_text"] = _extract_spoken_or_written_body(info)
        items.append(info)

    items.sort(key=lambda x: (x["start_dt"], x["folder"].name))

    chains = []
    for it in items:
        if chains:
            prev_chain = chains[-1]
            gap = (it["start_dt"] - prev_chain["end_dt"]).total_seconds()
            if -5 <= gap <= max_gap_sec:
                prev_chain["items"].append(it)
                prev_chain["folders"].append(it["folder"])
                prev_chain["end_dt"] = max(prev_chain["end_dt"], it["end_dt"] or it["start_dt"])
                prev_chain["combined_text"] += "\n" + it["body_text"]
                continue
        chains.append({
            "items": [it],
            "folders": [it["folder"]],
            "start_dt": it["start_dt"],
            "end_dt": it["end_dt"] or it["start_dt"],
            "combined_text": it["body_text"],
        })
    return chains


def find_contiguous_chain_folders(folder_path, max_gap_sec=DEFAULT_CHAIN_GAP_SEC):
    """Restituisce tutte le cartelle della stessa catena contigua di folder_path (inclusa se stessa)."""
    folder_path = Path(folder_path)
    archive_dir = folder_path.parent
    chains = _build_recording_chains(archive_dir, max_gap_sec=max_gap_sec)
    resolved = folder_path.resolve()
    for ch in chains:
        if any(f.resolve() == resolved for f in ch["folders"]):
            return ch["folders"]
    return [folder_path]


def _pick_target_chain(note, chains, lookback_hours=DEFAULT_LOOKBACK_HOURS):
    """Seleziona la catena audio piu' appropriata per la nota di contesto."""
    if not chains:
        return None, "nessun_audio_in_archivio"

    note_dt = note["note_dt"]
    target_dt = note.get("target_dt")

    # 1. Caso con orario/giorno esplicito
    if target_dt is not None:
        covering = [ch for ch in chains if ch["start_dt"] - timedelta(minutes=2) <= target_dt <= ch["end_dt"] + timedelta(minutes=2)]
        if covering:
            return covering[-1], "orario_esatto_dentro_audio"

        def _dist_sec(ch):
            if target_dt < ch["start_dt"]:
                return (ch["start_dt"] - target_dt).total_seconds()
            if target_dt > ch["end_dt"]:
                return (target_dt - ch["end_dt"]).total_seconds()
            return 0.0

        best = min(chains, key=_dist_sec)
        if _dist_sec(best) <= 3 * 3600:
            return best, f"orario_piu_vicino ({int(_dist_sec(best)//60)} min)"
        return None, "nessun_audio_entro_3h_da_orario"

    # 2. Caso senza orario: guarda indietro entro lookback_hours (default 8h)
    window_start = note_dt - timedelta(hours=lookback_hours)
    recent = [
        ch for ch in chains
        if window_start <= ch["start_dt"] and ch["start_dt"] <= note_dt + timedelta(seconds=60)
    ]
    if not recent:
        return None, f"nessun_audio_nelle_ultime_{lookback_hours}h"

    if len(recent) == 1:
        return recent[0], "unico_audio_recente"

    latest = recent[-1]
    gap_latest_min = (note_dt - latest["end_dt"]).total_seconds() / 60.0
    if gap_latest_min <= 15.0:
        return latest, f"immediatamente_successivo ({max(0, int(gap_latest_min))} min)"

    # Disambiguazione lessicale sulle trascrizioni della giornata/finestra
    note_kw = _tokenize_keywords(note["clean_text"])
    if note_kw:
        scored = []
        for ch in recent:
            ch_kw = _tokenize_keywords(ch["combined_text"])
            overlap = len(note_kw & ch_kw)
            scored.append((overlap, ch["end_dt"], ch))
        scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        if scored[0][0] >= 2 and (len(scored) == 1 or scored[0][0] > scored[1][0]):
            return scored[0][2], f"affinita_lessicale ({scored[0][0]} parole chiave)"

    return latest, "ultimo_audio_recente"


def _write_context_note_placeholder_analysis(note_folder, target_folders, match_reason, clean_text):
    """Scrive analisi.json e appunto.md minimi sulla cartella della nota di contesto per non riaccodarla in Ollama."""
    note_folder = Path(note_folder)
    target_names = [f.name for f in target_folders]
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    analisi = {
        "context_type": "MEMO_PERSONALE",
        "title": f"Premessa di contesto collegata a {', '.join(target_names[:2])}",
        "executive_summary": f"Contesto a posteriori collegato automaticamente ({match_reason}) alle schede: {', '.join(target_names)}. Testo: {clean_text}",
        "tone_and_mood": "Informativo",
        "attendees": ["Luca"],
        "context_sections": {"riflessione": clean_text, "punti_focali": target_names},
        "mindmap_mermaid": "mindmap\n  root((Contesto Collegato))\n    Destinazione\n      " + "\n      ".join(target_names),
        "promises": [],
        "tasks": [],
        "shopping_list": [],
        "location_triggers": [],
        "calendar_events": [],
        "credentials": [],
        "tags": ["#contesto", "#premessa"],
        "linked_targets": target_names,
    }
    _atomic_write_json(note_folder / "analisi.json", analisi)
    md = (
        f"# 🔗 {analisi['title']}\n\n"
        f"- **Applicato a:** {', '.join(target_names)}\n"
        f"- **Criterio:** `{match_reason}`\n"
        f"- **Data collegamento:** {now_str}\n\n"
        f"## Testo del contesto\n{clean_text}\n"
    )
    (note_folder / "appunto.md").write_text(md, encoding="utf-8")


def link_context_notes(archive_dir, dry_run=False, lookback_hours=DEFAULT_LOOKBACK_HOURS):
    """Scansiona 2_Archivio, rileva le nuove note di contesto e le collega alle registrazioni target."""
    archive_dir = Path(archive_dir)
    report = {"detected": 0, "linked": [], "skipped": [], "requeued": []}
    if not archive_dir.is_dir():
        return report

    detected_notes = []
    excluded_folders = set()
    for sub in sorted(archive_dir.iterdir(), key=lambda p: p.name):
        if not sub.is_dir() or sub.name.startswith((".", "_")):
            continue
        if (sub / APPLIED_MARKER).is_file():
            excluded_folders.add(sub.resolve())
            continue
        note = detect_context_note(sub)
        if note:
            detected_notes.append(note)
            excluded_folders.add(sub.resolve())

    report["detected"] = len(detected_notes)
    if not detected_notes:
        return report

    chains = _build_recording_chains(archive_dir, excluded_folders=excluded_folders)

    for note in detected_notes:
        note_folder = note["folder"]
        chosen_chain, reason = _pick_target_chain(note, chains, lookback_hours=lookback_hours)
        if not chosen_chain:
            report["skipped"].append({"note_folder": note_folder.name, "reason": reason})
            continue

        target_folders = chosen_chain["folders"]
        requeued_here = []
        if not dry_run:
            for tf in target_folders:
                add_context_note(
                    tf,
                    note["clean_text"],
                    source=note["source"],
                    source_folder=note_folder.name,
                    note_id=note_folder.name,
                    created_at=note["note_dt"].strftime("%Y-%m-%d %H:%M:%S"),
                )
                for fname in ("analisi.json", "appunto.md"):
                    fp = tf / fname
                    if fp.is_file():
                        fp.unlink()
                        if tf.name not in requeued_here:
                            requeued_here.append(tf.name)

            _atomic_write_json(
                note_folder / APPLIED_MARKER,
                {
                    "applied_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "source": note["source"],
                    "reason": reason,
                    "targets": [tf.name for tf in target_folders],
                },
            )
            _write_context_note_placeholder_analysis(note_folder, target_folders, reason, note["clean_text"])
        else:
            for tf in target_folders:
                if (tf / "analisi.json").is_file() or (tf / "appunto.md").is_file():
                    requeued_here.append(tf.name)

        report["requeued"].extend(requeued_here)
        report["linked"].append({
            "note_folder": note_folder.name,
            "source": note["source"],
            "reason": reason,
            "targets": [tf.name for tf in target_folders],
            "requeued": requeued_here,
        })

    return report


def main():
    parser = argparse.ArgumentParser(description="SegretarIA - Collegamento Contesto/Premessa a Posteriori")
    parser.add_argument("--archive-dir", default="/root/SegretarIA/2_Archivio", help="Percorso cartella 2_Archivio")
    parser.add_argument("--lookback-hours", type=int, default=DEFAULT_LOOKBACK_HOURS, help="Ore massime indietro senza orario esplicito")
    parser.add_argument("--dry-run", action="store_true", help="Simula senza scrivere su disco")
    args = parser.parse_args()

    res = link_context_notes(args.archive_dir, dry_run=args.dry_run, lookback_hours=args.lookback_hours)
    print(f"[*] Note di contesto rilevate: {res['detected']} | Collegate: {len(res['linked'])} | Saltate: {len(res['skipped'])}")
    for item in res["linked"]:
        prefix = "[DRY-RUN] " if args.dry_run else ""
        print(f"  {prefix}[+] {item['note_folder']} -> {', '.join(item['targets'])} ({item['reason']})")
    for sk in res["skipped"]:
        print(f"  [!] Saltata {sk['note_folder']}: {sk['reason']}")


if __name__ == "__main__":
    main()
