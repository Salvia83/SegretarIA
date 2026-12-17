#!/usr/bin/env python3
"""
SegretarIA - Dashboard Web Definitiva (Episodio 8)
Web App Streamlit per consultare tutte le registrazioni archiviate, mappe mentali
Mermaid, promesse, scadenzario globale, cassaforte credenziali, player audio
e integrazione Home Assistant (Lista della Spesa + Promemoria Geografici).

Compatibile con Linux (Lenovo Tiny LXC 101), macOS e Windows.
Avvio:
    streamlit run scripts/segretaria_dashboard.py
"""

import os
import re
import json
import shutil
import hashlib
import tempfile
import subprocess
import urllib.parse
from pathlib import Path
from datetime import datetime, date, timedelta

import streamlit as st

try:
    import streamlit_mermaid as stmd
    HAS_MERMAID = True
except ImportError:
    HAS_MERMAID = False

try:
    import segretaria_ha_sync as ha_sync
    HAS_HA_SYNC = True
except ImportError:
    HAS_HA_SYNC = False

try:
    import segretaria_glossary as sg_glossary
    HAS_GLOSSARY = True
except ImportError:
    sg_glossary = None
    HAS_GLOSSARY = False

try:
    import segretaria_google_sync as gsync
    HAS_GOOGLE_SYNC = True
except ImportError:
    gsync = None
    HAS_GOOGLE_SYNC = False


AUDIO_EXTENSIONS = (".mp3", ".wav", ".ogg", ".opus", ".m4a", ".flac", ".aac", ".wma")
AUDIO_MIME_MAP = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
}
PRIORITY_ORDER = {"alta": 0, "media": 1, "bassa": 2}


def find_ffmpeg_binary():
    """Individua ffmpeg di sistema o fornito da imageio-ffmpeg."""
    sys_ff = shutil.which("ffmpeg")
    if sys_ff:
        return sys_ff
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def is_mp2_audio(audio_path):
    """Rileva file .mp3 codificati in MPEG Layer II (MP2, tipico dei registratori Jieli BR25)."""
    try:
        with open(audio_path, "rb") as f:
            header = f.read(4096)
    except OSError:
        return False

    if len(header) < 4:
        return False

    offset = 0
    if header[:3] == b"ID3" and len(header) >= 10:
        tag_size = (
            ((header[6] & 0x7F) << 21)
            | ((header[7] & 0x7F) << 14)
            | ((header[8] & 0x7F) << 7)
            | (header[9] & 0x7F)
        )
        offset = min(len(header), 10 + tag_size)

    for i in range(offset, len(header) - 1):
        b0, b1 = header[i], header[i + 1]
        if b0 == 0xFF and (b1 & 0xE0) == 0xE0:
            layer_bits = (b1 & 0x06) >> 1
            # 2 = Layer II (MP2), 1 = Layer III (MP3), 3 = Layer I
            return layer_bits == 2
    return False


def prepare_playable_audio(audio_path):
    """Converte al volo in MP3/WAV standard (con cache in /tmp) i file MP2/OGG non riproducibili dai browser."""
    audio_path = Path(audio_path)
    ext = audio_path.suffix.lower()
    needs_transcode = is_mp2_audio(audio_path) or ext in {".ogg", ".opus", ".wma"}

    if not needs_transcode:
        return audio_path, AUDIO_MIME_MAP.get(ext, "audio/mpeg"), None

    ffmpeg_bin = find_ffmpeg_binary()
    if not ffmpeg_bin:
        return audio_path, AUDIO_MIME_MAP.get(ext, "audio/mpeg"), (
            "Audio codificato in MP2/OGG non supportato dal browser: installa `ffmpeg` per abilitare la conversione automatica."
        )

    try:
        st_stat = audio_path.stat()
        key_raw = f"{audio_path.resolve()}|{st_stat.st_size}|{st_stat.st_mtime_ns}".encode("utf-8")
    except OSError:
        key_raw = str(audio_path).encode("utf-8")
    cache_key = hashlib.sha1(key_raw).hexdigest()[:16]
    cache_dir = Path(tempfile.gettempdir()) / "segretaria_audio_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)

    mp3_cache = cache_dir / f"{cache_key}.mp3"
    if mp3_cache.exists() and mp3_cache.stat().st_size > 0:
        return mp3_cache, "audio/mpeg", None

    wav_cache = cache_dir / f"{cache_key}.wav"
    if wav_cache.exists() and wav_cache.stat().st_size > 0:
        return wav_cache, "audio/wav", None

    tmp_mp3 = cache_dir / f".tmp_{cache_key}.mp3"
    try:
        subprocess.run(
            [ffmpeg_bin, "-y", "-nostdin", "-v", "error", "-i", str(audio_path), "-c:a", "libmp3lame", "-b:a", "128k", str(tmp_mp3)],
            check=True,
            timeout=120,
        )
        if tmp_mp3.exists() and tmp_mp3.stat().st_size > 0:
            tmp_mp3.replace(mp3_cache)
            return mp3_cache, "audio/mpeg", None
    except Exception:
        tmp_mp3.unlink(missing_ok=True)

    tmp_wav = cache_dir / f".tmp_{cache_key}.wav"
    try:
        subprocess.run(
            [ffmpeg_bin, "-y", "-nostdin", "-v", "error", "-i", str(audio_path), "-c:a", "pcm_s16le", str(tmp_wav)],
            check=True,
            timeout=120,
        )
        if tmp_wav.exists() and tmp_wav.stat().st_size > 0:
            tmp_wav.replace(wav_cache)
            return wav_cache, "audio/wav", None
    except Exception as exc:
        tmp_wav.unlink(missing_ok=True)
        return audio_path, AUDIO_MIME_MAP.get(ext, "audio/mpeg"), f"Conversione audio fallita: {exc}"

    return audio_path, AUDIO_MIME_MAP.get(ext, "audio/mpeg"), None


def resolve_archive_dir():
    """Individua automaticamente la cartella SegretarIA - Archivio su Linux, Mac o Windows."""
    env_dir = os.environ.get("SEGRETARIA_ARCHIVE_DIR")
    candidates = []
    if env_dir:
        candidates.append(Path(env_dir))

    candidates.extend([
        Path("/root/SegretarIA - Archivio"),
        Path("/root/SegretarIA/2_Archivio"),
        Path.home() / "SyncThing/SegretarIA - Archivio",
        Path.home() / "Syncthing/SegretarIA - Archivio",
        Path("E:/Syncthing/SegretarIA - Archivio"),
        Path("D:/Syncthing/SegretarIA - Archivio"),
        Path("C:/Syncthing/SegretarIA - Archivio"),
        Path("./2_Archivio"),
        Path(__file__).resolve().parent.parent / "2_Archivio",
    ])

    for p in candidates:
        if p.exists() and p.is_dir():
            has_data = any(c.is_dir() and not c.name.startswith(".") for c in p.iterdir())
            if has_data:
                return p
    for p in candidates:
        if p.exists() and p.is_dir():
            return p
    return None


