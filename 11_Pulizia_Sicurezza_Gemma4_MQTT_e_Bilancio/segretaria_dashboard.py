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
import io
import csv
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

try:
    import segretaria_rag as srag
    HAS_RAG = True
except ImportError:
    srag = None
    HAS_RAG = False

try:
    import segretaria_daily_journal as sdj
    HAS_DAILY_JOURNAL = True
except ImportError:
    sdj = None
    HAS_DAILY_JOURNAL = False

try:
    import segretaria_cleanup_30gg as sclean
    HAS_CLEANUP = True
except ImportError:
    sclean = None
    HAS_CLEANUP = False

try:
    import segretaria_context_linker as sg_context
    HAS_CONTEXT_LINKER = True
except ImportError:
    sg_context = None
    HAS_CONTEXT_LINKER = False


try:
    from PIL import Image, ImageOps
    HAS_PIL = True
except ImportError:
    Image = None
    ImageOps = None
    HAS_PIL = False

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
    HAS_HEIF = True
except ImportError:
    pillow_heif = None
    HAS_HEIF = False


AUDIO_EXTENSIONS = (".mp3", ".wav", ".ogg", ".opus", ".m4a", ".flac", ".aac", ".wma")
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif")
PDF_EXTENSIONS = (".pdf",)
SOURCE_BADGE_MAP = {
    "audio": "🎙️",
    "image": "📸",
    "pdf": "📄",
    "text_link": "📝",
    "audio_photo_fused": "🔗",
    "wine": "🍷",
    "price": "🏷️",
}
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
            has_data = any(c.is_dir() and not c.name.startswith((".", "_")) for c in p.iterdir())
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
    """Scansiona tutte le cartelle di registrazione, foto, PDF e testi nell'archivio."""
    entries = []
    if not archive_dir or not archive_dir.exists():
        return entries

    for folder in sorted(archive_dir.iterdir(), key=lambda p: p.name, reverse=True):
        if not folder.is_dir() or folder.name.startswith((".", "_")):
            continue

        analysis_path = folder / "analisi.json"
        md_path = folder / "appunto.md"
        txt_path = folder / "trascrizione.txt"
        meta_path = folder / "media_meta.json"

        analysis = None
        if analysis_path.exists():
            try:
                analysis = json.loads(analysis_path.read_text(encoding="utf-8"))
            except Exception:
                analysis = None

        media_meta = None
        if meta_path.exists():
            try:
                media_meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                media_meta = None

        transcript = ""
        if txt_path.exists():
            try:
                transcript = txt_path.read_text(encoding="utf-8", errors="replace")
            except Exception:
                transcript = ""

        audio_file = None
        image_files = []
        pdf_files = []
        for f in sorted(folder.iterdir(), key=lambda p: p.name):
            if not f.is_file():
                continue
            low = f.suffix.lower()
            if low in AUDIO_EXTENSIONS and audio_file is None:
                audio_file = f
            elif low in IMAGE_EXTENSIONS:
                image_files.append(f)
            elif low in PDF_EXTENSIONS:
                pdf_files.append(f)

        if not analysis and not transcript and not audio_file and not image_files and not pdf_files:
            continue

        source_type = (analysis or {}).get("source_type") or (media_meta or {}).get("source_type") or ""
        if not source_type:
            if audio_file and image_files:
                source_type = "audio_photo_fused"
            elif pdf_files:
                source_type = "pdf"
            elif image_files:
                source_type = "image"
            elif (folder / "testo_originale.txt").exists():
                source_type = "text_link"
            else:
                source_type = "audio"

        wine_entry = (analysis or {}).get("wine_entry") or (analysis or {}).get("wine_tasting") or (media_meta or {}).get("wine_entry")
        price_entry = (analysis or {}).get("price_entry") or (analysis or {}).get("price_record") or (media_meta or {}).get("price_entry")

        badge = SOURCE_BADGE_MAP.get(source_type, "📝")
        if source_type == "image":
            if isinstance(wine_entry, dict) and any(str(v).strip() for v in wine_entry.values()):
                badge = "🍷"
            elif isinstance(price_entry, dict) and any(str(v).strip() for v in price_entry.values()):
                badge = "🏷️"

        display_date = folder.name.split("_")[0] if "_" in folder.name else folder.name
        title = (analysis or {}).get("title") or (media_meta or {}).get("vision_title") or folder.name

        entries.append({
            "folder_name": folder.name,
            "folder_path": folder,
            "date": display_date,
            "title": title,
            "analysis": analysis,
            "media_meta": media_meta,
            "has_analysis": analysis is not None,
            "md_path": md_path if md_path.exists() else None,
            "transcript": transcript,
            "talk_stats": parse_talk_stats(transcript) if transcript else [],
            "audio_file": audio_file,
            "image_files": image_files,
            "pdf_files": pdf_files,
            "source_type": source_type,
            "source_badge": badge,
            "wine_entry": wine_entry if isinstance(wine_entry, dict) and any(str(v).strip() for v in wine_entry.values()) else None,
            "price_entry": price_entry if isinstance(price_entry, dict) and any(str(v).strip() for v in price_entry.values()) else None,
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


def _load_context_notes_safe(folder_path):
    """Legge le note in contesto_utente.json con fallback locale se il modulo non e' importato."""
    if HAS_CONTEXT_LINKER:
        return sg_context.load_context_notes(folder_path)
    ctx_path = Path(folder_path) / "contesto_utente.json"
    if not ctx_path.is_file():
        return []
    try:
        data = json.loads(ctx_path.read_text(encoding="utf-8"))
        notes = data.get("notes", []) if isinstance(data, dict) else []
        return [n for n in notes if isinstance(n, dict) and str(n.get("text", "")).strip()]
    except Exception:
        return []


def _save_manual_context_safe(folder_path, text):
    """Salva o rimuove la nota manuale (source='dashboard_manual') in contesto_utente.json."""
    if HAS_CONTEXT_LINKER:
        return sg_context.set_manual_context_note(folder_path, text)
    folder_path = Path(folder_path)
    notes = [n for n in _load_context_notes_safe(folder_path) if n.get("source") != "dashboard_manual"]
    clean = str(text or "").strip()
    if clean:
        notes.append({
            "id": "dashboard_manual",
            "source": "dashboard_manual",
            "source_folder": "",
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "text": clean,
        })
    ctx_path = folder_path / "contesto_utente.json"
    if not notes:
        if ctx_path.exists():
            ctx_path.unlink()
        return None
    tmp = ctx_path.with_name(f".{ctx_path.name}.tmp.{os.getpid()}")
    tmp.write_text(json.dumps({"notes": notes}, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(ctx_path)
    return ctx_path


def render_context_panel(entry):
    """Pannello per aggiungere/modificare una premessa di contesto a posteriori e rielaborare con Ollama."""
    folder = Path(entry["folder_path"])
    fname = entry["folder_name"]
    notes = _load_context_notes_safe(folder)

    auto_notes = [n for n in notes if n.get("source") != "dashboard_manual"]
    manual_note = next((n.get("text", "") for n in notes if n.get("source") == "dashboard_manual"), "")

    if auto_notes:
        st.markdown("**Contesti automatici già collegati (Telegram / Registratore):**")
        src_labels = {
            "telegram_text": "💬 Testo Telegram",
            "telegram_voice": "🎙️ Vocale Telegram",
            "recorder_post": "📼 Audio Registratore",
        }
        for an in auto_notes:
            lbl = src_labels.get(an.get("source", ""), an.get("source", "Nota"))
            src_dir = f" *(da `{an['source_folder']}`)*" if an.get("source_folder") else ""
            st.info(f"**{lbl}**{src_dir}: {an.get('text', '')}")

    ctx_key = f"ctx_manual_{fname}"
    if ctx_key not in st.session_state:
        st.session_state[ctx_key] = manual_note

    edited_ctx = st.text_area(
        "Premessa / contesto aggiuntivo per Ollama (luogo, partecipanti reali, argomento):",
        key=ctx_key,
        height=110,
        placeholder="Es. Ero in cantina da Rossi con Marco e Giulia per definire i prezzi della vendemmia 2026...",
    )

    chain_folders = (
        sg_context.find_contiguous_chain_folders(folder)
        if HAS_CONTEXT_LINKER
        else [folder]
    )
    apply_chain = False
    if len(chain_folders) > 1:
        apply_chain = st.checkbox(
            f"Applica anche a tutti i {len(chain_folders)} spezzoni contigui della stessa registrazione (PART:1..{len(chain_folders)})",
            value=True,
            key=f"ctx_chain_{fname}",
        )

    targets = chain_folders if (apply_chain and len(chain_folders) > 1) else [folder]

    c_save, c_req = st.columns(2)
    if c_save.button("💾 Salva solo contesto", key=f"ctx_save_{fname}", use_container_width=True):
        for tf in targets:
            _save_manual_context_safe(tf, edited_ctx)
        st.success(f"Contesto salvato in `contesto_utente.json` su {len(targets)} cartella/e (Syncthing sincronizzerà subito).")
        st.rerun()

    if c_req.button("🔄 Salva contesto e Rimetti in coda Ollama", key=f"ctx_req_{fname}", type="primary", use_container_width=True):
        removed_all = []
        for tf in targets:
            _save_manual_context_safe(tf, edited_ctx)
            removed = requeue_note_locally(tf)
            if removed:
                removed_all.extend(f"{tf.name}/{r}" for r in removed)
        if removed_all:
            st.success(
                f"Contesto salvato su {len(targets)} cartella/e e rimossi `analisi.json`/`appunto.md`: "
                "al prossimo avvio Ollama rielaborerà con questa premessa!"
            )
        else:
            st.info(f"Contesto salvato su {len(targets)} cartella/e: già in coda per Ollama.")
        st.rerun()


def render_image_safe(img_path, caption=None):
    """Visualizza immagini standard e converte al volo HEIC/HEIF tramite Pillow per compatibilita browser."""
    p = Path(img_path)
    if p.suffix.lower() in (".heic", ".heif"):
        if not (HAS_PIL and HAS_HEIF):
            st.caption(f"📷 Immagine HEIC/HEIF (`{p.name}`): installa `pillow-heif` per anteprima nel browser.")
            return
        try:
            with Image.open(p) as im:
                rgb = ImageOps.exif_transpose(im).convert("RGB")
                st.image(rgb, caption=caption, use_container_width=True)
            return
        except Exception as exc:
            st.caption(f"📷 Anteprima HEIC non disponibile (`{p.name}`: {exc})")
            return
    st.image(str(p), caption=caption, use_container_width=True)


def render_single_note(entry, archive_dir, state, amazon_domain):
    """Mostra la scheda dettagliata della singola registrazione, foto, PDF o testo."""
    data = entry["analysis"]
    mmeta = entry.get("media_meta") or {}
    st.subheader(f"{entry.get('source_badge', '📝')} {entry['title']}")

    meta_cols = st.columns(4)
    meta_cols[0].metric("Data / Cartella", entry["date"])
    if data:
        meta_cols[1].metric("Categoria", data.get("context_type", "N/D"))
        meta_cols[2].metric("Tono", data.get("tone_and_mood", "Neutro"))
        meta_cols[3].metric("Fonte", entry.get("source_type", "audio"))
    else:
        meta_cols[1].info("⏳ In coda per Ollama (al prossimo avvio del Dell)")

    fused_photos = (data or {}).get("fused_photos") or mmeta.get("fused_photos") or []
    if fused_photos:
        p_names = ", ".join(f"`{fp.get('filename', '')}`" for fp in fused_photos if isinstance(fp, dict) and fp.get("filename"))
        st.info(f"🔗 **Fusione Retroattiva Audio + Foto attiva** — Allegati collegati automaticamente: {p_names}")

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

    # Galleria immagini allegate / fuse
    if entry.get("image_files"):
        with st.expander(f"📸 Immagini Originarie & Fuse ({len(entry['image_files'])})", expanded=(entry.get("source_type") == "image")):
            img_cols = st.columns(min(3, len(entry["image_files"])))
            for idx, img_p in enumerate(entry["image_files"]):
                with img_cols[idx % 3]:
                    render_image_safe(img_p, caption=img_p.name)

    # Documenti PDF allegati
    if entry.get("pdf_files"):
        for idx, pdf_p in enumerate(entry["pdf_files"]):
            try:
                pdf_bytes = pdf_p.read_bytes()
                st.download_button(
                    label=f"📄 Scarica PDF originale: {pdf_p.name}",
                    data=pdf_bytes,
                    file_name=pdf_p.name,
                    mime="application/pdf",
                    key=f"dl_pdf_{entry['folder_name']}_{idx}",
                )
            except OSError:
                st.caption(f"📄 PDF presente in archivio: `{pdf_p.name}`")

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
            with st.expander("📝 Contesto a Posteriori (Premessa per Ollama)", expanded=True):
                render_context_panel(entry)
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

    # 7B. CANTINA PERSONALE & RILEVAZIONE PREZZI (EP. 10)
    if entry.get("wine_entry"):
        w = entry["wine_entry"]
        with st.container(border=True):
            st.markdown("### 🍷 Scheda Vino / Cantina Personale")
            wc1, wc2, wc3 = st.columns(3)
            wc1.markdown(f"**Vino:** {w.get('wine_name') or 'N/D'}  \n**Produttore:** {w.get('producer') or 'N/D'}")
            wc2.markdown(f"**Annata:** {w.get('vintage') or 'N/D'}  \n**Denominazione:** {w.get('appellation') or 'N/D'}")
            wc3.markdown(f"**Tipologia:** {w.get('wine_type') or 'N/D'}  \n**Voto:** {w.get('rating_10') or 'N/D'} | **Prezzo:** {w.get('price_eur') or 'N/D'}")
            if w.get("tasting_notes") or w.get("pairing"):
                st.caption(f"**Note:** {w.get('tasting_notes', '')}  |  **Abbinamento:** {w.get('pairing', '')}")

    if entry.get("price_entry"):
        pr = entry["price_entry"]
        with st.container(border=True):
            st.markdown("### 🏷️ Rilevazione Prezzo Scaffale")
            pc1, pc2, pc3 = st.columns(3)
            pc1.markdown(f"**Prodotto:** {pr.get('product_name') or 'N/D'}  \n**Marca:** {pr.get('brand') or 'N/D'}")
            pc2.markdown(f"**Prezzo:** {pr.get('price_eur') or 'N/D'}  \n**Unitario:** {pr.get('unit_price') or 'N/D'}")
            pc3.markdown(f"**Formato:** {pr.get('quantity_size') or 'N/D'}  \n**Negozio:** {pr.get('store_name') or 'N/D'} ({pr.get('city') or ''})")

    # 8. PROMPT PER ANTIGRAVITY
    prompt_ag = (data.get("prompt_per_antigravity") or "").strip()
    if prompt_ag:
        st.markdown("### 🤖 Idea di Sviluppo (Prompt Pronto per Antigravity)")
        st.code(prompt_ag, language="text")

    # 9. CONTESTO A POSTERIORI (PREMESSA PER OLLAMA)
    has_existing_ctx = bool(_load_context_notes_safe(entry["folder_path"]))
    with st.expander("📝 Contesto a Posteriori (Premessa per Ollama)", expanded=has_existing_ctx):
        render_context_panel(entry)

    # 10. NOTE, TRASCRIZIONE COMPLETA & EDITOR RIELABORAZIONE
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
                ed_date = f2.date_input("Data inizio", value=ev["parsed_date"], key=f"gcal_d_{iid}_{idx}", disabled=already_sent)
                ed_all_day = f2.checkbox("Tutto il giorno", value=bool(ev.get("all_day", False)), key=f"gcal_allday_{iid}_{idx}", disabled=already_sent)
                ed_end_date = f3.date_input(
                    "Data fine",
                    value=ev.get("parsed_end_date") or ev["parsed_date"],
                    min_value=ed_date,
                    key=f"gcal_dend_{iid}_{idx}",
                    disabled=already_sent or not ed_all_day,
                )
                ed_time = f3.time_input("Ora inizio", value=ev["parsed_time"], key=f"gcal_tm_{iid}_{idx}", disabled=already_sent or ed_all_day)
                ed_dur = f4.number_input("Minuti", min_value=15, max_value=480, value=int(ev.get("duration_min", 60)), step=15, key=f"gcal_dur_{iid}_{idx}", disabled=already_sent or ed_all_day)
                ed_loc = f5.text_input("Luogo", value=ev["location"], key=f"gcal_loc_{iid}_{idx}", disabled=already_sent)

                if send_chk and not already_sent:
                    selected_events.append({
                        "item_id": iid,
                        "title": ed_title,
                        "start_dt": datetime.combine(ed_date, ed_time),
                        "end_date": ed_end_date,
                        "all_day": bool(ed_all_day),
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
                        end_date=item["end_date"],
                        all_day=item["all_day"],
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


def load_daily_journals(archive_dir):
    """Carica tutti i file YYYY-MM-DD.json da <archive_dir>/_diario_giornaliero."""
    jdir = Path(archive_dir) / "_diario_giornaliero"
    items = []
    if not jdir.exists():
        return items
    for jf in sorted(jdir.glob("*.json"), reverse=True):
        if jf.name.startswith("."):
            continue
        try:
            data = json.loads(jf.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(data, dict) and data.get("date"):
            items.append(data)
    return items


def render_rag_tab(archive_dir):
    """Tab Ep. 10: Chat col Passato (RAG ibrido su audio, foto OCR, PDF, cantina, prezzi e diario)."""
    st.subheader("💬 Chat col Passato (RAG su tutto l'Archivio + Diario)")

    if not HAS_RAG:
        st.error("Modulo `segretaria_rag.py` non trovato accanto alla dashboard.")
        return

    with st.container(border=True):
        if "rag_probed_hosts" not in st.session_state:
            st.session_state["rag_probed_hosts"] = srag.probe_ollama_hosts(timeout=1.0)
        probed = st.session_state["rag_probed_hosts"]
        host_choices = [p["host"] for p in probed]
        custom_label = "Solo Ricerca Locale (Dell spento / offline)"
        options_host = host_choices + [custom_label] if host_choices else [custom_label]

        c_h, c_m, c_btn = st.columns([1.8, 1.5, 1.1])
        sel_host_opt = c_h.selectbox("Motore Ollama LAN:", options_host, key="rag_host_select")
        manual_host = c_h.text_input("Oppure URL Ollama manuale:", value="", placeholder="es. http://192.168.188.21:11434", key="rag_host_manual")
        active_host = manual_host.strip() or ("" if sel_host_opt == custom_label else sel_host_opt)

        avail_models = []
        if active_host:
            cached_map = {p["host"]: p["models"] for p in probed}
            if active_host in cached_map:
                avail_models = cached_map[active_host]
            else:
                ok_h, avail_models = srag.check_ollama_models(active_host, timeout=1.2)
                if not ok_h:
                    avail_models = []
                    active_host = ""

        if active_host and avail_models:
            default_m = srag.pick_chat_model(None, avail_models)
            def_idx = avail_models.index(default_m) if default_m in avail_models else 0
            sel_model = c_m.selectbox("Modello conversazione:", avail_models, index=def_idx, key="rag_model_select")
            c_m.success(f"🟢 Ollama connesso ({sel_model})")
        else:
            sel_model = None
            c_m.warning("🟠 Modalità Ricerca Locale (BM25+ istantanea — Dell spento)")

        c_btn.write("")
        if c_btn.button("🔄 Aggiorna Indice RAG", use_container_width=True, key="rag_rebuild_btn"):
            st.session_state["rag_probed_hosts"] = srag.probe_ollama_hosts(timeout=1.0)
            with st.spinner("Indicizzazione archivio e diario giornaliero in corso..."):
                rep = srag.build_rag_index(archive_dir=archive_dir)
                st.success(f"Indice aggiornato: {rep['doc_count']} chunk ({rep['note_count']} note + {rep['journal_count']} diari).")
                st.rerun()

        idx_data = srag.load_or_build_index(archive_dir=archive_dir, auto_rebuild=False)
        st.caption(
            f"📚 Indice pronto: **{idx_data.get('doc_count', 0)}** estratti da **{idx_data.get('note_count', 0)}** note "
            f"e **{idx_data.get('journal_count', 0)}** giornate di diario *(ultimo aggiornamento: {idx_data.get('built_at', 'N/D')})*."
        )

    with st.expander("🎛️ Filtri per Fonte e Data", expanded=False):
        fc1, fc2, fc3 = st.columns(3)
        source_map = {
            "Tutto l'archivio": "",
            "Audio (🎙️)": "audio",
            "Foto & OCR (📸)": "image",
            "Documenti PDF (📄)": "pdf",
            "Testi & Link Telegram (📝)": "text_link",
            "Diario Giornaliero (📅)": "daily_journal",
            "Cantina Vini (🍷)": "wine",
            "Diario Prezzi (🏷️)": "price",
        }
        sel_src_lbl = fc1.selectbox("Filtra per fonte:", list(source_map.keys()), key="rag_src_filter")
        use_dates = fc2.checkbox("Limita intervallo date", value=False, key="rag_use_dates")
        d_from = fc2.date_input("Dal:", value=date.today() - timedelta(days=30), disabled=not use_dates, key="rag_d_from")
        d_to = fc3.date_input("Al:", value=date.today(), disabled=not use_dates, key="rag_d_to")

    st.caption("💡 **Domande rapide di esempio:**")
    q_cols = st.columns(4)
    sample_prompts = [
        "Che Barolo ho assaggiato e che voto gli ho dato?",
        "Quanto costava il caffe Lavazza alla Coop?",
        "Che meteo c'era il 18 dicembre a Stradella e quanti passi ho fatto?",
        "Cosa dice il preventivo fotovoltaico SolarTech Italia?",
    ]
    clicked_sample = None
    for idx, sp in enumerate(sample_prompts):
        if q_cols[idx].button(sp, key=f"rag_sample_{idx}", use_container_width=True):
            clicked_sample = sp

    if "rag_chat_history" not in st.session_state:
        st.session_state["rag_chat_history"] = []

    hc1, hc2 = st.columns([0.85, 0.15])
    if st.session_state["rag_chat_history"] and hc2.button("🧹 Pulisci chat", key="rag_clear_chat", use_container_width=True):
        st.session_state["rag_chat_history"] = []
        st.rerun()

    for turn in st.session_state["rag_chat_history"]:
        with st.chat_message(turn["role"]):
            st.markdown(turn["content"])
            if turn.get("hits"):
                with st.expander(f"📚 Fonti utilizzate ({len(turn['hits'])})", expanded=False):
                    for h in turn["hits"]:
                        icon = SOURCE_BADGE_MAP.get(h["source_type"], "📅" if h["source_type"] == "daily_journal" else "📄")
                        st.markdown(f"- {icon} **[{h['date'] or 'N/D'}] {h['title']}** *(score `{h['score']}`, `{h['source_id']}`)*")
                        st.caption(h["snippet"])

    user_q = st.chat_input("Chiedi qualsiasi cosa al tuo secondo cervello (note, vini, prezzi, PDF, diario)...")
    final_q = clicked_sample or user_q
    if final_q:
        st.session_state["rag_chat_history"].append({"role": "user", "content": final_q})
        with st.spinner("Ricerca semantica e sintesi in corso..."):
            res = srag.ask_rag(
                archive_dir=archive_dir,
                query=final_q,
                ollama_host=active_host or None,
                model=sel_model,
                history=st.session_state["rag_chat_history"][:-1],
                source_filter=source_map[sel_src_lbl] or None,
                date_from=d_from.isoformat() if use_dates else None,
                date_to=d_to.isoformat() if use_dates else None,
                allow_auto_probe=bool(active_host),
            )
        st.session_state["rag_chat_history"].append({
            "role": "assistant",
            "content": res["answer"],
            "hits": res["hits"],
        })
        st.rerun()


def render_daily_journal_tab(archive_dir, entries):
    """Tab Ep. 10: Diario Giornaliero Automatico (HA Pixel 8 Pro + Garmin + Google Calendar + Open-Meteo)."""
    st.subheader("📅 Diario Giornaliero Automatico (Home Assistant + Google Calendar + Meteo Reale)")

    top_c1, top_c2 = st.columns([0.75, 0.25])
    top_c1.caption("Storico persistente salvato in `_diario_giornaliero/` (supera il limite dei 10 giorni di Home Assistant).")
    if HAS_DAILY_JOURNAL and top_c2.button("🔄 Aggiorna Diario Oggi", use_container_width=True, key="dj_refresh_today"):
        try:
            with st.spinner("Sincronizzazione Home Assistant, Calendar e Meteo in corso..."):
                cmd = [sys.executable, str(Path(__file__).resolve().with_name("segretaria_daily_journal.py")), "--days-back", "2"]
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
                if proc.returncode == 0:
                    st.success("Diario aggiornato!")
                    st.rerun()
                else:
                    st.warning(proc.stderr or proc.stdout or "Aggiornamento parziale.")
        except Exception as exc:
            st.warning(f"Impossibile aggiornare da questa macchina: {exc}")

    journals = load_daily_journals(archive_dir)
    if not journals:
        st.info("Nessun diario giornaliero trovato in `_diario_giornaliero/`.")
        return

    only_rich = st.checkbox("Mostra solo giornate con dati Home Assistant / Meteo / Soste", value=True, key="dj_only_rich")
    filtered_j = []
    for j in journals:
        ha = j.get("home_assistant") or {}
        has_ha = bool(ha.get("stops") or ha.get("garmin") or ha.get("cities_visited") or j.get("location_weather"))
        if only_rich and not has_ha:
            continue
        filtered_j.append(j)
    if not filtered_j:
        filtered_j = journals

    # Tabella panoramica rapida
    overview_rows = []
    for j in filtered_j[:30]:
        ha = j.get("home_assistant") or {}
        gar = ha.get("garmin") or {}
        lw = j.get("location_weather") or []
        meteo_str = "; ".join(f"{w.get('city', '')}: {w.get('condition', '')} {w.get('temp_min_c', '')}..{w.get('temp_max_c', '')}°C" for w in lw[:2])
        overview_rows.append({
            "Data": j.get("date", ""),
            "Demo": "🧪" if j.get("_demo_ep10") else "",
            "Città Visitate": ", ".join((ha.get("cities_visited") or [])[:4]),
            "Meteo Reale": meteo_str or (f"Casa: {ha.get('weather', {}).get('temp_min_c', '')}..{ha.get('weather', {}).get('temp_max_c', '')}°C" if ha.get("weather") else "—"),
            "Passi": gar.get("steps") or "—",
            "Sonno (min)": gar.get("sleep_total_min") or "—",
            "Eventi Cal.": len(j.get("google_calendar") or []),
        })
    with st.expander("📊 Panoramica Ultime Giornate", expanded=False):
        st.dataframe(overview_rows, use_container_width=True, hide_index=True)

    date_labels = [
        f"{'🧪 ' if j.get('_demo_ep10') else ''}{j['date']} — {', '.join((j.get('home_assistant') or {}).get('cities_visited', [])[:3]) or 'Solo Calendario'}"
        for j in filtered_j
    ]
    sel_idx = st.selectbox("Seleziona giornata da ispezionare:", range(len(filtered_j)), format_func=lambda i: date_labels[i], key="dj_day_sel")
    day = filtered_j[sel_idx]
    ha = day.get("home_assistant") or {}
    gar = ha.get("garmin") or {}

    if day.get("_demo_ep10"):
        st.info("🧪 **Giornata DEMO Episodio 10:** dati sintetici sicuri per le riprese video.")

    st.divider()
    col_cal, col_met = st.columns(2)

    with col_cal:
        st.markdown("### 🗓️ Eventi Google Calendar")
        cal_list = day.get("google_calendar") or []
        if not cal_list:
            st.caption("Nessun evento in calendario per questa data.")
        else:
            for ev in cal_list:
                when = "Tutto il giorno" if ev.get("all_day") else f"{str(ev.get('start', ''))[-5:]} → {str(ev.get('end', ''))[-5:]}"
                loc = f" 📍 *{ev['location']}*" if ev.get("location") else ""
                st.markdown(f"- **`{when}`** **{ev.get('summary', '')}** *({ev.get('calendar', '')})*{loc}")

    with col_met:
        st.markdown("### 🌤️ Meteo Reale dei Luoghi Visitati (Open-Meteo)")
        lw_list = day.get("location_weather") or []
        if not lw_list:
            st.caption("Nessun dato meteo specifico sui luoghi visitati.")
        else:
            for lw in lw_list:
                with st.container(border=True):
                    st.markdown(
                        f"**{lw.get('city', '')}** ({lw.get('country_code', '')}) — *{lw.get('condition', '')}*  \n"
                        f"🌡️ `{lw.get('temp_min_c', 'N/D')}°C` .. `{lw.get('temp_max_c', 'N/D')}°C` | "
                        f"🌧️ Pioggia: `{lw.get('precipitation_mm', 0)} mm` | 💨 Vento max: `{lw.get('wind_max_kmh', 0)} km/h`"
                    )
        ha_w = ha.get("weather") or {}
        if ha_w.get("conditions") or ha_w.get("temp_min_c") is not None:
            st.caption(f"Riferimento meteo casa HA: {', '.join(ha_w.get('conditions') or [])} ({ha_w.get('temp_min_c', 'N/D')}..{ha_w.get('temp_max_c', 'N/D')}°C)")

    st.divider()
    st.markdown("### ⌚ Salute, Sonno & Sport (Garmin Enduro 3)")
    g1, g2, g3, g4, g5 = st.columns(5)
    sleep_min = gar.get("sleep_total_min")
    sleep_str = f"{sleep_min // 60}h {sleep_min % 60:02d}m" if isinstance(sleep_min, int) else "N/D"
    g1.metric("😴 Sonno", sleep_str, f"Score: {gar.get('sleep_score', 'N/D')}")
    g2.metric("🔋 Body Battery", f"{gar.get('body_battery_high', 'N/D')}", f"Min: {gar.get('body_battery_low', 'N/D')}")
    g3.metric("💓 HRV / FC Riposo", f"{gar.get('hrv_avg_ms', 'N/D')} ms", f"FC: {gar.get('resting_hr_bpm', 'N/D')} bpm")
    g4.metric("👣 Passi & Km", f"{gar.get('steps', 'N/D')}", f"{gar.get('distance_km', 'N/D')} km")
    g5.metric("🔥 Calorie / Stress", f"{gar.get('active_kcal', 'N/D')} kcal", f"Stress avg: {gar.get('stress_avg', 'N/D')}")

    acts = ha.get("activities") or []
    if acts:
        st.markdown("**🏅 Attività Sportive:** " + ", ".join(a.get("name", "") for a in acts if isinstance(a, dict) and a.get("name")))

    st.divider()
    st.markdown("### 📍 Spostamenti & Soste Principali (Pixel 8 Pro)")
    cities = ha.get("cities_visited") or []
    if cities:
        st.write("**Città attraversate/visitate:** " + " → ".join(cities))
    stops = ha.get("stops") or []
    if stops:
        sig = [s for s in stops if (s.get("minutes") or 0) >= 10] or stops[:10]
        st.dataframe(
            [{"Dalle": s.get("from"), "Alle": s.get("to"), "Min": s.get("minutes"), "Città": s.get("city"), "Indirizzo": s.get("address")} for s in sig],
            use_container_width=True,
            hide_index=True,
        )

    day_notes = [e for e in entries if e["date"] == day["date"]]
    if day_notes:
        st.divider()
        st.markdown(f"### 📎 Note, Foto e PDF registrati il {day['date']} ({len(day_notes)})")
        for dn in day_notes:
            st.markdown(f"- {dn.get('source_badge', '📝')} **{dn['title']}** *(`{dn['folder_name']}`)*")


def render_cellar_and_prices_tab(entries):
    """Tab Ep. 10: Cantina Personale (Wine Journal) & Diario Prezzi (Price Tracker)."""
    st.subheader("🍷 Cantina Personale & 🏷️ Diario Prezzi Scaffale")
    sub_wine, sub_price = st.tabs(["🍷 Cantina Personale (Wine Journal)", "🏷️ Diario Prezzi (Price Tracker)"])

    with sub_wine:
        wines = [e for e in entries if e.get("wine_entry")]
        if not wines:
            st.info("Nessun vino registrato nell'archivio attuale. Scatta una foto a un'etichetta (o abbinala a un vocale) per vederla qui!")
        else:
            f1, f2, f3 = st.columns([2, 1, 1])
            w_q = f1.text_input("Cerca vino, produttore, denominazione o note:", key="wine_q")
            types_avail = sorted({str(e["wine_entry"].get("wine_type") or "").strip() for e in wines if str(e["wine_entry"].get("wine_type") or "").strip()})
            w_type = f2.multiselect("Tipologia:", types_avail, key="wine_type_filter")
            vint_avail = sorted({str(e["wine_entry"].get("vintage") or "").strip() for e in wines if str(e["wine_entry"].get("vintage") or "").strip()}, reverse=True)
            w_vint = f3.multiselect("Annata:", vint_avail, key="wine_vint_filter")

            w_filtered = []
            for e in wines:
                w = e["wine_entry"]
                if w_type and (w.get("wine_type") or "").strip() not in w_type:
                    continue
                if w_vint and (w.get("vintage") or "").strip() not in w_vint:
                    continue
                if w_q.strip():
                    hay = json.dumps(w, ensure_ascii=False).lower() + " " + e["title"].lower()
                    if w_q.strip().lower() not in hay:
                        continue
                w_filtered.append(e)

            csv_buf = io.StringIO()
            writer = csv.writer(csv_buf)
            writer.writerow(["Data", "Vino", "Produttore", "Annata", "Denominazione", "Tipologia", "Vitigno", "Regione", "Gradazione", "Prezzo", "Voto", "Abbinamento", "Note"])
            for e in w_filtered:
                w = e["wine_entry"]
                writer.writerow([
                    e["date"], w.get("wine_name", ""), w.get("producer", ""), w.get("vintage", ""),
                    w.get("appellation", ""), w.get("wine_type", ""), w.get("grape_variety", ""),
                    w.get("region_country", ""), w.get("alcohol_pct", ""), w.get("price_eur", ""),
                    w.get("rating_10", ""), w.get("pairing", ""), w.get("tasting_notes") or w.get("notes", ""),
                ])
            st.download_button("⬇️ Esporta Cantina CSV", data=csv_buf.getvalue(), file_name="cantina_segretaria.csv", mime="text/csv", key="dl_wine_csv")

            for e in w_filtered:
                w = e["wine_entry"]
                with st.container(border=True):
                    c_img, c_det = st.columns([1, 2.5])
                    with c_img:
                        if e.get("image_files"):
                            render_image_safe(e["image_files"][0])
                        else:
                            st.caption("Nessuna foto etichetta")
                    with c_det:
                        vint_s = f" ({w['vintage']})" if w.get("vintage") else ""
                        st.markdown(f"#### 🍷 {w.get('wine_name') or e['title']}{vint_s}")
                        st.caption(f"Data: `{e['date']}` | Cartella: `{e['folder_name']}` | Fonte: `{e.get('source_type')}`")
                        st.write(
                            f"**Produttore:** {w.get('producer') or 'N/D'} | **Denominazione:** {w.get('appellation') or 'N/D'} | "
                            f"**Tipologia:** {w.get('wine_type') or 'N/D'}"
                        )
                        st.write(
                            f"**Vitigno:** {w.get('grape_variety') or 'N/D'} | **Zona:** {w.get('region_country') or 'N/D'} | "
                            f"**Gradazione:** {w.get('alcohol_pct') or 'N/D'} | **Prezzo:** {w.get('price_eur') or 'N/D'} | **Voto:** `{w.get('rating_10') or 'N/D'}`"
                        )
                        if w.get("tasting_notes") or w.get("notes"):
                            st.info(f"💬 **Note di degustazione:** {w.get('tasting_notes') or w.get('notes')}")
                        if w.get("pairing"):
                            st.caption(f"🍽️ **Abbinamento consigliato:** {w['pairing']}")

    with sub_price:
        prices = [e for e in entries if e.get("price_entry")]
        if not prices:
            st.info("Nessuna rilevazione prezzo presente nell'archivio attuale.")
        else:
            pq = st.text_input("Cerca prodotto, marca, negozio o città:", key="price_q")
            p_filtered = []
            for e in prices:
                pr = e["price_entry"]
                if pq.strip():
                    hay = json.dumps(pr, ensure_ascii=False).lower() + " " + e["title"].lower()
                    if pq.strip().lower() not in hay:
                        continue
                p_filtered.append(e)

            rows = []
            p_csv = io.StringIO()
            pw = csv.writer(p_csv)
            pw.writerow(["Data", "Prodotto", "Marca", "Prezzo (€)", "Prezzo Unitario", "Formato", "Negozio", "Citta", "Note"])
            for e in p_filtered:
                pr = e["price_entry"]
                row = {
                    "Data": e["date"],
                    "Prodotto": pr.get("product_name", ""),
                    "Marca": pr.get("brand", ""),
                    "Prezzo €": pr.get("price_eur", ""),
                    "Unitario": pr.get("unit_price", ""),
                    "Formato": pr.get("quantity_size", ""),
                    "Negozio": pr.get("store_name", ""),
                    "Città": pr.get("city", ""),
                }
                rows.append(row)
                pw.writerow([e["date"], pr.get("product_name", ""), pr.get("brand", ""), pr.get("price_eur", ""), pr.get("unit_price", ""), pr.get("quantity_size", ""), pr.get("store_name", ""), pr.get("city", ""), pr.get("notes", "")])

            st.dataframe(rows, use_container_width=True, hide_index=True)
            st.download_button("⬇️ Esporta Diario Prezzi CSV", data=p_csv.getvalue(), file_name="diario_prezzi_segretaria.csv", mime="text/csv", key="dl_price_csv")

            for e in p_filtered:
                pr = e["price_entry"]
                with st.container(border=True):
                    c1, c2 = st.columns([1, 2.5])
                    with c1:
                        if e.get("image_files"):
                            render_image_safe(e["image_files"][0])
                    with c2:
                        st.markdown(f"#### 🏷️ {pr.get('product_name') or e['title']} — **{pr.get('price_eur') or 'N/D'} €**")
                        st.write(f"**Marca:** {pr.get('brand') or 'N/D'} | **Formato:** {pr.get('quantity_size') or 'N/D'} | **Unitario:** {pr.get('unit_price') or 'N/D'}")
                        st.write(f"**Negozio:** {pr.get('store_name') or 'N/D'} ({pr.get('city') or 'N/D'}) | **Data:** `{e['date']}`")
                        if pr.get("notes"):
                            st.caption(pr["notes"])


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
    journals_list = load_daily_journals(archive_dir)
    rich_journals = sum(
        1 for j in journals_list
        if (j.get("home_assistant") or {}).get("stops") or (j.get("home_assistant") or {}).get("garmin") or j.get("location_weather")
    )
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Note & Media in Archivio", len(entries))
    k2.metric("Analizzate con Ollama", f"{analyzed_count} / {len(entries)}")
    k3.metric("Diari Giornalieri", f"{len(journals_list)} ({rich_journals} con HA/Meteo)")
    k4.metric("Note Filtrate", len(filtered))

    if HAS_CLEANUP:
        yearly_check = sclean.run_cleanup(archive_dir, days=365, apply=False)
        if yearly_check.get("eligible_count", 0) > 0:
            st.warning(
                f"🧹 **Avviso Spazio (1 Anno):** ci sono **{yearly_check['eligible_count']} file audio** "
                f"già elaborati da più di 365 giorni (**{yearly_check['mb_freed']} MB**). "
                "Nessuna cancellazione automatica è stata eseguita: apri la scheda **⚙️ Stato Sistema** "
                "per scegliere manualmente se eliminarli o lasciarli in archivio."
            )

    tab_notes, tab_rag, tab_journal, tab_cellar, tab_timeline, tab_ha, tab_google, tab_glossary, tab_sys = st.tabs([
        "📋 Schede & Note",
        "💬 Chat col Passato (RAG)",
        "📅 Diario Giornaliero",
        "🍷 Cantina & Prezzi",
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
                f"{e.get('source_badge', '📝')} {'🧠' if e['has_analysis'] else '⏳'} {e['date']} — {e['title']}"
                for e in filtered
            ]
            selected_idx = st.selectbox(
                "Seleziona registrazione:",
                range(len(filtered)),
                format_func=lambda i: labels[i],
            )
            st.divider()
            render_single_note(filtered[selected_idx], archive_dir, state, amazon_domain)

    with tab_rag:
        render_rag_tab(archive_dir)

    with tab_journal:
        render_daily_journal_tab(archive_dir, entries)

    with tab_cellar:
        render_cellar_and_prices_tab(entries)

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
        st.write(f"- **Supporto HEIC/HEIF (`pillow-heif`):** {'Attivo' if (HAS_PIL and HAS_HEIF) else 'Non installato'}")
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
        if HAS_RAG:
            ridx = srag.load_or_build_index(archive_dir=archive_dir, auto_rebuild=False)
            probed_rag = srag.probe_ollama_hosts(timeout=0.8)
            st.write(
                f"- **Motore RAG Chat col Passato (`segretaria_rag.py`):** {ridx.get('doc_count', 0)} chunk indicizzati "
                f"| Host Ollama online: {len(probed_rag)}"
            )
        else:
            st.write("- **Motore RAG Chat col Passato:** Non trovato (`segretaria_rag.py`)")
        w_cnt = sum(1 for e in entries if e.get("wine_entry"))
        p_cnt = sum(1 for e in entries if e.get("price_entry"))
        st.write(f"- **Diario Giornaliero:** {len(journals_list)} giornate totali ({rich_journals} con HA/Meteo) in `_diario_giornaliero/`")
        st.write(f"- **Cantina & Prezzi:** {w_cnt} vini in cantina | {p_cnt} rilevazioni prezzo scaffale")
        st.write(f"- **File stato checkbox:** `{archive_dir / 'stato_completati.json'}`")

        st.divider()
        st.subheader("🧹 Gestione Spazio & Pulizia Audio (Avviso 1 Anno + Conferma Manuale)")
        if not HAS_CLEANUP:
            st.info("Copia `segretaria_cleanup_30gg.py` nella cartella `scripts/` per gestire la pulizia manuale e lo spazio disco da qui.")
        else:
            st_stats = sclean.get_archive_storage_stats(archive_dir)
            cats = st_stats["categories"]
            s1, s2, s3, s4 = st.columns(4)
            s1.metric("Spazio Totale Archivio", f"{st_stats['total_gb']} GB", f"{st_stats['total_mb']} MB")
            s2.metric("File Audio Originali", f"{cats['audio']['bytes'] / (1024*1024):.1f} MB", f"{cats['audio']['count']} file")
            s3.metric(
                "Testi / JSON / Foto / PDF",
                f"{(cats['images']['bytes'] + cats['pdf']['bytes'] + cats['text_json_md']['bytes']) / (1024*1024):.1f} MB",
                f"Solo testi/JSON: {cats['text_json_md']['bytes'] / (1024*1024):.1f} MB",
            )
            s4.metric("Spazio Libero Disco", f"{st_stats['disk_free_gb']} GB", f"su {st_stats['disk_total_gb']} GB ({st_stats['disk_used_pct']}% usato)")

            if st_stats.get("date_min"):
                st.caption(f"Periodo coperto dall'archivio: `{st_stats['date_min']}` → `{st_stats['date_max']}` ({st_stats['dated_folders']} cartelle datate).")

            sel_days = st.selectbox(
                "Controlla file audio originali già elaborati più vecchi di:",
                [365, 180, 90, 30],
                index=0,
                format_func=lambda d: f"{d} giorni (Consigliato — 1 anno)" if d == 365 else f"{d} giorni",
                key="cleanup_days_sel",
            )
            c_res = sclean.run_cleanup(archive_dir, days=sel_days, apply=False)
            eligible = c_res.get("eligible_files", [])
            if not eligible:
                st.success(f"Nessun file audio elaborato supera i {sel_days} giorni: nessuna azione necessaria.")
            else:
                st.warning(
                    f"Trovati **{len(eligible)} file audio** già completati (`trascrizione.txt` + `analisi.json` + `appunto.md` integri) "
                    f"più vecchi di **{sel_days} giorni** (**{c_res['mb_freed']} MB**). "
                    "Se vuoi tenerli ancora per riascoltarli, lascia tutto deselezionato."
                )
                sel_all = st.checkbox("Seleziona tutti i file elegibili", value=False, key="cleanup_sel_all")
                chosen_items = []
                for idx_c, item in enumerate(eligible):
                    sz_mb = item["size_bytes"] / (1024 * 1024)
                    chk = st.checkbox(
                        f"[{item['date']}] `{item['folder']}/{item['file']}` ({sz_mb:.2f} MB)",
                        value=sel_all,
                        key=f"cleanup_item_{idx_c}_{item['folder']}_{item['file']}",
                    )
                    if chk:
                        chosen_items.append(item)

                confirm_del = st.checkbox(
                    "Confermo di voler eliminare definitivamente SOLO i file audio selezionati (mantenendo intatti trascrizioni, JSON e schede Markdown)",
                    value=False,
                    key="cleanup_confirm_del",
                )
                if st.button(
                    f"🗑️ Elimina {len(chosen_items)} audio selezionati",
                    type="primary",
                    disabled=not (chosen_items and confirm_del),
                    key="cleanup_btn_del",
                ):
                    freed = 0
                    removed = 0
                    for it in chosen_items:
                        fp = Path(it["path"])
                        if fp.exists():
                            try:
                                sz = fp.stat().st_size
                                fp.unlink()
                                freed += sz
                                removed += 1
                            except OSError as exc:
                                st.error(f"Errore su {fp.name}: {exc}")
                    st.success(f"Eliminati {removed} file audio ({freed / (1024*1024):.2f} MB liberati). Tutte le note restano intatte.")
                    st.rerun()


if __name__ == "__main__":
    main()
