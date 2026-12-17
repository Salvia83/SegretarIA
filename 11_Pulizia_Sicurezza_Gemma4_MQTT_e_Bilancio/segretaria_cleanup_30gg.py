#!/usr/bin/env python3
"""
SegretarIA - Pulizia Sicura Media Pesanti dopo 30 Giorni (Episodio 11)

Elimina i file audio originali pesanti (o opzionalmente immagini) piu' vecchi di N giorni
SOLO SE la cartella e' stata completamente elaborata con successo:
  - `trascrizione.txt` presente e > 20 byte
  - `analisi.json` presente e JSON valido (oggetto dict)
  - `appunto.md` presente e > 20 byte

Per default gira in modalita' DRY-RUN sicura; passare `--apply` per eseguire
effettivamente le eliminazioni. Non tocca mai `.txt`, `.json`, `.md`, `glossario.json`,
`_diario_giornaliero`, `_rag_index` o `_scarti`.
"""

import argparse
import json
import os
import re
import shutil
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

AUDIO_EXTENSIONS = (".mp3", ".wav", ".ogg", ".opus", ".m4a", ".flac", ".aac", ".wma")
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif")
FOLDER_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:_|$)")


def get_folder_age_date(folder_path, sample_file):
    """Ricava la data della cartella dal prefisso `YYYY-MM-DD_` o dal mtime del file."""
    m = FOLDER_DATE_RE.match(folder_path.name)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    try:
        return datetime.fromtimestamp(sample_file.stat().st_mtime)
    except OSError:
        return datetime.now()


def is_folder_fully_processed(folder_path):
    """Verifica che trascrizione, analisi JSON valida e appunto Markdown esistano e siano integri."""
    tr = folder_path / "trascrizione.txt"
    an = folder_path / "analisi.json"
    md = folder_path / "appunto.md"
    if not tr.exists() or not an.exists() or not md.exists():
        return False, "file_mancanti"
    try:
        if tr.stat().st_size <= 20 or md.stat().st_size <= 20:
            return False, "file_vuoti"
        parsed = json.loads(an.read_text(encoding="utf-8"))
        if not isinstance(parsed, dict) or not parsed:
            return False, "analisi_json_non_valida"
    except Exception:
        return False, "errore_verifica"
    return True, "ok"


def run_cleanup(archive_dir, days=30, apply=False, include_images=False, now=None):
    """Scansiona l'archivio e rimuove (se apply=True) i soli media elegibili oltre N giorni."""
    arch = Path(archive_dir)
    if not arch.exists():
        return {
            "archive_dir": str(arch),
            "apply": apply,
            "days": days,
            "folders_inspected": 0,
            "eligible_files": [],
            "deleted_files": [],
            "skipped_unprocessed": 0,
            "skipped_recent": 0,
            "bytes_freed": 0,
            "errors": [f"Cartella non trovata: {arch}"],
        }

    ref_now = now or datetime.now()
    cutoff = ref_now - timedelta(days=int(days))
    target_exts = AUDIO_EXTENSIONS + (IMAGE_EXTENSIONS if include_images else ())

    folders_inspected = 0
    skipped_unprocessed = 0
    skipped_recent = 0
    eligible_files = []
    deleted_files = []
    bytes_freed = 0
    errors = []

    for folder in sorted(arch.iterdir()):
        if not folder.is_dir() or folder.name.startswith((".", "_")):
            continue
        media_files = sorted(
            f for f in folder.iterdir()
            if f.is_file() and f.suffix.lower() in target_exts
        )
        if not media_files:
            continue

        folders_inspected += 1
        ok, _reason = is_folder_fully_processed(folder)
        if not ok:
            skipped_unprocessed += 1
            continue

        folder_dt = get_folder_age_date(folder, media_files[0])
        if folder_dt >= cutoff:
            skipped_recent += 1
            continue

        for mf in media_files:
            try:
                sz = mf.stat().st_size
            except OSError as exc:
                errors.append(f"{mf}: {exc}")
                continue
            item = {
                "folder": folder.name,
                "file": mf.name,
                "path": str(mf),
                "date": folder_dt.strftime("%Y-%m-%d"),
                "size_bytes": sz,
            }
            eligible_files.append(item)
            if apply:
                try:
                    mf.unlink()
                    deleted_files.append(item)
                    bytes_freed += sz
                except OSError as exc:
                    errors.append(f"{mf}: {exc}")
            else:
                bytes_freed += sz

    return {
        "archive_dir": str(arch),
        "apply": apply,
        "days": int(days),
        "include_images": bool(include_images),
        "folders_inspected": folders_inspected,
        "eligible_count": len(eligible_files),
        "deleted_count": len(deleted_files),
        "skipped_unprocessed": skipped_unprocessed,
        "skipped_recent": skipped_recent,
        "bytes_freed": bytes_freed,
        "mb_freed": round(bytes_freed / (1024 * 1024), 2),
        "eligible_files": eligible_files,
        "errors": errors,
    }


