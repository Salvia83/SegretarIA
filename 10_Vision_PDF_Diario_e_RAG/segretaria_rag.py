#!/usr/bin/env python3
"""
SegretarIA - Motore RAG "Chat col Passato" (Episodio 10)
Indicizzazione leggera e ricerca ibrida locale su tutto l'archivio storico di Luca:
  - Trascrizioni audio & riassunti Ollama (analisi.json + trascrizione.txt)
  - Foto OCR, locandine, screenshot & PDF
  - Note testuali / link Telegram
  - Cantina Personale (wine_entry) & Diario Prezzi (price_entry)
  - Diario Giornaliero automatico (_diario_giornaliero/*.json: Google Calendar, Pixel 8 Pro, Meteo Reale Open-Meteo, Garmin)

Progettato per girare H24 anche con zero RAM extra sui 2,2 GB del Lenovo Tiny (LXC 101)
e anche quando il Dell OptiPlex è spento (fallback istantaneo BM25+ con citazione fonti).
"""

import os
import re
import sys
import json
import math
import time
import argparse
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from collections import Counter
from datetime import datetime

try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:
    np = None
    HAS_NUMPY = False


INDEX_SUBDIR = "_rag_index"
JOURNAL_SUBDIR = "_diario_giornaliero"
INDEX_FILENAME = "index.json"
EMBEDDINGS_FILENAME = "embeddings.npz"

DEFAULT_ARCHIVE_CANDIDATES = [
    Path("/root/SegretarIA - Archivio"),
    Path("/root/SegretarIA/2_Archivio"),
    Path.home() / "SyncThing/SegretarIA - Archivio",
    Path.home() / "Syncthing/SegretarIA - Archivio",
    Path("E:/Syncthing/SegretarIA - Archivio"),
    Path("./2_Archivio"),
]

DEFAULT_OLLAMA_CANDIDATES = [
    os.environ.get("SEGRETARIA_RAG_OLLAMA_HOST", "").strip(),
    os.environ.get("OLLAMA_HOST", "").strip(),
    "http://127.0.0.1:11434",
    "http://192.168.188.21:11434",   # Dell LXC 100
    "http://192.168.188.115:11434",  # Trooper Studio
]

CHAT_MODEL_PREFERENCE = [
    "qwen3.5:9b",
    "gemma4:12b",
    "qwen2.5:7b",
    "gemma4:26b",
    "llama3.1:8b",
    "qwen2.5:14b",
    "qwen2.5:32b",
    "qwen3.8:27b",
]

MONTHS_IT = {
    1: "gennaio", 2: "febbraio", 3: "marzo", 4: "aprile",
    5: "maggio", 6: "giugno", 7: "luglio", 8: "agosto",
    9: "settembre", 10: "ottobre", 11: "novembre", 12: "dicembre",
}

ITALIAN_STOPWORDS = {
    "a", "ad", "al", "alla", "alle", "allo", "ai", "agli", "all",
    "anche", "avere", "che", "chi", "ci", "con", "cosa", "cose",
    "cui", "da", "dal", "dalla", "dalle", "dallo", "dai", "dagli",
    "de", "degli", "dei", "del", "della", "delle", "dello", "di",
    "dove", "e", "ed", "era", "erano", "essere", "fa", "fatto",
    "fino", "fra", "gli", "ha", "hai", "hanno", "ho", "i", "il",
    "in", "io", "l", "la", "le", "lei", "li", "lo", "loro", "lui",
    "ma", "me", "mi", "mia", "mie", "miei", "mio", "molto", "ne",
    "negli", "nei", "nel", "nella", "nelle", "nello", "no", "noi",
    "non", "o", "od", "ogni", "per", "perche", "piu", "poi", "quale",
    "quali", "quando", "quanto", "quanti", "quante", "quel", "quella",
    "quelle", "quelli", "quello", "questa", "queste", "questi", "questo",
    "qui", "se", "sei", "senza", "si", "sia", "siamo", "sono", "sopra",
    "sotto", "stato", "stata", "su", "sua", "sue", "sui", "sul", "sulla",
    "sulle", "sullo", "suo", "suoi", "te", "ti", "tra", "tu", "tua",
    "tue", "tuo", "tuoi", "tutti", "tutto", "un", "una", "uno", "va",
    "vai", "vi", "voi",
}

SYNONYM_GROUPS = {
    "vino": ("vino", "vini", "bottiglia", "bottiglie", "cantina", "etichetta", "degustazione"),
    "prezzo": ("prezzo", "prezzi", "costo", "costato", "pagato", "euro", "scaffale", "spesa"),
    "meteo": ("meteo", "tempo", "piovuto", "pioggia", "sole", "temperatura", "gradi", "vento"),
    "sonno": ("sonno", "dormito", "sveglia", "notte", "riposo", "hrv"),
    "sport": ("sport", "camminata", "corsa", "bici", "passi", "attivita", "km"),
    "calendario": ("calendario", "appuntamento", "evento", "eventi", "riunione", "impegni"),
}