def make_item_id(folder_name, kind, text):
    """Genera un ID stabile e corto per salvare lo stato delle checkbox."""
    raw = f"{folder_name}|{kind}|{text}".encode("utf-8", errors="ignore")
    return hashlib.sha1(raw).hexdigest()[:14]


def load_completion_state(archive_dir):
    """Carica lo stato delle spunte da stato_completati.json (sincronizzabile via Syncthing)."""
    state_file = archive_dir / "stato_completati.json"
    if not state_file.exists():
        return {}
    try:
        return json.loads(state_file.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_completion_state(archive_dir, state):
    """Salva su disco lo stato delle checkbox."""
    state_file = archive_dir / "stato_completati.json"
    state_file.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def parse_talk_stats(transcript_text):
    """Estrae le statistiche di parlato (% Talk Time) dall'intestazione di trascrizione.txt."""
    stats = []
    pattern = re.compile(r"•\s+(.+?)\s*:\s*([0-9:]+)\s*\(\s*([0-9.]+)%\)")
    for line in transcript_text.splitlines()[:40]:
        m = pattern.search(line)
        if m:
            stats.append({
                "speaker": m.group(1).strip(),
                "duration": m.group(2).strip(),
                "percent": float(m.group(3)),
            })
    return stats


def clean_mermaid_code(code):
    """Rimuove eventuali recinzioni markdown ```mermaid superflue."""
    text = (code or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def load_archive_entries(archive_dir):
    """Scansiona tutte le cartelle di registrazione nell'archivio."""
    entries = []
    if not archive_dir or not archive_dir.exists():
        return entries

    for folder in sorted(archive_dir.iterdir(), key=lambda p: p.name, reverse=True):
        if not folder.is_dir() or folder.name.startswith("."):
            continue

        analysis_path = folder / "analisi.json"
        md_path = folder / "appunto.md"
        txt_path = folder / "trascrizione.txt"

        analysis = None
        if analysis_path.exists():
            try:
                analysis = json.loads(analysis_path.read_text(encoding="utf-8"))
            except Exception:
                analysis = None

        transcript = ""
        if txt_path.exists():
            try:
                transcript = txt_path.read_text(encoding="utf-8", errors="replace")
            except Exception:
                transcript = ""

        audio_file = None
        for f in folder.iterdir():
            if f.is_file() and f.suffix.lower() in AUDIO_EXTENSIONS:
                audio_file = f
                break

        if not analysis and not transcript and not audio_file:
            continue

        display_date = folder.name.split("_")[0] if "_" in folder.name else folder.name
        title = (analysis or {}).get("title") or folder.name

        entries.append({
            "folder_name": folder.name,
            "folder_path": folder,
            "date": display_date,
            "title": title,
            "analysis": analysis,
            "has_analysis": analysis is not None,
            "md_path": md_path if md_path.exists() else None,
            "transcript": transcript,
            "talk_stats": parse_talk_stats(transcript) if transcript else [],
            "audio_file": audio_file,
        })
    return entries


def render_checkbox_item(archive_dir, state, item_id, label, default=False, scope="main"):
    """Mostra una checkbox persistente salvando subito lo stato su disco."""
    checked = bool(state.get(item_id, default))
    wkey = f"chk_{scope}_{item_id}"
    new_val = st.checkbox(label, value=checked, key=wkey)
    if new_val != checked:
        state[item_id] = new_val
        save_completion_state(archive_dir, state)
        for k in list(st.session_state.keys()):
            if k != wkey and k.startswith("chk_") and k.endswith(f"_{item_id}"):
                del st.session_state[k]
        st.rerun()
    return new_val


def save_transcript_file(folder_path, new_text):
    """Salva atomicamente trascrizione.txt nella cartella della nota."""
    txt_path = Path(folder_path) / "trascrizione.txt"
    tmp_path = txt_path.with_name(f".{txt_path.name}.tmp.{os.getpid()}")
    tmp_path.write_text(new_text, encoding="utf-8")
    tmp_path.replace(txt_path)
    return txt_path


def requeue_note_locally(folder_path):
    """Rimuove analisi.json e appunto.md lasciando intatti trascrizione.txt e audio."""
    if HAS_GLOSSARY:
        return sg_glossary.requeue_for_ollama(folder_path)
    folder = Path(folder_path)
    removed = []
    for name in ("analisi.json", "appunto.md"):
        target = folder / name
        if target.exists() and target.is_file():
            target.unlink()
            removed.append(name)
    return removed


def render_transcript_editor(entry):
    """Editor rapido trascrizione con Trova/Sostituisci e pulsante Rimetti in coda Ollama."""
    folder = entry["folder_path"]
    fname = entry["folder_name"]
    txt_key = f"tr_edit_{fname}"
    if txt_key not in st.session_state:
        st.session_state[txt_key] = entry["transcript"] or ""

    st.caption(
        "Correggi un nome proprio o una frase storpiata da Whisper. "
        "Con **🔄 Salva e Rimetti in coda Ollama**, il Dell salta Whisper e rigenera `analisi.json` e `appunto.md` al prossimo avvio."
    )

    c_find, c_rep, c_ci, c_apply = st.columns([2, 2, 1.3, 1.5])
    find_str = c_find.text_input("Trova:", key=f"tr_find_{fname}", placeholder="es. Solartec")
    rep_str = c_rep.text_input("Sostituisci con:", key=f"tr_rep_{fname}", placeholder="es. SolarTech Italia")
    ignore_case = c_ci.checkbox("Ignora maiusc.", value=True, key=f"tr_ci_{fname}")
    c_apply.write("")
    if c_apply.button("✨ Applica nell'editor", key=f"tr_apply_{fname}", use_container_width=True):
        if not find_str.strip():
            st.warning("Inserisci la parola da cercare.")
        else:
            current_txt = st.session_state[txt_key]
            if HAS_GLOSSARY and ignore_case:
                new_txt, counts = sg_glossary.apply_replacements_to_text(current_txt, {find_str.strip(): rep_str})
                n_hits = sum(counts.values())
            else:
                flags = re.IGNORECASE if ignore_case else 0
                pattern = re.compile(rf"(?<!\w){re.escape(find_str.strip())}(?!\w)", flags=flags)
                new_txt, n_hits = pattern.subn(lambda _m: rep_str, current_txt)
            st.session_state[txt_key] = new_txt
            if n_hits > 0:
                st.success(f"Sostituite {n_hits} occorrenze nell'editor (ricordati di salvare!).")
            else:
                st.info("Nessuna occorrenza trovata.")

    edited_text = st.text_area(
        "Testo trascrizione (modificabile):",
        key=txt_key,
        height=320,
    )

    b_save, b_requeue = st.columns(2)
    if b_save.button("💾 Salva solo trascrizione", key=f"tr_save_{fname}", use_container_width=True):
        save_transcript_file(folder, edited_text)
        st.success("`trascrizione.txt` salvata su disco (Syncthing la sincronizza in pochi secondi).")

    if b_requeue.button("🔄 Salva e Rimetti in coda Ollama", key=f"tr_req_{fname}", type="primary", use_container_width=True):
        save_transcript_file(folder, edited_text)
        removed = requeue_note_locally(folder)
        if removed:
            st.success(f"Trascrizione salvata e rimossi `{', '.join(removed)}`. Al prossimo avvio il Dell rielaborerà solo Ollama!")
        else:
            st.info("Trascrizione salvata: la nota era già in coda per Ollama.")
        st.rerun()


def render_single_note(entry, archive_dir, state, amazon_domain):
    """Mostra la scheda dettagliata della singola registrazione."""
    data = entry["analysis"]
    st.subheader(f"📝 {entry['title']}")

    meta_cols = st.columns(4)
    meta_cols[0].metric("Data / Cartella", entry["date"])
    if data:
        meta_cols[1].metric("Categoria", data.get("context_type", "N/D"))
        meta_cols[2].metric("Tono", data.get("tone_and_mood", "Neutro"))
        meta_cols[3].metric("Partecipanti", str(len(data.get("attendees", []))))
    else:
        meta_cols[1].info("⏳ In coda per Ollama (al prossimo avvio del Dell)")

    if data:
        continuity = data.get("continuity") if isinstance(data.get("continuity"), dict) else None
        if continuity and continuity.get("previous_folder"):
            st.info(
                f"🔗 **Spezzone consecutivo collegato automaticamente a:** `{continuity['previous_folder']}` "
                f"*(stacco rilevato: {continuity.get('gap_seconds', 0)}s — contesto unito senza duplicare task)*"
            )
        attendees = data.get("attendees", [])
        tags = data.get("tags", [])
        if attendees:
            st.caption(f"**Partecipanti rilevati:** {', '.join(attendees)}")
        if tags:
            st.caption(f"**Tag:** {' '.join(tags)}")

    # Player audio + bilancio parlato
    if entry["audio_file"] or entry["talk_stats"]:
        with st.expander("🎧 Audio Originale & Bilancio del Parlato", expanded=False):
            if entry["audio_file"]:
                play_path, play_mime, audio_warn = prepare_playable_audio(entry["audio_file"])
                if audio_warn:
                    st.warning(audio_warn)
                st.audio(str(play_path), format=play_mime)
            if entry["talk_stats"]:
                for stat in entry["talk_stats"]:
                    st.write(f"**{stat['speaker']}** — {stat['duration']} ({stat['percent']:.1f}%)")
                    st.progress(min(max(stat["percent"] / 100.0, 0.0), 1.0))

    if not data:
        if entry["transcript"]:
            with st.expander("✏️ Trascrizione & Editor Rapido (In Coda Ollama)", expanded=True):
                render_transcript_editor(entry)
        return

    # 1. BOX PROMESSE AD ALTA PRIORITA'
    promises = data.get("promises", [])
    if promises:
        st.error("⚠️ **PROMESSE DI LUCA (Alta Priorità)** — Impegni assunti verso terzi")
        for idx, p in enumerate(promises):
            to_whom = p.get("to_whom", "Interlocutore")
            comm = p.get("commitment", "")
            dl = p.get("deadline") or "Nessuna scadenza"
            iid = make_item_id(entry["folder_name"], f"promise_{idx}", comm)
            render_checkbox_item(
                archive_dir,
                state,
                iid,
                f"**Verso {to_whom}:** {comm}  *(Scadenza: {dl})*",
                scope="note",
            )

    # 2. SINTESI E SEZIONI CONTESTUALI
    st.markdown("### 💡 Sintesi Esecutiva")
    st.write(data.get("executive_summary", ""))

    sections = data.get("context_sections", {})
    if sections:
        with st.expander("📑 Dettagli del Template Contestuale", expanded=True):
            for sec_name, sec_val in sections.items():
                if not sec_val or sec_name.lower() == "mindmap_mermaid":
                    continue
                st.markdown(f"**{sec_name.replace('_', ' ').title()}**")
                st.write(sec_val)

    # 3. MAPPA MENTALE MERMAID
    mindmap = clean_mermaid_code(data.get("mindmap_mermaid", ""))
    if mindmap:
        st.markdown("### 🧠 Mappa Mentale Concettuale")
        if HAS_MERMAID:
            try:
                stmd.st_mermaid(mindmap, height="380px")
            except Exception:
                st.code(mindmap, language="mermaid")
        else:
            st.info("Installa `streamlit-mermaid` per il grafico interattivo; codice Mermaid:")
            st.code(mindmap, language="mermaid")

    # 4. LISTE ATOMICHE (TASK, SPESA, GEOFENCE)
    col_a, col_b = st.columns(2)
    with col_a:
        st.markdown("### ✅ Cose da Fare (Task)")
        tasks = data.get("tasks", [])
        if not tasks:
            st.caption("Nessun task operativo estratto.")
        for idx, t in enumerate(tasks):
            tdesc = t.get("task", "")
            prio = t.get("priority", "media").upper()
            assignee = t.get("assignee", "Luca")
            due = f" *(Entro: {t['due_date']})*" if t.get("due_date") else ""
            iid = make_item_id(entry["folder_name"], f"task_{idx}", tdesc)
            render_checkbox_item(
                archive_dir,
                state,
                iid,
                f"`[{prio}]` **{tdesc}** — *{assignee}*{due}",
                scope="note",
            )

    with col_b:
        st.markdown("### 🛒 Lista della Spesa")
        shopping = data.get("shopping_list", [])
        if not shopping:
            st.caption("Nessun articolo da acquistare.")
        for idx, s in enumerate(shopping):
            item = s.get("item", "")
            qty = f" ({s['quantity']})" if s.get("quantity") else ""
            cat = f" `#{s['category']}`" if s.get("category") else ""
            iid = make_item_id(entry["folder_name"], f"shop_{idx}", item)
            render_checkbox_item(archive_dir, state, iid, f"{item}{qty}{cat}", scope="note")

        loc_triggers = data.get("location_triggers", [])
        if loc_triggers:
            st.markdown("### 📍 Promemoria Geografici (Home Assistant)")
            for idx, lt in enumerate(loc_triggers):
                task_txt = lt.get("task", "")
                loc = lt.get("location", "")
                cond = "All'arrivo a" if lt.get("condition") == "arrive" else "Alla partenza da"
                cat = lt.get("category", "micro")
                iid = make_item_id(entry["folder_name"], f"geo_{idx}", f"{loc}:{task_txt}")
                render_checkbox_item(
                    archive_dir,
                    state,
                    iid,
                    f"**{cond} `{loc}`** (`{cat}`): {task_txt}",
                    scope="note",
                )

    # 5. EVENTI CALENDARIO
    events = data.get("calendar_events", [])
    if events:
        st.markdown("### 📅 Eventi Rilevati per il Calendario")
        for ev in events:
            loc = f" @ {ev['location']}" if ev.get("location") else ""
            st.markdown(f"- **{ev.get('title', 'Evento')}** — `{ev.get('datetime_text', '')}`{loc}")
            if ev.get("description"):
                st.caption(f"  {ev['description']}")

    # 6. CASSAFORTE CREDENZIALI (OSCURATA DI DEFAULT)
    creds = data.get("credentials", [])
    if creds:
        st.markdown("### 🔐 Cassaforte Credenziali & Accessi")
        reveal = st.toggle("🔓 Mostra password / PIN in chiaro", value=False, key=f"rev_{entry['folder_name']}")
        for c in creds:
            svc = c.get("service_or_device", "Servizio")
            usr = c.get("username", "—")
            pwd = c.get("password_or_pin", "") if reveal else "••••••••••"
            notes = f" — *{c['notes']}*" if c.get("notes") else ""
            st.write(f"- **{svc}** | Utente/SSID: `{usr}` | Segreto: `{pwd}`{notes}")

    # 7. LINK RAPIDI AMAZON
    amz = data.get("amazon_links", [])
    if amz:
        st.markdown("### 📦 Riacquista su Amazon")
        for a in amz:
            q = a.get("search_query", "")
            if not q:
                continue
            enc_q = urllib.parse.quote_plus(q)
            reason = a.get("reason", "")
            st.write(f"**{q}**" + (f" — *{reason}*" if reason else ""))
            b1, b2 = st.columns(2)
            b1.link_button("🔍 Cerca nei Miei Ordini", f"https://www.{amazon_domain}/gp/your-account/order-history?search={enc_q}")
            b2.link_button("🛒 Cerca su Amazon", f"https://www.{amazon_domain}/s?k={enc_q}")

    # 8. PROMPT PER ANTIGRAVITY
    prompt_ag = (data.get("prompt_per_antigravity") or "").strip()
    if prompt_ag:
        st.markdown("### 🤖 Idea di Sviluppo (Prompt Pronto per Antigravity)")
        st.code(prompt_ag, language="text")

    # 9. NOTE, TRASCRIZIONE COMPLETA & EDITOR RIELABORAZIONE
    with st.expander("📄 Trascrizione Integrale, Markdown & Modifica Errori"):
        t1, t2, t3 = st.tabs(["Trascrizione (.txt)", "Verbale Markdown (.md)", "✏️ Modifica & Rielabora"])
        with t1:
            st.text(entry["transcript"] or "Non disponibile")
        with t2:
            if entry["md_path"]:
                st.markdown(entry["md_path"].read_text(encoding="utf-8", errors="replace"))
            else:
                st.caption("File appunto.md non presente.")
        with t3:
            if entry["transcript"]:
                render_transcript_editor(entry)
            else:
                st.caption("Nessun file `trascrizione.txt` disponibile in questa cartella.")


def render_global_timeline(entries, archive_dir, state):
    """Tab 2: Scadenzario unificato di tutte le Promesse, Task ed Eventi dell'archivio."""
    st.subheader("⏳ Scadenzario & Task Globali")
    f1, f2 = st.columns(2)
    show_filter = f1.radio("Mostra:", ["Solo da completare", "Tutti", "Solo completati"], horizontal=True)
    prio_filter = f2.multiselect("Priorità task:", ["alta", "media", "bassa"], default=["alta", "media", "bassa"])

    all_promises = []
    all_tasks = []
    all_events = []

    for e in entries:
        data = e["analysis"]
        if not data:
            continue
        fname = e["folder_name"]

        for idx, p in enumerate(data.get("promises", [])):
            comm = p.get("commitment", "")
            iid = make_item_id(fname, f"promise_{idx}", comm)
            done = bool(state.get(iid, False))
            all_promises.append({
                "id": iid,
                "done": done,
                "date": e["date"],
                "title": e["title"],
                "to_whom": p.get("to_whom", "Interlocutore"),
                "text": comm,
                "deadline": p.get("deadline") or "Nessuna scadenza",
            })

        for idx, t in enumerate(data.get("tasks", [])):
            tdesc = t.get("task", "")
            prio = t.get("priority", "media").lower()
            if prio not in prio_filter:
                continue
            iid = make_item_id(fname, f"task_{idx}", tdesc)
            done = bool(state.get(iid, False))
            all_tasks.append({
                "id": iid,
                "done": done,
                "date": e["date"],
                "title": e["title"],
                "prio": prio,
                "assignee": t.get("assignee", "Luca"),
                "due_date": t.get("due_date") or "",
                "text": tdesc,
            })

        for ev in data.get("calendar_events", []):
            all_events.append({
                "nota": e["date"],
                "titolo": ev.get("title", ""),
                "quando": ev.get("datetime_text", ""),
                "luogo": ev.get("location", ""),
            })

    def keep_item(done_flag):
        if show_filter == "Solo da completare":
            return not done_flag
        if show_filter == "Solo completati":
            return done_flag
        return True

    # Promesse
    vis_promises = [p for p in all_promises if keep_item(p["done"])]
    st.markdown(f"### ⚠️ Promesse di Luca ({len(vis_promises)})")
    if not vis_promises:
        st.caption("Nessuna promessa in questa vista.")
    for p in vis_promises:
        render_checkbox_item(
            archive_dir,
            state,
            p["id"],
            f"[{p['date']}] **Verso {p['to_whom']}:** {p['text']} *(Scadenza: {p['deadline']} — da: {p['title']})*",
            scope="timeline",
        )

    st.divider()

    # Task ordinati per priorita' e scadenza
    vis_tasks = [t for t in all_tasks if keep_item(t["done"])]
    vis_tasks.sort(key=lambda x: (PRIORITY_ORDER.get(x["prio"], 9), x["due_date"] or "9999", x["date"]))
    st.markdown(f"### ✅ Task Operativi ({len(vis_tasks)})")
    if not vis_tasks:
        st.caption("Nessun task in questa vista.")
    for t in vis_tasks:
        due_txt = f" | 📅 Entro: **{t['due_date']}**" if t["due_date"] else ""
        render_checkbox_item(
            archive_dir,
            state,
            t["id"],
            f"`[{t['prio'].upper()}]` **{t['text']}** — *{t['assignee']}*{due_txt} *(Nota {t['date']}: {t['title']})*",
            scope="timeline",
        )

    if all_events:
        st.divider()
        st.markdown(f"### 📅 Eventi Estratti ({len(all_events)})")
        st.dataframe(all_events, use_container_width=True, hide_index=True)


def render_ha_tab(entries, archive_dir, state):
    """Tab 3: Lista Spesa, Geofence, Task & Promesse verso Home Assistant con conferma manuale."""
    st.subheader("🏡 Home Assistant (Conferma Manuale Selettiva)")

    st.info(
        "ℹ️ **Controllo manuale attivo:** nessun elemento viene spedito alle liste To-Do di Home Assistant senza la tua spunta. "
        "Seleziona solo le voci utili per evitare di riempire il telefono di falsi positivi."
    )

    ha_url_default = os.environ.get("HA_URL", "http://192.168.188.107:8123")
    cfg = None
    if HAS_HA_SYNC:
        cfg = ha_sync.load_ha_config()
        ha_url_default = cfg.get("url") or ha_url_default

    col_sync1, col_sync2 = st.columns([2.2, 1])
    col_sync1.caption(f"Endpoint Home Assistant configurato: `{ha_url_default}`")
    if col_sync2.button("🔍 Verifica Connessione HA", use_container_width=True):
        if not HAS_HA_SYNC:
            st.error("Modulo `segretaria_ha_sync.py` non trovato accanto alla dashboard.")
        else:
            ok, msg = ha_sync.check_ha_connection(cfg)
            if ok:
                st.success(msg)
            else:
                st.error(msg)

    if not HAS_HA_SYNC:
        st.error("Modulo `segretaria_ha_sync.py` non trovato accanto alla dashboard.")
        return

    grouped = ha_sync.collect_archive_ha_items(archive_dir, cfg=cfg)
    ha_synced_ids = ha_sync.load_ha_sync_state(archive_dir)
    selected_to_send = []

    def render_ha_bucket(title_md, items_list, empty_msg):
        st.markdown(title_md)
        if not items_list:
            st.caption(empty_msg)
            return
        for idx, it in enumerate(items_list):
            already = it["id"] in ha_synced_ids
            badge = "✅ Già su HA" if already else "⏳ Da confermare"
            label = f"{badge} | **[{it['date']}]** {it['label']}"
            chk = st.checkbox(
                label,
                value=False,
                disabled=already,
                key=f"ha_sel_{it['bucket']}_{it['id']}_{idx}",
            )
            if chk and not already:
                selected_to_send.append(it)

    c1, c2 = st.columns(2)
    with c1:
        render_ha_bucket(
            f"### 🛒 Lista della Spesa ({len(grouped['shopping'])})",
            grouped["shopping"],
            "Nessun articolo in lista spesa.",
        )
        st.divider()
        render_ha_bucket(
            f"### ✅ Cose da Fare — Task ({len(grouped['tasks'])})",
            grouped["tasks"],
            "Nessun task operativo estratto.",
        )

    with c2:
        render_ha_bucket(
            f"### 📍 Promemoria Geografici ({len(grouped['geofence'])})",
            grouped["geofence"],
            "Nessun promemoria geografico.",
        )
        st.divider()
        render_ha_bucket(
            f"### ⚠️ Promesse di Luca ({len(grouped['promises'])})",
            grouped["promises"],
            "Nessuna promessa estratta.",
        )

    st.divider()
    if st.button(
        f"🏡 Invia {len(selected_to_send)} elementi selezionati a Home Assistant",
        type="primary",
        disabled=not selected_to_send,
        use_container_width=True,
    ):
        with st.spinner("Invio elementi selezionati a Home Assistant..."):
            ok, report_msg = ha_sync.send_selected_ha_items(archive_dir, selected_to_send, cfg=cfg)
            if ok:
                st.success(report_msg)
                st.rerun()
            else:
                st.error(report_msg)


def render_google_tab(archive_dir):
    """Tab 4: Invio con conferma manuale verso Google Calendar e Google Tasks (Ep. 9)."""
    st.subheader("📅 Google Calendar & Google Tasks (Con Conferma Manuale)")

    st.info(
        "ℹ️ **Perché Google Tasks insieme a Google Calendar (e non Google Keep)?** "
        "L'API ufficiale di Google Keep (`keep.googleapis.com`) è riservata agli account aziendali Google Workspace "
        "e non funziona sui normali `@gmail.com`. **Google Tasks** invece usa la stessa API ufficiale OAuth 2.0 gratuita "
        "di Google Calendar, con un unico login e sincronizzazione nativa sull'app Google Tasks e nel pannello laterale di Calendar."
    )

    if not HAS_GOOGLE_SYNC:
        st.error("Modulo `segretaria_google_sync.py` non trovato accanto alla dashboard.")
        return

    gst = gsync.get_google_status()
    s1, s2, s3, s4 = st.columns([1.2, 1.2, 1.2, 1.4])
    s1.metric("Librerie Google", "✅ OK" if gst["libs_installed"] else "❌ Mancanti")
    s2.metric("Client Secret", "✅ Presente" if gst["credentials_exists"] else "⚠️ Assente")
    s3.metric("Token OAuth", "✅ Presente" if gst["token_exists"] else "⚠️ Da autorizzare")
    with s4:
        st.write("")
        if st.button("🔍 Verifica Connessione Google", use_container_width=True):
            ok, msg = gsync.check_google_connection()
            if ok:
                st.success(msg)
            else:
                st.error(msg)

    if not gst["libs_installed"]:
        st.warning("Installa le librerie Google nel virtualenv: `pip install google-api-python-client google-auth-httplib2 google-auth-oauthlib`")
    elif not gst["credentials_exists"] or not gst["token_exists"]:
        st.caption(f"Percorso atteso credenziali: `{gst['credentials_path']}` | Token: `{gst['token_path']}`")

    events, tasks = gsync.collect_archive_google_items(archive_dir)
    gstate = gsync.load_google_sync_state(archive_dir)

    st.divider()
    st.markdown(f"### 📅 Eventi rilevati → Google Calendar ({len(events)})")
    if not events:
        st.caption("Nessun evento calendario estratto nell'archivio attuale.")
    else:
        selected_events = []
        for idx, ev in enumerate(events):
            iid = ev["item_id"]
            already_sent = iid in gstate["events"]
            badge = "✅ Già su Calendar" if already_sent else "⏳ Da confermare"
            with st.container(border=True):
                c_chk, c_meta = st.columns([0.12, 0.88])
                send_chk = c_chk.checkbox(
                    "Invia",
                    value=False,
                    disabled=already_sent,
                    key=f"gcal_chk_{iid}_{idx}",
                )
                c_meta.markdown(f"**{badge}** — Fonte: `{ev['note_date']}` ({ev['note_title']})")
                if ev["datetime_text"]:
                    c_meta.caption(f"Data letta da Ollama: `{ev['datetime_text']}`" + ("" if ev["parsed_ok"] else " ⚠️ *(data stimata: controlla prima di inviare)*"))

                f1, f2, f3, f4, f5 = st.columns([2.2, 1.1, 0.9, 0.8, 1.5])
                ed_title = f1.text_input("Titolo evento", value=ev["title"], key=f"gcal_t_{iid}_{idx}", disabled=already_sent)
                ed_date = f2.date_input("Data", value=ev["parsed_date"], key=f"gcal_d_{iid}_{idx}", disabled=already_sent)
                ed_time = f3.time_input("Ora inizio", value=ev["parsed_time"], key=f"gcal_tm_{iid}_{idx}", disabled=already_sent)
                ed_dur = f4.number_input("Minuti", min_value=15, max_value=480, value=60, step=15, key=f"gcal_dur_{iid}_{idx}", disabled=already_sent)
                ed_loc = f5.text_input("Luogo", value=ev["location"], key=f"gcal_loc_{iid}_{idx}", disabled=already_sent)

                if send_chk and not already_sent:
                    selected_events.append({
                        "item_id": iid,
                        "title": ed_title,
                        "start_dt": datetime.combine(ed_date, ed_time),
                        "duration_min": int(ed_dur),
                        "location": ed_loc,
                        "description": f"{ev['description']}\n\n[SegretarIA: {ev['note_date']} — {ev['note_title']}]".strip(),
                    })

        if st.button("📅 Invia eventi selezionati a Google Calendar", type="primary", disabled=not selected_events):
            ok_count = 0
            for item in selected_events:
                try:
                    sent, msg, _rec = gsync.send_calendar_event(
                        archive_dir,
                        item["item_id"],
                        item["title"],
                        item["start_dt"],
                        duration_min=item["duration_min"],
                        location=item["location"],
                        description=item["description"],
                    )
                    if sent:
                        ok_count += 1
                        st.success(msg)
                    else:
                        st.info(msg)
                except Exception as exc:
                    st.error(f"Errore su '{item['title']}': {exc}")
            if ok_count:
                st.rerun()

    st.divider()
    st.markdown(f"### ✅ Promesse & Task → Google Tasks ({len(tasks)})")
    if not tasks:
        st.caption("Nessuna promessa o task aperto trovato nell'archivio attuale.")
    else:
        selected_tasks = []
        for idx, tk in enumerate(tasks):
            iid = tk["item_id"]
            already_sent = iid in gstate["tasks"]
            status_lbl = "✅ Già su Tasks" if already_sent else "⏳ Da confermare"
            due_info = f" *(Scadenza: {tk['due_text']})*" if tk["due_text"] else ""
            label = f"{status_lbl} | `{tk['kind']}` **[{tk['note_date']}]** {tk['title']}{due_info}"
            chk = st.checkbox(label, value=False, disabled=already_sent, key=f"gtask_chk_{iid}_{idx}")
            if chk and not already_sent:
                selected_tasks.append(tk)

        if st.button("✅ Invia selezionati a Google Tasks", type="primary", disabled=not selected_tasks):
            ok_count = 0
            for tk in selected_tasks:
                try:
                    sent, msg, _rec = gsync.send_google_task(
                        archive_dir,
                        tk["item_id"],
                        tk["title"],
                        notes=tk["notes"],
                        due_date=tk["due_date"],
                    )
                    if sent:
                        ok_count += 1
                        st.success(msg)
                    else:
                        st.info(msg)
                except Exception as exc:
                    st.error(f"Errore su '{tk['title']}': {exc}")
            if ok_count:
                st.rerun()


def render_glossary_tab(archive_dir):
    """Tab 5: Gestione condivisa di glossario.json (Whisper + Ollama + Storico, Ep. 9)."""
    st.subheader("📖 Glossario Personalizzato (Whisper + Sostituzioni + Ollama)")

    if not HAS_GLOSSARY:
        st.error("Modulo `segretaria_glossary.py` non trovato accanto alla dashboard.")
        return

    gpath = sg_glossary.resolve_glossary_path(archive_dir=archive_dir)
    glossary = sg_glossary.load_glossary(archive_dir=archive_dir)

    st.info(
        f"📂 File condiviso via Syncthing: `{gpath}` ({'attivo' if gpath.exists() else 'verrà creato al primo salvataggio'}). "
        "Ogni modifica qui viene letta automaticamente dal Dell su **Whisper (`hotwords`)**, **post-trascrizione** e **Ollama**."
    )

    active_temp, expired_temp = sg_glossary.split_temporary_terms(glossary)

    with st.container(border=True):
        st.markdown(f"### ⏱️ Termini Temporanei / Eventi (es. Fiera) — {len(active_temp)} attivi")
        st.caption(
            "Ideale per fiere, cantieri o eventi di pochi giorni: i termini attivi vengono messi **in cima con priorità** negli "
            "`hotwords` di Whisper e nel prompt di Ollama, poi a scadenza superata vengono ignorati in automatico senza intasare il glossario fisso."
        )

        d_col1, d_col2 = st.columns([1.4, 1])
        dur_choice = d_col1.selectbox(
            "Validità / Scadenza:",
            ["3 giorni", "1 giorno (24h)", "7 giorni", "14 giorni", "Data personalizzata"],
            index=0,
            key="temp_glossary_dur",
        )
        days_map = {
            "1 giorno (24h)": 1,
            "3 giorni": 3,
            "7 giorni": 7,
            "14 giorni": 14,
        }
        if dur_choice == "Data personalizzata":
            exp_date = d_col2.date_input(
                "Valido fino al:",
                value=date.today() + timedelta(days=3),
                min_value=date.today(),
                key="temp_glossary_custom_date",
            )
        else:
            exp_date = date.today() + timedelta(days=days_map[dur_choice])
            d_col2.metric("Scade il", exp_date.strftime("%d/%m/%Y"))

        with st.form("add_temp_glossary_form", clear_on_submit=True):
            bulk_raw = st.text_area(
                "Incolla aziende, nomi o prodotti (uno per riga o separati da virgola):",
                height=100,
                placeholder="Azienda Alpha\nBeta Tech Srl\nGamma Systems",
            )
            ev_label = st.text_input("Etichetta evento (opzionale):", placeholder="es. Fiera 3 dicembre")
            if st.form_submit_button("⏱️ Aggiungi al Glossario Temporaneo", type="primary", use_container_width=True):
                parsed = sg_glossary.parse_bulk_terms_text(bulk_raw)
                if not parsed:
                    st.warning("Incolla almeno un termine o nome azienda.")
                else:
                    glossary, added_n = sg_glossary.add_temporary_terms(
                        glossary,
                        parsed,
                        expires_at=exp_date,
                        label=ev_label,
                    )
                    sg_glossary.save_glossary(glossary, archive_dir=archive_dir)
                    st.success(f"Aggiunti {added_n} termini temporanei fino al {exp_date.isoformat()}!")
                    st.rerun()

        if active_temp:
            for idx, item in enumerate(active_temp):
                lbl = f" `[{item['label']}]`" if item.get("label") else ""
                c_txt, c_btn = st.columns([0.88, 0.12])
                c_txt.write(f"• **{item['term']}**{lbl} — 📅 fino al `{item['expires_at']}`")
                if c_btn.button("🗑️", key=f"del_temp_{idx}_{item['term']}", help=f"Rimuovi {item['term']}"):
                    glossary["temporary_terms"] = [
                        e for e in glossary["temporary_terms"]
                        if e["term"].lower() != item["term"].lower()
                    ]
                    sg_glossary.save_glossary(glossary, archive_dir=archive_dir)
                    st.rerun()

        if active_temp or expired_temp:
            act_c1, act_c2 = st.columns(2)
            if expired_temp and act_c1.button(f"🧹 Rimuovi scaduti ({len(expired_temp)})", use_container_width=True):
                glossary, _ = sg_glossary.purge_expired_temporary_terms(glossary)
                sg_glossary.save_glossary(glossary, archive_dir=archive_dir)
                st.rerun()
            if active_temp and act_c2.button("🗑️ Svuota tutti i temporanei", use_container_width=True):
                glossary["temporary_terms"] = []
                sg_glossary.save_glossary(glossary, archive_dir=archive_dir)
                st.rerun()

    st.divider()
    col_terms, col_reps = st.columns(2)

    with col_terms:
        st.markdown(f"### 🏷️ Nomi Propri, Aziende & Termini ({len(glossary['terms'])})")
        with st.form("add_glossary_term_form", clear_on_submit=True):
            new_term = st.text_input("Nuovo termine esatto:", placeholder="es. SolarTech Italia")
            new_note = st.text_input("Nota opzionale per Ollama:", placeholder="es. Azienda partner fotovoltaico")
            if st.form_submit_button("➕ Aggiungi Termine", use_container_width=True):
                t_clean = new_term.strip()
                if not t_clean:
                    st.warning("Inserisci un termine valido.")
                else:
                    if not any(t.lower() == t_clean.lower() for t in glossary["terms"]):
                        glossary["terms"].append(t_clean)
                    if new_note.strip():
                        glossary["notes"][t_clean] = new_note.strip()
                    sg_glossary.save_glossary(glossary, archive_dir=archive_dir)
                    st.success(f"Aggiunto `{t_clean}` al glossario!")
                    st.rerun()

        if not glossary["terms"]:
            st.caption("Nessun termine inserito nel glossario.")
        else:
            for idx, term in enumerate(glossary["terms"]):
                note = glossary["notes"].get(term, "")
                c_lbl, c_del = st.columns([0.85, 0.15])
                c_lbl.write(f"• **{term}**" + (f" — *{note}*" if note else ""))
                if c_del.button("🗑️", key=f"del_term_{idx}_{term}", help=f"Rimuovi {term}"):
                    glossary["terms"] = [t for t in glossary["terms"] if t != term]
                    glossary["notes"].pop(term, None)
                    sg_glossary.save_glossary(glossary, archive_dir=archive_dir)
                    st.rerun()

    with col_reps:
        st.markdown(f"### 🔁 Sostituzioni Fisse `Sbagliato → Corretto` ({len(glossary['replacements'])})")
        with st.form("add_glossary_rep_form", clear_on_submit=True):
            r_wrong = st.text_input("Errore ricorrente di Whisper:", placeholder="es. Solartec")
            r_right = st.text_input("Forma corretta:", placeholder="es. SolarTech Italia")
            add_as_term = st.checkbox("Aggiungi anche la forma corretta ai termini Whisper/Ollama", value=True)
            if st.form_submit_button("🔁 Aggiungi Regola", use_container_width=True):
                w_clean = r_wrong.strip()
                c_clean = r_right.strip()
                if not w_clean or not c_clean:
                    st.warning("Compila sia la parola sbagliata che quella corretta.")
                elif w_clean.lower() == c_clean.lower():
                    st.warning("Le due parole coincidono.")
                else:
                    glossary["replacements"][w_clean] = c_clean
                    if add_as_term and not any(t.lower() == c_clean.lower() for t in glossary["terms"]):
                        glossary["terms"].append(c_clean)
                    sg_glossary.save_glossary(glossary, archive_dir=archive_dir)
                    st.success(f"Regola salvata: `{w_clean}` → `{c_clean}`")
                    st.rerun()

        if not glossary["replacements"]:
            st.caption("Nessuna regola di sostituzione configurata.")
        else:
            for idx, (w_key, c_val) in enumerate(sorted(glossary["replacements"].items(), key=lambda kv: kv[0].lower())):
                c_lbl, c_del = st.columns([0.85, 0.15])
                c_lbl.write(f"• `{w_key}` → **{c_val}**")
                if c_del.button("🗑️", key=f"del_rep_{idx}_{w_key}", help=f"Rimuovi regola {w_key}"):
                    glossary["replacements"].pop(w_key, None)
                    sg_glossary.save_glossary(glossary, archive_dir=archive_dir)
                    st.rerun()

    st.divider()
    st.markdown("### 🛠️ Applica le Sostituzioni Fisse allo Storico Esistente")
    requeue_modified = st.checkbox(
        "Rimetti automaticamente in coda Ollama (`rimuovi analisi.json e appunto.md`) le note modificate",
        value=True,
    )
    b_dry, b_apply = st.columns(2)
    if b_dry.button("🔎 Anteprima su tutto lo storico (Dry Run)", use_container_width=True):
        rep = sg_glossary.apply_glossary_to_archive(archive_dir, glossary["replacements"], dry_run=True, requeue=False)
        st.info(
            f"Anteprima su {rep['scanned_files']} trascrizioni: **{rep['modified_files']}** note verrebbero aggiornate "
            f"per un totale di **{rep['total_replacements']}** sostituzioni."
        )
        for d in rep["details"]:
            st.write(f"  - `{d['folder']}`: {d['changes']} occorrenze `{d['rules_matched']}`")

    if b_apply.button("🛠️ Applica Sostituzioni allo Storico", type="primary", use_container_width=True, disabled=not glossary["replacements"]):
        rep = sg_glossary.apply_glossary_to_archive(
            archive_dir,
            glossary["replacements"],
            dry_run=False,
            requeue=requeue_modified,
        )
        st.success(
            f"Aggiornate **{rep['modified_files']}** trascrizioni ({rep['total_replacements']} sostituzioni). "
            f"Rimesse in coda Ollama: **{rep['requeued_folders']}**."
        )
        if rep["modified_files"] > 0:
            st.rerun()


def main():
    st.set_page_config(
        page_title="SegretarIA - Secondo Cervello",
        page_icon="🧠",
        layout="wide",
        initial_sidebar_state="expanded",
    )

    st.title("🧠 SegretarIA — Dashboard del Secondo Cervello")

    detected_dir = resolve_archive_dir()
    with st.sidebar:
        st.header("📂 Archivio & Filtri")
        custom_path = st.text_input(
            "Percorso cartella Archivio:",
            value=str(detected_dir) if detected_dir else "",
            placeholder="/root/SegretarIA/2_Archivio",
        )
        archive_dir = Path(custom_path).expanduser() if custom_path else None
        amazon_domain = st.selectbox("Negozio Amazon:", ["amazon.fr", "amazon.it", "amazon.com"], index=0)

    if not archive_dir or not archive_dir.exists():
        st.error(
            "Cartella `SegretarIA - Archivio` non trovata. "
            "Inserisci il percorso corretto nella barra laterale (es. `~/SyncThing/SegretarIA - Archivio` o `/root/SegretarIA/2_Archivio`)."
        )
        st.stop()

    entries = load_archive_entries(archive_dir)
    state = load_completion_state(archive_dir)

    with st.sidebar:
        query = st.text_input("🔎 Cerca nelle note", placeholder="es. preventivo, casa, wifi...")
        all_cats = sorted({e["analysis"].get("context_type") for e in entries if e["analysis"] and e["analysis"].get("context_type")})
        cat_filter = st.multiselect("Filtra per categoria:", all_cats)

        all_tags = sorted({tag for e in entries if e["analysis"] for tag in e["analysis"].get("tags", [])})
        tag_filter = st.multiselect("Filtra per tag:", all_tags)

    filtered = []
    q_low = query.strip().lower()
    for e in entries:
        data = e["analysis"] or {}
        if cat_filter and data.get("context_type") not in cat_filter:
            continue
        if tag_filter and not any(t in data.get("tags", []) for t in tag_filter):
            continue
        if q_low:
            haystack = " ".join([
                e["folder_name"],
                e["title"],
                data.get("executive_summary", ""),
                " ".join(data.get("tags", [])),
                e["transcript"],
            ]).lower()
            if q_low not in haystack:
                continue
        filtered.append(e)

    analyzed_count = sum(1 for e in entries if e["has_analysis"])
    k1, k2, k3 = st.columns(3)
    k1.metric("Registrazioni Totali", len(entries))
    k2.metric("Analizzate con Ollama", f"{analyzed_count} / {len(entries)}")
    k3.metric("Note Filtrate", len(filtered))

    tab_notes, tab_timeline, tab_ha, tab_google, tab_glossary, tab_sys = st.tabs([
        "📋 Schede & Note",
        "⏳ Scadenzario Globale",
        "🏡 Spesa & Home Assistant",
        "📅 Google Calendar & Tasks",
        "📖 Glossario",
        "⚙️ Stato Sistema",
    ])

    with tab_notes:
        if not filtered:
            st.info("Nessuna registrazione corrisponde ai filtri attuali.")
        else:
            labels = [
                f"{'🧠' if e['has_analysis'] else '⏳'} {e['date']} — {e['title']}"
                for e in filtered
            ]
            selected_idx = st.selectbox(
                "Seleziona registrazione:",
                range(len(filtered)),
                format_func=lambda i: labels[i],
            )
            st.divider()
            render_single_note(filtered[selected_idx], archive_dir, state, amazon_domain)

    with tab_timeline:
        render_global_timeline(entries, archive_dir, state)

    with tab_ha:
        render_ha_tab(entries, archive_dir, state)

    with tab_google:
        render_google_tab(archive_dir)

    with tab_glossary:
        render_glossary_tab(archive_dir)

    with tab_sys:
        st.subheader("⚙️ Diagnostica Locale")
        st.write(f"- **Cartella Archivio attiva:** `{archive_dir}`")
        st.write(f"- **Rendering Mappe Mermaid:** {'Attivo (`streamlit-mermaid`)' if HAS_MERMAID else 'Solo codice (installa `streamlit-mermaid`)'}")
        st.write(f"- **Modulo Bridge Home Assistant:** {'Presente (`segretaria_ha_sync.py`)' if HAS_HA_SYNC else 'Non trovato'}")
        if HAS_GOOGLE_SYNC:
            gst = gsync.get_google_status()
            st.write(
                f"- **Modulo Google Calendar & Tasks:** Presente | Librerie: {'OK' if gst['libs_installed'] else 'Assenti'} | "
                f"Credentials: {'OK' if gst['credentials_exists'] else 'Assenti'} | Token: {'OK' if gst['token_exists'] else 'Assente'}"
            )
        else:
            st.write("- **Modulo Google Calendar & Tasks:** Non trovato (`segretaria_google_sync.py`)")
        if HAS_GLOSSARY:
            gl = sg_glossary.load_glossary(archive_dir=archive_dir)
            gp = sg_glossary.resolve_glossary_path(archive_dir=archive_dir)
            act_t, exp_t = sg_glossary.split_temporary_terms(gl)
            st.write(
                f"- **Glossario Personalizzato (`glossario.json`):** `{gp}` — "
                f"{len(act_t)} temporanei attivi ({len(exp_t)} scaduti), "
                f"{len(gl['terms'])} permanenti, {len(gl['replacements'])} sostituzioni"
            )
        else:
            st.write("- **Glossario Personalizzato:** Non trovato (`segretaria_glossary.py`)")
        st.write(f"- **File stato checkbox:** `{archive_dir / 'stato_completati.json'}`")


if __name__ == "__main__":
    main()