def get_archive_storage_stats(archive_dir):
    """Calcola la ripartizione reale dello spazio in archivio e lo spazio libero su disco."""
    arch = Path(archive_dir)
    cats = {
        "audio": {"count": 0, "bytes": 0},
        "images": {"count": 0, "bytes": 0},
        "pdf": {"count": 0, "bytes": 0},
        "text_json_md": {"count": 0, "bytes": 0},
        "other": {"count": 0, "bytes": 0},
    }
    dates = []
    if arch.exists():
        for root_str, _dirs, files in os.walk(arch):
            p_root = Path(root_str)
            if p_root.parent == arch and not p_root.name.startswith(("_", ".")):
                m = FOLDER_DATE_RE.match(p_root.name)
                if m:
                    dates.append(f"{m.group(1)}-{m.group(2)}-{m.group(3)}")
            for fn in files:
                fp = p_root / fn
                try:
                    sz = fp.stat().st_size
                except OSError:
                    continue
                ext = fp.suffix.lower()
                if ext in AUDIO_EXTENSIONS:
                    k = "audio"
                elif ext in IMAGE_EXTENSIONS:
                    k = "images"
                elif ext == ".pdf":
                    k = "pdf"
                elif ext in (".txt", ".json", ".md"):
                    k = "text_json_md"
                else:
                    k = "other"
                cats[k]["count"] += 1
                cats[k]["bytes"] += sz

    total_bytes = sum(v["bytes"] for v in cats.values())
    disk_total_gb = 0.0
    disk_free_gb = 0.0
    disk_used_pct = 0.0
    try:
        target_for_du = arch if arch.exists() else Path("/")
        du = shutil.disk_usage(target_for_du)
        disk_total_gb = round(du.total / (1024 ** 3), 2)
        disk_free_gb = round(du.free / (1024 ** 3), 2)
        disk_used_pct = round((du.used / du.total) * 100.0, 1) if du.total else 0.0
    except OSError:
        pass

    return {
        "archive_dir": str(arch),
        "total_bytes": total_bytes,
        "total_mb": round(total_bytes / (1024 * 1024), 1),
        "total_gb": round(total_bytes / (1024 ** 3), 2),
        "categories": cats,
        "date_min": min(dates) if dates else None,
        "date_max": max(dates) if dates else None,
        "dated_folders": len(dates),
        "disk_total_gb": disk_total_gb,
        "disk_free_gb": disk_free_gb,
        "disk_used_pct": disk_used_pct,
    }


def send_telegram_cleanup_alert(res, bot_token, chat_id, timeout=10):
    """Invia avviso Telegram quando esistono file audio elaborati oltre la soglia (senza cancellare nulla)."""
    token = (bot_token or "").strip()
    cid = str(chat_id or "").strip()
    if not token or not cid or cid == "0" or res.get("apply") or res.get("eligible_count", 0) <= 0:
        return False, "Nessun invio richiesto"

    msg = (
        f"🧹 *SegretarIA — Avviso Spazio Archivio*\n\n"
        f"Ci sono *{res['eligible_count']} file audio originali* già elaborati "
        f"(con trascrizione, JSON e appunto completi) più vecchi di *{res['days']} giorni* "
        f"per un totale di *{res['mb_freed']} MB*.\n\n"
        f"Nessun file è stato eliminato: apri la Dashboard Streamlit nella scheda "
        f"*⚙️ Stato Sistema* se vuoi cancellarli manualmente o lasciarli in archivio."
    )
    payload = urllib.parse.urlencode({
        "chat_id": cid,
        "text": msg,
        "parse_mode": "Markdown",
    }).encode("utf-8")
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=payload,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        return bool(raw.get("ok")), "Avviso Telegram inviato"
    except Exception as exc:
        return False, f"Errore Telegram: {exc}"