_SYN_LOOKUP = {}
for _canon, _forms in SYNONYM_GROUPS.items():
    for _f in _forms:
        _SYN_LOOKUP[_f] = _canon


def normalize_ollama_host(host_str):
    if not host_str:
        return ""
    if "://" not in host_str:
        host_str = "http://" + host_str
    host_str = host_str.replace("://0.0.0.0", "://127.0.0.1")
    parsed = urllib.parse.urlsplit(host_str)
    if not parsed.port:
        host_str = f"{parsed.scheme}://{parsed.hostname}:11434"
    return host_str.rstrip("/")


def resolve_archive_dir(explicit=None):
    if explicit:
        return Path(explicit).expanduser()
    env = os.environ.get("SEGRETARIA_ARCHIVE_DIR")
    if env:
        return Path(env).expanduser()
    for p in DEFAULT_ARCHIVE_CANDIDATES:
        if p.exists() and p.is_dir():
            return p
    return DEFAULT_ARCHIVE_CANDIDATES[0]


def normalize_text(text):
    """Rimuove accenti e normalizza in minuscolo per matching robusto."""
    s = unicodedata.normalize("NFKD", str(text or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return s.lower()


def light_stem_it(tok):
    """Stemming leggero italiano su token >= 4 caratteri + mappatura sinonimi dominio."""
    if tok in _SYN_LOOKUP:
        return _SYN_LOOKUP[tok]
    if len(tok) <= 3 or tok.isdigit():
        return tok
    for suffix in ("azioni", "azione", "imenti", "imento", "avano", "evano", "ivano", "mente", "abile", "ibile"):
        if len(tok) > len(suffix) + 2 and tok.endswith(suffix):
            return tok[:-len(suffix)]
    if len(tok) >= 5 and tok[-1] in ("a", "e", "i", "o"):
        stem = tok[:-1]
        if stem in _SYN_LOOKUP:
            return _SYN_LOOKUP[stem]
        return stem
    return tok


def tokenize_it(text, include_synonyms=True):
    """Tokenizza in italiano con rimozione stopword e stemming leggero."""
    norm = normalize_text(text)
    raw_tokens = re.findall(r"[a-z0-9]+", norm)
    out = []
    for tok in raw_tokens:
        if tok in ITALIAN_STOPWORDS:
            continue
        if len(tok) == 1 and not tok.isdigit():
            continue
        out.append(tok)
        st = light_stem_it(tok)
        if st != tok:
            out.append(st)
        if include_synonyms and st in _SYN_LOOKUP:
            out.append(_SYN_LOOKUP[st])
    return out


def format_date_italian(date_str):
    """Converte '2026-12-06' -> '6 dicembre 2026'."""
    try:
        dt = datetime.strptime(date_str[:10], "%Y-%m-%d")
        return f"{dt.day} {MONTHS_IT[dt.month]} {dt.year}"
    except Exception:
        return date_str


def _chunk_text(text, chunk_size=1100, overlap=200):
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= chunk_size:
        return [text]
    chunks = []
    pos = 0
    n = len(text)
    while pos < n:
        end = min(n, pos + chunk_size)
        if end < n:
            cut = text.rfind("\n", pos + int(chunk_size * 0.55), end)
            if cut == -1:
                cut = text.rfind(" ", pos + int(chunk_size * 0.65), end)
            if cut > pos:
                end = cut
        part = text[pos:end].strip()
        if part:
            chunks.append(part)
        if end >= n:
            break
        pos = max(pos + 1, end - overlap)
    return chunks


def _detect_note_types(folder, analysis, media_meta):
    """Determina source_type principale e lista di sub_types filtrabili."""
    stype = (analysis or {}).get("source_type") or (media_meta or {}).get("source_type") or ""
    if not stype:
        if any(f.suffix.lower() == ".pdf" for f in folder.iterdir() if f.is_file()):
            stype = "pdf"
        elif any(f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp") for f in folder.iterdir() if f.is_file()):
            stype = "image"
        elif (folder / "testo_originale.txt").exists():
            stype = "text_link"
        else:
            stype = "audio"

    sub_types = {stype}
    if (analysis or {}).get("wine_entry") or (media_meta or {}).get("wine_entry"):
        sub_types.add("wine")
    if (analysis or {}).get("price_entry") or (media_meta or {}).get("price_entry"):
        sub_types.add("price")
    if stype == "audio_photo_fused":
        sub_types.update({"audio", "image"})
    return stype, sorted(sub_types)


def _format_analysis_summary_doc(folder_name, date_str, title, analysis):
    """Crea un testo denso e leggibile con tutti i campi strutturati di analisi.json."""
    lines = [
        f"Data: {date_str} ({format_date_italian(date_str)})",
        f"Cartella: {folder_name}",
        f"Titolo: {title}",
    ]
    if analysis.get("context_type"):
        lines.append(f"Categoria: {analysis['context_type']}")
    if analysis.get("attendees"):
        lines.append(f"Partecipanti: {', '.join(str(a) for a in analysis['attendees'])}")
    if analysis.get("tags"):
        lines.append(f"Tag: {' '.join(str(t) for t in analysis['tags'])}")
    if analysis.get("executive_summary"):
        lines.append(f"Sintesi: {analysis['executive_summary']}")

    secs = analysis.get("context_sections") or {}
    if isinstance(secs, dict):
        for k, v in secs.items():
            if v:
                lines.append(f"{k.replace('_', ' ').title()}: {v}")

    for p in analysis.get("promises") or []:
        lines.append(f"Promessa verso {p.get('to_whom', 'altri')}: {p.get('commitment', '')} (scadenza: {p.get('deadline', '')})")
    for t in analysis.get("tasks") or []:
        lines.append(f"Task [{t.get('priority', 'media')}]: {t.get('task', '')} (assegnato: {t.get('assignee', '')}, entro: {t.get('due_date', '')})")
    for s in analysis.get("shopping_list") or []:
        lines.append(f"Acquisto/Spesa: {s.get('item', '')} {s.get('quantity', '')}")
    for ev in analysis.get("calendar_events") or []:
        lines.append(f"Evento calendario: {ev.get('title', '')} | {ev.get('datetime_text', '')} | {ev.get('location', '')} | {ev.get('description', '')}")

    wine = analysis.get("wine_entry") or analysis.get("wine_tasting")
    if isinstance(wine, dict) and any(str(v).strip() for v in wine.values()):
        parts = [f"{k}: {v}" for k, v in wine.items() if str(v or "").strip()]
        lines.append("Scheda Vino Cantina: " + " | ".join(parts))

    price = analysis.get("price_entry") or analysis.get("price_record")
    if isinstance(price, dict) and any(str(v).strip() for v in price.values()):
        parts = [f"{k}: {v}" for k, v in price.items() if str(v or "").strip()]
        lines.append("Rilevazione Prezzo Scaffale: " + " | ".join(parts))

    return "\n".join(lines)


def _format_journal_doc(jdata):
    """Trasforma un JSON di _diario_giornaliero in documento testuale ricco per RAG."""
    d_str = jdata.get("date", "")
    lines = [
        f"Diario Giornaliero del {d_str} ({format_date_italian(d_str)})",
    ]

    cal_events = jdata.get("google_calendar") or []
    if cal_events:
        lines.append("Eventi Google Calendar:")
        for ev in cal_events:
            cal_name = ev.get("calendar", "")
            when = "Tutto il giorno" if ev.get("all_day") else f"{ev.get('start', '')} - {ev.get('end', '')}"
            loc = f" presso {ev['location']}" if ev.get("location") else ""
            lines.append(f"- [{cal_name}] {ev.get('summary', '')} ({when}){loc}")

    ha = jdata.get("home_assistant") or {}
    cities = ha.get("cities_visited") or []
    if cities:
        lines.append(f"Citta e luoghi visitati (Pixel 8 Pro): {', '.join(cities)}")

    stops = ha.get("stops") or []
    sig_stops = [s for s in stops if (s.get("minutes") or 0) >= 15]
    if sig_stops:
        lines.append("Soste principali della giornata:")
        for s in sig_stops[:12]:
            lines.append(f"- {s.get('from', '')}-{s.get('to', '')} ({s.get('minutes', 0)} min): {s.get('city', '')} — {s.get('address', '')}")

    loc_w = jdata.get("location_weather") or []
    if loc_w:
        lines.append("Meteo reale dei luoghi visitati (Open-Meteo):")
        for lw in loc_w:
            lines.append(
                f"- {lw.get('city', '')} ({lw.get('country_code', '')}): {lw.get('condition', '')}, "
                f"min {lw.get('temp_min_c', '')}°C / max {lw.get('temp_max_c', '')}°C, "
                f"pioggia {lw.get('precipitation_mm', 0)} mm, vento max {lw.get('wind_max_kmh', 0)} km/h"
            )

    ha_w = ha.get("weather") or {}
    if ha_w.get("conditions") or ha_w.get("temp_min_c") is not None:
        conds = ", ".join(ha_w.get("conditions") or [])
        lines.append(f"Meteo casa (Home Assistant): {conds} ({ha_w.get('temp_min_c', '')}..{ha_w.get('temp_max_c', '')}°C)")

    gar = ha.get("garmin") or {}
    if gar:
        g_bits = []
        if gar.get("sleep_total_min") is not None:
            h, m = divmod(int(gar["sleep_total_min"]), 60)
            g_bits.append(f"sonno {h}h{m:02d}m (score {gar.get('sleep_score', 'N/D')})")
        if gar.get("body_battery_high") is not None:
            g_bits.append(f"Body Battery {gar.get('body_battery_low', '?')}-{gar['body_battery_high']}")
        if gar.get("hrv_avg_ms") is not None:
            g_bits.append(f"HRV {gar['hrv_avg_ms']} ms ({gar.get('hrv_status', '')})")
        if gar.get("training_readiness") is not None:
            g_bits.append(f"Training Readiness {gar['training_readiness']}")
        if gar.get("resting_hr_bpm") is not None:
            g_bits.append(f"FC riposo {gar['resting_hr_bpm']} bpm")
        if gar.get("stress_avg") is not None:
            g_bits.append(f"stress medio {gar['stress_avg']}")
        if gar.get("steps") is not None:
            g_bits.append(f"passi {gar['steps']}")
        if gar.get("distance_km") is not None:
            g_bits.append(f"distanza {gar['distance_km']} km")
        if gar.get("active_kcal") is not None:
            g_bits.append(f"calorie attive {gar['active_kcal']} kcal")
        if g_bits:
            lines.append("Garmin Enduro 3: " + ", ".join(g_bits))

    acts = ha.get("activities") or []
    if acts:
        act_names = [a.get("name", "") for a in acts if isinstance(a, dict) and a.get("name")]
        if act_names:
            lines.append(f"Attivita sportive svolte: {', '.join(act_names)}")

    return "\n".join(lines), cities


def _latest_archive_mtime(archive_dir):
    latest = 0.0
    if not archive_dir.exists():
        return latest
    for p in archive_dir.iterdir():
        if p.is_dir() and not p.name.startswith((".", "_")):
            for fn in ("analisi.json", "trascrizione.txt", "media_meta.json"):
                fp = p / fn
                if fp.exists():
                    try:
                        latest = max(latest, fp.stat().st_mtime)
                    except OSError:
                        pass
    jdir = archive_dir / JOURNAL_SUBDIR
    if jdir.exists():
        for fp in jdir.glob("*.json"):
            if not fp.name.startswith("."):
                try:
                    latest = max(latest, fp.stat().st_mtime)
                except OSError:
                    pass
    return latest


def build_rag_index(archive_dir=None, with_embeddings=False, ollama_host=None, embed_model="nomic-embed-text"):
    """Costruisce e salva l'indice RAG completo in <archive_dir>/_rag_index/index.json."""
    archive_dir = resolve_archive_dir(archive_dir)
    rag_dir = archive_dir / INDEX_SUBDIR
    rag_dir.mkdir(parents=True, exist_ok=True)

    docs = []
    note_count = 0
    journal_count = 0

    if archive_dir.exists():
        for folder in sorted(archive_dir.iterdir(), key=lambda p: p.name):
            if not folder.is_dir() or folder.name.startswith((".", "_")):
                continue

            analysis = None
            a_path = folder / "analisi.json"
            if a_path.exists():
                try:
                    analysis = json.loads(a_path.read_text(encoding="utf-8"))
                except Exception:
                    analysis = None

            mmeta = None
            m_path = folder / "media_meta.json"
            if m_path.exists():
                try:
                    mmeta = json.loads(m_path.read_text(encoding="utf-8"))
                except Exception:
                    mmeta = None

            transcript = ""
            t_path = folder / "trascrizione.txt"
            if t_path.exists():
                try:
                    transcript = t_path.read_text(encoding="utf-8", errors="replace").strip()
                except Exception:
                    transcript = ""

            if not analysis and not transcript:
                continue

            note_count += 1
            date_str = folder.name.split("_")[0] if re.match(r"^\d{4}-\d{2}-\d{2}", folder.name) else ""
            title = (analysis or {}).get("title") or (mmeta or {}).get("vision_title") or folder.name
            stype, sub_types = _detect_note_types(folder, analysis, mmeta)
            tags_str = " ".join(str(t) for t in ((analysis or {}).get("tags") or []))
            meta_keywords = f"{date_str} {format_date_italian(date_str)} {title} {tags_str}".strip()

            if analysis:
                summary_txt = _format_analysis_summary_doc(folder.name, date_str, title, analysis)
                docs.append({
                    "id": f"{folder.name}#summary",
                    "source_id": folder.name,
                    "source_type": stype,
                    "sub_types": sub_types,
                    "date": date_str,
                    "title": title,
                    "keywords": meta_keywords,
                    "text": summary_txt,
                })

            if transcript:
                for idx, ch in enumerate(_chunk_text(transcript, chunk_size=1100, overlap=200)):
                    docs.append({
                        "id": f"{folder.name}#tr_{idx}",
                        "source_id": folder.name,
                        "source_type": stype,
                        "sub_types": sub_types,
                        "date": date_str,
                        "title": title,
                        "keywords": meta_keywords,
                        "text": f"[{date_str} | {title}]\n{ch}",
                    })

        jdir = archive_dir / JOURNAL_SUBDIR
        if jdir.exists():
            for jf in sorted(jdir.glob("*.json")):
                if jf.name.startswith("."):
                    continue
                try:
                    jdata = json.loads(jf.read_text(encoding="utf-8"))
                except Exception:
                    continue
                journal_count += 1
                d_str = jdata.get("date") or jf.stem
                j_text, cities = _format_journal_doc(jdata)
                city_kw = " ".join(cities)
                lw_cities = " ".join(w.get("city", "") for w in (jdata.get("location_weather") or []))
                docs.append({
                    "id": f"diario#{d_str}",
                    "source_id": f"_diario_giornaliero/{jf.name}",
                    "source_type": "daily_journal",
                    "sub_types": ["daily_journal"],
                    "date": d_str,
                    "title": f"Diario Giornaliero {format_date_italian(d_str)}",
                    "keywords": f"{d_str} {format_date_italian(d_str)} diario giornata {city_kw} {lw_cities}".strip(),
                    "text": j_text,
                })

    # Calcola statistiche BM25 pre-calcolate per velocizzare le query su Tiny/Mac
    doc_freqs = Counter()
    total_len = 0
    for d in docs:
        toks = tokenize_it(d["text"])
        kw_toks = tokenize_it(d.get("keywords", ""))
        d["_len"] = len(toks) + len(kw_toks)
        total_len += d["_len"]
        for t in set(toks) | set(kw_toks):
            doc_freqs[t] += 1

    index_payload = {
        "version": 1,
        "built_at": datetime.now().isoformat(timespec="seconds"),
        "latest_source_mtime": _latest_archive_mtime(archive_dir),
        "archive_dir": str(archive_dir),
        "note_count": note_count,
        "journal_count": journal_count,
        "doc_count": len(docs),
        "avg_doc_len": (total_len / len(docs)) if docs else 1.0,
        "doc_freqs": dict(doc_freqs),
        "docs": docs,
    }

    idx_path = rag_dir / INDEX_FILENAME
    tmp_path = idx_path.with_name(f".{INDEX_FILENAME}.tmp.{os.getpid()}")
    tmp_path.write_text(json.dumps(index_payload, ensure_ascii=False), encoding="utf-8")
    tmp_path.replace(idx_path)

    emb_saved = False
    if with_embeddings and HAS_NUMPY and ollama_host and docs:
        emb_saved = _build_embeddings_file(rag_dir, docs, normalize_ollama_host(ollama_host), embed_model)

    return {
        "index_path": str(idx_path),
        "note_count": note_count,
        "journal_count": journal_count,
        "doc_count": len(docs),
        "embeddings": emb_saved,
    }


def _fetch_ollama_embedding(host, model, text, timeout=15):
    for endpoint, key in (("/api/embed", "input"), ("/api/embeddings", "prompt")):
        try:
            req = urllib.request.Request(
                f"{host}{endpoint}",
                data=json.dumps({"model": model, key: text}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            if "embeddings" in raw and raw["embeddings"]:
                return raw["embeddings"][0]
            if "embedding" in raw and raw["embedding"]:
                return raw["embedding"]
        except Exception:
            continue
    return None


def _build_embeddings_file(rag_dir, docs, host, embed_model):
    vecs = []
    ids = []
    for d in docs:
        v = _fetch_ollama_embedding(host, embed_model, d["text"][:2000])
        if not v:
            return False
        vecs.append(v)
        ids.append(d["id"])
    arr = np.array(vecs, dtype=np.float32)
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    arr = arr / norms
    np.savez_compressed(
        rag_dir / EMBEDDINGS_FILENAME,
        ids=np.array(ids),
        vectors=arr,
        model=np.array([embed_model]),
    )
    return True


def load_or_build_index(archive_dir=None, auto_rebuild=True):
    """Carica l'indice RAG o lo ricostruisce se assente o non aggiornato."""
    archive_dir = resolve_archive_dir(archive_dir)
    idx_path = archive_dir / INDEX_SUBDIR / INDEX_FILENAME
    if idx_path.exists():
        try:
            data = json.loads(idx_path.read_text(encoding="utf-8"))
            if not auto_rebuild:
                return data
            cur_mtime = _latest_archive_mtime(archive_dir)
            if cur_mtime <= float(data.get("latest_source_mtime", 0.0)) + 0.01:
                return data
        except Exception:
            pass
    build_rag_index(archive_dir=archive_dir)
    if idx_path.exists():
        return json.loads(idx_path.read_text(encoding="utf-8"))
    return {"doc_count": 0, "note_count": 0, "journal_count": 0, "avg_doc_len": 1.0, "doc_freqs": {}, "docs": []}


def _bm25_score_docs(index_data, query_tokens, filtered_indices):
    docs = index_data.get("docs") or []
    N = max(1, len(docs))
    avgdl = max(1.0, float(index_data.get("avg_doc_len", 1.0)))
    df_map = index_data.get("doc_freqs") or {}
    k1 = 1.5
    b = 0.75
    delta = 0.5  # BM25+

    q_unique = list(dict.fromkeys(query_tokens))
    scores = {}

    for idx in filtered_indices:
        d = docs[idx]
        d_toks = tokenize_it(d.get("text", ""), include_synonyms=False)
        kw_toks = tokenize_it(d.get("keywords", ""), include_synonyms=False)
        tf_body = Counter(d_toks)
        tf_kw = Counter(kw_toks)
        dl = max(1, d.get("_len") or (len(d_toks) + len(kw_toks)))

        sc = 0.0
        matched_q = 0
        for qt in q_unique:
            tf = tf_body.get(qt, 0) + (2.2 * tf_kw.get(qt, 0))
            if tf <= 0:
                continue
            matched_q += 1
            df = int(df_map.get(qt, 1))
            idf = math.log(1.0 + (N - df + 0.5) / (df + 0.5))
            num = tf * (k1 + 1.0)
            den = tf + k1 * (1.0 - b + b * (dl / avgdl))
            sc += idf * ((num / den) + delta)

        if matched_q > 0:
            # Bonus copertura termini query e fonti di sintesi
            coverage = matched_q / max(1, len(q_unique))
            sc *= (1.0 + 0.45 * coverage)
            if str(d.get("id", "")).endswith("#summary") or d.get("source_type") == "daily_journal":
                sc *= 1.12
            scores[idx] = sc
    return scores


def _make_snippet(text, query_tokens, max_len=420):
    txt = (text or "").strip()
    if len(txt) <= max_len:
        return txt
    norm = normalize_text(txt)
    best_pos = 0
    for qt in query_tokens:
        if len(qt) < 3:
            continue
        p = norm.find(qt)
        if p != -1:
            best_pos = max(0, p - 120)
            break
    end = min(len(txt), best_pos + max_len)
    snip = txt[best_pos:end].strip()
    if best_pos > 0:
        snip = "..." + snip
    if end < len(txt):
        snip = snip + "..."
    return snip


def search_rag(
    archive_dir=None,
    query="",
    top_k=8,
    source_filter=None,
    date_from=None,
    date_to=None,
    ollama_host=None,
    auto_rebuild=True,
):
    """Ricerca ibrida BM25+ (+ eventuale semantic RRF se embeddings presenti)."""
    archive_dir = resolve_archive_dir(archive_dir)
    idx_data = load_or_build_index(archive_dir=archive_dir, auto_rebuild=auto_rebuild)
    docs = idx_data.get("docs") or []
    if not docs:
        return []

    sf = (source_filter or "").strip().lower()
    if sf in ("", "tutto", "all"):
        sf = ""

    filtered_indices = []
    for i, d in enumerate(docs):
        if sf:
            subs = [s.lower() for s in (d.get("sub_types") or [d.get("source_type", "")])]
            if sf not in subs and sf != str(d.get("source_type", "")).lower():
                continue
        d_date = d.get("date") or ""
        if date_from and d_date and d_date < str(date_from):
            continue
        if date_to and d_date and d_date > str(date_to):
            continue
        filtered_indices.append(i)

    q_tokens = tokenize_it(query, include_synonyms=True)
    if not q_tokens:
        # Query vuota con solo filtri: restituisci i documenti piu' recenti
        recent = sorted(filtered_indices, key=lambda i: docs[i].get("date", ""), reverse=True)[:top_k]
        return [
            {
                "score": 1.0,
                "date": docs[i].get("date", ""),
                "source_type": docs[i].get("source_type", ""),
                "sub_types": docs[i].get("sub_types", []),
                "title": docs[i].get("title", ""),
                "source_id": docs[i].get("source_id", ""),
                "snippet": _make_snippet(docs[i].get("text", ""), []),
                "full_chunk": docs[i].get("text", ""),
            }
            for i in recent
        ]

    bm25_scores = _bm25_score_docs(idx_data, q_tokens, filtered_indices)
    bm25_ranked = sorted(bm25_scores.items(), key=lambda kv: kv[1], reverse=True)

    # Livello 2 opzionale: semantico RRF se embeddings.npz presente
    emb_path = archive_dir / INDEX_SUBDIR / EMBEDDINGS_FILENAME
    final_scores = dict(bm25_scores)
    if emb_path.exists() and HAS_NUMPY and ollama_host:
        try:
            npz = np.load(emb_path, allow_pickle=False)
            emodel = str(npz["model"][0]) if "model" in npz else "nomic-embed-text"
            qvec = _fetch_ollama_embedding(normalize_ollama_host(ollama_host), emodel, query, timeout=6)
            if qvec:
                qv = np.array(qvec, dtype=np.float32)
                qn = np.linalg.norm(qv)
                if qn > 0:
                    qv = qv / qn
                vecs = npz["vectors"]
                sims = vecs @ qv
                id_to_idx = {d["id"]: i for i, d in enumerate(docs)}
                sem_pairs = []
                for pos_e, did in enumerate(npz["ids"]):
                    di = id_to_idx.get(str(did))
                    if di is not None and di in filtered_indices:
                        sem_pairs.append((di, float(sims[pos_e])))
                sem_pairs.sort(key=lambda kv: kv[1], reverse=True)
                rrf = {}
                for rank, (di, _) in enumerate(bm25_ranked[:40]):
                    rrf[di] = rrf.get(di, 0.0) + 1.0 / (60.0 + rank + 1.0)
                for rank, (di, _) in enumerate(sem_pairs[:40]):
                    rrf[di] = rrf.get(di, 0.0) + 1.0 / (60.0 + rank + 1.0)
                final_scores = rrf
        except Exception:
            pass

    ranked = sorted(final_scores.items(), key=lambda kv: kv[1], reverse=True)[:top_k]
    hits = []
    for idx, sc in ranked:
        d = docs[idx]
        hits.append({
            "score": round(float(sc), 3),
            "date": d.get("date", ""),
            "source_type": d.get("source_type", ""),
            "sub_types": d.get("sub_types", []),
            "title": d.get("title", ""),
            "source_id": d.get("source_id", ""),
            "snippet": _make_snippet(d.get("text", ""), q_tokens),
            "full_chunk": d.get("text", ""),
        })
    return hits


def check_ollama_models(host, timeout=1.5):
    host = normalize_ollama_host(host)
    if not host:
        return False, []
    try:
        req = urllib.request.Request(f"{host}/api/tags", method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return True, [m.get("name") for m in data.get("models", []) if m.get("name")]
    except Exception:
        return False, []


def probe_ollama_hosts(candidates=None, timeout=1.5):
    """Testa rapidamente gli host Ollama noti in LAN e restituisce quelli attivi."""
    raw_list = candidates or DEFAULT_OLLAMA_CANDIDATES
    seen = set()
    active = []
    for raw in raw_list:
        h = normalize_ollama_host(raw)
        if not h or h in seen:
            continue
        seen.add(h)
        ok, models = check_ollama_models(h, timeout=timeout)
        if ok:
            active.append({"host": h, "models": models})
    return active


def pick_chat_model(preferred, available_models):
    if not available_models:
        return preferred
    if preferred and preferred in available_models:
        return preferred
    for cand in CHAT_MODEL_PREFERENCE:
        if cand in available_models:
            return cand
    return available_models[0]


RAG_SYSTEM_PROMPT = """Sei SegretarIA, l'assistente personale di Luca.
Rispondi in italiano chiaro, diretto e utile basandoti ESCLUSIVAMENTE sugli estratti forniti dal suo archivio personale (trascrizioni audio, foto OCR, PDF, cantina vini, prezzi scaffale e diario giornaliero).
REGOLE TASSATIVE:
1. Cita sempre la data e la fonte tra parentesi quadre nel testo, ad esempio `[2026-12-18 — Cantina / Barolo]` oppure `[2026-12-06 — Diario Giornaliero]`.
2. Non inventare, dedurre o completare numeri, prezzi, orari o fatti assenti dagli estratti.
3. Se gli estratti non contengono l'informazione richiesta, dichiaralo apertamente senza fare ipotesi."""


def ask_rag(
    archive_dir=None,
    query="",
    ollama_host=None,
    model=None,
    history=None,
    top_k=5,
    source_filter=None,
    date_from=None,
    date_to=None,
    keep_alive="2m",
    timeout=180,
    allow_auto_probe=True,
):
    """Esegue ricerca RAG + sintesi conversazionale su Ollama (con fallback search_only se offline)."""
    archive_dir = resolve_archive_dir(archive_dir)
    hits = search_rag(
        archive_dir=archive_dir,
        query=query,
        top_k=top_k,
        source_filter=source_filter,
        date_from=date_from,
        date_to=date_to,
        ollama_host=ollama_host,
    )

    if not hits:
        return {
            "mode": "empty",
            "answer": "Non ho trovato alcun contenuto pertinente nell'archivio locale per questa ricerca.",
            "hits": [],
            "model_used": None,
            "host_used": None,
        }

    chosen_host = normalize_ollama_host(ollama_host) if ollama_host else ""
    avail_models = []
    if chosen_host:
        ok, avail_models = check_ollama_models(chosen_host, timeout=2.0)
        if not ok:
            chosen_host = ""

    if not chosen_host and allow_auto_probe:
        probed = probe_ollama_hosts(timeout=1.5)
        if probed:
            chosen_host = probed[0]["host"]
            avail_models = probed[0]["models"]

    if not chosen_host or not avail_models:
        lines = ["**Modalita Ricerca Locale (nessun server Ollama raggiungibile in questo momento — es. Dell spento):**\n"]
        for i, h in enumerate(hits, 1):
            lines.append(f"{i}. **[{h['date'] or 'N/D'} — {h['title']}]** *(tipo: `{h['source_type']}`, score: {h['score']})*\n   {h['snippet']}")
        return {
            "mode": "search_only",
            "answer": "\n".join(lines),
            "hits": hits,
            "model_used": None,
            "host_used": None,
        }

    chosen_model = pick_chat_model(model, avail_models)
    ctx_blocks = []
    for i, h in enumerate(hits, 1):
        ctx_blocks.append(
            f"[FONTE {i} | Data: {h['date'] or 'N/D'} | Tipo: {h['source_type']} | Titolo: {h['title']} | Cartella: {h['source_id']}]\n"
            f"{h['full_chunk']}"
        )

    messages = [{"role": "system", "content": RAG_SYSTEM_PROMPT}]
    for msg in (history or [])[-4:]:
        role = msg.get("role")
        content = msg.get("content", "")
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content})

    messages.append({
        "role": "user",
        "content": (
            f"DOMANDA DI LUCA:\n{query}\n\n"
            f"ESTRATTI RECUPERATI DALL'ARCHIVIO:\n\n" + "\n\n---\n\n".join(ctx_blocks)
        ),
    })

    payload = {
        "model": chosen_model,
        "messages": messages,
        "stream": False,
        "keep_alive": 0 if str(keep_alive) == "0" else keep_alive,
        "think": False,
        "options": {"temperature": 0.15, "num_ctx": 8192},
    }

    try:
        req = urllib.request.Request(
            f"{chosen_host}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        if err.code == 400:
            payload.pop("think", None)
            req = urllib.request.Request(
                f"{chosen_host}/api/chat",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
        else:
            raise

    ans = (raw.get("message") or {}).get("content", "").strip()
    return {
        "mode": "llm",
        "answer": ans or "Risposta vuota ricevuta da Ollama.",
        "hits": hits,
        "model_used": chosen_model,
        "host_used": chosen_host,
    }


def main():
    parser = argparse.ArgumentParser(description="SegretarIA Ep. 10 - Motore RAG 'Chat col Passato'")
    parser.add_argument("--archive-dir", default="", help="Percorso SegretarIA - Archivio")
    parser.add_argument("--build-index", action="store_true", help="Ricostruisce l'indice RAG locale")
    parser.add_argument("--with-embeddings", action="store_true", help="Genera anche embeddings vettoriali via Ollama")
    parser.add_argument("--embed-model", default="nomic-embed-text", help="Modello embeddings Ollama")
    parser.add_argument("--query", default="", help="Ricerca locale istantanea BM25+ senza chiamare LLM")
    parser.add_argument("--ask", default="", help="Domanda RAG completa (ricerca + sintesi Ollama se online)")
    parser.add_argument("--source", default="", help="Filtro opzionale fonte (audio, image, pdf, text_link, daily_journal, wine, price)")
    parser.add_argument("--host", default="", help="Endpoint Ollama esplicito (es. http://192.168.188.21:11434)")
    parser.add_argument("--model", default="", help="Modello chat Ollama esplicito")
    parser.add_argument("--top-k", type=int, default=8, help="Numero massimo di fonti recuperate")
    parser.add_argument("--check", action="store_true", help="Verifica stato indice RAG ed endpoint Ollama attivi")
    args = parser.parse_args()

    arch = resolve_archive_dir(args.archive_dir or None)

    if args.check:
        idx_path = arch / INDEX_SUBDIR / INDEX_FILENAME
        print(f"[*] Archivio: {arch}")
        if idx_path.exists():
            data = json.loads(idx_path.read_text(encoding="utf-8"))
            print(f"[*] Indice RAG: PRESENTE ({data.get('doc_count', 0)} chunk da {data.get('note_count', 0)} note + {data.get('journal_count', 0)} diari, aggiornato {data.get('built_at')})")
        else:
            print("[*] Indice RAG: non ancora costruito")
        probed = probe_ollama_hosts([args.host] if args.host else None)
        print(f"[*] Endpoint Ollama online: {probed if probed else 'nessuno (modalita ricerca locale sempre attiva)'}")
        return

    if args.build_index:
        rep = build_rag_index(
            archive_dir=arch,
            with_embeddings=args.with_embeddings,
            ollama_host=args.host or None,
            embed_model=args.embed_model,
        )
        print(
            f"[+] Indice RAG costruito in {rep['index_path']}: "
            f"{rep['doc_count']} chunk ({rep['note_count']} note + {rep['journal_count']} diari, embeddings={rep['embeddings']})."
        )

    if args.query:
        hits = search_rag(
            archive_dir=arch,
            query=args.query,
            top_k=args.top_k,
            source_filter=args.source or None,
            ollama_host=args.host or None,
        )
        print(f"[*] Risultati per '{args.query}': {len(hits)}")
        for i, h in enumerate(hits, 1):
            print(f"  {i}. [{h['score']}] {h['date']} | {h['source_type']} | {h['title']} ({h['source_id']})")
            print(f"     {h['snippet'][:220]}")

    if args.ask:
        res = ask_rag(
            archive_dir=arch,
            query=args.ask,
            ollama_host=args.host or None,
            model=args.model or None,
            top_k=args.top_k,
            source_filter=args.source or None,
        )
        print(f"[*] Modalita risposta: {res['mode']} (host={res['host_used']}, model={res['model_used']})")
        print("\n" + res["answer"])


if __name__ == "__main__":
    main()
