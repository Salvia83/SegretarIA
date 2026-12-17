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
from datetime import datetime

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
        meta_cols[1].info("In attesa di elaborazione Ollama")

    if data:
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
            st.text_area("Trascrizione grezza", entry["transcript"], height=350)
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

    # 9. NOTE E TRASCRIZIONE COMPLETA
    with st.expander("📄 Trascrizione Integrale & Markdown"):
        t1, t2 = st.tabs(["Trascrizione (.txt)", "Verbale Markdown (.md)"])
        with t1:
            st.text(entry["transcript"] or "Non disponibile")
        with t2:
            if entry["md_path"]:
                st.markdown(entry["md_path"].read_text(encoding="utf-8", errors="replace"))
            else:
                st.caption("File appunto.md non presente.")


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
    """Tab 3: Lista della Spesa + Trigger Geografici + Sincronizzazione Home Assistant."""
    st.subheader("🏡 Lista Spesa & Geofence Home Assistant")

    ha_url_default = os.environ.get("HA_URL", "http://192.168.188.107:8123")
    if HAS_HA_SYNC:
        cfg = ha_sync.load_ha_config()
        ha_url_default = cfg.get("url") or ha_url_default

    col_sync1, col_sync2 = st.columns([2, 1])
    col_sync1.info(f"Endpoint Home Assistant configurato: `{ha_url_default}`")
    if col_sync2.button("🔄 Invia nuovi elementi a Home Assistant", use_container_width=True):
        if not HAS_HA_SYNC:
            st.error("Modulo segretaria_ha_sync.py non trovato accanto alla dashboard.")
        else:
            with st.spinner("Sincronizzazione con Home Assistant in corso..."):
                ok, report_msg = ha_sync.sync_archive(archive_dir)
                if ok:
                    st.success(report_msg)
                else:
                    st.error(report_msg)

    c1, c2 = st.columns(2)
    with c1:
        st.markdown("### 🛒 Tutti gli Acquisti Estratti")
        found_shop = False
        for e in entries:
            data = e["analysis"]
            if not data:
                continue
            for idx, s in enumerate(data.get("shopping_list", [])):
                found_shop = True
                item = s.get("item", "")
                qty = f" ({s['quantity']})" if s.get("quantity") else ""
                cat = f" `#{s['category']}`" if s.get("category") else ""
                iid = make_item_id(e["folder_name"], f"shop_{idx}", item)
                render_checkbox_item(archive_dir, state, iid, f"[{e['date']}] {item}{qty}{cat}", scope="ha")
        if not found_shop:
            st.caption("Nessun articolo in lista spesa.")

    with c2:
        st.markdown("### 📍 Tutti i Promemoria Geografici")
        found_geo = False
        for e in entries:
            data = e["analysis"]
            if not data:
                continue
            for idx, lt in enumerate(data.get("location_triggers", [])):
                found_geo = True
                task_txt = lt.get("task", "")
                loc = lt.get("location", "")
                cond = "Arrivo a" if lt.get("condition") == "arrive" else "Partenza da"
                iid = make_item_id(e["folder_name"], f"geo_{idx}", f"{loc}:{task_txt}")
                render_checkbox_item(archive_dir, state, iid, f"[{e['date']}] **{cond} `{loc}`:** {task_txt}", scope="ha")
        if not found_geo:
            st.caption("Nessun promemoria geografico.")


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

    tab_notes, tab_timeline, tab_ha, tab_sys = st.tabs([
        "📋 Schede & Note",
        "⏳ Scadenzario Globale",
        "🏡 Spesa & Home Assistant",
        "⚙️ Stato Sistema",
    ])

    with tab_notes:
        if not filtered:
            st.info("Nessuna registrazione corrisponde ai filtri attuali.")
        else:
            labels = [
                f"{'🧠' if e['has_analysis'] else '📝'} {e['date']} — {e['title']}"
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

    with tab_sys:
        st.subheader("⚙️ Diagnostica Locale")
        st.write(f"- **Cartella Archivio attiva:** `{archive_dir}`")
        st.write(f"- **Rendering Mappe Mermaid:** {'Attivo (`streamlit-mermaid`)' if HAS_MERMAID else 'Solo codice (installa `streamlit-mermaid`)'}")
        st.write(f"- **Modulo Bridge Home Assistant:** {'Presente (`segretaria_ha_sync.py`)' if HAS_HA_SYNC else 'Non trovato'}")
        st.write(f"- **File stato checkbox:** `{archive_dir / 'stato_completati.json'}`")


if __name__ == "__main__":
    main()