def main():
    parser = argparse.ArgumentParser(description="SegretarIA - Gestione Spazio & Pulizia Audio (Episodio 11)")
    parser.add_argument("--archive-dir", default="/root/SegretarIA/2_Archivio", help="Percorso 2_Archivio")
    parser.add_argument("--days", type=int, default=365, help="Soglia minima giorni dalla registrazione (default: 365 = 1 anno)")
    parser.add_argument("--apply", action="store_true", help="Esegue realmente la cancellazione (senza: solo Dry-Run / Avviso)")
    parser.add_argument("--include-images", action="store_true", help="Include anche immagini oltre ai file audio")
    parser.add_argument("--stats", action="store_true", help="Mostra la ripartizione dello spazio occupato in archivio")
    parser.add_argument("--notify-telegram", action="store_true", help="Invia avviso Telegram se ci sono file oltre soglia (solo senza --apply)")
    parser.add_argument("--telegram-token", default=os.environ.get("TELEGRAM_BOT_TOKEN", ""), help="Token Bot Telegram (o env TELEGRAM_BOT_TOKEN)")
    parser.add_argument("--telegram-chat-id", default=os.environ.get("TELEGRAM_CHAT_ID", ""), help="Chat ID Telegram (o env TELEGRAM_CHAT_ID)")
    parser.add_argument("--json", action="store_true", help="Output JSON dettagliato")
    args = parser.parse_args()

    res = run_cleanup(
        archive_dir=args.archive_dir,
        days=args.days,
        apply=args.apply,
        include_images=args.include_images,
    )
    stats = get_archive_storage_stats(args.archive_dir) if args.stats or args.json else None

    tg_status = None
    if args.notify_telegram and not args.apply and res.get("eligible_count", 0) > 0:
        ok_tg, msg_tg = send_telegram_cleanup_alert(res, args.telegram_token, args.telegram_chat_id)
        tg_status = {"sent": ok_tg, "detail": msg_tg}

    if args.json:
        out = dict(res)
        if stats:
            out["storage_stats"] = stats
        if tg_status:
            out["telegram_alert"] = tg_status
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return

    mode_lbl = "APPLICATA (ELIMINAZIONE REALE)" if res["apply"] else "SOLO CONTROLLO / AVVISO (NESSUN FILE RIMOSSO)"
    print(f"=== SegretarIA Gestione Audio > {res['days']}gg [{mode_lbl}] ===")
    if stats:
        c = stats["categories"]
        print(
            f"Spazio totale       : {stats['total_mb']} MB ({stats['total_gb']} GB) "
            f"[{stats['date_min']} -> {stats['date_max']}, {stats['dated_folders']} cartelle] | "
            f"Disco libero: {stats['disk_free_gb']} GB / {stats['disk_total_gb']} GB"
        )
        print(
            f"Dettaglio           : audio={c['audio']['bytes']/(1024*1024):.1f} MB ({c['audio']['count']}), "
            f"img={c['images']['bytes']/(1024*1024):.1f} MB ({c['images']['count']}), "
            f"pdf={c['pdf']['bytes']/(1024*1024):.1f} MB ({c['pdf']['count']}), "
            f"testi/json={c['text_json_md']['bytes']/(1024*1024):.1f} MB ({c['text_json_md']['count']})"
        )
    print(f"Archivio            : {res['archive_dir']}")
    print(f"Cartelle con media  : {res['folders_inspected']}")
    print(f"Saltate (< {res['days']}gg)   : {res['skipped_recent']}")
    print(f"Saltate (non pronte): {res['skipped_unprocessed']}")
    verb = "Eliminati" if res["apply"] else "Elegibili"
    print(f"File media {verb}: {res['eligible_count']} ({res['mb_freed']} MB)")
    for item in res["eligible_files"][:20]:
        print(f"  - [{item['date']}] {item['folder']}/{item['file']} ({item['size_bytes'] / (1024*1024):.2f} MB)")
    if len(res["eligible_files"]) > 20:
        print(f"  ... e altri {len(res['eligible_files']) - 20} file.")
    if tg_status:
        print(f"Avviso Telegram     : {tg_status['detail']}")
    if res["errors"]:
        print(f"Errori ({len(res['errors'])}): {res['errors']}")


if __name__ == "__main__":
    main()
